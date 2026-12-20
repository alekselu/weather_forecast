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

from app.ml.models.forecaster_ensemble import ForecasterGate

logger = logging.getLogger(__name__)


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
        if self._active is None:
            return False
        if hasattr(self._active, "has_city"):
            return self._active.has_city(city_key)
        return True

    def has_models(self, city_key: str, targets: list[str]) -> bool:
        if self._active is None:
            return False
        return all(self._active.has_model(target, city_key) for target in targets)

    # ── Init at start ────────────────────────────────────────────
    async def load_from_disk(self, path: str) -> None:
        """Load saved ensemble when the container starts."""
        ensemble = ForecasterGate.load(path)
        async with self._lock:
            self._active = ensemble
            self._version = self._read_version(path)
        logger.info("Model loaded from %s (version=%s)", path, self._version)

    async def load_ensemble(self, ensemble: ForecasterGate, version: str) -> None:
        async with self._lock:
            self._staging = ensemble
        await self.promote(version)

    async def reload_active_from_store(self) -> bool:
        """Load the DB-designated active version. Keep previous model on failure."""
        from app.ml.storage.artifact_store import get_artifact_store
        from app.ml.training.training_registry import TrainingRegistry

        try:
            training_registry = TrainingRegistry()
            active = training_registry.get_active_version()
        except Exception:
            logger.exception("Cannot read active model version from DB")
            return False
        if active is None:
            return False
        if active.version_id == self._version and self._active is not None:
            return True
        try:
            store = get_artifact_store()
            store.validate_ensemble(active.version_id)
            ensemble, _meta = store.load_ensemble(active.version_id)
        except Exception:
            logger.exception(
                "Failed to load model version %s; keeping current active model",
                active.version_id,
            )
            return False
        async with self._lock:
            self._active = ensemble
            self._version = active.version_id
        logger.info("Inference replica switched to version=%s", active.version_id)
        return True

    # ── Переобучение и атомарная подмена ───────────────────────────────────
    async def begin_retraining(self) -> bool:
        """Returns False if retraining has already begun."""
        async with self._lock:
            if self._retraining:
                return False
            self._retraining = True
        return True

    def set_retraining(self, value: bool) -> None:
        self._retraining = value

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
