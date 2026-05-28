# app/ml/training/historical_fetcher.py
import datetime
import logging
from app.router.messages.messages import (
    Request as MLRequest,
    RequiredRequestParams,
    TimeRequestParams,
)
from app.router.router import AsyncRouter
from app.utils.structures import Coordinates, TimePeriod
from app.db.utils import get_db_connections
from app.db.models.weather_daily import WeatherDaily
from app.db.models.weather_hourly import WeatherHourly
from app.db.models.city import City as CityModel

from sqlalchemy.orm import Session

from app.router.messages.messages import (
    PlacedResponseData,
    DailyDataParams,
    HourlyDataParams,
)
from app.utils.structures import Coordinates, TimePeriod
from app.core.logging import LoggerAdapter


def _upsert_city(session: Session, city_name: str, coords: Coordinates) -> CityModel:
    city = (
        session.query(CityModel)
        .filter_by(latitude=coords.latitude, longitude=coords.longitude)
        .first()
    )
    if city is None:
        city = CityModel(
            name=city_name,
            latitude=coords.latitude,
            longitude=coords.longitude,
        )
        session.add(city)
        session.flush()  # получаем city.id без commit
    return city


def _store_daily(session: Session, city_id: int, placed: PlacedResponseData) -> None:
    for row in placed.data.data:
        if not isinstance(row.data_params, DailyDataParams):
            continue

        date = datetime.datetime.strptime(row.params.time, "%Y-%m-%d").date()
        values = row.data_params.to_dict()

        existing = (
            session.query(WeatherDaily).filter_by(city_id=city_id, date=date).first()
        )
        if existing is None:
            session.add(WeatherDaily(city_id=city_id, date=date, **values))
        else:
            for k, v in values.items():
                setattr(existing, k, v)


def _store_hourly(session: Session, city_id: int, placed: PlacedResponseData) -> None:
    for row in placed.data.data:
        if not isinstance(row.data_params, HourlyDataParams):
            continue

        dt = datetime.datetime.strptime(row.params.time, "%Y-%m-%dT%H:%M")
        values = row.data_params.to_dict()

        existing = (
            session.query(WeatherHourly).filter_by(city_id=city_id, datetime=dt).first()
        )
        if existing is None:
            session.add(WeatherHourly(city_id=city_id, datetime=dt, **values))
        else:
            for k, v in values.items():
                setattr(existing, k, v)


ALL_DAILY_PARAMS = [
    "temperature_2m_mean",
    "temperature_2m_min",
    "temperature_2m_max",
    "apparent_temperature_mean",
    "apparent_temperature_min",
    "apparent_temperature_max",
    "precipitation_sum",
    "rain_sum",
    "snowfall_sum",
    "precipitation_hours",
    "pressure_msl_mean",
    "relative_humidity_2m_mean",
    "wind_speed_10m_max",
    "wind_gusts_10m_max",
    "shortwave_radiation_sum",
    "sunshine_duration",
    "uv_index_max",
    "daylight_duration",
    "weather_code",
]
ALL_HOURLY_PARAMS = [
    "temperature_2m",
    "apparent_temperature",
    "precipitation",
    "rain",
    "snowfall",
    "pressure_msl",
    "relative_humidity_2m",
    "wind_speed_10m",
    "wind_gusts_10m",
    "shortwave_radiation",
    "visibility",
    "uv_index",
]

default_logger = logging.getLogger(__name__)
logger = LoggerAdapter("MAIN", default_logger)


class HistoricalDataFetcher:
    def __init__(self) -> None:
        self._router = AsyncRouter()  # уже существующий клиент Open-Meteo

    async def fetch_and_store(self, coords: Coordinates, city_name: str) -> None:
        end = datetime.date.today()
        start = end.replace(year=end.year - 3)

        request = MLRequest(
            required_params=RequiredRequestParams(coords=coords),
            time_params=TimeRequestParams(start_date=start, end_date=end),
            time_periods=[TimePeriod.DAILY, TimePeriod.HOURLY],
        )
        # Переиспользуем существующий AsyncRouter
        placed = await self._router.send_request(request)

        conn = get_db_connections()
        with conn.session_scope() as session:
            city_row = _upsert_city(session, city_name, coords)
            if city_row is None or city_row.id is None:
                error_msg = f"Failed to upsert city '{city_name}' at {coords}"
                logger.error(error_msg)
                raise ValueError(error_msg)
            _store_daily(session, city_row.id, placed)
            _store_hourly(session, city_row.id, placed)
            session.commit()

    async def aclose(self) -> None:
        await self._router.aclose()
