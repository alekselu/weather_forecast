"""Central training-run status stored in PostgreSQL/SQLite."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Iterable

from sqlalchemy.exc import IntegrityError

from app.db.models.city import City
from app.db.models.training import (
    ACTIVE_RUN_STATUSES,
    ModelVersion,
    TrainingRun,
    TrainingTask,
)
from app.db.models.weather_daily import WeatherDaily
from app.db.session import get_db_connections
from app.params import DAILY_PARAMS


class DuplicateTrainingRun(Exception):
    """Raised when an equivalent training run is already active."""


class TrainingRegistry:
    def __init__(self) -> None:
        self._conn = get_db_connections()

    def create_run(
        self,
        scope: str,
        trigger: str,
        parallelism: int,
        city_id: int | None = None,
    ) -> TrainingRun:
        with self._conn.session_scope() as session:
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
                trigger=trigger,
                created_at=datetime.utcnow(),
            )
            session.add(run)
            try:
                session.flush()
            except IntegrityError as exc:
                raise DuplicateTrainingRun("Active training run already exists") from exc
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

    def has_active_run(self, scope: str | None = None, city_id: int | None = None) -> bool:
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

    def create_tasks(self, run_id: int, cities: Iterable[City], granularity: str = "daily") -> list[TrainingTask]:
        created: list[TrainingTask] = []
        with self._conn.session_scope() as session:
            for city in cities:
                for target in sorted(DAILY_PARAMS):
                    column = getattr(WeatherDaily, target, None)
                    if column is not None:
                        city_rows = (
                            session.query(WeatherDaily)
                            .filter(WeatherDaily.city_id == city.id)
                            .count()
                        )
                        rows = (
                            session.query(WeatherDaily)
                            .filter(
                                WeatherDaily.city_id == city.id,
                                column.isnot(None),
                            )
                            .count()
                        )
                        if city_rows > 0 and rows < 14:
                            continue
                    task = TrainingTask(
                        run_id=run_id,
                        city_id=city.id,
                        target=target,
                        granularity=granularity,
                        status="pending",
                        attempt=0,
                    )
                    session.add(task)
                    created.append(task)
            session.flush()
            for task in created:
                session.refresh(task)
                session.expunge(task)
        return created

    def list_tasks(self, run_id: int, statuses: tuple[str, ...] | None = None) -> list[TrainingTask]:
        with self._conn.get_session() as session:
            query = session.query(TrainingTask).filter(TrainingTask.run_id == run_id)
            if statuses:
                query = query.filter(TrainingTask.status.in_(statuses))
            tasks = query.order_by(TrainingTask.id).all()
            for task in tasks:
                session.expunge(task)
            return tasks

    def claim_task(self, task_id: int, worker: str, max_attempts: int) -> TrainingTask | None:
        with self._conn.session_scope() as session:
            task = session.get(TrainingTask, task_id)
            if task is None:
                return None
            if task.status == "succeeded":
                session.expunge(task)
                return None
            if task.attempt >= max_attempts and task.status == "failed":
                session.expunge(task)
                return None
            task.status = "running"
            task.attempt = int(task.attempt or 0) + 1
            task.worker = worker
            task.started_at = datetime.utcnow()
            task.error = None
            session.flush()
            session.refresh(task)
            session.expunge(task)
            return task

    def complete_task(
        self,
        task_id: int,
        artifact_uri: str,
        metrics: dict | None = None,
    ) -> None:
        with self._conn.session_scope() as session:
            task = session.get(TrainingTask, task_id)
            if task is None:
                raise ValueError(f"Unknown task {task_id}")
            task.status = "succeeded"
            task.artifact_uri = artifact_uri
            task.metrics_json = json.dumps(metrics or {})
            task.finished_at = datetime.utcnow()
            task.error = None

    def fail_task(self, task_id: int, error: str, max_attempts: int) -> None:
        with self._conn.session_scope() as session:
            task = session.get(TrainingTask, task_id)
            if task is None:
                raise ValueError(f"Unknown task {task_id}")
            task.error = error[:4000]
            task.finished_at = datetime.utcnow()
            if task.attempt < max_attempts:
                task.status = "pending"
            else:
                task.status = "failed"

    def reset_stale_running_tasks(self, run_id: int) -> int:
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
                task.status = "pending"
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
    ) -> None:
        with self._conn.session_scope() as session:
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

    def previous_successful_version(self, current_version: str | None) -> ModelVersion | None:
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
