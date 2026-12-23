import httpx
from fastapi import FastAPI, Query, Depends, HTTPException, Request
import logging
from fastapi.middleware.cors import CORSMiddleware
from typing import Any, Annotated, Dict
from app import db
from datetime import date
from app.core.logging import setup_logging
from contextlib import asynccontextmanager
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from app.schemas.forecast import (
    ErrorResponse,
    ForecastResponse,
    ForecastPayload,
    PredictRequest,
    PredictResponse,
)
from app.params import classify_params
from app.utils.structures import City
from app.clients.ml_client import MLClient, MLPredictRequest
from app.core.logging import setup_logging, LoggerAdapter
from app.schemas.forecast import ErrorResponse, ForecastResponse, HealthResponse
from app.utils.structures import City, Coordinates
from app.utils.geolocation import GeoCoder, get_geo_coder
from app.dependencies import get_ml_client
from app.ml.registry import ModelRegistry
from app.ml.trainer import Trainer
from app.ml.predictor import Predictor
from app.ml.routers import predict, health, retrain
from app.config import settings
from app.router.cities import router as cities_router
from app.ml.training.keys import format_city_key
import asyncio
import os

setup_logging()
default_logger = logging.getLogger(__name__)
logger = LoggerAdapter("MAIN", default_logger)

registry = ModelRegistry()
trainer = Trainer(registry, model_path=settings.MODEL_PATH)
predictor = Predictor(registry)
scheduler = AsyncIOScheduler()


async def _watch_model_versions() -> None:
    while True:
        try:
            registry.set_retraining(await asyncio.to_thread(trainer.is_running))
            await registry.reload_active_from_store()
        except Exception:
            logger.exception("Model version watcher failed")
        await asyncio.sleep(settings.MODEL_WATCH_INTERVAL_SEC)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.registry = registry
    app.state.predictor = predictor
    app.state.trainer = trainer
    # ── Start ──────────────────────────────────────────────────────────────
    print("In life span")
    loaded = await registry.reload_active_from_store()
    ensemble_pkl = os.path.join(settings.MODEL_PATH, "ensemble.pkl")
    if not loaded and os.path.exists(ensemble_pkl):
        print(f"Loading saved model from {os.path.abspath(ensemble_pkl)}...")
        try:
            await registry.load_from_disk(settings.MODEL_PATH)
            loaded = True
        except Exception:
            logger.exception("Failed to load legacy ensemble.pkl")
    skip_train = os.getenv("SKIP_LIFESPAN_TRAINING", "").lower() in {"1", "true", "yes"}
    if not loaded and settings.AUTO_TRAIN_ON_START and not skip_train:
        print("Scheduling initial training without blocking API startup...")
        asyncio.create_task(trainer.run(trigger="startup"))
    watch_task = asyncio.create_task(_watch_model_versions())
    # Local Compose keeps an in-process weekly scheduler; Kubernetes uses CronJob.
    if settings.TRAINING_BACKEND == "local" and not skip_train:
        scheduler.add_job(
            trainer.run,
            trigger="cron",
            day_of_week="sun",
            hour=settings.RETRAIN_HOUR,
            minute=settings.RETRAIN_MINUTE,
            timezone="Europe/Moscow",
            id="retrain",
            replace_existing=True,
        )
        scheduler.start()
    yield
    # ── Stopping ──────────────────────────────────────────────────────────
    watch_task.cancel()
    try:
        await watch_task
    except asyncio.CancelledError:
        pass
    if scheduler.running:
        scheduler.shutdown(wait=False)
    client = get_ml_client()
    await client.aclose()


app = FastAPI(title="Weather Forecast Service", lifespan=lifespan)

app.include_router(predict.router)
app.include_router(health.router)
app.include_router(retrain.router)

