"""Versioned artifact storage: local filesystem or MinIO."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import joblib

from app.config import settings


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name, dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as tmp:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.remove(tmp_name)
        raise


def atomic_joblib_dump(obj: Any, path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name, dir=str(path.parent))
    os.close(fd)
    try:
        joblib.dump(obj, tmp_name)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.remove(tmp_name)
        raise
    return sha256_file(path)


class ArtifactStore(ABC):
    @abstractmethod
    def put_task_artifact(self, run_id: int, city_id: int, target: str, model: Any) -> str:
        raise NotImplementedError

    @abstractmethod
    def get_task_artifact(self, uri: str) -> Any:
        raise NotImplementedError

    @abstractmethod
    def put_ensemble(self, version_id: str, ensemble: Any, meta: dict) -> tuple[str, str]:
        raise NotImplementedError

    @abstractmethod
    def load_ensemble(self, version_id: str) -> tuple[Any, dict]:
        raise NotImplementedError

    @abstractmethod
    def ensemble_exists(self, version_id: str) -> bool:
        raise NotImplementedError

    @abstractmethod
    def validate_ensemble(self, version_id: str) -> dict:
        raise NotImplementedError


class LocalArtifactStore(ArtifactStore):
    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root or settings.MODEL_PATH)
        self.root.mkdir(parents=True, exist_ok=True)

    def _task_path(self, run_id: int, city_id: int, target: str) -> Path:
        return self.root / "tasks" / str(run_id) / str(city_id) / f"{target}.pkl"

    def _version_dir(self, version_id: str) -> Path:
        return self.root / "versions" / version_id

    def put_task_artifact(self, run_id: int, city_id: int, target: str, model: Any) -> str:
        path = self._task_path(run_id, city_id, target)
        atomic_joblib_dump(model, path)
        return str(path)

    def get_task_artifact(self, uri: str) -> Any:
        return joblib.load(uri)

    def put_ensemble(self, version_id: str, ensemble: Any, meta: dict) -> tuple[str, str]:
        version_dir = self._version_dir(version_id)
        version_dir.mkdir(parents=True, exist_ok=True)
        pkl_path = version_dir / "ensemble.pkl"
        checksum = atomic_joblib_dump(ensemble, pkl_path)
        meta = {**meta, "checksum": checksum, "version": version_id}
        atomic_write_bytes(
            version_dir / "meta.json",
            json.dumps(meta, indent=2, sort_keys=True).encode("utf-8"),
        )
        # Compatibility copies for legacy loaders.
        atomic_joblib_dump(ensemble, self.root / "ensemble.pkl")
        atomic_write_bytes(
            self.root / "meta.json",
            json.dumps({"version": version_id, "checksum": checksum}).encode("utf-8"),
        )
        pointer = {"version_id": version_id, "checksum": checksum}
        atomic_write_bytes(
            self.root / "active.json",
            json.dumps(pointer).encode("utf-8"),
        )
        return str(pkl_path), checksum

    def load_ensemble(self, version_id: str) -> tuple[Any, dict]:
        version_dir = self._version_dir(version_id)
        ensemble = joblib.load(version_dir / "ensemble.pkl")
        meta_path = version_dir / "meta.json"
        meta = json.loads(meta_path.read_text()) if meta_path.exists() else {"version": version_id}
        return ensemble, meta

    def ensemble_exists(self, version_id: str) -> bool:
        return (self._version_dir(version_id) / "ensemble.pkl").exists()

    def validate_ensemble(self, version_id: str) -> dict:
        version_dir = self._version_dir(version_id)
        pkl_path = version_dir / "ensemble.pkl"
        meta_path = version_dir / "meta.json"
        if not pkl_path.exists() or not meta_path.exists():
            raise FileNotFoundError(f"Incomplete artifacts for version {version_id}")
        meta = json.loads(meta_path.read_text())
        checksum = sha256_file(pkl_path)
        if meta.get("checksum") and meta["checksum"] != checksum:
            raise ValueError(f"Checksum mismatch for version {version_id}")
        ensemble = joblib.load(pkl_path)
        if not getattr(ensemble, "models", None):
            raise ValueError(f"Empty ensemble for version {version_id}")
        return meta

    def import_legacy_if_needed(self) -> str | None:
        legacy = self.root / "ensemble.pkl"
        versions_dir = self.root / "versions"
        if versions_dir.exists() and any(versions_dir.iterdir()):
            return None
        if not legacy.exists():
            return None
        version_id = "legacy"
        version_dir = self._version_dir(version_id)
        version_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(legacy, version_dir / "ensemble.pkl")
        checksum = sha256_file(version_dir / "ensemble.pkl")
        meta = {"version": version_id, "checksum": checksum, "source": "legacy"}
        atomic_write_bytes(
            version_dir / "meta.json",
            json.dumps(meta, indent=2).encode("utf-8"),
        )
        return version_id


class MinioArtifactStore(ArtifactStore):
    def __init__(self) -> None:
        from minio import Minio

        self.bucket = settings.MINIO_BUCKET
        self.client = Minio(
            settings.MINIO_ENDPOINT,
            access_key=settings.MINIO_ACCESS_KEY,
            secret_key=settings.MINIO_SECRET_KEY,
            secure=settings.MINIO_SECURE,
        )
        if not self.client.bucket_exists(self.bucket):
            self.client.make_bucket(self.bucket)
        self._local = LocalArtifactStore(Path(tempfile.gettempdir()) / "weather-minio-cache")

    def _put_file(self, object_name: str, path: Path) -> None:
        self.client.fput_object(self.bucket, object_name, str(path))

    def _get_file(self, object_name: str, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.client.fget_object(self.bucket, object_name, str(path))

    def put_task_artifact(self, run_id: int, city_id: int, target: str, model: Any) -> str:
        local_uri = self._local.put_task_artifact(run_id, city_id, target, model)
        object_name = f"tasks/{run_id}/{city_id}/{target}.pkl"
        self._put_file(object_name, Path(local_uri))
        return f"s3://{self.bucket}/{object_name}"

    def get_task_artifact(self, uri: str) -> Any:
        object_name = uri.split(f"s3://{self.bucket}/", 1)[-1]
        local_path = self._local.root / object_name
        self._get_file(object_name, local_path)
        return joblib.load(local_path)

    def put_ensemble(self, version_id: str, ensemble: Any, meta: dict) -> tuple[str, str]:
        local_uri, checksum = self._local.put_ensemble(version_id, ensemble, meta)
        version_dir = self._local._version_dir(version_id)
        self._put_file(f"versions/{version_id}/ensemble.pkl", version_dir / "ensemble.pkl")
        self._put_file(f"versions/{version_id}/meta.json", version_dir / "meta.json")
        self._put_file("ensemble.pkl", self._local.root / "ensemble.pkl")
        self._put_file("meta.json", self._local.root / "meta.json")
        self._put_file("active.json", self._local.root / "active.json")
        return f"s3://{self.bucket}/versions/{version_id}/ensemble.pkl", checksum

    def load_ensemble(self, version_id: str) -> tuple[Any, dict]:
        version_dir = self._local._version_dir(version_id)
        self._get_file(f"versions/{version_id}/ensemble.pkl", version_dir / "ensemble.pkl")
        self._get_file(f"versions/{version_id}/meta.json", version_dir / "meta.json")
        return self._local.load_ensemble(version_id)

    def ensemble_exists(self, version_id: str) -> bool:
        try:
            self.client.stat_object(self.bucket, f"versions/{version_id}/ensemble.pkl")
            return True
        except Exception:
            return False

    def validate_ensemble(self, version_id: str) -> dict:
        self.load_ensemble(version_id)
        return self._local.validate_ensemble(version_id)


def get_artifact_store() -> ArtifactStore:
    backend = (settings.ARTIFACT_BACKEND or "local").lower()
    if backend == "minio":
        return MinioArtifactStore()
    return LocalArtifactStore()
