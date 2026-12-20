from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    text,
    UniqueConstraint,
    Index,
)
from sqlalchemy.orm import relationship

from app.db.base import Base

ACTIVE_RUN_STATUSES = ("pending", "running", "aggregating")


class TrainingRun(Base):
    __tablename__ = "training_runs"

    id = Column(Integer, primary_key=True)
    scope = Column(String(16), nullable=False)  # full | city
    city_id = Column(Integer, ForeignKey("city.id"), nullable=True)
    status = Column(String(32), nullable=False, default="pending")
    parallelism = Column(Integer, nullable=False, default=1)
    model_type = Column(
        String(16), nullable=False, default="sarimax", server_default="sarimax"
    )
    tuning_trials = Column(Integer, nullable=False, default=0, server_default=text("0"))
    trigger = Column(String(32), nullable=False, default="manual")
    error = Column(Text, nullable=True)
    version_id = Column(String(64), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)

    city = relationship("City")
    tasks = relationship("TrainingTask", back_populates="run")

    __table_args__ = (
        Index("ix_training_runs_status", "status"),
        Index("ix_training_runs_scope_city", "scope", "city_id"),
        Index(
            "uq_training_runs_single_active",
            text("(1)"),
            unique=True,
            postgresql_where=text("status IN ('pending','running','aggregating')"),
            sqlite_where=text("status IN ('pending','running','aggregating')"),
        ),
    )


class TrainingTask(Base):
    __tablename__ = "training_tasks"

    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("training_runs.id"), nullable=False)
    city_id = Column(Integer, ForeignKey("city.id"), nullable=False)
    target = Column(String(64), nullable=False)
    granularity = Column(String(16), nullable=False, default="daily")
    status = Column(String(32), nullable=False, default="pending")
    attempt = Column(Integer, nullable=False, default=0)
    metrics_json = Column(Text, nullable=True)
    artifact_uri = Column(String(512), nullable=True)
    worker = Column(String(128), nullable=True)
    error = Column(Text, nullable=True)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)

    run = relationship("TrainingRun", back_populates="tasks")
    city = relationship("City")

    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "city_id",
            "target",
            "granularity",
            name="uq_training_task_identity",
        ),
        Index("ix_training_tasks_run_status", "run_id", "status"),
    )


class ModelVersion(Base):
    __tablename__ = "model_versions"

    id = Column(Integer, primary_key=True)
    version_id = Column(String(64), nullable=False, unique=True)
    status = Column(String(32), nullable=False, default="staging")
    artifact_uri = Column(String(512), nullable=False)
    checksum = Column(String(128), nullable=True)
    metrics_json = Column(Text, nullable=True)
    parent_version = Column(String(64), nullable=True)
    is_active = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    published_at = Column(DateTime, nullable=True)
    mae = Column(Float, nullable=True)

    __table_args__ = (
        Index(
            "uq_model_versions_active",
            "is_active",
            unique=True,
            postgresql_where=text("is_active = true"),
            sqlite_where=text("is_active = 1"),
        ),
    )
