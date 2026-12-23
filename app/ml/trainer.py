"""Background retraining + atomic model swap."""

import asyncio
import logging
import datetime
from app.ml.registry import ModelRegistry
from app.ml.models.forecaster_ensemble import ForecasterGate
from app.db.session import ConnectionParams, get_db_connections
from app.db.models.city import City
from app.db.models.weather_daily import WeatherDaily
from app.ml.models.sarimax_forecaster import SARIMAXForecaster
from app.ml.models.xgb_forecaster import XGBForecaster
from sqlalchemy import select
from app.params import DAILY_PARAMS
import pandas as pd
from pathlib import Path
from app.ml.tuning.sarimax.tuner import SARIMAXTuner
from app.ml.training.coordinator import TrainingCoordinator
from app.ml.training.keys import format_city_key
from app.ml.training.training_registry import TrainingRegistry

logger = logging.getLogger(__name__)


TRUE_TRAIN = False


class Trainer:
    def __init__(self, registry: ModelRegistry, model_path: str) -> None:
        self._registry = registry
        self._model_path = model_path
        self._training_registry = None
        self._tasks: set[asyncio.Task] = set()

    def _runs(self) -> TrainingRegistry:
        if self._training_registry is None:
            self._training_registry = TrainingRegistry()
        return self._training_registry

    def is_running(self) -> bool:
        try:
            active = self._runs().has_active_run()
        except Exception:
            logger.exception("Cannot read training status from database")
            return self._registry.retraining
        self._registry.set_retraining(active)
        return active

    async def reserve(
        self, trigger: str = "manual", scope: str = "full", city_id: int | None = None
    ) -> dict:
        return await asyncio.to_thread(
            lambda: TrainingCoordinator().start_run(
                trigger=trigger, scope=scope, city_id=city_id, execute=False
            )
        )

    async def execute_reserved(self, run_id: int) -> None:
        try:
            await asyncio.to_thread(lambda: TrainingCoordinator().execute_run(run_id))
            await self._registry.reload_active_from_store()
        except Exception:
            logger.exception("Training run %s failed", run_id)
        finally:
            self.is_running()

    def schedule_reserved(self, run_id: int) -> None:
        task = asyncio.create_task(self.execute_reserved(run_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def run(
        self, trigger: str = "manual", scope: str = "full", city_id: int | None = None
    ) -> dict:
        """Launched by planner, POST /retrain, bootstrap or city onboarding."""
        started = await self._registry.begin_retraining()
        if not started:
            logger.warning("Retraining already in progress, skipping.")
            return {"status": "already_running"}
        logger.info("Retraining started.")
        loop = asyncio.get_running_loop()
        try:
            result = await loop.run_in_executor(
                None,
                lambda: TrainingCoordinator().start_run(
                    scope=scope,
                    trigger=trigger,
                    city_id=city_id,
                    execute=True,
                ),
            )
            if result.get("status") == "already_running":
                await self._registry.abort_retraining()
                return result
            if result.get("status") == "failed":
                await self._registry.abort_retraining()
                return result
            loaded = await self._registry.reload_active_from_store()
            if not loaded:
                raise RuntimeError(
                    "Training finished but active model could not be loaded"
                )
            async with self._registry._lock:
                self._registry._retraining = False
            logger.info("Retraining complete. Result: %s", result)
            return result
        except Exception as e:
            logger.exception("Retraining failed: %s", e)
            await self._registry.abort_retraining()
            return {"status": "failed", "error": str(e)}

    async def run_city(self, city_id: int, trigger: str = "city") -> dict:
        return await self.run(trigger=trigger, scope="city", city_id=city_id)

    def _train_blocking(self) -> ForecasterGate:
        """
        WARNING: Сейчас без настройки параметров.

        Sync training block - run in executor.
        Uses existing ForecasterGate + XGBTuner.
        """
        from app.ml.models.forecaster_ensemble import ForecasterGate
        from app.ml.models.xgb_forecaster import XGBForecaster
        from app.ml.tuning.xgb.tuner import XGBTuner

        conn = get_db_connections()
        with conn.session_scope() as session:
            stmt = select(
                WeatherDaily.date,
                City.id.label("city_id"),
                City.name.label("city_name"),
                City.latitude,
                City.longitude,
                WeatherDaily.temperature_2m_mean,
                WeatherDaily.temperature_2m_min,
                WeatherDaily.temperature_2m_max,
                WeatherDaily.precipitation_sum,
                WeatherDaily.rain_sum,
                WeatherDaily.snowfall_sum,
                WeatherDaily.precipitation_hours,
                WeatherDaily.pressure_msl_mean,
                WeatherDaily.relative_humidity_2m_mean,
                WeatherDaily.wind_speed_10m_max,
                WeatherDaily.wind_gusts_10m_max,
                WeatherDaily.shortwave_radiation_sum,
                WeatherDaily.sunshine_duration,
                WeatherDaily.uv_index_max,
                WeatherDaily.daylight_duration,
            ).join(City, WeatherDaily.city_id == City.id)
            df = pd.read_sql(
                stmt,
                session.bind,
                parse_dates={"date": "%Y-%m-%d"},
            )
        logger.info("Training...")

        city_dfs = {
            city: group.reset_index(drop=True)
            for city, group in df.groupby("city_name")
        }

        ensemble = ForecasterGate()
        for city, city_df in city_dfs.items():
            for target in DAILY_PARAMS:
                print(f"Training {target} for {city}...")
                lat = city_df.iloc[0]["latitude"]
                lon = city_df.iloc[0]["longitude"]
                city_coords = format_city_key(lat, lon)
                X = city_df[["date", "latitude", "longitude"]]
                y = city_df[target]
                if TRUE_TRAIN:
                    tuner = SARIMAXTuner(target=target, city=city_coords)
                    result = tuner.tune(X, y)
                    best_params = result.best_params
                    model = SARIMAXForecaster(
                        order=(best_params["p"], best_params["q"], best_params["q"])
                    )
                else:
                    model = SARIMAXForecaster(
                        order=(2, 1, 0),
                    )
                model.fit(X, y)
                ensemble.register_model(target=target, model=model, city=city_coords)
        return ensemble

    def _save(self, ensemble: ForecasterGate, version: str) -> None:
        import os, json, joblib

        path = self._model_path
        os.makedirs(path, exist_ok=True)
        print("Saving to: ", path)
        joblib.dump(ensemble, os.path.join(path, "ensemble.pkl"))
        with open(os.path.join(path, "meta.json"), "w") as f:
            json.dump({"version": version}, f)
