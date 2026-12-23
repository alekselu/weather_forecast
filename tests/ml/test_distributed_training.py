"""Tests for distributed training coordination, versioning and rollback."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import create_engine

from app.db.base import Base
from app.db.models import city as city_model  # noqa: F401
from app.db.models.city import City
from app.db.models.weather_daily import WeatherDaily
from app.db.models.weather_hourly import WeatherHourly
from app.db.models.training import ModelVersion, TrainingRun, TrainingTask
from app.db.session import ConnectionParams
from app.ml.models.forecaster_ensemble import ForecasterGate
from app.ml.storage.artifact_store import LocalArtifactStore
from app.ml.training.coordinator import TrainingCoordinator
from app.ml.training.keys import format_city_key
from app.ml.training.training_registry import DuplicateTrainingRun, TrainingRegistry
from app.params import DAILY_PARAMS, HOURLY_PARAMS
from app.router.messages.messages import DailyDataParams, HourlyDataParams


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
    monkeypatch.setattr(
        "app.ml.training.training_registry.get_db_connections", lambda: conn
    )
    monkeypatch.setattr("app.ml.training.city_trainer.get_db_connections", lambda: conn)
    store = LocalArtifactStore(tmp_path / "models")
    with conn.session_scope() as session:
        session.add(City(name="Alpha", latitude=59.57, longitude=30.19))
        session.add(City(name="Beta", latitude=55.75, longitude=37.62))
        session.flush()
        for city_id in (1, 2):
            for day in range(16):
                session.add(
                    WeatherDaily(
                        city_id=city_id,
                        date=date(2025, 1, 1) + timedelta(days=day),
                        **{target: float(day) for target in DAILY_PARAMS},
                    )
                )
            for hour in range(48):
                session.add(
                    WeatherHourly(
                        city_id=city_id,
                        datetime=datetime(2025, 1, 1) + timedelta(hours=hour),
                        **{target: float(hour % 24) for target in HOURLY_PARAMS},
                    )
                )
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
    assert len(tasks) == len(cities) * (len(DAILY_PARAMS) + len(HOURLY_PARAMS))
    identities = {(t.city_id, t.target, t.granularity) for t in tasks}
    assert len(identities) == len(tasks)
    assert {t.granularity for t in tasks} == {"daily", "hourly"}


@pytest.mark.parametrize(
    ("city_count", "granularity", "cap", "expected_parallelism"),
    [(1, "hourly", 4, 1), (1, None, 4, 2), (2, None, 4, 4), (2, None, 2, 2)],
)
def test_adaptive_parallelism_uses_actual_task_count(
    sqlite_env, city_count, granularity, cap, expected_parallelism
):
    registry = TrainingRegistry()
    run = registry.create_run("full", "manual", cap)
    tasks = registry.create_tasks(
        run.id, registry.list_cities()[:city_count], granularity, tasks_per_worker=12
    )
    assert tasks
    assert registry.get_run(run.id).parallelism == expected_parallelism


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
    store.put_ensemble(
        "v1", first, {"cities": ["59.57000,30.19000", "55.75000,37.62000"]}
    )

    registry = TrainingRegistry()
    registry.publish_version("v1", "uri", "abc", {}, None)

    merged = first.clone()
    merged.register_model(
        "temperature_2m_mean", DummyModel("alpha-new"), city="59.57,30.19"
    )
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
    with patch.object(
        store, "validate_ensemble", side_effect=ValueError("bad artifact")
    ):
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
    with patch("app.ml.training.coordinator.get_training_backend"):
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
    uri, checksum = store.put_ensemble(
        "v-test", ensemble, {"cities": ["59.57000,30.19000"]}
    )
    assert Path(uri).exists()
    meta = store.validate_ensemble("v-test")
    assert meta["checksum"] == checksum


def test_real_hourly_training_and_prediction(sqlite_env, monkeypatch):
    from app.ml.training.city_trainer import train_city_target
    from app.ml.predictor import Predictor
    from app.ml.registry import ModelRegistry
    from app.schemas.forecast import PredictRequest

    conn, _, _ = sqlite_env
    monkeypatch.setattr("app.ml.predictor.get_db_connections", lambda: conn)
    payload = train_city_target(1, "temperature_2m", "hourly")
    ensemble = ForecasterGate()
    ensemble.register_model(payload["target"], payload["model"], payload["city_key"])
    registry = ModelRegistry()
    registry._active = ensemble
    result = Predictor(registry).predict(
        PredictRequest(
            latitude=59.57,
            longitude=30.19,
            start_date=date(2025, 1, 3),
            end_date=date(2025, 1, 4),
            hourly=["temperature_2m"],
            daily=[],
        )
    )
    assert len(result.hourly["temperature_2m"]) == 48
    assert all(value == value for value in result.hourly["temperature_2m"])
    later = Predictor(registry).predict(
        PredictRequest(
            latitude=59.57,
            longitude=30.19,
            start_date=date(2025, 1, 4),
            end_date=date(2025, 1, 4),
            hourly=["temperature_2m"],
            daily=[],
        )
    )
    assert later.hourly["temperature_2m"] == result.hourly["temperature_2m"][24:]


def test_hourly_ingestion_upserts_without_losing_time(sqlite_env, monkeypatch):
    from app.db.utils import ApiDbProxy
    from app.router.messages.messages import (
        PlacedResponseData,
        ResponseData,
        ResponseParams,
        ResponseSpecificParams,
    )
    from app.utils.structures import City as PlaceCity, Coordinates

    conn, _, _ = sqlite_env
    monkeypatch.setattr(ApiDbProxy, "connection", conn)
    response = PlacedResponseData(
        coords=Coordinates(59.57, 30.19),
        data=ResponseData(
            data=[
                ResponseParams(
                    ResponseSpecificParams("2025-01-03T01:00"),
                    HourlyDataParams(temperature_2m=1.5),
                ),
                ResponseParams(
                    ResponseSpecificParams("2025-01-03T02:00"),
                    HourlyDataParams(temperature_2m=2.5),
                ),
                ResponseParams(
                    ResponseSpecificParams("2025-01-03"),
                    DailyDataParams(temperature_2m_mean=9.0),
                ),
            ]
        ),
    )
    proxy = ApiDbProxy()
    proxy.insert_into_table(PlaceCity("Alpha"), response)
    proxy.insert_into_table(PlaceCity("Alpha"), response)
    with conn.get_session() as session:
        hourly = (
            session.query(WeatherHourly)
            .filter(
                WeatherHourly.city_id == 1,
                WeatherHourly.datetime >= datetime(2025, 1, 3),
            )
            .order_by(WeatherHourly.datetime)
            .all()
        )
        assert [row.datetime.hour for row in hourly] == [1, 2]
        assert [row.temperature_2m for row in hourly] == [1.5, 2.5]
        daily = (
            session.query(WeatherDaily)
            .filter_by(city_id=1, date=date(2025, 1, 3))
            .one()
        )
        assert daily.temperature_2m_mean == 9.0


def test_concurrent_run_reservation(sqlite_env):
    def reserve(scope, city_id):
        try:
            return TrainingRegistry().create_run(scope, "test", 2, city_id).id
        except DuplicateTrainingRun:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(reserve, "full", None)
        second = pool.submit(reserve, "city", 1)
        results = [first.result(), second.result()]
    assert sum(result is not None for result in results) == 1


def test_task_claim_and_retry_are_exclusive(sqlite_env):
    registry = TrainingRegistry()
    run = registry.create_run("full", "test", 2)
    task = registry.create_tasks(run.id, registry.list_cities()[:1])[0]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda worker: TrainingRegistry().claim_task(task.id, worker, 2),
                ["a", "b"],
            )
        )
    assert sum(result is not None for result in results) == 1
    registry.reset_stale_running_tasks(run.id, 2)
    attempt = registry.claim_task(task.id, "retry", 2)
    assert attempt.attempt == 2
    registry.reset_stale_running_tasks(run.id, 2)
    assert registry.claim_task(task.id, "exhausted", 2) is None


@pytest.mark.parametrize("cap,tasks_per_worker", [(2, 0), (4, 12)])
def test_k8s_job_spreads_across_hosts(sqlite_env, monkeypatch, cap, tasks_per_worker):
    from app.ml.training.backends import KubernetesTrainingBackend
    from kubernetes import client, config

    registry = TrainingRegistry()
    run = registry.create_run("full", "test", cap)
    registry.create_tasks(
        run.id, registry.list_cities()[:1], tasks_per_worker=tasks_per_worker
    )
    batch = MagicMock()
    batch.list_namespaced_job.return_value.items = []
    batch.read_namespaced_job.return_value.status.conditions = [
        client.V1JobCondition(type="Complete", status="True")
    ]
    monkeypatch.setattr(config, "load_incluster_config", lambda: None)
    monkeypatch.setattr(client, "BatchV1Api", lambda: batch)
    KubernetesTrainingBackend().run_tasks(registry, sqlite_env[1], run.id)
    spec = batch.create_namespaced_job.call_args.kwargs["body"].spec
    assert spec.completion_mode == "Indexed"
    assert spec.parallelism == 2
    assert spec.backoff_limit_per_index == 0
    assert (
        spec.template.spec.topology_spread_constraints[0].topology_key
        == "kubernetes.io/hostname"
    )


def test_recovery_attaches_to_existing_k8s_job(sqlite_env, monkeypatch):
    from app.ml.training.backends import KubernetesTrainingBackend
    from kubernetes import client, config

    registry = TrainingRegistry()
    run = registry.create_run("full", "test", 2)
    tasks = registry.create_tasks(run.id, registry.list_cities()[:1])
    registry.claim_task(tasks[0].id, "worker", 3)
    batch = MagicMock()
    job = MagicMock()
    job.status.conditions = []
    job.metadata.name = "existing-job"
    job.spec.active_deadline_seconds = 20
    batch.list_namespaced_job.return_value.items = [job]
    monkeypatch.setattr(config, "load_incluster_config", lambda: None)
    monkeypatch.setattr(client, "BatchV1Api", lambda: batch)
    backend = KubernetesTrainingBackend()
    with patch.object(backend, "_wait_job") as wait:
        backend.run_tasks(registry, sqlite_env[1], run.id)
        wait.assert_called_once()
    batch.create_namespaced_job.assert_not_called()
    assert registry.list_tasks(run.id, statuses=("running",))[0].id == tasks[0].id


@pytest.mark.asyncio
async def test_real_run_publishes_daily_and_hourly_to_both_replicas(
    sqlite_env, monkeypatch
):
    from app.ml.registry import ModelRegistry

    conn, store, _ = sqlite_env
    monkeypatch.setattr(
        "app.ml.storage.artifact_store.get_artifact_store", lambda: store
    )
    registry = TrainingRegistry()
    run = registry.create_run("full", "test", 1)
    with conn.session_scope() as session:
        session.add_all(
            [
                TrainingTask(
                    run_id=run.id,
                    city_id=1,
                    target="temperature_2m_mean",
                    granularity="daily",
                ),
                TrainingTask(
                    run_id=run.id,
                    city_id=1,
                    target="temperature_2m",
                    granularity="hourly",
                ),
            ]
        )
    TrainingCoordinator(registry, store).execute_run(run.id)
    finished = registry.get_run(run.id)
    active = registry.get_active_version()
    assert finished.status == "succeeded"
    assert finished.version_id == active.version_id
    key = format_city_key(59.57, 30.19)
    for replica in (ModelRegistry(), ModelRegistry()):
        assert await replica.reload_active_from_store()
        assert replica.version == active.version_id
        assert replica.has_models(key, ["temperature_2m_mean", "temperature_2m"])


def test_run_uses_persisted_xgboost_algorithm(sqlite_env, monkeypatch):
    from app.config import settings
    from app.ml.models.xgb_forecaster import XGBForecaster
    from app.ml.predictor import Predictor
    from app.ml.registry import ModelRegistry
    from app.schemas.forecast import PredictRequest

    conn, store, _ = sqlite_env
    monkeypatch.setattr("app.ml.predictor.get_db_connections", lambda: conn)
    monkeypatch.setattr(settings, "TRAINING_ALGORITHM", "xgboost")
    registry = TrainingRegistry()
    run = registry.create_run("full", "test", 1)
    monkeypatch.setattr(settings, "TRAINING_ALGORITHM", "sarimax")

    with conn.session_scope() as session:
        session.add(
            TrainingTask(
                run_id=run.id,
                city_id=1,
                target="temperature_2m",
                granularity="hourly",
            )
        )
    TrainingCoordinator(registry, store).execute_run(run.id)
    active = registry.get_active_version()
    ensemble, _ = store.load_ensemble(active.version_id)
    key = format_city_key(59.57, 30.19)
    assert registry.get_run(run.id).model_type == "xgboost"
    assert isinstance(ensemble.models["temperature_2m"][key], XGBForecaster)
    instance = ModelRegistry()
    instance._active = ensemble
    result = Predictor(instance).predict(
        PredictRequest(
            latitude=59.57,
            longitude=30.19,
            start_date=date(2025, 1, 3),
            end_date=date(2025, 1, 3),
            hourly=["temperature_2m"],
            daily=[],
        )
    )
    assert len(result.hourly["temperature_2m"]) == 24


def test_distributed_sarimax_optuna_tuning(sqlite_env):
    from app.ml.training.city_trainer import train_city_target

    payload = train_city_target(1, "temperature_2m", "hourly", tuning_trials=1)
    params = payload["metrics"]["best_params"]
    assert params is not None
    assert payload["model"].order == (params["p"], params["d"], params["q"])
    assert payload["metrics"]["tuning_trials"] == 1
