from sqlalchemy import Column, Integer, Float, Date, String, Index, ForeignKey, DateTime
from app.db.base import Base
from sqlalchemy.orm import relationship


class WeatherHourly(Base):
    __tablename__ = "weather_hourly"

    id = Column(Integer, primary_key=True)

    # ключи
    city_id = Column(Integer, ForeignKey("city.id"), nullable=False)
    city = relationship("City")

    datetime = Column(DateTime, nullable=False, index=True)

    # температура
    temperature_2m = Column(Float)
    apparent_temperature = Column(Float)

    # осадки
    precipitation = Column(Float)
    rain = Column(Float)
    snowfall = Column(Float)

    # влажность / давление
    pressure_msl = Column(Float)
    relative_humidity_2m = Column(Float)

    # ветер
    wind_speed_10m = Column(Float)
    wind_gusts_10m = Column(Float)

    # радиация
    shortwave_radiation = Column(Float)

    # видимость / UV
    visibility = Column(Float)
    uv_index = Column(Float)

    __table_args__ = (
        Index(
            "ix_weather_hourly_city_datetime",
            "city_id",
            "datetime",
            unique=True,
        ),
    )
