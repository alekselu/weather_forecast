import asyncio

from fastapi import APIRouter, Request, Response
from app.schemas.forecast import HealthResponse

router = APIRouter()


@router.get("/health", response_model=HealthResponse)
async def health(request: Request) -> HealthResponse:
    reg = request.app.state.registry
    return HealthResponse(
        status="ok" if reg.is_ready() else "no_model",
        model_loaded=reg.is_ready(),
        model_version=reg.version,
        retraining_now=await asyncio.to_thread(request.app.state.trainer.is_running),
    )


@router.get("/ready")
async def ready(request: Request, response: Response) -> dict:
    reg = request.app.state.registry
    if not reg.is_ready():
        response.status_code = 503
        return {
            "status": "no_model",
            "model_loaded": False,
            "model_version": reg.version,
        }
    return {
        "status": "ok",
        "model_loaded": True,
        "model_version": reg.version,
    }


@router.get("/live")
async def live() -> dict:
    return {"status": "ok"}
