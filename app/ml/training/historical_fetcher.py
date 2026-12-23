"""Historical weather ingestion helpers reused by city onboarding."""

from __future__ import annotations

import asyncio
import logging

import httpx
from sqlalchemy import text

from app.db.session import get_db_connections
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
        self._router = router or AsyncRouter()
        self._service = CityService(
            db_proxy=db_proxy or ApiDbProxy(),
            geocoder=geocoder or GeoCoder(),
            router=self._router,
        )
        self._db = db_proxy or ApiDbProxy()

    def city_in_db(self, name: str) -> bool:
        try:
            self._db.check_city_existence(City(name=name))
            return True
        except ValueError:
            return False

    async def ensure_city_history(
        self, name: str, country_code: str = "ru"
    ) -> Coordinates:
        city = City(name=name, country_code=country_code)
        if self.city_in_db(name):
            data = self._db.check_city_existence(city)
            coords = Coordinates(latitude=data.latitude, longitude=data.longitude)
            await self._service.ingest_data_for_city(city, coords)
            await asyncio.to_thread(self._backfill_uv_index, name, coords)
            return coords
        coords = await self._service.add_city_without_ingestion(city)
        await self._service.ingest_data_for_city(city, coords)
        logger.info("Historical data ingested for city %s", name)
        await asyncio.to_thread(self._backfill_uv_index, name, coords)
        return coords

    def _backfill_uv_index(self, name: str, coords: Coordinates) -> None:
        """Archive API often returns null uv_index_max; forecast past_days has values."""
        city = self._db.check_city_existence(City(name=name))
        try:
            response = httpx.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": coords.latitude,
                    "longitude": coords.longitude,
                    "daily": "uv_index_max",
                    "past_days": 30,
                    "forecast_days": 1,
                },
                timeout=30,
            )
            response.raise_for_status()
        except Exception:
            logger.exception("UV backfill request failed for %s", name)
            return
        daily = response.json().get("daily") or {}
        days = daily.get("time") or []
        values = daily.get("uv_index_max") or []
        updated = 0
        conn = get_db_connections()
        with conn.session_scope() as session:
            for day, value in zip(days, values):
                if value is None:
                    continue
                result = session.execute(
                    text(
                        "UPDATE weather_daily SET uv_index_max = :value "
                        "WHERE city_id = :city_id AND date = :day AND uv_index_max IS NULL"
                    ),
                    {"value": float(value), "city_id": city.id, "day": day},
                )
                updated += result.rowcount or 0
        logger.info("Backfilled uv_index_max for %s rows=%s", name, updated)

    async def aclose(self) -> None:
        await self._router.aclose()
