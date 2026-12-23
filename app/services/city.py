import logging
from datetime import datetime, timedelta

from app.core.logging import LoggerAdapter
from app.config import settings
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

# Сколько дней истории загружать для нового города,
# если в БД ещё нет ни одного города с данными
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
        """
        Шаг 1: геокодинг + вставка в БД.
        Возвращает координаты.
        Бросает ValueError если город уже есть.
        """
        # Проверка на дубликат
        try:
            self._db.check_city_existence(city)
            raise ValueError(f"City '{city.name}' already exists in the database.")
        except ValueError as e:
            if "already exists" in str(e):
                raise
            # "No city found" — всё нормально, продолжаем

        # Геокодинг
        logger.info(f"Geocoding city: {city.name}")
        coords: Coordinates = await self._geocoder.fetch_location_from(city)
        logger.info(
            f"Resolved {city.name} → lat={coords.latitude}, lon={coords.longitude}"
        )

        # Вставка в БД
        self._db.insert_city(city, coords)
        logger.info(f"City '{city.name}' saved to DB")

        return coords

    async def ingest_data_for_city(self, city: City, coords: Coordinates) -> None:
        """
        Шаг 2 (фоновый): загрузка исторических данных из Open-Meteo.
        Вызывается через BackgroundTasks — не блокирует HTTP-ответ.
        """
        time_params = self._resolve_time_params()
        place = Place(city=city, coords=coords)
        await self._ingest_data(place, time_params)

    async def add_city(self, city: City) -> Coordinates:
        """
        Полный цикл (геокодинг + вставка + загрузка данных) в одном вызове.
        Используется в update_data и тестах.
        """
        coords = await self.add_city_without_ingestion(city)
        await self.ingest_data_for_city(city, coords)
        return coords

    def _resolve_time_params(self) -> TimeRequestParams:
        """
        Определяет диапазон дат для загрузки данных нового города.

        Логика:
        - Берём минимальную дату среди уже загруженных данных всех городов,
          чтобы новый город имел такой же исторический охват.
        - Если данных ещё нет ни у одного города — загружаем последние
          NEW_CITY_HISTORY_YEARS лет.
        """
        yesterday = datetime.today().date() - timedelta(days=1)

        min_start = self._db.get_min_date_across_cities()
        if min_start is None:
            start = datetime.today().date() - relativedelta(
                years=NEW_CITY_HISTORY_YEARS
            )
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

    async def _ingest_data(self, place: Place, time_params: TimeRequestParams) -> None:
        """Запрашивает данные из Open-Meteo и сохраняет в БД."""
        necessary_params = RequiredRequestParams(coords=place.coords)
        hourly_start = max(
            time_params.start_date,
            time_params.end_date
            - timedelta(days=settings.TRAINING_HOURLY_HISTORY_DAYS - 1),
        )
        requests = [
            Request(necessary_params, time_params, [TimePeriod.DAILY]),
            Request(
                necessary_params,
                TimeRequestParams(
                    start_date=hourly_start, end_date=time_params.end_date
                ),
                [TimePeriod.HOURLY],
            ),
        ]

        try:
            for request in requests:
                response: PlacedResponseData = await self._router.send_request(request)
                self._db.insert_into_table(place.city, response)
                logger.info(
                    f"Ingested {len(response.data.data)} records for '{place.city.name}' "
                    f"({request.time_params.start_date} – {request.time_params.end_date})"
                )
        except Exception as e:
            logger.error(f"Failed to ingest data for '{place.city.name}': {e}")
            raise
