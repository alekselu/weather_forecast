"""Create, execute, aggregate and publish a training run."""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from datetime import datetime, timezone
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

        cities = self.registry.list_cities(city_id if scope == "city" else None)
        if not cities:
            self.registry.mark_failed(run.id, "No cities available for training")
            return {"status": "failed", "run_id": run.id, "error": "no_cities"}
        self.registry.create_tasks(run.id, cities)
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
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        stale_after = max(300, int(settings.TRAINING_TASK_TIMEOUT_SEC))
        for run in self.registry.unfinished_runs():
            started = run.started_at or run.created_at
            if started is not None and (now - started).total_seconds() < stale_after:
                logger.info("Skip recover for active training run %s", run.id)
                continue
            logger.info("Recovering unfinished training run %s", run.id)
            self.registry.reset_stale_running_tasks(run.id)
            self.execute_run(run.id)

    def execute_run(self, run_id: int) -> None:
        run = self.registry.get_run(run_id)
        if run is None:
            raise ValueError(f"Unknown run {run_id}")
        self.registry.mark_running(run_id)
        try:
            backend = get_training_backend()
            backend.run_tasks(self.registry, self.store, run_id)
            # Retry remaining pending tasks after first pass.
            for _ in range(settings.TRAINING_MAX_ATTEMPTS):
                pending = self.registry.list_tasks(run_id, statuses=("pending",))
                if not pending:
                    break
                backend.run_tasks(self.registry, self.store, run_id)
            failed = self.registry.list_tasks(run_id, statuses=("failed", "pending", "running"))
            succeeded = self.registry.list_tasks(run_id, statuses=("succeeded",))
            if failed or not succeeded:
                raise RuntimeError(
                    f"Training run {run_id} is incomplete: "
                    f"succeeded={len(succeeded)} unsuccessful={len(failed)}"
                )
            self.registry.mark_aggregating(run_id)
            version_id = self._publish(run_id, succeeded)
            self.registry.mark_succeeded(run_id, version_id)
        except Exception as exc:
            logger.exception("Training run %s failed", run_id)
            self.registry.mark_failed(run_id, str(exc))
            raise

    def _publish(self, run_id: int, tasks) -> str:
        ensemble = self._base_ensemble()
        maes: list[float] = []
        cities = set()
        targets = set()
        for task in tasks:
            payload = self.store.get_task_artifact(task.artifact_uri)
            ensemble.register_model(
                target=payload["target"],
                model=payload["model"],
                city=payload["city_key"],
            )
            cities.add(payload["city_key"])
            targets.add(payload["target"])
            mae = (payload.get("metrics") or {}).get("mae")
            if mae is not None:
                maes.append(float(mae))
        version_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        parent = self.registry.get_active_version()
        metrics = {
            "mae": (sum(maes) / len(maes)) if maes else None,
            "tasks": len(tasks),
            "cities": sorted(cities),
            "targets": sorted(targets),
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
