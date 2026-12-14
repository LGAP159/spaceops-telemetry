from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Boolean, DateTime, Float, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from spaceops.database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator[datetime]):
    """Keep datetimes timezone-aware when SQLite strips timezone metadata."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def process_result_value(self, value: datetime | None, dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class TelemetryReading(Base):
    __tablename__ = "telemetry_readings"
    __table_args__ = (
        Index("ix_reading_component_metric_time", "component", "metric", "timestamp"),
        Index("ix_reading_subsystem_time", "subsystem", "timestamp"),
        Index("ix_reading_run_time", "simulation_run_id", "timestamp"),
        Index("ix_reading_detector_context", "spacecraft_id", "component", "metric", "operating_mode", "data_origin", "timestamp"),
        UniqueConstraint("spacecraft_id", "subsystem", "component", "metric", "timestamp", name="uq_reading_identity"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, index=True)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)
    spacecraft_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    subsystem: Mapped[str] = mapped_column(String(80), nullable=False)
    component: Mapped[str] = mapped_column(String(100), nullable=False)
    metric: Mapped[str] = mapped_column(String(100), nullable=False)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit: Mapped[str] = mapped_column(String(32), nullable=False)
    is_injected_fault: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_anomaly: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    scenario: Mapped[str | None] = mapped_column(String(80), nullable=True)
    simulation_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    operating_mode: Mapped[str] = mapped_column(String(80), default="nominal", server_default="nominal", nullable=False)
    data_origin: Mapped[str] = mapped_column(String(30), default="unknown", server_default="unknown", nullable=False)
    source_dataset: Mapped[str | None] = mapped_column(String(100), nullable=True)
    source_channel: Mapped[str | None] = mapped_column(String(80), nullable=True)


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (
        Index("ix_alert_fingerprint_status", "fingerprint", "status"),
        Index("ix_alert_run_last_seen", "simulation_run_id", "last_seen"),
        Index("ix_alert_correlation_id", "correlation_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(300), nullable=False)
    first_seen: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    last_seen: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    spacecraft_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    subsystem: Mapped[str] = mapped_column(String(80), nullable=False)
    component: Mapped[str] = mapped_column(String(100), nullable=False)
    metric: Mapped[str] = mapped_column(String(100), nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False)
    alert_type: Mapped[str] = mapped_column(String(80), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    occurrences: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    simulation_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    operating_mode: Mapped[str] = mapped_column(String(80), default="nominal", server_default="nominal", nullable=False)
    data_origin: Mapped[str] = mapped_column(String(30), default="unknown", server_default="unknown", nullable=False)
    source_dataset: Mapped[str | None] = mapped_column(String(100), nullable=True)
    source_channel: Mapped[str | None] = mapped_column(String(80), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(36), nullable=True, default=lambda: str(uuid4()))
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    resolution_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)


class SimulationRun(Base):
    __tablename__ = "simulation_runs"

    run_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    scenario: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    operating_mode: Mapped[str] = mapped_column(String(80), default="nominal", server_default="nominal", nullable=False)
    data_origin: Mapped[str] = mapped_column(String(30), default="synthetic", server_default="synthetic", nullable=False)
    source_dataset: Mapped[str | None] = mapped_column(String(100), nullable=True)
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    sample_count: Mapped[int] = mapped_column(Integer, nullable=False)
    readings_generated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    fault_started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    finished_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    true_positives: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    false_positives: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    true_negatives: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    false_negatives: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    precision: Mapped[float | None] = mapped_column(Float, nullable=True)
    recall: Mapped[float | None] = mapped_column(Float, nullable=True)
    f1: Mapped[float | None] = mapped_column(Float, nullable=True)
    false_alarm_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    detection_latency_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)


class DetectorBaseline(Base):
    """Frozen nominal calibration for one detector stream/context."""

    __tablename__ = "detector_baselines"

    baseline_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    spacecraft_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    subsystem: Mapped[str] = mapped_column(String(80), nullable=False)
    component: Mapped[str] = mapped_column(String(100), nullable=False)
    metric: Mapped[str] = mapped_column(String(100), nullable=False)
    operating_mode: Mapped[str] = mapped_column(String(80), nullable=False)
    data_origin: Mapped[str] = mapped_column(String(30), nullable=False)
    source_dataset: Mapped[str | None] = mapped_column(String(100), nullable=True)
    source_channel: Mapped[str | None] = mapped_column(String(80), nullable=True)
    simulation_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    center: Mapped[float] = mapped_column(Float, nullable=False)
    sigma: Mapped[float] = mapped_column(Float, nullable=False)
    sample_count: Mapped[int] = mapped_column(Integer, nullable=False)
    training_start_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    training_end_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    calibrated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)


class DetectorMonitorState(Base):
    """Incremental EWMA/CUSUM state; separate from the immutable baseline."""

    __tablename__ = "detector_monitor_states"

    baseline_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    ewma: Mapped[float] = mapped_column(Float, nullable=False)
    cusum_positive: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    cusum_negative: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    observations: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_timestamp: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)
