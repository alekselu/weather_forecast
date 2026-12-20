"""Tests for distributed training coordination, versioning and rollback."""
from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine

from app.db.base import Base
from app.db.models import city as city_model  # noqa: F401
from app.db.models.city import City
from app.db.models.training import ModelVersion, TrainingRun, TrainingTask
from app.db.session import ConnectionParams
from app.ml.models.forecaster_ensemble import ForecasterGate
from app.ml.storage.artifact_store import LocalArtifactStore
from app.ml.training.coordinator import TrainingCoordinator
from app.ml.training.keys import format_city_key
from app.ml.training.training_registry import DuplicateTrainingRun, TrainingRegistry
from app.params import DAILY_PARAMS
from app.router.messages.messages import DailyDataParams


class DummyModel:
    def __init__(self, name: str = "dummy") -> None:
        self.name = name

    def predict(self, *args, **kwargs):
        return [0.0]


@pytest.fixture
def sqlite_env(tmp_path, monkeypatch):
    db_path = tmp_path / "train.db"
    url = f"sqlite+pysqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", url)
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    conn = ConnectionParams(db_url=url, engine=engine)
    monkeypatch.setattr("app.db.session.db_connections", conn)
    monkeypatch.setattr("app.ml.training.training_registry.get_db_connections", lambda: conn)
    monkeypatch.setattr("app.ml.training.city_trainer.get_db_connections", lambda: conn)
    store = LocalArtifactStore(tmp_path / "models")
    with conn.session_scope() as session:
        session.add(City(name="Alpha", latitude=59.57, longitude=30.19))
        session.add(City(name="Beta", latitude=55.75, longitude=37.62))
    return conn, store, tmp_path


def test_city_key_normalization():
    assert format_city_key(59.57, 30.19) == "59.57000,30.19000"


def test_duplicate_full_run_rejected(sqlite_env):
    registry = TrainingRegistry()
    first = registry.create_run("full", "manual", 2)
    assert first.id is not None
    with pytest.raises(DuplicateTrainingRun):
        registry.create_run("full", "manual", 2)


def test_duplicate_city_run_rejected(sqlite_env):
    registry = TrainingRegistry()
    registry.create_run("city", "forecast", 1, city_id=1)
    with pytest.raises(DuplicateTrainingRun):
        registry.create_run("city", "forecast", 1, city_id=1)
    with pytest.raises(DuplicateTrainingRun):
        registry.create_run("city", "forecast", 1, city_id=2)
    with pytest.raises(DuplicateTrainingRun):
        registry.create_run("full", "manual", 1)


def test_task_split_covers_city_and_target(sqlite_env):
    registry = TrainingRegistry()
    run = registry.create_run("full", "manual", 2)
    cities = registry.list_cities()
    tasks = registry.create_tasks(run.id, cities)
    assert len(tasks) == len(cities) * len(DAILY_PARAMS)
    identities = {(t.city_id, t.target, t.granularity) for t in tasks}
    assert len(identities) == len(tasks)


def test_recover_resets_running_tasks(sqlite_env):
    registry = TrainingRegistry()
    run = registry.create_run("full", "manual", 1)
    cities = registry.list_cities()
    tasks = registry.create_tasks(run.id, cities[:1])
    claimed = registry.claim_task(tasks[0].id, "worker-a", 3)
    assert claimed.status == "running"
    reset = registry.reset_stale_running_tasks(run.id)
    assert reset == 1
    pending = registry.list_tasks(run.id, statuses=("pending",))
    assert pending


def test_merge_city_models_keeps_other_cities(sqlite_env):
    store = sqlite_env[1]
    first = ForecasterGate()
    first.register_model("temperature_2m_mean", DummyModel("alpha"), city="59.57,30.19")
    first.register_model("temperature_2m_mean", DummyModel("beta"), city="55.75,37.62")
    store.put_ensemble("v1", first, {"cities": ["59.57000,30.19000", "55.75000,37.62000"]})

    registry = TrainingRegistry()
    registry.publish_version("v1", "uri", "abc", {}, None)

    merged = first.clone()
    merged.register_model("temperature_2m_mean", DummyModel("alpha-new"), city="59.57,30.19")
    assert merged.has_city("55.75,37.62")
    assert merged.has_city("59.57,30.19")


