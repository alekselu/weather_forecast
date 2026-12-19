from fastapi import APIRouter, Request, BackgroundTasks
from app.schemas.forecast import RetrainResponse

router = APIRouter()


@router.post("/retrain", response_model=RetrainResponse)
async def retrain(request: Request, bg: BackgroundTasks) -> RetrainResponse:
    trainer = request.app.state.trainer
    if trainer.is_running():
        return RetrainResponse(
            status="already_running",
            message="Retraining is already in progress",
        )
    bg.add_task(trainer.run)
    return RetrainResponse(
        status="started", message="Retraining scheduled in background"
    )


@router.post("/models/rollback", response_model=RetrainResponse)
async def rollback_model(request: Request) -> RetrainResponse:
    from app.ml.training.coordinator import TrainingCoordinator

    coordinator = TrainingCoordinator()
    version_id = coordinator.rollback()
    await request.app.state.registry.reload_active_from_store()
    return RetrainResponse(
        status="rolled_back",
        message=f"Active model rolled back to {version_id}",
    )
