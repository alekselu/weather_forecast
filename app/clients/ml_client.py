"""Асинхронный клиент для обращения к ML-контейнеру."""

import httpx
import logging
from datetime import date
from pydantic import BaseModel
from fastapi import Request, HTTPException

from app.schemas.forecast import ForecastPayload, PredictRequest
from app.ml.predictor import Predictor
from app.core.logging import LoggerAdapter

default_logger = logging.getLogger(__name__)
logger = LoggerAdapter("MlClient", default_logger)


class MLPredictRequest(BaseModel):
    latitude: float
    longitude: float
    start_date: date
    end_date: date
    hourly: list[str] = []
    daily: list[str] = []


class MLClient:
    def __init__(self, base_url: str) -> None:
        self._client = httpx.AsyncClient(base_url=base_url, timeout=30.0)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def predict(self, request: MLPredictRequest) -> ForecastPayload:
        print("Inside MLClient::predict", type(self._client))
        response = await self._client.post(
            "/predict",
            json=request.model_dump(mode="json"),
        )
        response.raise_for_status()
        return ForecastPayload(**response.json())

    def sync_predict(self, req: PredictRequest, request: Request) -> ForecastPayload:
        print("State: ", vars(request.app.state))
        predictor: Predictor = request.app.state.predictor
        if not request.app.state.registry.is_ready():
            error_msg = "Model not loaded yet"
            logger.error(error_msg)
            raise HTTPException(status_code=425, detail=error_msg)
        try:
            response = predictor.predict(req)
            return ForecastPayload(
                hourly=response.hourly,
                daily=response.daily,
            )
        except Exception as e:
            logger.error(e)
            raise HTTPException(status_code=400, detail=str(e))

    async def health(self) -> dict:
        response = await self._client.get("/health")
        response.raise_for_status()
        return response.json()
