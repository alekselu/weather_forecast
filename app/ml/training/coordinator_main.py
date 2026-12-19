"""Entrypoint for CronJob / bootstrap coordinator."""

from __future__ import annotations

import argparse
import logging
import sys

from app.core.logging import setup_logging
from app.ml.training.coordinator import TrainingCoordinator

setup_logging()
logger = logging.getLogger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scope", default="full", choices=("full", "city"))
    parser.add_argument("--city-id", type=int, default=None)
    parser.add_argument("--trigger", default="cron")
    parser.add_argument("--recover", action="store_true")
    args = parser.parse_args()
    coordinator = TrainingCoordinator()
    if args.recover:
        coordinator.recover_unfinished()
        return 0
    result = coordinator.start_run(
        scope=args.scope,
        trigger=args.trigger,
        city_id=args.city_id,
        execute=True,
    )
    logger.info("Coordinator result: %s", result)
    if result["status"] in {"failed"}:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
