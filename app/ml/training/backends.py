"""Execute training tasks locally or as Kubernetes Indexed Jobs."""

from __future__ import annotations

import logging
import math
import os
import socket
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from uuid import uuid4

from app.config import settings
from app.ml.storage.artifact_store import ArtifactStore, LocalArtifactStore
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
        return registry.task_succeeded(task_id)
    try:
        run = registry.get_run(task.run_id)
        result = train_task(
            {
                "city_id": task.city_id,
                "target": task.target,
                "granularity": task.granularity,
                "model_type": run.model_type,
                "tuning_trials": run.tuning_trials,
            }
        )
        uri = store.put_task_artifact(
            task.run_id,
            task.city_id,
            f"{task.granularity}/{task.target}-{task.attempt}",
            result,
        )
        registry.complete_task(
            task.id, uri, result.get("metrics"), attempt=task.attempt
        )
        return True
    except Exception as exc:
        logger.exception("Task %s failed", task_id)
        registry.fail_task(
            task.id, str(exc), settings.TRAINING_MAX_ATTEMPTS, attempt=task.attempt
        )
        return False


class LocalTrainingBackend:
    def run_tasks(
        self, registry: TrainingRegistry, store: ArtifactStore, run_id: int
    ) -> None:
        registry.reset_stale_running_tasks(run_id, settings.TRAINING_MAX_ATTEMPTS)
        runnable = registry.list_tasks(run_id, statuses=("pending",))
        if not runnable:
            return
        workers = max(1, int(registry.get_run(run_id).parallelism))
        worker_name = f"local-{socket.gethostname()}"
        if workers == 1:
            for task in runnable:
                execute_one_task(registry, store, task.id, worker_name)
            return
        import multiprocessing as mp

        ctx = mp.get_context("spawn")
        with ProcessPoolExecutor(max_workers=workers, mp_context=ctx) as pool:
            futures = {
                pool.submit(
                    _local_task_entry,
                    task.id,
                    str(store.root) if isinstance(store, LocalArtifactStore) else None,
                ): task.id
                for task in runnable
            }
            for future in as_completed(futures):
                future.result()


def _local_task_entry(task_id: int, local_root: str | None = None) -> bool:
    from app.ml.storage.artifact_store import get_artifact_store

    registry = TrainingRegistry()
    store = LocalArtifactStore(local_root) if local_root else get_artifact_store()
    worker_name = f"local-{socket.gethostname()}-{os.getpid()}"
    return execute_one_task(registry, store, task_id, worker_name)


class KubernetesTrainingBackend:
    def run_tasks(
        self, registry: TrainingRegistry, store: ArtifactStore, run_id: int
    ) -> None:
        from kubernetes import client, config
        from kubernetes.client import ApiException

        try:
            config.load_incluster_config()
        except config.ConfigException:
            config.load_kube_config()

        namespace = settings.KUBERNETES_NAMESPACE
        batch = client.BatchV1Api()
        labels = {"app": "weather-train", "run-id": str(run_id)}
        selector = f"app=weather-train,run-id={run_id}"
        # Reattach after a coordinator restart before reclaiming tasks.
        for job in batch.list_namespaced_job(namespace, label_selector=selector).items:
            if not self._terminal(job):
                self._wait_job(
                    batch,
                    namespace,
                    job.metadata.name,
                    job.spec.active_deadline_seconds,
                )
                return

        registry.reset_stale_running_tasks(run_id, settings.TRAINING_MAX_ATTEMPTS)
        tasks = registry.list_tasks(run_id)
        completions = len(tasks)
        if not any(task.status == "pending" for task in tasks):
            return
        parallelism = max(
            1, min(int(registry.get_run(run_id).parallelism), completions)
        )
        job_name = f"weather-train-{run_id}-{uuid4().hex[:8]}"
        deadline_seconds = settings.TRAINING_TASK_TIMEOUT_SEC * math.ceil(
            completions / parallelism
        )
        body = client.V1Job(
            metadata=client.V1ObjectMeta(name=job_name, labels=labels),
            spec=client.V1JobSpec(
                completions=completions,
                parallelism=parallelism,
                completion_mode="Indexed",
                backoff_limit=completions,
                backoff_limit_per_index=0,
                ttl_seconds_after_finished=86400,
                active_deadline_seconds=deadline_seconds,
                template=client.V1PodTemplateSpec(
                    metadata=client.V1ObjectMeta(labels=labels),
                    spec=client.V1PodSpec(
                        restart_policy="Never",
                        active_deadline_seconds=settings.TRAINING_TASK_TIMEOUT_SEC,
                        service_account_name="weather-trainer",
                        topology_spread_constraints=[
                            client.V1TopologySpreadConstraint(
                                max_skew=1,
                                topology_key="kubernetes.io/hostname",
                                when_unsatisfiable=settings.TRAINING_SPREAD_POLICY,
                                label_selector=client.V1LabelSelector(
                                    match_labels=labels
                                ),
                            )
                        ],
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
                                    client.V1EnvVar(
                                        name="TRAINING_RUN_ID", value=str(run_id)
                                    ),
                                ],
                                env_from=[
                                    client.V1EnvFromSource(
                                        config_map_ref=client.V1ConfigMapEnvSource(
                                            name="weather-config"
                                        )
                                    ),
                                    client.V1EnvFromSource(
                                        secret_ref=client.V1SecretEnvSource(
                                            name="weather-secret"
                                        )
                                    ),
                                ],
                                resources=client.V1ResourceRequirements(
                                    requests={
                                        "cpu": settings.TRAINING_CPU_REQUEST,
                                        "memory": settings.TRAINING_MEMORY_REQUEST,
                                    },
                                    limits={
                                        "cpu": settings.TRAINING_CPU_LIMIT,
                                        "memory": settings.TRAINING_MEMORY_LIMIT,
                                    },
                                ),
                            )
                        ],
                    ),
                ),
            ),
        )
        batch.create_namespaced_job(namespace=namespace, body=body)
        self._wait_job(batch, namespace, job_name, deadline_seconds)

    @staticmethod
    def _terminal(job) -> bool:
        return any(
            condition.status == "True" and condition.type in ("Complete", "Failed")
            for condition in (getattr(job.status, "conditions", None) or [])
        )

    def _wait_job(
        self, batch, namespace: str, job_name: str, deadline_seconds: int | None
    ):
        from kubernetes.client import ApiException

        deadline = (
            time.monotonic()
            + (deadline_seconds or settings.TRAINING_TASK_TIMEOUT_SEC)
            + 60
        )
        while time.monotonic() < deadline:
            try:
                job = batch.read_namespaced_job(job_name, namespace)
            except ApiException as exc:
                if exc.status == 404:
                    return
                raise
            if self._terminal(job):
                return
            time.sleep(5)
        raise TimeoutError(f"Indexed Job {job_name} did not reach a terminal state")


def get_training_backend():
    if (settings.TRAINING_BACKEND or "local").lower() == "k8s":
        return KubernetesTrainingBackend()
    return LocalTrainingBackend()
