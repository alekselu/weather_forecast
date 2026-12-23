from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field


class Settings(BaseSettings):
    MODEL_PATH: str = "/models"
    RETRAIN_HOUR: int = 2
    RETRAIN_MINUTE: int = 0
    DB_HOST: str = Field("db", validation_alias="POSTGRES_HOST")
    DB_PORT: int = Field(5432, validation_alias="POSTGRES_PORT")
    DB_NAME: str = Field("weather", validation_alias="POSTGRES_DB")
    DB_USER: str = Field("admin", validation_alias="POSTGRES_USER")
    DB_PASSWORD: str = Field("admin", validation_alias="POSTGRES_PASSWORD")

    ML_SERVICE_URL: str = "http://localhost:8000"

    TRAINING_BACKEND: str = "local"
    ARTIFACT_BACKEND: str = "local"
    TRAINING_ALGORITHM: Literal["sarimax", "xgboost"] = "sarimax"
    TRAINING_TUNING_TRIALS: int = Field(0, ge=0)
    TRAINING_HOURLY_HISTORY_DAYS: int = Field(90, ge=2)
    TRAINING_PARALLELISM: int = Field(2, ge=1)
    TRAINING_TASKS_PER_WORKER: int = Field(0, ge=0)
    TRAINING_SPREAD_POLICY: Literal["ScheduleAnyway", "DoNotSchedule"] = (
        "ScheduleAnyway"
    )
    TRAINING_CPU_REQUEST: str = "500m"
    TRAINING_CPU_LIMIT: str = "1"
    TRAINING_MEMORY_REQUEST: str = "384Mi"
    TRAINING_MEMORY_LIMIT: str = "768Mi"
    TRAINING_MAX_ATTEMPTS: int = Field(3, ge=1)
    TRAINING_TASK_TIMEOUT_SEC: int = 1800
    AUTO_TRAIN_ON_START: bool = True
    MODEL_WATCH_INTERVAL_SEC: int = 10
    KUBERNETES_NAMESPACE: str = "weather-forecast"
    TRAINING_IMAGE: str = "weather-forecast-api:local"

    MINIO_ENDPOINT: str = "minio:9000"
    MINIO_ACCESS_KEY: str = "weather"
    MINIO_SECRET_KEY: str = "weather-secret"
    MINIO_BUCKET: str = "weather-models"
    MINIO_SECURE: bool = False

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
    )


settings = Settings()
