"""Background retraining + atomic model swap."""

import asyncio
import logging
import datetime
from app.ml.registry import ModelRegistry
from app.ml.models.forecaster_ensemble import ForecasterGate
from app.db.session import ConnectionParams, get_db_connections
from app.db.models.city import City
from app.db.models.weather_daily import WeatherDaily
from app.db.models.weather_hourly import WeatherHourly
from app.ml.models.sarimax_forecaster import SARIMAXForecaster
from app.ml.models.xgb_forecaster import XGBForecaster
from sqlalchemy import select
from sqlalchemy import func
from app.params import DAILY_PARAMS, HOURLY_PARAMS
import pandas as pd
from pathlib import Path
from app.ml.tuning.sarimax.tuner import SARIMAXTuner

logger = logging.getLogger(__name__)


TRUE_TRAIN = False


class Trainer:
    def __init__(self, registry: ModelRegistry, model_path: str) -> None:
        self._registry = registry
        self._model_path = model_path

    async def run(self) -> None:
        """Launched by planner (APScheduler) or POST /retrain."""
        started = await self._registry.begin_retraining()
        if not started:
            logger.warning("Retraining already in progress, skipping.")
            return
        logger.info("Retraining started.")
        loop = asyncio.get_running_loop()
        try:
            new_ensemble = await loop.run_in_executor(
                None,  # ThreadPoolExecutor by default
                self._train_blocking,
            )
            version = datetime.datetime.now(datetime.timezone.utc).strftime(
                "%Y%m%dT%H%M%S"
            )
            self._registry.set_staging(new_ensemble)
            await self._registry.promote(version)
            self._save(new_ensemble, version)
            logger.info("Retraining complete. New version: %s", version)
        except Exception as e:
            logger.exception("Retraining failed: %s", e)
            await self._registry.abort_retraining()

    def _train_blocking(self) -> ForecasterGate:
        """
        WARNING: Сейчас без настройки параметров.

        Sync training block - run in executor.
        Uses existing ForecasterGate + XGBTuner.
        """
        from app.ml.models.forecaster_ensemble import ForecasterGate
        from app.ml.models.xgb_forecaster import XGBForecaster
        from app.ml.tuning.xgb.tuner import XGBTuner

        # Daily training

        # ... загрузить данные из БД, обучить, вернуть новый ансамбль
        # WARNING берем данные из файла, пока их нет в БД
        conn = get_db_connections()
        with conn.session_scope() as session:
            stmt = select(
                WeatherDaily.date,
                # информация о городе
                City.id.label("city_id"),
                City.name.label("city_name"),
                City.latitude,
                City.longitude,
                # погодные данные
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
        # df = pd.read_csv(
        #     Path(__file__).parent.parent.parent / "tests/fixtures/data_2023_2026.csv",
        #     parse_dates=["time"],
        #     date_format="%Y-%m-%d",
        # ).rename(columns={"time": "date"})
        # df["city_name"] = "Saint Petersburg"
        # df["latitude"] = 59.57
        # df["longitude"] = 30.19

        # Далее без изменений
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
                city_coords = f"{lat},{lon}"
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
                # WARNING заменить на название города или его id?
                ensemble.register_model(target=target, model=model, city=city_coords)

        # Hourly training

        conn = get_db_connections()
        with conn.session_scope() as session:
            stmt = select(
                WeatherHourly.datetime,
                # информация о городе
                City.id.label("city_id"),
                City.name.label("city_name"),
                City.latitude,
                City.longitude,
                # погодные данные
                WeatherHourly.temperature_2m,
                WeatherHourly.apparent_temperature,
                WeatherHourly.precipitation,
                WeatherHourly.rain,
                WeatherHourly.snowfall,
                WeatherHourly.pressure_msl,
                WeatherHourly.relative_humidity_2m,
                WeatherHourly.wind_speed_10m,
                WeatherHourly.wind_gusts_10m,
                WeatherHourly.shortwave_radiation,
            ).join(City, WeatherHourly.city_id == City.id)
            df = pd.read_sql(
                stmt,
                session.bind,
                parse_dates={"datetime": "%Y-%m-%dT%H:%M"},
            )
        logger.info("Training hourly...")
        # df = pd.read_csv(
        #     Path(__file__).parent.parent.parent / "tests/fixtures/data_2023_2026.csv",
        #     parse_dates=["time"],
        #     date_format="%Y-%m-%d",
        # ).rename(columns={"time": "date"})
        # df["city_name"] = "Saint Petersburg"
        # df["latitude"] = 59.57
        # df["longitude"] = 30.19

        # Далее без изменений
        city_dfs = {
            city: group.reset_index(drop=True)
            for city, group in df.groupby("city_name")
        }

        for city, city_df in city_dfs.items():
            for target in HOURLY_PARAMS:
                print(f"Training {target} for {city} hourly...")
                lat = city_df.iloc[0]["latitude"]
                lon = city_df.iloc[0]["longitude"]
                city_coords = f"{lat},{lon}"
                X = city_df[["datetime", "latitude", "longitude"]]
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
                # WARNING заменить на название города или его id?
                ensemble.register_model(target=target, model=model, city=city_coords)

        return ensemble

    def train_city_blocking(
        self, city_key: str, city_name: str
    ) -> dict[str, SARIMAXForecaster]:
        """
        Обучает модели только для одного города.
        city_key: строка "latitude,longitude"
        city_name: название города (используется только для читаемости)
        """

        lat, lon = map(float, city_key.split(","))
        conn = get_db_connections()

        with conn.session_scope() as session:
            stmt = (
                select(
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
                )
                .join(City, WeatherDaily.city_id == City.id)
                .where(
                    (func.abs(City.latitude - lat) < 0.5)
                    & (func.abs(City.longitude - lon) < 0.5)
                )
                #                 .where(
                #     (cast(City.latitude, Numeric(10,2)) == round(lat, 2)) &
                #     (cast(City.longitude, Numeric(10,2)) == round(lon, 2))
                # )
            )
            df = pd.read_sql(
                stmt,
                session.bind,
                parse_dates={"date": "%Y-%m-%d"},
            )

        if df.empty:
            error_msg = f"No data found for city_key={city_key}"
            logger.error(error_msg)
            raise ValueError(error_msg)

        logger.info(f"Data was founded for city with lat: {lat} and lon: {lon}")
        models: dict[str, SARIMAXForecaster] = {}
        for target in DAILY_PARAMS:
            X = df[["date", "latitude", "longitude"]]
            y = df[target]
            model = SARIMAXForecaster(order=(2, 1, 0))
            model.fit(X, y)
            models[target] = model

        return models

    def _save(self, ensemble: ForecasterGate, version: str) -> None:
        import os, json, joblib

        path = self._model_path
        os.makedirs(path, exist_ok=True)
        print("Saving to: ", path)
        joblib.dump(ensemble, os.path.join(path, "ensemble.pkl"))
        with open(os.path.join(path, "meta.json"), "w") as f:
            json.dump({"version": version}, f)
