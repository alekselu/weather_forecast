"""Central training-run status stored in PostgreSQL/SQLite."""

from __future__ import annotations

import json
import math
import threading
from contextlib import contextmanager
from datetime import datetime
from typing import Iterable

from sqlalchemy import distinct, func, select, text, update
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.db.models.city import City
from app.db.models.training import (
    ACTIVE_RUN_STATUSES,
    ModelVersion,
    TrainingRun,
    TrainingTask,
)
from app.db.session import get_db_connections
from app.ml.training.city_trainer import (
    TRAINING_SOURCES,
    training_conditions,
    minimum_training_rows,
)

_LOCAL_EXECUTION_LOCK = threading.Lock()


class DuplicateTrainingRun(Exception):
    """Raised when an equivalent training run is already active."""


class TrainingRegistry:
    def __init__(self) -> None:
        self._conn = get_db_connections()

    @contextmanager
    def execution_lock(self, run_id: int):
        """Own a run until its coordinator exits, including process crashes.

        PostgreSQL advisory locks are released with their connection. Local
        SQLite execution has one coordinator process and a thread-level lock.
        """
        engine = self._conn.engine
        if engine.dialect.name == "postgresql":
            with engine.connect().execution_options(
                isolation_level="AUTOCOMMIT"
            ) as conn:
                args = {"namespace": 742305, "run_id": run_id}
                acquired = conn.scalar(
                    text("SELECT pg_try_advisory_lock(:namespace, :run_id)"), args
                )
                try:
                    yield acquired
                finally:
                    if acquired:
                        conn.execute(
                            text("SELECT pg_advisory_unlock(:namespace, :run_id)"), args
                        )
        else:
            acquired = _LOCAL_EXECUTION_LOCK.acquire(blocking=False)
            try:
                yield acquired
            finally:
                if acquired:
                    _LOCAL_EXECUTION_LOCK.release()

    @staticmethod
    def _lock_publication(session) -> None:
        dialect = session.get_bind().dialect.name
        if dialect == "postgresql":
            session.execute(text("SELECT pg_advisory_xact_lock(742305, 0)"))
        elif dialect == "sqlite":
            session.execute(text("BEGIN IMMEDIATE"))

    def create_run(
        self,
        scope: str,
        trigger: str,
        parallelism: int,
        city_id: int | None = None,
    ) -> TrainingRun:
        with self._conn.session_scope() as session:
            self._lock_publication(session)
            existing = session.query(TrainingRun).filter(
                TrainingRun.status.in_(ACTIVE_RUN_STATUSES)
            )
            if existing.first() is not None:
                raise DuplicateTrainingRun(
                    "An active training run already exists; refusing overlapping publish"
                )
            run = TrainingRun(
                scope=scope,
                city_id=city_id,
                status="pending",
                parallelism=parallelism,
                model_type=settings.TRAINING_ALGORITHM,
                tuning_trials=settings.TRAINING_TUNING_TRIALS,
                trigger=trigger,
                created_at=datetime.utcnow(),
            )
            session.add(run)
            try:
                session.flush()
            except IntegrityError as exc:
                raise DuplicateTrainingRun(
                    "Active training run already exists"
                ) from exc
            session.refresh(run)
            session.expunge(run)
            return run

    def mark_running(self, run_id: int) -> None:
        self._update_run(run_id, status="running", started_at=datetime.utcnow())

    def mark_aggregating(self, run_id: int) -> None:
        self._update_run(run_id, status="aggregating")

    def mark_succeeded(self, run_id: int, version_id: str) -> None:
        self._update_run(
            run_id,
            status="succeeded",
            version_id=version_id,
            finished_at=datetime.utcnow(),
        )

    def mark_failed(self, run_id: int, error: str) -> None:
        self._update_run(
            run_id,
            status="failed",
            error=error[:4000],
            finished_at=datetime.utcnow(),
        )

    def _update_run(self, run_id: int, **fields) -> None:
        with self._conn.session_scope() as session:
            run = session.get(TrainingRun, run_id)
            if run is None:
                raise ValueError(f"Unknown training run {run_id}")
            for key, value in fields.items():
                setattr(run, key, value)

    def get_run(self, run_id: int) -> TrainingRun | None:
        with self._conn.get_session() as session:
            run = session.get(TrainingRun, run_id)
            if run is None:
                return None
            session.expunge(run)
            return run

    def has_active_run(
        self, scope: str | None = None, city_id: int | None = None
    ) -> bool:
        with self._conn.get_session() as session:
            query = session.query(TrainingRun).filter(
                TrainingRun.status.in_(ACTIVE_RUN_STATUSES)
            )
            if scope is not None:
                query = query.filter(TrainingRun.scope == scope)
            if city_id is not None:
                query = query.filter(TrainingRun.city_id == city_id)
            return query.first() is not None

    def list_cities(self, city_id: int | None = None) -> list[City]:
        with self._conn.get_session() as session:
            query = session.query(City)
            if city_id is not None:
                query = query.filter(City.id == city_id)
            cities = query.order_by(City.id).all()
            for city in cities:
                session.expunge(city)
            return cities

    def create_tasks(
        self,
        run_id: int,
        cities: Iterable[City],
        granularity: str | None = None,
        tasks_per_worker: int = 0,
    ) -> list[TrainingTask]:
        created: list[TrainingTask] = []
        granularities = (granularity,) if granularity else tuple(TRAINING_SOURCES)
        with self._conn.session_scope() as session:
            run = session.get(TrainingRun, run_id)
            if run is None:
                raise ValueError(f"Unknown run {run_id}")
            for city in cities:
                for period in granularities:
                    table, timestamp, targets, _ = TRAINING_SOURCES[period]
                    minimum = minimum_training_rows(
                        period, run.model_type, run.tuning_trials
                    )
                    conditions = training_conditions(session, city.id, period)
                    for target in sorted(targets):
                        column = getattr(table, target)
                        rows = session.scalar(
                            select(func.count(distinct(timestamp))).where(
                                *conditions, column.isnot(None)
                            )
                        )
                        if rows < minimum:
                            continue
                        task = TrainingTask(
                            run_id=run_id,
                            city_id=city.id,
                            target=target,
                            granularity=period,
                            status="pending",
                            attempt=0,
                        )
                        session.add(task)
                        created.append(task)
            if tasks_per_worker > 0 and created:
                # Persist the selected concurrency in the same transaction as
                # the task list, so retries and coordinator recovery reuse it.
                run.parallelism = max(
                    1, min(run.parallelism, math.ceil(len(created) / tasks_per_worker))
                )
            session.flush()
            for task in created:
                session.refresh(task)
                session.expunge(task)
        return created

    def list_tasks(
        self, run_id: int, statuses: tuple[str, ...] | None = None
    ) -> list[TrainingTask]:
        with self._conn.get_session() as session:
            query = session.query(TrainingTask).filter(TrainingTask.run_id == run_id)
            if statuses:
                query = query.filter(TrainingTask.status.in_(statuses))
            tasks = query.order_by(TrainingTask.id).all()
            for task in tasks:
                session.expunge(task)
            return tasks

    def claim_task(
        self, task_id: int, worker: str, max_attempts: int
    ) -> TrainingTask | None:
        with self._conn.session_scope() as session:
            stmt = (
                update(TrainingTask)
                .where(
                    TrainingTask.id == task_id,
                    TrainingTask.status == "pending",
                    TrainingTask.attempt < max_attempts,
                    TrainingTask.run_id.in_(
                        select(TrainingRun.id).where(
                            TrainingRun.status.in_(("pending", "running"))
                        )
                    ),
                )
                .values(
                    status="running",
                    attempt=TrainingTask.attempt + 1,
                    worker=worker,
                    started_at=datetime.utcnow(),
                    finished_at=None,
                    error=None,
                )
                .returning(TrainingTask)
            )
            task = session.execute(stmt).scalar_one_or_none()
            if task is not None:
                session.expunge(task)
            return task

    def task_succeeded(self, task_id: int) -> bool:
        with self._conn.get_session() as session:
            task = session.get(TrainingTask, task_id)
            return task is not None and task.status == "succeeded"

    def complete_task(
        self,
        task_id: int,
        artifact_uri: str,
        metrics: dict | None = None,
        attempt: int | None = None,
    ) -> None:
        with self._conn.session_scope() as session:
            task = session.get(TrainingTask, task_id)
            if task is None:
                raise ValueError(f"Unknown task {task_id}")
            if attempt is not None and (
                task.status != "running" or task.attempt != attempt
            ):
                raise RuntimeError(f"Stale training task completion: {task_id}")
            task.status = "succeeded"
            task.artifact_uri = artifact_uri
            task.metrics_json = json.dumps(metrics or {})
            task.finished_at = datetime.utcnow()
            task.error = None

    def fail_task(
        self, task_id: int, error: str, max_attempts: int, attempt: int | None = None
    ) -> None:
        with self._conn.session_scope() as session:
            task = session.get(TrainingTask, task_id)
            if task is None:
                raise ValueError(f"Unknown task {task_id}")
            if attempt is not None and (
                task.status != "running" or task.attempt != attempt
            ):
                return
            task.error = error[:4000]
            task.finished_at = datetime.utcnow()
            if task.attempt < max_attempts:
                task.status = "pending"
            else:
                task.status = "failed"

    def reset_stale_running_tasks(self, run_id: int, max_attempts: int = 3) -> int:
        """Return unfinished running tasks to pending after coordinator restart."""
        reset = 0
        with self._conn.session_scope() as session:
            tasks = (
                session.query(TrainingTask)
                .filter(
                    TrainingTask.run_id == run_id,
                    TrainingTask.status == "running",
                )
                .all()
            )
            for task in tasks:
                task.status = "pending" if task.attempt < max_attempts else "failed"
                task.error = "Worker ended before reporting its result"
                reset += 1
        return reset

    def unfinished_runs(self) -> list[TrainingRun]:
        with self._conn.get_session() as session:
            runs = (
                session.query(TrainingRun)
                .filter(TrainingRun.status.in_(ACTIVE_RUN_STATUSES))
                .all()
            )
            for run in runs:
                session.expunge(run)
            return runs

    def publish_version(
        self,
        version_id: str,
        artifact_uri: str,
        checksum: str,
        metrics: dict | None,
        parent_version: str | None,
        run_id: int | None = None,
    ) -> None:
        with self._conn.session_scope() as session:
            self._lock_publication(session)
            session.query(ModelVersion).filter(ModelVersion.is_active.is_(True)).update(
                {"is_active": False, "status": "retired"}
            )
            row = (
                session.query(ModelVersion)
                .filter(ModelVersion.version_id == version_id)
                .one_or_none()
            )
            now = datetime.utcnow()
            mae = None
            if metrics and metrics.get("mae") is not None:
                mae = float(metrics["mae"])
            if row is None:
                row = ModelVersion(
                    version_id=version_id,
                    artifact_uri=artifact_uri,
                    checksum=checksum,
                    metrics_json=json.dumps(metrics or {}),
                    parent_version=parent_version,
                    is_active=True,
                    status="active",
                    created_at=now,
                    published_at=now,
                    mae=mae,
                )
                session.add(row)
            else:
                row.artifact_uri = artifact_uri
                row.checksum = checksum
                row.metrics_json = json.dumps(metrics or {})
                row.parent_version = parent_version
                row.is_active = True
                row.status = "active"
                row.published_at = now
                row.mae = mae

            if run_id is not None:
                run = session.get(TrainingRun, run_id)
                if run is None or run.status != "aggregating":
                    raise RuntimeError(f"Run {run_id} is not ready to publish")
                run.status = "succeeded"
                run.version_id = version_id
                run.finished_at = now

    def get_active_version(self) -> ModelVersion | None:
        with self._conn.get_session() as session:
            row = (
                session.query(ModelVersion)
                .filter(ModelVersion.is_active.is_(True))
                .one_or_none()
            )
            if row is None:
                return None
            session.expunge(row)
            return row

    def get_version(self, version_id: str) -> ModelVersion | None:
        with self._conn.get_session() as session:
            row = (
                session.query(ModelVersion)
                .filter(ModelVersion.version_id == version_id)
                .one_or_none()
            )
            if row is None:
                return None
            session.expunge(row)
            return row

    def previous_successful_version(
        self, current_version: str | None
    ) -> ModelVersion | None:
        with self._conn.get_session() as session:
            query = session.query(ModelVersion).filter(
                ModelVersion.status.in_(("retired", "active"))
            )
            if current_version:
                query = query.filter(ModelVersion.version_id != current_version)
            row = query.order_by(ModelVersion.published_at.desc()).first()
            if row is None:
                return None
            session.expunge(row)
            return row

    def rollback_to(self, version_id: str) -> ModelVersion:
        with self._conn.session_scope() as session:
            self._lock_publication(session)
            if (
                session.query(TrainingRun)
                .filter(TrainingRun.status.in_(ACTIVE_RUN_STATUSES))
                .first()
            ):
                raise DuplicateTrainingRun("Cannot roll back while training is active")
            target = (
                session.query(ModelVersion)
                .filter(ModelVersion.version_id == version_id)
                .one_or_none()
            )
            if target is None:
                raise ValueError(f"Unknown model version {version_id}")
            session.query(ModelVersion).filter(ModelVersion.is_active.is_(True)).update(
                {"is_active": False, "status": "retired"}
            )
            target.is_active = True
            target.status = "active"
            target.published_at = datetime.utcnow()
            session.flush()
            session.refresh(target)
            session.expunge(target)
            return target
