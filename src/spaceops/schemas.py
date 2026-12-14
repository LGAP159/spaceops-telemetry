from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ReadingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timestamp: datetime
    spacecraft_id: str = Field(min_length=1, max_length=80)
    subsystem: str = Field(min_length=1, max_length=80)
    component: str = Field(min_length=1, max_length=100)
    metric: str = Field(min_length=1, max_length=100)
    value: float | None = Field(default=None, allow_inf_nan=False)
    unit: str = Field(min_length=1, max_length=32)
    is_injected_fault: bool = False
    is_anomaly: bool | None = None
    scenario: str | None = Field(default=None, max_length=80)
    simulation_run_id: str | None = Field(default=None, max_length=36)
    operating_mode: str = Field(default="nominal", min_length=1, max_length=80)
    data_origin: Literal["synthetic", "public_dataset", "operational", "unknown"] = "unknown"
    source_dataset: str | None = Field(default=None, max_length=100)
    source_channel: str | None = Field(default=None, max_length=80)

    @field_validator("timestamp")
    @classmethod
    def timestamp_must_have_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamp deve incluir fuso horário")
        return value


class TelemetryBatch(BaseModel):
    # A 500-step simulation emits seven subsystem measurements per step.
    readings: list[ReadingInput] = Field(min_length=1, max_length=3500)


class DetectorCalibrationRequest(BaseModel):
    """Operator-selected nominal time window used to freeze detector limits."""

    spacecraft_id: str = Field(min_length=1, max_length=80)
    subsystem: str = Field(min_length=1, max_length=80)
    component: str = Field(min_length=1, max_length=100)
    metric: str = Field(min_length=1, max_length=100)
    operating_mode: str = Field(default="nominal", min_length=1, max_length=80)
    data_origin: Literal["synthetic", "public_dataset", "operational", "unknown"] = "unknown"
    source_dataset: str | None = Field(default=None, max_length=100)
    source_channel: str | None = Field(default=None, max_length=80)
    simulation_run_id: str | None = Field(default=None, max_length=36)
    start: datetime
    end: datetime
    min_samples: int = Field(default=10, ge=10, le=10000)
    replace: bool = False

    @field_validator("start", "end")
    @classmethod
    def calibration_times_must_have_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("start e end precisam incluir fuso horário")
        return value


class ReadingOutput(ReadingInput):
    model_config = ConfigDict(from_attributes=True)

    id: int
    received_at: datetime


class AlertOutput(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    first_seen: datetime
    last_seen: datetime
    spacecraft_id: str
    subsystem: str
    component: str
    metric: str
    value: float
    unit: str
    severity: str
    alert_type: str
    message: str
    status: str
    occurrences: int
    simulation_run_id: str | None
    operating_mode: str
    data_origin: str
    source_dataset: str | None
    source_channel: str | None
    correlation_id: str | None
    resolved_at: datetime | None
    resolution_reason: str | None


class SimulationRequest(BaseModel):
    scenario: Literal[
        "normal",
        "overheating",
        "voltage_drop",
        "sensor_stuck",
        "comm_loss",
        "gradual_degradation",
    ] = "overheating"
    count: int = Field(default=60, ge=10, le=500)
    seed: int = 7
    operating_mode: Literal["nominal", "safe_mode", "high_power"] = "nominal"


class SimulationResponse(BaseModel):
    run_id: str
    scenario: str
    operating_mode: str
    readings_generated: int
    alerts_opened_or_updated: int
    true_positives: int
    false_positives: int
    true_negatives: int
    false_negatives: int
    precision: float | None
    recall: float | None
    f1: float | None
    false_alarm_rate: float | None
    first_alert_at: datetime | None
    fault_started_at: datetime | None
    detection_latency_seconds: float | None


class SimulationRunOutput(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    run_id: str
    scenario: str
    operating_mode: str
    data_origin: str
    source_dataset: str | None
    seed: int
    sample_count: int
    readings_generated: int
    started_at: datetime
    fault_started_at: datetime | None
    finished_at: datetime
    true_positives: int
    false_positives: int
    true_negatives: int
    false_negatives: int
    precision: float | None
    recall: float | None
    f1: float | None
    false_alarm_rate: float | None
    detection_latency_seconds: float | None


class SimulationReplayOutput(BaseModel):
    run: SimulationRunOutput
    readings: list[ReadingOutput]
    alerts: list[AlertOutput]
