"""
ModelRegistry — zero-downtime replacement of ForecasterGate.

Principle:
  - _active  — current ensemble, used for predictions (readonly).
  - _staging — new ensemble, created in the background during retraining.
  - promote() — atomically replace _active with _staging using asyncio.Lock.

Predictions (predict) take _active without blocking - readonly operation is safe with concurrent queries because Python GIL and reference immutability guarantee consistency of ensemble image during the call.
"""
import asyncio
import logging
import datetime
from typing import Optional
from app.ml.core.forecast_model import ForecastModel
from app.ml.models.forecaster_ensemble import ForecasterGate

logger = logging.getLogger(__name__)

ALL_DAILY_PARAMS = [
    "temperature_2m_mean",
    "temperature_2m_min",
    "temperature_2m_max",
    "apparent_temperature_mean",
    "apparent_temperature_min",
    "apparent_temperature_max",
    "precipitation_sum",
    "rain_sum",
    "snowfall_sum",
    "precipitation_hours",
    "pressure_msl_mean",
    "relative_humidity_2m_mean",
    "wind_speed_10m_max",
    "wind_gusts_10m_max",
    "shortwave_radiation_sum",
    "sunshine_duration",
    "uv_index_max",
    "daylight_duration",
    "weather_code",
]
ALL_HOURLY_PARAMS = [
    "temperature_2m",
    "apparent_temperature",
    "precipitation",
    "rain",
    "snowfall",
    "pressure_msl",
    "relative_humidity_2m",
    "wind_speed_10m",
    "wind_gusts_10m",
    "shortwave_radiation",
    "visibility",
    "uv_index",
]


class ModelRegistry:
    def __init__(self) -> None:
        self._active: Optional[ForecasterGate] = None
        self._staging: Optional[ForecasterGate] = None
        self._lock: asyncio.Lock = asyncio.Lock()
        self._version: str = "none"
        self._retraining: bool = False

    # ── Read (non blocking) ─────────────────────────────────────────────
    @property
    def active(self) -> Optional[ForecasterGate]:
        return self._active

    @property
    def version(self) -> str:
        return self._version

    @property
    def retraining(self) -> bool:
        return self._retraining

    def is_ready(self) -> bool:
        return self._active is not None

    def has_city(self, city_key: str) -> bool:
        """
        Возвращает True, если для данного city_key зарегистрирована
        хотя бы одна модель (для любого target).
        """
        return any(
            self._active.has_model(target, city_key) for target in ALL_DAILY_PARAMS
        )

    def register_model(self, target: str, model: ForecastModel, city: str = None):
        self._active.register_model(target=target, model=model, city=city)

    # ── Init at start ────────────────────────────────────────────
    async def load_from_disk(self, path: str) -> None:
        """Load saved ensemble when the container starts."""
        ensemble = ForecasterGate.load(path)
        async with self._lock:
            self._active = ensemble
            self._version = self._read_version(path)
        logger.info("Model loaded from %s (version=%s)", path, self._version)

    # ── Переобучение и атомарная подмена ───────────────────────────────────
    async def begin_retraining(self) -> bool:
        """Returns False if retraining has already begun."""
        async with self._lock:
            if self._retraining:
                return False
            self._retraining = True
        return True

    def set_staging(self, ensemble: ForecasterGate) -> None:
        """Called from the training thread (executor) — without await."""
        self._staging = ensemble

    async def promote(self, version: str) -> None:
        """Atomically replace _active with _staging."""
        async with self._lock:
            if self._staging is None:
                raise RuntimeError("No staging model to promote")
            self._active = self._staging
            self._staging = None
            self._version = version
            self._retraining = False
        logger.info("Model promoted to version=%s", version)

    async def abort_retraining(self) -> None:
        async with self._lock:
            self._staging = None
            self._retraining = False

    @staticmethod
    def _read_version(path: str) -> str:
        import os, json

        meta = os.path.join(path, "meta.json")
        if os.path.exists(meta):
            with open(meta) as f:
                return json.load(f).get("version", "unknown")
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S")
