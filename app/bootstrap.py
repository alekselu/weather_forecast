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

setup_logging()
logger = logging.getLogger(__name__)

DEFAULT_CITY = "Saint Petersburg"


async def bootstrap(city_name: str = DEFAULT_CITY) -> None:
    store = get_artifact_store()
    if isinstance(store, LocalArtifactStore):
        legacy = store.import_legacy_if_needed()
        if legacy:
            logger.info("Imported legacy ensemble as version %s", legacy)

    db = ApiDbProxy()
    cities = db.get_all_cities()
    fetcher = HistoricalFetcher()
    if not cities:
        logger.info("No cities in DB, ingesting %s", city_name)
        await fetcher.ensure_city_history(city_name)
    else:
        for place in cities:
            logger.info("Ensuring historical data for %s", place.city.name)
            await fetcher.ensure_city_history(place.city.name)

    registry = TrainingRegistry()
    coordinator = TrainingCoordinator(registry=registry, store=store)
    coordinator.recover_unfinished()
    if registry.get_active_version() is None:
        logger.info("No active model version, starting initial training")
        result = coordinator.start_run(scope="full", trigger="bootstrap", execute=True)
        logger.info("Bootstrap training result: %s", result)
    else:
        logger.info("Active model version already present, skip initial training")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--city", default=DEFAULT_CITY)
    args = parser.parse_args()
    asyncio.run(bootstrap(args.city))
    return 0


if __name__ == "__main__":
    sys.exit(main())
