"""Train an independent city, target and granularity model."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import func, select

from app.config import settings
from app.db.models.city import City
from app.db.models.weather_daily import WeatherDaily
from app.db.models.weather_hourly import WeatherHourly
from app.db.session import get_db_connections
from app.ml.models.sarimax_forecaster import SARIMAXForecaster
from app.ml.training.keys import format_city_key
from app.params import DAILY_PARAMS, HOURLY_PARAMS

logger = logging.getLogger(__name__)

TRAINING_SOURCES = {
    "daily": (WeatherDaily, WeatherDaily.date, DAILY_PARAMS, 14),
    "hourly": (WeatherHourly, WeatherHourly.datetime, HOURLY_PARAMS, 24),
}


def training_conditions(session, city_id: int, granularity: str):
    table, timestamp, _, _ = TRAINING_SOURCES[granularity]
    conditions = [table.city_id == city_id]
    if granularity == "hourly":
        latest = session.scalar(select(func.max(timestamp)).where(*conditions))
        if latest is not None:
            cutoff = latest - timedelta(days=settings.TRAINING_HOURLY_HISTORY_DAYS)
            conditions.append(timestamp > cutoff)
    return conditions


def load_city_frame(city_id: int, target: str, granularity: str) -> pd.DataFrame:
    table, timestamp, targets, _ = TRAINING_SOURCES[granularity]
    if target not in targets:
        raise ValueError(f"Unsupported {granularity} target: {target}")
    column = getattr(table, target)
    time_field = timestamp.key
    conn = get_db_connections()
    with conn.session_scope() as session:
        stmt = (
            select(timestamp, City.latitude, City.longitude, column.label(target))
            .join(City, table.city_id == City.id)
            .where(*training_conditions(session, city_id, granularity))
            .order_by(timestamp, table.id)
        )
        frame = pd.read_sql(stmt, session.connection(), parse_dates=[time_field])
    return frame.drop_duplicates(time_field, keep="last").reset_index(drop=True)


def _holdout_mae(
    model: SARIMAXForecaster, X: pd.DataFrame, y: pd.Series, minimum: int
) -> float | None:
    if len(y) < minimum + 5:
        return None
    split = max(minimum, int(len(y) * 0.8))
    try:
        probe = SARIMAXForecaster(order=model.order)
        probe.exog_cols = list(model.exog_cols)
        probe.fit(X.iloc[:split], y.iloc[:split])
        preds = probe.predict(X.iloc[split:])
        actual = y.iloc[split:].reset_index(drop=True)
        predicted = pd.Series(preds).reset_index(drop=True)
        mae = (actual - predicted).abs().mean()
        return float(mae) if pd.notna(mae) else None
    except Exception:
        logger.exception("Holdout MAE failed")
        return None


def train_city_target(
    city_id: int, target: str, granularity: str = "daily"
) -> dict[str, Any]:
    if granularity not in TRAINING_SOURCES:
        raise ValueError(f"Unsupported granularity: {granularity}")
    _, timestamp, targets, minimum = TRAINING_SOURCES[granularity]
    if target not in targets:
        raise ValueError(f"Unsupported {granularity} target: {target}")
    frame = load_city_frame(city_id, target, granularity)
    time_field = timestamp.key
    valid = frame[target].notna().sum()
    if valid < minimum:
        raise ValueError(
            f"Not enough {granularity} rows for {target}, city {city_id}: {valid}"
        )

    lat = float(frame.iloc[0]["latitude"])
    lon = float(frame.iloc[0]["longitude"])
    # Preserve the elapsed time between missing observations; SARIMAX supports
    # missing endogenous values and uses a regular temporal grid.
    frequency = "h" if granularity == "hourly" else "D"
    regular = frame.set_index(time_field).asfreq(frequency).reset_index()
    regular["latitude"] = lat
    regular["longitude"] = lon
    X = regular[[time_field, "latitude", "longitude"]]
    y = regular[target]
    model = SARIMAXForecaster(order=(2, 1, 0))
    if granularity == "hourly":
        model.exog_cols += ["hour_sin", "hour_cos"]
    model.fit(X, y)
    sample = X.iloc[-1:].copy()
    sample[time_field] = sample[time_field] + pd.Timedelta(
        hours=1 if granularity == "hourly" else 24
    )
    if not np.isfinite(model.predict(sample)).all():
        raise ValueError(
            f"Model for {target}, city {city_id} produced a non-finite forecast"
        )
    mae = _holdout_mae(model, X, y, minimum)
    return {
        "city_id": city_id,
        "city_key": format_city_key(lat, lon),
        "target": target,
        "granularity": granularity,
        "model": model,
        "metrics": {"mae": mae, "rows": int(valid)},
    }


def train_task(payload: dict[str, Any]) -> dict[str, Any]:
    return train_city_target(
        city_id=int(payload["city_id"]),
        target=str(payload["target"]),
        granularity=str(payload.get("granularity", "daily")),
    )
