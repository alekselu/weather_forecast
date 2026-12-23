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
from app.ml.models.xgb_forecaster import XGBForecaster
from app.ml.preprocessing.xgb_preprocessor import XGBPreprocessor
from app.ml.tuning.sarimax.tuner import SARIMAXTuner
from app.ml.tuning.xgb.tuner import XGBTuner
from app.ml.training.keys import format_city_key
from app.params import DAILY_PARAMS, HOURLY_PARAMS

logger = logging.getLogger(__name__)

TRAINING_SOURCES = {
    "daily": (WeatherDaily, WeatherDaily.date, DAILY_PARAMS, 14),
    "hourly": (WeatherHourly, WeatherHourly.datetime, HOURLY_PARAMS, 24),
}


def minimum_training_rows(granularity: str, model_type: str, tuning_trials: int) -> int:
    minimum = TRAINING_SOURCES[granularity][3]
    if model_type == "xgboost":
        minimum = max(minimum, max(XGBPreprocessor.DEFAULT_LAGS) + 2)
        if tuning_trials:
            minimum *= 4  # TimeSeriesSplit uses three validation folds.
    elif tuning_trials:
        minimum = max(minimum, 30)
    return minimum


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
    model: SARIMAXForecaster | XGBForecaster,
    X: pd.DataFrame,
    y: pd.Series,
    minimum: int,
) -> float | None:
    if len(y) < minimum + 5:
        return None
    split = max(minimum, int(len(y) * 0.8))
    try:
        if isinstance(model, XGBForecaster):
            probe = XGBForecaster(params=model.params)
        else:
            probe = SARIMAXForecaster(order=model.order)
            probe.exog_cols = list(model.exog_cols)
        probe.fit(X.iloc[:split], y.iloc[:split])
        preds = probe.predict(X.iloc[split:], X.iloc[:split], y.iloc[:split])
        actual = y.iloc[split:].reset_index(drop=True)
        predicted = pd.Series(preds).reset_index(drop=True)
        mae = (actual - predicted).abs().mean()
        return float(mae) if pd.notna(mae) else None
    except Exception:
        logger.exception("Holdout MAE failed")
        return None


def train_city_target(
    city_id: int,
    target: str,
    granularity: str = "daily",
    model_type: str = "sarimax",
    tuning_trials: int = 0,
) -> dict[str, Any]:
    if granularity not in TRAINING_SOURCES:
        raise ValueError(f"Unsupported granularity: {granularity}")
    if model_type not in ("sarimax", "xgboost"):
        raise ValueError(f"Unknown model algorithm: {model_type}")
    _, timestamp, targets, _ = TRAINING_SOURCES[granularity]
    minimum = minimum_training_rows(granularity, model_type, tuning_trials)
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
    tuning = None
    city_key = format_city_key(lat, lon)
    if model_type == "xgboost":
        X = X.rename(columns={"latitude": "lat", "longitude": "lon"})
        X["city_id"] = city_id
        y = y.interpolate().ffill().bfill()
        params = {"n_estimators": 100, "max_depth": 4, "n_jobs": 1, "random_state": 42}
        if tuning_trials:
            tuning = XGBTuner(target, city_key, n_trials=tuning_trials).tune(X, y)
            params.update(tuning.best_params)
        model = XGBForecaster(params=params)
    else:
        order = (2, 1, 0)
        if tuning_trials:
            tuning = SARIMAXTuner(target, city_key, n_trials=tuning_trials).tune(X, y)
            params = tuning.best_params
            order = (params["p"], params["d"], params["q"])
        model = SARIMAXForecaster(order=order)
        if granularity == "hourly":
            model.exog_cols += ["hour_sin", "hour_cos"]
    model.fit(X, y)
    sample = X.iloc[-1:].copy()
    sample[time_field] = sample[time_field] + pd.Timedelta(
        hours=1 if granularity == "hourly" else 24
    )
    if not np.isfinite(model.predict(sample, X, y)).all():
        raise ValueError(
            f"Model for {target}, city {city_id} produced a non-finite forecast"
        )
    mae = _holdout_mae(model, X, y, minimum)
    return {
        "city_id": city_id,
        "city_key": city_key,
        "target": target,
        "granularity": granularity,
        "model_type": model_type,
        "model": model,
        "metrics": {
            "mae": mae,
            "rows": int(valid),
            "algorithm": model_type,
            "tuning_trials": tuning_trials,
            "best_params": tuning.best_params if tuning is not None else None,
        },
    }


def train_task(payload: dict[str, Any]) -> dict[str, Any]:
    return train_city_target(
        city_id=int(payload["city_id"]),
        target=str(payload["target"]),
        granularity=str(payload.get("granularity", "daily")),
        model_type=str(payload.get("model_type", "sarimax")),
        tuning_trials=int(payload.get("tuning_trials", 0)),
    )
