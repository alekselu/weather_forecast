from fastapi import APIRouter, Request, BackgroundTasks
from app.schemas.forecast import RetrainResponse

router = APIRouter()


@router.post("/retrain", response_model=RetrainResponse)
async def retrain(request: Request, bg: BackgroundTasks) -> RetrainResponse:
    trainer = request.app.state.trainer
    result = await trainer.reserve()
    if result["status"] == "already_running":
        return RetrainResponse(
            status="already_running",
            message="Retraining is already in progress",
        )
    if result["status"] != "started":
        return RetrainResponse(status="failed", message="Could not reserve retraining")
    bg.add_task(trainer.execute_reserved, result["run_id"])
    return RetrainResponse(
        status="started", message="Retraining scheduled in background"
    )


@router.post("/models/rollback", response_model=RetrainResponse)
async def rollback_model(request: Request) -> RetrainResponse:
    from app.ml.training.coordinator import TrainingCoordinator

    from fastapi import HTTPException
    from app.ml.training.training_registry import DuplicateTrainingRun

    coordinator = TrainingCoordinator()
    try:
        version_id = coordinator.rollback()
    except DuplicateTrainingRun as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await request.app.state.registry.reload_active_from_store()
    return RetrainResponse(
        status="rolled_back",
        message=f"Active model rolled back to {version_id}",
    )
