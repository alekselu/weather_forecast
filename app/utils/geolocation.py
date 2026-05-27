from __future__ import annotations
import socket
import aiohttp
from enum import Enum
from functools import partial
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


class IPv4AioHTTPAdapter(AioHTTPAdapter):
    """AioHTTPAdapter с принудительным IPv4 — обходит таймауты в Docker."""

    @property
    def session(self):
        s = self.__dict__.get("session")
        if s is None:
            s = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(family=socket.AF_INET),
                trust_env=False,
                raise_for_status=False,
            )
            self.__dict__["session"] = s
        return s


class GeoCoder:
    def __init__(self, request_delay: float = 1):
        self._user_agent = (
            "WeatherPredictorForCities "
            "(https://github.com/alekselu/weather_forecast)"
        )
        self._request_delay = request_delay
        self._geolocator: Nominatim | None = None
        self._ratelimiter = None

    def _ensure_geolocator(self) -> None:
        if self._geolocator is not None:
            return

        self._geolocator = Nominatim(
            user_agent=self._user_agent,
            adapter_factory=IPv4AioHTTPAdapter,
        )
        process = partial(
            _process_function_by,
            from_func=self._geolocator.geocode,
            to_func=self._geolocator.reverse,
        )
        self._ratelimiter = AsyncRateLimiter(
            process,
            min_delay_seconds=self._request_delay,
        )

    async def _fetch_location_by(self, direction: Direction, **kwargs) -> Location:
        self._ensure_geolocator()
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

    async def fetch_location_from(self, place: City) -> Coordinates:
        query = f"{place.name}, {place.country_code}"
        loc: Location = await self._fetch_location_by(
            direction=Direction.FROM,
            query=query,
            exactly_one=True,
        )
        return Coordinates(float(loc.latitude), float(loc.longitude))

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
        loc: Location = await self._fetch_location_by(
            direction=Direction.TO,
            query=(coords.latitude, coords.longitude),
            exactly_one=True,
            addressdetails=True,
            language="en",
        )
        return self._extract_city_and_country_code(loc)


# Module-level singleton
_geo_coder = GeoCoder()


def get_geo_coder() -> GeoCoder:
    return _geo_coder

