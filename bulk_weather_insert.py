from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from app.db.models.weather_daily import WeatherDaily
from app.db.models.city import City
from dotenv import load_dotenv
import os
import pandas as pd

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

DB_URL = os.getenv("DATABASE_URL")
if DB_URL is None:
    raise ValueError("DATABASE_URL is not set")
engine = create_engine(DB_URL)

df = pd.read_csv(
    "./data_2023_2026_full.csv",
    parse_dates=["time"],
    date_format="%Y-%m-%d",
).rename(columns={"time": "date"})
df["latitude"] = 59.57
df["longitude"] = 30.19
df["city_name"] = "Saint Petersburg"

with Session(engine) as session:
    unique_cities = df[["city_name", "latitude", "longitude"]].drop_duplicates()
    city_map = {}
    for _, row in unique_cities.iterrows():
        city = session.scalar(select(City).where(City.name == row["city_name"]))
        if city is None:
            print(f"lat={row['latitude']}, lon={row['longitude']}", flush=True)
            city = City(
                name=row["city_name"],
                latitude=row["latitude"],
                longitude=row["longitude"],
            )
            session.add(city)
            session.flush()
        city_map[row["city_name"]] = city.id
    session.commit()


records = []
for _, row in df.iterrows():
    records.append(
        {
            "city_id": city_map[row["city_name"]],
            "date": row["date"],
            "temperature_2m_mean": row["temperature_2m_mean"],
            "temperature_2m_min": row["temperature_2m_min"],
            "temperature_2m_max": row["temperature_2m_max"],
            "apparent_temperature_mean": row["apparent_temperature_mean"],
            "apparent_temperature_min": row["apparent_temperature_min"],
            "apparent_temperature_max": row["apparent_temperature_max"],
            "precipitation_sum": row["precipitation_sum"],
            "rain_sum": row["rain_sum"],
            "snowfall_sum": row["snowfall_sum"],
            "precipitation_hours": row["precipitation_hours"],
            "pressure_msl_mean": row["pressure_msl_mean"],
            "relative_humidity_2m_mean": row["relative_humidity_2m_mean"],
            "wind_speed_10m_max": row["wind_speed_10m_max"],
            "wind_gusts_10m_max": row["wind_gusts_10m_max"],
            "shortwave_radiation_sum": row["shortwave_radiation_sum"],
            "sunshine_duration": row["sunshine_duration"],
            "uv_index_max": row["uv_index_max"],
            "daylight_duration": row["daylight_duration"],
            "weather_code": row["weather_code"],
        }
    )

with Session(engine) as session:
    session.bulk_insert_mappings(WeatherDaily, records)
    session.commit()
