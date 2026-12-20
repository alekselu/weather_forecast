"""Orchestration of predict-flow: data -> ForecasterGate -> Response."""
from datetime import date, timedelta
from pathlib import Path
import pandas as pd
from app.db.session import get_db_connections
from app.db.models.city import City
from app.db.models.weather_daily import WeatherDaily
from app.db.models.weather_hourly import WeatherHourly
from app.params import classify_params
from sqlalchemy import select, func
from app.ml.registry import ModelRegistry
from app.ml.training.keys import format_city_key
from app.schemas.forecast import PredictRequest, PredictResponse


def _date_range(start: date, end: date) -> list[date]:
    delta = (end - start).days + 1
    return [start + timedelta(days=i) for i in range(delta)]


class Predictor:
    def __init__(self, registry: ModelRegistry) -> None:
        self._registry = registry

    def predict(self, request: PredictRequest) -> PredictResponse:
        ensemble = self._registry.active
        if ensemble is None:
            raise RuntimeError("Model not loaded")
        dates = _date_range(request.start_date, request.end_date)
        X_future = self._build_features(request.latitude, request.longitude, dates)
        city_key = format_city_key(request.latitude, request.longitude)
        result = PredictResponse()
        for target in request.daily:
            X_history, y_history = self._load_history(
                request.latitude, request.longitude, target
            )
            preds = ensemble.predict(
                city=city_key,
                target=target,
                X_future=X_future,
                X_history=X_history,
                y_history=y_history,
            )
            result.daily[target] = [round(float(v), 2) for v in preds]
        for target in request.hourly:
            X_future_h = self._build_hourly_features(
                request.latitude, request.longitude, dates
            )
            X_history_h, y_history_h = self._load_history_hourly(
                request.latitude, request.longitude, target
            )
            preds = ensemble.predict(
                city=city_key,
                target=target,
                X_future=X_future_h,
                X_history=X_history_h,
                y_history=y_history_h,
            )
            result.hourly[target] = [round(float(v), 2) for v in preds]
        print("Returning result...")
        return result

    def _build_features(self, lat, lon, dates) -> pd.DataFrame:
        df = pd.DataFrame()
        df["date"] = pd.to_datetime(dates)
        df["lat"] = lat
        df["lon"] = lon
        return df

    def _build_hourly_features(self, lat, lon, dates) -> pd.DataFrame:
        return self._build_features(lat=lat, lon=lon, dates=dates)

    def _load_history(self, lat, lon, target) -> tuple[pd.DataFrame, pd.Series]:
        """WARNING: Заглушка до тех пор, пока данные не будут положены в БД."""
        # df = pd.read_csv(
        #     Path(__file__).parent.parent.parent / "data_2023_2026_full.csv",
        #     parse_dates=["time"],
        #     date_format="%Y-%m-%d",
        # ).rename(columns={"time": "date"})
        conn = get_db_connections()
        with conn.session_scope() as session:
            stmt = (
                select(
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
                )
                .join(City, WeatherDaily.city_id == City.id)
                .where(
                    (func.abs(City.latitude - lat) < 0.5)
                    & (func.abs(City.longitude - lon) < 0.5)
                )
            )
            df = pd.read_sql(
                stmt,
                session.bind,
                parse_dates={"date": "%Y-%m-%d"},
            )
        df["lat"] = lat
        df["lon"] = lon
        return df.drop(columns=[target]), df[target]

    def _load_history_hourly(self, lat, lon, target) -> tuple[pd.DataFrame, pd.Series]:
        conn = get_db_connections()
        with conn.session_scope() as session:
            stmt = (
                select(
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
                )
                .join(City, WeatherHourly.city_id == City.id)
                .where(
                    (func.abs(City.latitude - lat) < 0.5)
                    & (func.abs(City.longitude - lon) < 0.5)
                )
            )
            df = pd.read_sql(
                stmt,
                session.bind,
                parse_dates={"datetime": "%Y-%m-%dT%H:%M"},
            )
        df["lat"] = lat
        df["lon"] = lon
        return df.drop(columns=[target]), df[target]
