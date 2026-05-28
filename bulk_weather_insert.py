from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from app.db.models.weather_daily import WeatherDaily
from app.db.models.weather_hourly import WeatherHourly
from app.db.models.city import City
from dotenv import load_dotenv
import os
import pandas as pd
import argparse
import sys

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

DB_URL = os.getenv("DATABASE_URL")
if DB_URL is None:
    raise ValueError("DATABASE_URL is not set")
engine = create_engine(DB_URL)

parser = argparse.ArgumentParser(
    description="Add location columns to CSV and rename/parse datetime column"
)
parser.add_argument("input", help="Input CSV file path")
parser.add_argument("latitude", type=float, help="Latitude value to add as a column")
parser.add_argument("longitude", type=float, help="Longitude value to add as a column")
parser.add_argument("city", help="City name to add as a column")
parser.add_argument(
    "--rename-to",
    default="date",
    choices=["date", "hour"],
    help="Target column name: 'date' or 'hour' (determines source column and datetime format)",
)

args = parser.parse_args()

if args.rename_to == "date":
    rename_from = "time"
    datetime_format = "%Y-%m-%d"
elif args.rename_to == "hour":
    rename_from = "time"
    datetime_format = "%Y-%m-%dT%H:%M"
else:
    raise ValueError("rename_to must be 'date' or 'hour'")

df = pd.read_csv(args.input)

if rename_from not in df.columns:
    print(
        f"Warning: column '{rename_from}' not found. Skipping rename and datetime parsing."
    )
    sys.exit()
else:
    df[rename_from] = pd.to_datetime(df[rename_from], format=datetime_format)
    df = df.rename(columns={rename_from: args.rename_to})

df["latitude"] = args.latitude
df["longitude"] = args.longitude
df["city_name"] = args.city

print(df.head())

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
    if args.rename_to == "date":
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
    else:
        records.append(
            {
                "city_id": city_map[row["city_name"]],
                "datetime": row["hour"],
                "temperature_2m": row["temperature_2m"],
                "apparent_temperature": row["apparent_temperature"],
                "precipitation": row["precipitation"],
                "rain": row["rain"],
                "snowfall": row["snowfall"],
                "pressure_msl": row["pressure_msl"],
                "relative_humidity_2m": row["relative_humidity_2m"],
                "wind_speed_10m": row["wind_speed_10m"],
                "wind_gusts_10m": row["wind_gusts_10m"],
                "shortwave_radiation": row["shortwave_radiation"],
                "visibility": row["visibility"],
                "uv_index": row["uv_index"],
            }
        )

with Session(engine) as session:
    if args.rename_to == "date":
        session.bulk_insert_mappings(WeatherDaily, records)
    else:
        session.bulk_insert_mappings(WeatherHourly, records)
    session.commit()
