from __future__ import annotations

from enum import Enum
from functools import partial
from threading import RLock

from geopy.adapters import AioHTTPAdapter
from geopy.exc import GeocoderServiceError, GeocoderTimedOut, GeocoderUnavailable
from geopy.extra.rate_limiter import AsyncRateLimiter
from geopy.geocoders import Nominatim
from geopy.location import Location

from app.utils.structures import City, Coordinates


class Direction(Enum):
    FROM = 1
    TO = 2


async def _process_function_by(from_func, to_func, direction: Direction, **kwargs):
    match direction:
        case Direction.FROM:
            return await from_func(**kwargs)
        case Direction.TO:
            return await to_func(**kwargs)
        case _:
            raise ValueError("Unsupported Enum Value")


class GeoCoder:
    def __init__(self, request_delay: float = 1):
        self._user_agent = (
            "WeatherPredictorForCities "
            "(https://github.com/alekselu/weather_forecast)"
        )

        self._geolocator = Nominatim(
            user_agent=self._user_agent,
            adapter_factory=AioHTTPAdapter,
        )

        self._process = partial(
            _process_function_by,
            from_func=self._geolocator.geocode,
            to_func=self._geolocator.reverse,
        )

        self._ratelimiter = AsyncRateLimiter(
            self._process,
            min_delay_seconds=request_delay,
        )
        self._cache_lock = RLock()
        self._from_cache: dict[tuple[str, str], Coordinates] = {}
        self._to_cache: dict[tuple[float, float], City] = {}

    async def _fetch_location_by(self, direction: Direction, **kwargs) -> Location:
        try:
            loc = await self._ratelimiter(direction=direction, **kwargs)
        except GeocoderTimedOut as e:
            raise RuntimeError(
                "Nominatim timed out – too many requests or server overload"
            ) from e
        except GeocoderUnavailable as e:
            raise RuntimeError(
                "Nominatim is unavailable – possibly rate-limited or blocked"
            ) from e
        except GeocoderServiceError as e:
            raise RuntimeError(f"Nominatim service error: {e}") from e

        if loc is None:
            raise ValueError(f"Could not resolve location from arguments: {kwargs!r}")

        return loc

    async def fetch_location_from(
        self,
        place: City,
    ) -> Coordinates:
        cache_key = (
            place.name.strip().casefold(),
            place.country_code.strip().casefold(),
        )
        with self._cache_lock:
            cached_coords = self._from_cache.get(cache_key)
        if cached_coords is not None:
            return cached_coords

        loc: Location = await self._fetch_location_by(
            direction=Direction.FROM,
            query={
                "city": place.name,
                "countrycodes": place.country_code,
            },
            exactly_one=True,
        )

        coords = Coordinates(float(loc.latitude), float(loc.longitude))
        with self._cache_lock:
            self._from_cache[cache_key] = coords
        return coords

    @staticmethod
    def _extract_city_and_country_code(location: Location | None) -> City:
        if location is None:
            raise ValueError("Got empty location")

        address = location.raw.get("address", {})
        place_name = address.get("city", None)
        country_code = address.get("country_code")

        if not place_name:
            raise ValueError(f"Could not extract place from address: {address!r}")

        if not country_code:
            raise ValueError(
                f"Could not extract country code from address: {address!r}"
            )

        return City(
            name=place_name,
            country_code=country_code,
        )

    async def fetch_location_to(self, coords: Coordinates) -> City:
        cache_key = (round(coords.latitude, 6), round(coords.longitude, 6))
        with self._cache_lock:
            cached_city = self._to_cache.get(cache_key)
        if cached_city is not None:
            return cached_city

        loc: Location = await self._fetch_location_by(
            direction=Direction.TO,
            query=(coords.latitude, coords.longitude),
            exactly_one=True,
            addressdetails=True,
            language="en",
        )

        city = self._extract_city_and_country_code(loc)
        with self._cache_lock:
            self._to_cache[cache_key] = city
        return city


# Module-level singleton
_geo_coder = GeoCoder()


def get_geo_coder() -> GeoCoder:
    return _geo_coder
