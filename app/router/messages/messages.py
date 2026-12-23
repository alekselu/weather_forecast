from dataclasses import dataclass, fields, field, asdict
from datetime import date, datetime
from typing import ClassVar, Any, Dict, Optional
from abc import ABC, abstractmethod
from enum import StrEnum

from app.utils.structures import TimePeriod, Coordinates
from app.params import HOURLY_PARAMS


@dataclass
class ISimpleParams(ABC):
    @abstractmethod
    def as_params(self) -> Dict[str, str]:
        pass


@dataclass
class RequiredRequestParams(ISimpleParams):
    coords: Coordinates = field(init=False)

    def __init__(
        self,  # No overloading in Python(
        coords: Optional[Coordinates] = None,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
    ):
        if coords is not None:
            self.coords = coords
        elif latitude is not None and longitude is not None:
            self.coords = Coordinates(latitude, longitude)
        else:
            raise ValueError("Either provide coords or both latitude and longitude")

    def as_params(self) -> Dict[str, str]:
        return asdict(self.coords)

    def coordinates(self) -> Coordinates:
        return self.coords


@dataclass
class TimeFormat:
    time_format: ClassVar[str] = "%Y-%m-%d"

    @classmethod
    def str_to_date(cls, string: str) -> datetime:
        return datetime.strptime(string, cls.time_format)

    @classmethod
    def str_from_date(cls, date: datetime) -> str:
        return date.strftime(cls.time_format)


@dataclass
class TimeRequestParams(TimeFormat, ISimpleParams):
    start_date: date
    end_date: date

    def as_params(self) -> Dict[str, str]:
        return dict(
            map(
                lambda item: (item[0], TimeFormat.str_from_date(item[1])),
                asdict(self).items(),
            )
        )


@dataclass
class DataParams(ABC):
    @classmethod
    @abstractmethod
    def time_period(cls) -> TimePeriod:
        pass

    @classmethod
    def field_names(cls) -> tuple[str, ...]:
        return tuple(f.name for f in fields(cls))

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DailyDataParams(DataParams):
    temperature_2m_mean: float | None = None
    temperature_2m_min: float | None = None
    temperature_2m_max: float | None = None
    apparent_temperature_mean: float | None = None
    apparent_temperature_min: float | None = None
    apparent_temperature_max: float | None = None
    precipitation_sum: float | None = None
    rain_sum: float | None = None
    snowfall_sum: float | None = None
    precipitation_hours: float | None = None
    pressure_msl_mean: float | None = None
    relative_humidity_2m_mean: float | None = None
    wind_speed_10m_max: float | None = None
    wind_gusts_10m_max: float | None = None
    shortwave_radiation_sum: float | None = None
    sunshine_duration: float | None = None
    uv_index_max: float | None = None
    daylight_duration: float | None = None
    weather_code: int | None = None

    @classmethod
    def time_period(cls) -> TimePeriod:
        return TimePeriod.DAILY


# Maybe will be used later
@dataclass
class HourlyDataParams(DataParams):
    temperature_2m: float | None = None
    relative_humidity_2m: float | None = None
    precipitation: float | None = None
    rain: float | None = None
    snowfall: float | None = None
    apparent_temperature: float | None = None
    pressure_msl: float | None = None
    wind_speed_10m: float | None = None
    wind_gusts_10m: float | None = None
    shortwave_radiation: float | None = None
    visibility: float | None = None
    uv_index: float | None = None

    @classmethod
    def time_period(cls) -> TimePeriod:
        return TimePeriod.HOURLY


def _data_params_class(time_period: TimePeriod) -> type[DataParams]:
    match time_period:
        case TimePeriod.DAILY:
            return DailyDataParams
        case TimePeriod.HOURLY:
            return HourlyDataParams
        case _:
            raise ValueError(f"Unknown period: {time_period}")


def data_params_by_period(time_period: TimePeriod, **kwargs) -> DataParams:
    params_class: type[DataParams] = _data_params_class(time_period)
    return params_class(**kwargs)


@dataclass
class Request:
    required_params: RequiredRequestParams
    time_params: TimeRequestParams
    time_periods: list[TimePeriod]
    type: str = "GET"
    url_continuation: str = ""

    def provided_params(self) -> Dict[str, Any]:
        result: Dict[str, Any] = {}
        result |= self.required_params.as_params()
        result |= self.time_params.as_params()
        return result

    def requested_params(self) -> Dict[TimePeriod, tuple[str, ...]]:
        """
        Returns:
          {
            "daily": ("temperature_2m_mean", "temperature_2m_min", ...),
            "hourly": ("temperature_2m",)
          }
        """
        result: Dict[TimePeriod, tuple[str, ...]] = {}
        for period in self.time_periods:
            data_cls: type[DataParams] = _data_params_class(period)
            variable_names = data_cls.field_names()
            if period == TimePeriod.HOURLY:
                variable_names = tuple(
                    name for name in variable_names if name in HOURLY_PARAMS
                )
            result[period] = variable_names
        return result

    def coordinates(self) -> Coordinates:
        return self.required_params.coordinates()


@dataclass
class ResponseSpecificParams:
    time: str

    @classmethod
    def as_params_names(cls) -> tuple[str, ...]:
        return tuple(f.name for f in fields(cls))

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ResponseParams(TimeFormat):
    params: ResponseSpecificParams
    data_params: DataParams

    @classmethod
    def specific_params(cls):
        return ResponseSpecificParams.as_params_names()


@dataclass
class ResponseData:
    data: list[ResponseParams]


@dataclass
class PlacedResponseData:
    coords: Coordinates
    data: ResponseData
