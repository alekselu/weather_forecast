"""Orchestration of predict-flow: data -> ForecasterGate -> Response."""
from datetime import date, timedelta
from pathlib import Path
import pandas as pd
from sqlalchemy import select

from app.ml.registry import ModelRegistry
from app.schemas.forecast import PredictRequest, PredictResponse
from app.db.session import get_db_connections
from app.db.models.city import City as CityTable
from app.db.models.weather_daily import WeatherDaily
from app.db.models.weather_hourly import WeatherHourly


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

        result = PredictResponse()

        for target in request.daily:
            X_history, y_history = self._load_history(
                request.latitude, request.longitude, target
            )
            preds = ensemble.predict(
                city=f"{request.latitude},{request.longitude}",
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
                city=f"{request.latitude},{request.longitude}",
                target=target,
                X_future=X_future_h,
                X_history=X_history_h,
                y_history=y_history_h,
            )
            result.hourly[target] = [round(float(v), 2) for v in preds]

        return result

    def _build_features(self, lat, lon, dates) -> pd.DataFrame:
        df = pd.DataFrame()
        df["date"] = pd.to_datetime(dates)
        df["lat"] = lat
        df["lon"] = lon
        return df

    def _build_hourly_features(self, lat, lon, dates) -> pd.DataFrame:
        """Разворачивает даты в почасовые слоты (24 строки на каждый день)."""
        rows = []
        for d in dates:
            for hour in range(24):
                rows.append({
                    "date": pd.Timestamp(d).replace(hour=hour),
                    "lat": lat,
                    "lon": lon,
                })
        return pd.DataFrame(rows)

    def _load_history(
        self, lat: float, lon: float, target: str
    ) -> tuple[pd.DataFrame, pd.Series]:
        """Загружает дневную историю из БД по координатам города."""
        conn = get_db_connections()
        with conn.session_scope() as session:
            stmt = (
                select(
                    WeatherDaily.date,
                    CityTable.latitude,
                    CityTable.longitude,
                    getattr(WeatherDaily, target),
                )
                .join(CityTable, WeatherDaily.city_id == CityTable.id)
                .where(CityTable.latitude == lat, CityTable.longitude == lon)
                .order_by(WeatherDaily.date)
            )
            df = pd.read_sql(stmt, session.bind, parse_dates={"date": "%Y-%m-%d"})

        if df.empty:
            raise ValueError(
                f"No daily weather history found for lat={lat}, lon={lon}. "
                "Add the city via POST /cities first."
            )

        df = df.rename(columns={"latitude": "lat", "longitude": "lon"})
        y = df[target]
        X = df.drop(columns=[target])
        return X, y

    def _load_history_hourly(
        self, lat: float, lon: float, target: str
    ) -> tuple[pd.DataFrame, pd.Series]:
        """Загружает почасовую историю из БД по координатам города."""
        conn = get_db_connections()
        with conn.session_scope() as session:
            stmt = (
                select(
                    WeatherHourly.datetime,
                    CityTable.latitude,
                    CityTable.longitude,
                    getattr(WeatherHourly, target),
                )
                .join(CityTable, WeatherHourly.city_id == CityTable.id)
                .where(CityTable.latitude == lat, CityTable.longitude == lon)
                .order_by(WeatherHourly.datetime)
            )
            df = pd.read_sql(stmt, session.bind, parse_dates={"datetime": "%Y-%m-%dT%H:%M"})

        if df.empty:
            raise ValueError(
                f"No hourly weather history found for lat={lat}, lon={lon}. "
                "Add the city via POST /cities first."
            )

        df = df.rename(columns={"latitude": "lat", "longitude": "lon", "datetime": "date"})
        y = df[target]
        X = df.drop(columns=[target])
        return X, y

