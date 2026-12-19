"""Train a single city × target × granularity model."""

from __future__ import annotations

import logging
import os
from typing import Any

import pandas as pd
from sqlalchemy import select

from app.db.models.city import City
from app.db.models.weather_daily import WeatherDaily
from app.db.session import get_db_connections
from app.ml.models.sarimax_forecaster import SARIMAXForecaster
from app.ml.training.keys import format_city_key
from app.params import DAILY_PARAMS

logger = logging.getLogger(__name__)

MIN_TRAIN_ROWS = 14


def _limit_threads() -> None:
    for key in (
        "OMP_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
        "VECLIB_MAXIMUM_THREADS",
    ):
        os.environ.setdefault(key, "1")


def load_city_frame(city_id: int) -> pd.DataFrame:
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
            .where(City.id == city_id)
        )
        df = pd.read_sql(stmt, session.bind, parse_dates={"date": "%Y-%m-%d"})
    return df.sort_values("date").drop_duplicates(subset=["date"]).reset_index(drop=True)


def _holdout_mae(model: SARIMAXForecaster, X: pd.DataFrame, y: pd.Series) -> float | None:
    if len(y) < MIN_TRAIN_ROWS + 5:
        return None
    split = max(MIN_TRAIN_ROWS, int(len(y) * 0.8))
    try:
        probe = SARIMAXForecaster(order=model.order)
        probe.fit(X.iloc[:split], y.iloc[:split])
        preds = probe.predict(X.iloc[split:])
        actual = y.iloc[split:].reset_index(drop=True)
        predicted = pd.Series(preds).reset_index(drop=True)
        return float((actual - predicted).abs().mean())
    except Exception:
        logger.exception("Holdout MAE failed")
        return None


def train_city_target(
    city_id: int,
    target: str,
    granularity: str = "daily",
) -> dict[str, Any]:
    """Fit one model and return artifact payload plus metrics."""
    _limit_threads()
    if granularity != "daily":
        raise ValueError(f"Unsupported granularity: {granularity}")
    if target not in DAILY_PARAMS:
        raise ValueError(f"Unsupported daily target: {target}")

    df = load_city_frame(city_id)
    if df.empty:
        raise ValueError(f"No weather_daily rows for city_id={city_id}")
    if target not in df.columns:
        raise ValueError(f"Target {target} is missing for city_id={city_id}")

    series = df[target]
    valid = df.loc[series.notna()].reset_index(drop=True)
    if len(valid) < MIN_TRAIN_ROWS:
        raise ValueError(
            f"Not enough rows to train {target} for city_id={city_id}: {len(valid)}"
        )

    lat = float(valid.iloc[0]["latitude"])
    lon = float(valid.iloc[0]["longitude"])
    city_key = format_city_key(lat, lon)
    X = valid[["date", "latitude", "longitude"]]
    y = valid[target]
    model = SARIMAXForecaster(order=(2, 1, 0))
    model.fit(X, y)
    mae = _holdout_mae(model, X, y)
    return {
        "city_id": city_id,
        "city_key": city_key,
        "target": target,
        "granularity": granularity,
        "model": model,
        "metrics": {"mae": mae, "rows": int(len(valid))},
    }


def train_task(payload: dict[str, Any]) -> dict[str, Any]:
    """Process-pool entrypoint. Returns a serializable result without the model."""
    result = train_city_target(
        city_id=int(payload["city_id"]),
        target=str(payload["target"]),
        granularity=str(payload.get("granularity", "daily")),
    )
    return result
