"""Create, execute, aggregate and publish a training run."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from uuid import uuid4
from typing import Any

from app.config import settings
from app.ml.models.forecaster_ensemble import ForecasterGate
from app.ml.storage.artifact_store import ArtifactStore, get_artifact_store
from app.ml.training.backends import get_training_backend
from app.ml.training.training_registry import DuplicateTrainingRun, TrainingRegistry

logger = logging.getLogger(__name__)


class TrainingCoordinator:
    def __init__(
        self,
        registry: TrainingRegistry | None = None,
        store: ArtifactStore | None = None,
    ) -> None:
        self.registry = registry or TrainingRegistry()
        self.store = store or get_artifact_store()

    def start_run(
        self,
        scope: str = "full",
        trigger: str = "manual",
        city_id: int | None = None,
        execute: bool = True,
    ) -> dict[str, Any]:
        try:
            run = self.registry.create_run(
                scope=scope,
                trigger=trigger,
                parallelism=settings.TRAINING_PARALLELISM,
                city_id=city_id,
            )
        except DuplicateTrainingRun:
            return {"status": "already_running", "run_id": None}

        if execute:
            self.execute_run(run.id)
            finished = self.registry.get_run(run.id)
            return {
                "status": finished.status if finished else "unknown",
                "run_id": run.id,
                "version_id": finished.version_id if finished else None,
            }
        return {"status": "started", "run_id": run.id}

    def recover_unfinished(self) -> None:
        for run in self.registry.unfinished_runs():
            self.execute_run(run.id)

    def execute_run(self, run_id: int) -> None:
        with self.registry.execution_lock(run_id) as acquired:
            if not acquired:
                logger.info("Run %s already has a coordinator", run_id)
                return
            run = self.registry.get_run(run_id)
            if run is None:
                raise ValueError(f"Unknown run {run_id}")
            if run.status not in ("pending", "running", "aggregating"):
                return

            try:
                self.registry.mark_running(run_id)
                if not self.registry.list_tasks(run_id):
                    cities = self.registry.list_cities(
                        run.city_id if run.scope == "city" else None
                    )
                    if not cities:
                        raise RuntimeError("No cities available for training")
                    if run.scope == "city":
                        from app.ml.training.historical_fetcher import HistoricalFetcher

                        async def ingest():
                            fetcher = HistoricalFetcher()
                            try:
                                await fetcher.ensure_city_history(cities[0].name)
                            finally:
                                await fetcher.aclose()

                        asyncio.run(ingest())
                    tasks = self.registry.create_tasks(
                        run_id,
                        cities,
                        tasks_per_worker=settings.TRAINING_TASKS_PER_WORKER,
                    )
                    if not tasks:
                        raise RuntimeError(
                            "No weather series have enough observations for training"
                        )
                    logger.info(
                        "Training run %s: %s tasks, parallelism=%s (limit=%s)",
                        run_id,
                        len(tasks),
                        self.registry.get_run(run_id).parallelism,
                        run.parallelism,
                    )

                backend = get_training_backend()
                for _ in range(settings.TRAINING_MAX_ATTEMPTS + 1):
                    backend.run_tasks(self.registry, self.store, run_id)
                    if not self.registry.list_tasks(
                        run_id, statuses=("pending", "running")
                    ):
                        break
                failed = self.registry.list_tasks(
                    run_id, statuses=("failed", "pending", "running")
                )
                succeeded = self.registry.list_tasks(run_id, statuses=("succeeded",))
                if failed or not succeeded:
                    raise RuntimeError(
                        f"Training run {run_id} is incomplete: "
                        f"succeeded={len(succeeded)} unsuccessful={len(failed)}"
                    )
                self.registry.mark_aggregating(run_id)
                self._publish(run_id, succeeded)
            except Exception as exc:
                logger.exception("Training run %s failed", run_id)
                self.registry.mark_failed(run_id, str(exc))
                raise

    def _publish(self, run_id: int, tasks) -> str:
        ensemble = self._base_ensemble()
        maes: list[float] = []
        cities = set()
        targets = set()
        algorithms = set()
        for task in tasks:
            payload = self.store.get_task_artifact(task.artifact_uri)
            if (
                payload.get("city_id"),
                payload.get("target"),
                payload.get("granularity", "daily"),
            ) != (task.city_id, task.target, task.granularity):
                raise ValueError(f"Training artifact does not match task {task.id}")
            if payload.get("model") is None:
                raise ValueError(f"Training task {task.id} produced no model")
            ensemble.register_model(
                target=payload["target"],
                model=payload["model"],
                city=payload["city_key"],
            )
            cities.add(payload["city_key"])
            targets.add(payload["target"])
            algorithms.add(payload.get("model_type", "sarimax"))
            mae = (payload.get("metrics") or {}).get("mae")
            if mae is not None:
                maes.append(float(mae))
        version_id = (
            datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
            + "-"
            + uuid4().hex[:12]
        )
        parent = self.registry.get_active_version()
        metrics = {
            "mae": (sum(maes) / len(maes)) if maes else None,
            "tasks": len(tasks),
            "cities": sorted(cities),
            "targets": sorted(targets),
            "algorithms": sorted(algorithms),
        }
        meta = {
            "version": version_id,
            "run_id": run_id,
            "cities": sorted(cities),
            "targets": sorted(targets),
            "metrics": metrics,
            "parent_version": parent.version_id if parent else None,
        }
        uri, checksum = self.store.put_ensemble(version_id, ensemble, meta)
        validated = self.store.validate_ensemble(version_id)
        if not validated:
            raise RuntimeError("Published ensemble failed validation")
        self.registry.publish_version(
            version_id=version_id,
            artifact_uri=uri,
            checksum=checksum,
            metrics=metrics,
            parent_version=parent.version_id if parent else None,
            run_id=run_id,
        )
        return version_id

    def _base_ensemble(self) -> ForecasterGate:
        active = self.registry.get_active_version()
        if active is None:
            return ForecasterGate()
        try:
            ensemble, _meta = self.store.load_ensemble(active.version_id)
            return ensemble.clone() if hasattr(ensemble, "clone") else ensemble
        except Exception as exc:
            logger.exception("Could not load active ensemble %s", active.version_id)
            raise RuntimeError(
                f"Active ensemble {active.version_id} could not be loaded; refusing empty publish"
            ) from exc

    def rollback(self, version_id: str | None = None) -> str:
        if self.registry.has_active_run():
            raise DuplicateTrainingRun("Cannot roll back while training is active")
        current = self.registry.get_active_version()
        target_id = version_id
        if target_id is None:
            previous = self.registry.previous_successful_version(
                current.version_id if current else None
            )
            if previous is None:
                raise RuntimeError("No previous model version to roll back to")
            target_id = previous.version_id
        if not self.store.ensemble_exists(target_id):
            raise FileNotFoundError(f"Artifacts for {target_id} are missing")
        self.store.validate_ensemble(target_id)
        self.registry.rollback_to(target_id)
        return target_id
