from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.db.utils import ApiDbProxy
from app.router.router import AsyncRouter
from app.services.city import CityService
from app.utils.geolocation import GeoCoder, get_geo_coder
from app.utils.structures import City, Coordinates

router = APIRouter(prefix="/cities", tags=["cities"])


async def _ingest_and_train_city(service: CityService, city: City, coords) -> None:
    try:
        from app.db.utils import ApiDbProxy
        from app.main import trainer

        db_city = ApiDbProxy().check_city_existence(city)
        result = await trainer.reserve(
            trigger="cities", scope="city", city_id=db_city.id
        )
        if result["status"] == "started":
            await trainer.execute_reserved(result["run_id"])
        else:
            # Store observations even if another run currently owns publishing.
            await service.ingest_data_for_city(city, coords)
    except Exception:
        import logging

        logging.getLogger(__name__).exception(
            "Failed to start city training after ingest for %s", city.name
        )


# ── Schemas ──────────────────────────────────────────────────────────────────


class AddCityRequest(BaseModel):
    name: str = Field(..., example="Москва")
    country_code: str = Field("ru", example="ru")


class AddCityResponse(BaseModel):
    name: str
    country_code: str
    latitude: float
    longitude: float
    message: str


# ── Dependencies ─────────────────────────────────────────────────────────────


def get_db_proxy() -> ApiDbProxy:
    return ApiDbProxy()


def get_async_router() -> AsyncRouter:
    return AsyncRouter()


# ── Endpoint ──────────────────────────────────────────────────────────────────


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=AddCityResponse,
    summary="Add a new city and load its historical weather data",
    responses={
        201: {"description": "City added, data ingestion started"},
        409: {"description": "City already exists"},
        422: {"description": "Geocoding failed"},
        502: {"description": "Open-Meteo error"},
    },
)
async def add_city(
    body: AddCityRequest,
    background_tasks: BackgroundTasks,
    geocoder: GeoCoder = Depends(get_geo_coder),
    db_proxy: ApiDbProxy = Depends(get_db_proxy),
    async_router: AsyncRouter = Depends(get_async_router),
) -> AddCityResponse:
    """
    Добавляет новый город:
    1. Геокодирует название через Nominatim
    2. Сохраняет в таблицу cities
    3. Запускает в фоне загрузку исторических данных из Open-Meteo
    """
    city = City(name=body.name, country_code=body.country_code)
    service = CityService(db_proxy=db_proxy, geocoder=geocoder, router=async_router)

    # Геокодинг и вставка — синхронно (быстро),
    # загрузка исторических данных — в фоне, чтобы не блокировать ответ.
    try:
        coords: Coordinates = await service.add_city_without_ingestion(city)
    except ValueError as e:
        msg = str(e)
        if "already exists" in msg:
            raise HTTPException(status_code=409, detail=msg)
        raise HTTPException(status_code=422, detail=msg)
    except LookupError as e:
        raise HTTPException(status_code=422, detail=f"Geocoding failed: {e}")
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))

    # Фоновая задача: загрузка данных из Open-Meteo и обучение моделей города
    background_tasks.add_task(_ingest_and_train_city, service, city, coords)

    return AddCityResponse(
        name=city.name,
        country_code=city.country_code,
        latitude=coords.latitude,
        longitude=coords.longitude,
        message="City added. Historical data ingestion started in background.",
    )
