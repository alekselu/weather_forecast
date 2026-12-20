"""Orchestration of predict-flow: data -> ForecasterGate -> Response."""

from datetime import date, timedelta
import pandas as pd
from app.db.session import get_db_connections
from app.db.models.city import City
from app.db.models.weather_daily import WeatherDaily
from app.db.models.weather_hourly import WeatherHourly
from app.params import DAILY_PARAMS, HOURLY_PARAMS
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
        hours = pd.date_range(pd.Timestamp(dates[0]), periods=len(dates) * 24, freq="h")
        return pd.DataFrame({"datetime": hours, "lat": lat, "lon": lon})

    def _load_history(self, lat, lon, target) -> tuple[pd.DataFrame, pd.Series]:
        return self._load_observations(
            lat, lon, target, WeatherDaily, "date", DAILY_PARAMS
        )

    def _load_history_hourly(self, lat, lon, target) -> tuple[pd.DataFrame, pd.Series]:
        return self._load_observations(
            lat, lon, target, WeatherHourly, "datetime", HOURLY_PARAMS
        )

    @staticmethod
    def _load_observations(lat, lon, target, table, time_field, targets):
        if target not in targets:
            raise ValueError(f"Unknown weather target: {target}")
        column = getattr(table, target)
        timestamp = getattr(table, time_field)
        # Match the normalized coordinate key used by training, rather than
        # mixing observations from multiple cities within a half-degree radius.
        distance = func.abs(City.latitude - lat) + func.abs(City.longitude - lon)
        city_id = (
            select(City.id)
            .where(
                func.abs(City.latitude - lat) < 0.00001,
                func.abs(City.longitude - lon) < 0.00001,
            )
            .order_by(distance, City.id)
            .limit(1)
            .scalar_subquery()
        )
        stmt = (
            select(timestamp, column.label(target))
            .where(table.city_id == city_id, column.isnot(None))
            .order_by(timestamp, table.id)
        )
        conn = get_db_connections()
        with conn.session_scope() as session:
            frame = pd.read_sql(stmt, session.connection(), parse_dates=[time_field])
        frame = frame.drop_duplicates(time_field, keep="last").reset_index(drop=True)
        frame["lat"] = lat
        frame["lon"] = lon
        return frame.drop(columns=[target]), frame[target]