origins = [
    "http://localhost",
    "http://localhost:3000",
    "http://localhost:5173",
    "http://weather-forecast.polytech",
    "https://weather-forecast.polytech",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

geocoder = GeoCoder()
app.include_router(cities_router)

# ── Endpoints ────────────────────────────────────────────────────────────────


@app.get(
    "/",
    summary="App standup check",
)
def root():
    return {"message": "API is up"}


@app.get(
    "/health/db",
    summary="DB accessibility check",
)
def check_db() -> dict[str, Any]:
    result: db.DatabaseHealthResponse = db.check_db()
    return {"res": "extra", **result.to_dict()}


# Example: GET /forecast?time=2026-05-06&params=temperature&params=humidity&params=wind
@app.get(
    "/forecast",
    response_model=ForecastResponse,
    summary="Get weather forecast for a city",
    responses={
        200: {"description": "Successful forecast", "model": ForecastResponse},
        400: {"description": "Invalid input", "model": ErrorResponse},
        404: {"description": "City not found", "model": ErrorResponse},
        503: {"description": "ML model unavailable", "model": ErrorResponse},
    },
)
async def get_forecast(
    req: Request,
    city: Annotated[str, Query(description="City name")],
    params: Annotated[list[str], Query(description="Open-Meteo parameter names")] = [],
    start_date: Annotated[
        date | None, Query(description="Start of forecast range (YYYY-MM-DD)")
    ] = None,
    end_date: Annotated[
        date | None, Query(description="End of forecast range (YYYY-MM-DD)")
    ] = None,
    time: Annotated[
        date | None,
        Query(deprecated=True, description="Deprecated. Use start_date/end_date."),
    ] = None,
    country_code: str = "ru",
    geocoder: Annotated[GeoCoder, Depends(get_geo_coder)] = ...,
    ml_client: Annotated[MLClient, Depends(get_ml_client)] = ...,
) -> ForecastResponse:
    """Retrieve weather forecast for a specified city and date.

    This endpoint accepts query parameters to get forecast data including
    geographical coordinates and requested weather parameters for the given
    location and time.
    """
    # ── 1. Normalization time → (start_date, end_date) ──────────────────────
    if time is not None and start_date is None and end_date is None:
        start_date = end_date = time

    if start_date is None or end_date is None:
        raise HTTPException(
            status_code=400,
            detail="Provide start_date and end_date (or the deprecated time parameter).",
        )
        logger.debug(
            f"For city: {city}, country: {country_code} get lat: {coords.latitude} and long: {coords.longitude}"
        )
        result["coords"] = str(coords)
    if start_date > end_date:
        raise HTTPException(status_code=400, detail="start_date must be ≤ end_date.")

    # ── 2. Param classification ─────────────────────────────────────────
    hourly_params, daily_params, unknown = classify_params(params)
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown params: {unknown}")

    # ── 3. Geocoding ───────────────────────────────────────────────────
    try:
        from app.db.utils import ApiDbProxy

        try:
            db_city = ApiDbProxy().check_city_existence(City(city, country_code))
            coords = Coordinates(db_city.latitude, db_city.longitude)
        except ValueError:
            coords = await geocoder.fetch_location_from(City(city, country_code))
    except (LookupError, ValueError) as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Geocoder error: {e}")

    # ── 4. ML container query ───────────────────────────────────────────
    ml_request = MLPredictRequest(
        latitude=coords.latitude,
        longitude=coords.longitude,
        start_date=start_date,
        end_date=end_date,
        hourly=hourly_params,
        daily=daily_params,
    )
    predict_request = PredictRequest(
        latitude=coords.latitude,
        longitude=coords.longitude,
        start_date=start_date,
        end_date=end_date,
        hourly=hourly_params,
        daily=daily_params,
    )
    city_key = format_city_key(coords.latitude, coords.longitude)
    registry_state = req.app.state.registry
    trainer_state = req.app.state.trainer
    if registry_state.is_ready() and not registry_state.has_models(
        city_key, daily_params + hourly_params
    ):
        try:
            from sqlalchemy.exc import IntegrityError

            proxy = ApiDbProxy()
            place = City(city, country_code)
            try:
                db_city = proxy.check_city_existence(place)
            except ValueError:
                try:
                    proxy.insert_city(place, coords)
                except IntegrityError:
                    # Another replica inserted the same unique city first.
                    pass
                db_city = proxy.check_city_existence(place)
            result = await trainer_state.reserve(
                trigger="forecast", scope="city", city_id=db_city.id
            )
            if result["status"] == "started":
                trainer_state.schedule_reserved(result["run_id"])
            detail = "Model for this city or requested parameter is not ready yet. Retry later."
        except Exception:
            logger.exception("Failed to schedule training for %s", city)
            detail = "Model is unavailable and training could not be scheduled."
        raise HTTPException(status_code=503, detail=detail)
    try:
        payload: ForecastPayload = await asyncio.to_thread(
            ml_client.sync_predict, predict_request, req
        )
    except HTTPException:
        raise
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 503:
            raise HTTPException(status_code=503, detail="ML model is not available.")
        raise HTTPException(status_code=502, detail=f"ML service error: {e}")
    except httpx.RequestError as e:
        raise HTTPException(status_code=503, detail=f"ML service unreachable: {e}")

    # ── 5. Response ──────────────────────────────────────────────────────────
    return ForecastResponse(
        start_date=start_date,
        end_date=end_date,
        city=city,
        country_code=country_code,
        params=params,
        coords=str(coords),
        payload=payload,
    )
