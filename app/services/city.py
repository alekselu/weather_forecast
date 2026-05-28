import logging
from datetime import datetime, timedelta

from app.core.logging import LoggerAdapter
from app.db.utils import ApiDbProxy
from app.router.messages.messages import (
    Request,
    RequiredRequestParams,
    TimeRequestParams,
    PlacedResponseData,
)
from app.router.router import AsyncRouter
from app.utils.geolocation import GeoCoder
from app.utils.structures import City, Coordinates, Place, TimePeriod
from dateutil.relativedelta import relativedelta

default_logger = logging.getLogger(__name__)
logger = LoggerAdapter("CityService", default_logger)

NEW_CITY_HISTORY_YEARS = 3


class CityService:
    def __init__(
        self,
        db_proxy: ApiDbProxy,
        geocoder: GeoCoder,
        router: AsyncRouter,
    ) -> None:
        self._db = db_proxy
        self._geocoder = geocoder
        self._router = router

    async def add_city_without_ingestion(self, city: City) -> Coordinates:
        try:
            self._db.check_city_existence(city)
            raise ValueError(f"City '{city.name}' already exists in the database.")
        except ValueError as e:
            if "already exists" in str(e):
                raise

        logger.info(f"Geocoding city: {city.name}")
        coords: Coordinates = await self._geocoder.fetch_location_from(city)
        logger.info(
            f"Resolved {city.name} → lat={coords.latitude}, lon={coords.longitude}"
        )

        self._db.insert_city(city, coords)
        logger.info(f"City '{city.name}' saved to DB")

        return coords

    async def ingest_data_for_city(self, city: City, coords: Coordinates) -> None:
        """
        Фоновая загрузка исторических данных из Open-Meteo.
        Загружает и daily и hourly.
        """
        time_params = self._resolve_time_params()
        place = Place(city=city, coords=coords)
        await self._ingest_daily(place, time_params)
        await self._ingest_hourly(place, time_params)

    async def add_city(self, city: City) -> Coordinates:
        coords = await self.add_city_without_ingestion(city)
        await self.ingest_data_for_city(city, coords)
        return coords

    def _resolve_time_params(self) -> TimeRequestParams:
        yesterday = datetime.today().date() - timedelta(days=1)
        min_start = self._db.get_min_date_across_cities()
        if min_start is None:
            start = datetime.today().date() - relativedelta(years=NEW_CITY_HISTORY_YEARS)
            logger.info(
                f"No existing weather data — loading last {NEW_CITY_HISTORY_YEARS} years "
                f"({start} … {yesterday})"
            )
        else:
            start = min_start
            logger.info(
                f"Aligning new city to existing data range: {start} … {yesterday}"
            )
        return TimeRequestParams(start_date=start, end_date=yesterday)

    async def _ingest_daily(self, place: Place, time_params: TimeRequestParams) -> None:
        """Загружает дневные данные из Open-Meteo."""
        necessary_params = RequiredRequestParams(coords=place.coords)
        request = Request(necessary_params, time_params, [TimePeriod.DAILY])
        try:
            response: PlacedResponseData = await self._router.send_request(request)
            self._db.insert_into_table(place.city, response)
            logger.info(
                f"Ingested {len(response.data.data)} daily records for '{place.city.name}' "
                f"({time_params.start_date} … {time_params.end_date})"
            )
        except Exception as e:
            logger.error(f"Failed to ingest daily data for '{place.city.name}': {e}")
            raise

    async def _ingest_hourly(self, place: Place, time_params: TimeRequestParams) -> None:
        """Загружает почасовые данные из Open-Meteo."""
        necessary_params = RequiredRequestParams(coords=place.coords)
        request = Request(necessary_params, time_params, [TimePeriod.HOURLY])
        try:
            response: PlacedResponseData = await self._router.send_request(request)
            self._db.insert_into_table(place.city, response)
            logger.info(
                f"Ingested {len(response.data.data)} hourly records for '{place.city.name}' "
                f"({time_params.start_date} … {time_params.end_date})"
            )
        except Exception as e:
            logger.error(f"Failed to ingest hourly data for '{place.city.name}': {e}")
            raise