def test_failed_publish_keeps_previous_active(sqlite_env):
    registry = TrainingRegistry()
    store = sqlite_env[1]
    ensemble = ForecasterGate()
    ensemble.register_model("temperature_2m_mean", DummyModel(), city="59.57,30.19")
    uri, checksum = store.put_ensemble("v1", ensemble, {})
    registry.publish_version("v1", uri, checksum, {}, None)

    coordinator = TrainingCoordinator(registry=registry, store=store)
    with patch.object(store, "validate_ensemble", side_effect=ValueError("bad artifact")):
        with pytest.raises(ValueError):
            coordinator._publish(1, [])
    active = registry.get_active_version()
    assert active.version_id == "v1"


def test_missing_active_artifacts_do_not_publish_empty(sqlite_env):
    registry = TrainingRegistry()
    store = sqlite_env[1]
    ensemble = ForecasterGate()
    ensemble.register_model("temperature_2m_mean", DummyModel(), city="59.57,30.19")
    uri, checksum = store.put_ensemble("v1", ensemble, {})
    registry.publish_version("v1", uri, checksum, {}, None)
    coordinator = TrainingCoordinator(registry=registry, store=store)
    with patch.object(store, "load_ensemble", side_effect=FileNotFoundError("missing")):
        with pytest.raises(RuntimeError):
            coordinator._base_ensemble()
    assert registry.get_active_version().version_id == "v1"


def test_rollback_switches_active_pointer(sqlite_env):
    registry = TrainingRegistry()
    store = sqlite_env[1]
    ensemble = ForecasterGate()
    ensemble.register_model("temperature_2m_mean", DummyModel(), city="59.57,30.19")
    uri1, sum1 = store.put_ensemble("v1", ensemble, {})
    uri2, sum2 = store.put_ensemble("v2", ensemble, {})
    registry.publish_version("v1", uri1, sum1, {}, None)
    registry.publish_version("v2", uri2, sum2, {}, "v1")
    coordinator = TrainingCoordinator(registry=registry, store=store)
    rolled = coordinator.rollback("v1")
    assert rolled == "v1"
    assert registry.get_active_version().version_id == "v1"


def test_partial_run_does_not_publish(sqlite_env):
    registry = TrainingRegistry()
    store = sqlite_env[1]
    ensemble = ForecasterGate()
    ensemble.register_model("temperature_2m_mean", DummyModel(), city="59.57,30.19")
    uri, checksum = store.put_ensemble("v1", ensemble, {})
    registry.publish_version("v1", uri, checksum, {}, None)

    run = registry.create_run("full", "manual", 1)
    cities = registry.list_cities()
    tasks = registry.create_tasks(run.id, cities[:1])
    registry.complete_task(tasks[0].id, "unused", {})
    registry.claim_task(tasks[1].id, "worker-a", 1)
    registry.fail_task(tasks[1].id, "boom", max_attempts=1)

    coordinator = TrainingCoordinator(registry=registry, store=store)
    with pytest.raises(RuntimeError):
        coordinator.execute_run(run.id)
    assert registry.get_active_version().version_id == "v1"
    assert registry.get_run(run.id).status == "failed"


def test_daily_ingest_covers_training_targets():
    fields = set(DailyDataParams.field_names())
    missing = set(DAILY_PARAMS) - fields
    assert not missing


def test_atomic_local_write(tmp_path):
    store = LocalArtifactStore(tmp_path)
    ensemble = ForecasterGate()
    ensemble.register_model("temperature_2m_mean", DummyModel(), city="59.57,30.19")
    uri, checksum = store.put_ensemble("v-test", ensemble, {"cities": ["59.57000,30.19000"]})
    assert Path(uri).exists()
    meta = store.validate_ensemble("v-test")
    assert meta["checksum"] == checksum
