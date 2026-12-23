"""Kubernetes Indexed Job worker: train one task selected by completion index."""

from __future__ import annotations

import logging
import os
import socket
import sys

from app.core.logging import setup_logging
from app.ml.storage.artifact_store import get_artifact_store
from app.ml.training.backends import execute_one_task
from app.ml.training.training_registry import TrainingRegistry

setup_logging()
logger = logging.getLogger(__name__)


def main() -> int:
    run_id = int(os.environ["TRAINING_RUN_ID"])
    index = int(os.environ.get("JOB_COMPLETION_INDEX", "0"))
    registry = TrainingRegistry()
    store = get_artifact_store()
    tasks = registry.list_tasks(run_id)
    if index >= len(tasks):
        logger.error("Completion index %s is out of range for run %s", index, run_id)
        return 1
    task = tasks[index]
    if task.status == "succeeded":
        return 0
    worker_name = f"{socket.gethostname()}:{index}"
    ok = execute_one_task(registry, store, task.id, worker_name)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
