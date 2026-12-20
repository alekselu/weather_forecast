"""Execute training tasks locally or as Kubernetes Indexed Jobs."""

from __future__ import annotations

import logging
import os
import socket
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from typing import Callable

from app.config import settings
from app.ml.storage.artifact_store import ArtifactStore
from app.ml.training.city_trainer import train_task
from app.ml.training.training_registry import TrainingRegistry

logger = logging.getLogger(__name__)


def execute_one_task(
    registry: TrainingRegistry,
    store: ArtifactStore,
    task_id: int,
    worker_name: str,
) -> bool:
    task = registry.claim_task(task_id, worker_name, settings.TRAINING_MAX_ATTEMPTS)
    if task is None:
        return True
    try:
        result = train_task(
            {
                "city_id": task.city_id,
                "target": task.target,
                "granularity": task.granularity,
            }
        )
        uri = store.put_task_artifact(
            task.run_id, task.city_id, task.target, result
        )
        registry.complete_task(task.id, uri, result.get("metrics"))
        return True
    except Exception as exc:
        logger.exception("Task %s failed", task_id)
        registry.fail_task(task.id, str(exc), settings.TRAINING_MAX_ATTEMPTS)
        return False


class LocalTrainingBackend:
    def run_tasks(self, registry: TrainingRegistry, store: ArtifactStore, run_id: int) -> None:
        runnable = [task for task in registry.list_tasks(run_id, statuses=("pending",))]
        if not runnable:
            return
        workers = max(1, int(settings.TRAINING_PARALLELISM))
        worker_name = f"local-{socket.gethostname()}"
        if workers == 1:
            for task in runnable:
                execute_one_task(registry, store, task.id, worker_name)
            return
        import multiprocessing as mp

        ctx = mp.get_context("spawn")
        with ProcessPoolExecutor(max_workers=workers, mp_context=ctx) as pool:
            futures = {
                pool.submit(_local_task_entry, task.id): task.id for task in runnable
            }
            for future in as_completed(futures):
                future.result()


def _local_task_entry(task_id: int) -> bool:
    from app.ml.storage.artifact_store import get_artifact_store

    registry = TrainingRegistry()
    store = get_artifact_store()
    worker_name = f"local-{socket.gethostname()}-{os.getpid()}"
    return execute_one_task(registry, store, task_id, worker_name)


class KubernetesTrainingBackend:
    def run_tasks(self, registry: TrainingRegistry, store: ArtifactStore, run_id: int) -> None:
        from kubernetes import client, config
        from kubernetes.client import ApiException

        try:
            config.load_incluster_config()
        except config.ConfigException:
            config.load_kube_config()

        tasks = registry.list_tasks(run_id)
        completions = len(tasks)
        if completions == 0:
            return
        unfinished = [task for task in tasks if task.status != "succeeded"]
        if not unfinished:
            return
        parallelism = max(1, min(int(settings.TRAINING_PARALLELISM), completions))
        attempt = max((task.attempt or 0) for task in tasks) + 1
        job_name = f"weather-train-{run_id}-{attempt}"
        namespace = settings.KUBERNETES_NAMESPACE
        batch = client.BatchV1Api()
        body = client.V1Job(
            metadata=client.V1ObjectMeta(name=job_name, labels={"app": "weather-train", "run-id": str(run_id)}),
            spec=client.V1JobSpec(
                completions=completions,
                parallelism=parallelism,
                completion_mode="Indexed",
                backoff_limit=settings.TRAINING_MAX_ATTEMPTS,
                ttl_seconds_after_finished=86400,
                active_deadline_seconds=settings.TRAINING_TASK_TIMEOUT_SEC * max(1, completions),
                template=client.V1PodTemplateSpec(
                    metadata=client.V1ObjectMeta(labels={"app": "weather-train", "run-id": str(run_id)}),
                    spec=client.V1PodSpec(
                        restart_policy="Never",
                        service_account_name="weather-trainer",
                        tolerations=[
                            client.V1Toleration(
                                key="node-role.kubernetes.io/control-plane",
                                operator="Exists",
                                effect="NoSchedule",
                            )
                        ],
                        containers=[
                            client.V1Container(
                                name="trainer",
                                image=settings.TRAINING_IMAGE,
                                image_pull_policy="IfNotPresent",
                                command=["python", "-m", "app.ml.training.worker"],
                                env=[
                                    client.V1EnvVar(name="TRAINING_RUN_ID", value=str(run_id)),
                                ],
                                env_from=[
                                    client.V1EnvFromSource(
                                        config_map_ref=client.V1ConfigMapEnvSource(name="weather-config")
                                    ),
                                    client.V1EnvFromSource(
                                        secret_ref=client.V1SecretEnvSource(name="weather-secret")
                                    ),
                                ],
                                resources=client.V1ResourceRequirements(
                                    requests={"cpu": "100m", "memory": "256Mi"},
                                    limits={"cpu": "1", "memory": "768Mi"},
                                ),
                            )
                        ],
                    ),
                ),
            ),
        )
        try:
            batch.create_namespaced_job(namespace=namespace, body=body)
        except ApiException as exc:
            if exc.status != 409:
                raise
            logger.info("Job %s already exists, waiting for completion", job_name)

        deadline = time.time() + settings.TRAINING_TASK_TIMEOUT_SEC * max(1, completions)
        while time.time() < deadline:
            job = batch.read_namespaced_job(job_name, namespace)
            succeeded = job.status.succeeded or 0
            failed = job.status.failed or 0
            if succeeded >= completions:
                return
            if failed and (succeeded + failed) >= completions and succeeded < completions:
                raise RuntimeError(f"Indexed Job {job_name} failed: succeeded={succeeded} failed={failed}")
            time.sleep(5)
        raise TimeoutError(f"Indexed Job {job_name} timed out")


def get_training_backend():
    if (settings.TRAINING_BACKEND or "local").lower() == "k8s":
        return KubernetesTrainingBackend()
    return LocalTrainingBackend()
