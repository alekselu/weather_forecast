import asyncio

from fastapi import APIRouter, Request, HTTPException
from app.ml.training.keys import format_city_key
from app.schemas.forecast import PredictRequest, PredictResponse

router = APIRouter()


@router.post("/predict", response_model=PredictResponse)
async def predict(req: PredictRequest, request: Request) -> PredictResponse:
    predictor = request.app.state.predictor
    if not request.app.state.registry.is_ready():
        raise HTTPException(status_code=503, detail="Model not loaded yet")
    key = format_city_key(req.latitude, req.longitude)
    if not request.app.state.registry.has_models(key, req.daily + req.hourly):
        raise HTTPException(
            status_code=503, detail="Requested weather model is not available"
        )
    try:
        return await asyncio.to_thread(predictor.predict, req)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
