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
    value: float | None = None
    unit: str = Field(min_length=1, max_length=32)
    is_injected_fault: bool = False
    scenario: str | None = Field(default=None, max_length=80)

    @field_validator("timestamp")
    @classmethod
    def timestamp_must_have_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamp deve incluir fuso horário")
        return value


class TelemetryBatch(BaseModel):
    readings: list[ReadingInput] = Field(min_length=1, max_length=2000)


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


class SimulationResponse(BaseModel):
    scenario: str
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
