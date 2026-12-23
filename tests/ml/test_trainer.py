"""Unit tests for Trainer orchestration against the distributed coordinator."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.ml.trainer import Trainer


def make_registry(begin_returns: bool = True) -> AsyncMock:
    reg = AsyncMock()
    reg.begin_retraining = AsyncMock(return_value=begin_returns)
    reg.abort_retraining = AsyncMock()
    reg.reload_active_from_store = AsyncMock(return_value=True)
    reg._lock = AsyncMock()
    reg._lock.__aenter__ = AsyncMock()
    reg._lock.__aexit__ = AsyncMock()
    return reg


def make_trainer(registry, tmp_path) -> Trainer:
    return Trainer(registry=registry, model_path=str(tmp_path))


class TestTrainerNormalFlow:
    @pytest.mark.asyncio
    async def test_begin_retraining_called(self, tmp_path):
        reg = make_registry()
        trainer = make_trainer(reg, tmp_path)
        with patch("app.ml.trainer.TrainingCoordinator") as coord_cls:
            coord_cls.return_value.start_run.return_value = {"status": "succeeded"}
            await trainer.run()
        reg.begin_retraining.assert_called_once()

    @pytest.mark.asyncio
    async def test_reload_called_after_success(self, tmp_path):
        reg = make_registry()
        trainer = make_trainer(reg, tmp_path)
        with patch("app.ml.trainer.TrainingCoordinator") as coord_cls:
            coord_cls.return_value.start_run.return_value = {"status": "succeeded"}
            await trainer.run()
        reg.reload_active_from_store.assert_called_once()

    @pytest.mark.asyncio
    async def test_skip_when_begin_false(self, tmp_path):
        reg = make_registry(begin_returns=False)
        trainer = make_trainer(reg, tmp_path)
        with patch("app.ml.trainer.TrainingCoordinator") as coord_cls:
            result = await trainer.run()
        assert result["status"] == "already_running"
        coord_cls.return_value.start_run.assert_not_called()

    @pytest.mark.asyncio
    async def test_abort_on_failed_status(self, tmp_path):
        reg = make_registry()
        trainer = make_trainer(reg, tmp_path)
        with patch("app.ml.trainer.TrainingCoordinator") as coord_cls:
            coord_cls.return_value.start_run.return_value = {"status": "failed"}
            result = await trainer.run()
        assert result["status"] == "failed"
        reg.abort_retraining.assert_called()

    @pytest.mark.asyncio
    async def test_run_does_not_raise_on_training_error(self, tmp_path):
        reg = make_registry()
        trainer = make_trainer(reg, tmp_path)
        with patch("app.ml.trainer.TrainingCoordinator") as coord_cls:
            coord_cls.return_value.start_run.side_effect = RuntimeError("OOM")
            result = await trainer.run()
        assert result["status"] == "failed"
        reg.abort_retraining.assert_called()
