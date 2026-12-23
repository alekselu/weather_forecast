"""Initial data load and training for a freshly deployed environment."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from app.core.logging import setup_logging
from app.db.utils import ApiDbProxy
from app.ml.storage.artifact_store import LocalArtifactStore, get_artifact_store
from app.ml.training.coordinator import TrainingCoordinator
from app.ml.training.historical_fetcher import HistoricalFetcher
from app.ml.training.training_registry import TrainingRegistry
from app.ml.training.keys import format_city_key
from app.params import DAILY_PARAMS, HOURLY_PARAMS

setup_logging()
logger = logging.getLogger(__name__)

DEFAULT_CITY = "Saint Petersburg"


async def bootstrap(city_name: str = DEFAULT_CITY) -> None:
    store = get_artifact_store()
    registry = TrainingRegistry()
    coordinator = TrainingCoordinator(registry=registry, store=store)
    await asyncio.to_thread(coordinator.recover_unfinished)

    db = ApiDbProxy()
    cities = db.get_all_cities()
    active = registry.get_active_version()
    if active and cities:
        ensemble, _ = await asyncio.to_thread(store.load_ensemble, active.version_id)
        # Already initialized deployments can be updated without downloading
        # their history again. An old daily-only ensemble needs its hourly models.
        if all(
            any(
                ensemble.has_model(
                    target,
                    format_city_key(place.coords.latitude, place.coords.longitude),
                )
                for target in DAILY_PARAMS
            )
            and any(
                ensemble.has_model(
                    target,
                    format_city_key(place.coords.latitude, place.coords.longitude),
                )
                for target in HOURLY_PARAMS
            )
            for place in cities
        ):
            logger.info("Existing daily and hourly models are ready")
            return

    if isinstance(store, LocalArtifactStore) and active is None:
        legacy = store.import_legacy_if_needed()
        if legacy:
            logger.info("Imported legacy model artifact %s", legacy)

    fetcher = HistoricalFetcher()
    try:
        if not cities:
            await fetcher.ensure_city_history(city_name)
        else:
            for place in cities:
                await fetcher.ensure_city_history(place.city.name)
    finally:
        await fetcher.aclose()

    result = await asyncio.to_thread(coordinator.start_run, "full", "bootstrap")
    logger.info("Bootstrap training result: %s", result)
    if result["status"] not in ("succeeded", "already_running"):
        raise RuntimeError(f"Bootstrap did not publish a model: {result}")
    if registry.get_active_version() is None:
        raise RuntimeError("Initial model is unavailable")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--city", default=DEFAULT_CITY)
    args = parser.parse_args()
    asyncio.run(bootstrap(args.city))
    return 0


if __name__ == "__main__":
    sys.exit(main())
