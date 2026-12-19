"""Historical weather ingestion helpers reused by city onboarding."""

from __future__ import annotations

import logging

from app.db.utils import ApiDbProxy
from app.router.router import AsyncRouter
from app.services.city import CityService
from app.utils.geolocation import GeoCoder
from app.utils.structures import City, Coordinates

logger = logging.getLogger(__name__)


class HistoricalFetcher:
    def __init__(
        self,
        db_proxy: ApiDbProxy | None = None,
        geocoder: GeoCoder | None = None,
        router: AsyncRouter | None = None,
    ) -> None:
        self._service = CityService(
            db_proxy=db_proxy or ApiDbProxy(),
            geocoder=geocoder or GeoCoder(),
            router=router or AsyncRouter(),
        )
        self._db = db_proxy or ApiDbProxy()

    def city_in_db(self, name: str) -> bool:
        try:
            self._db.check_city_existence(City(name=name))
            return True
        except ValueError:
            return False

    async def ensure_city_history(self, name: str, country_code: str = "ru") -> Coordinates:
        city = City(name=name, country_code=country_code)
        if self.city_in_db(name):
            data = self._db.check_city_existence(city)
            coords = Coordinates(latitude=data.latitude, longitude=data.longitude)
            await self._service.ingest_data_for_city(city, coords)
            return coords
        coords = await self._service.add_city_without_ingestion(city)
        await self._service.ingest_data_for_city(city, coords)
        logger.info("Historical data ingested for city %s", name)
        return coords
