from dataclasses import dataclass
from datetime import timezone
from statistics import median

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from spaceops.models import Alert, TelemetryReading


@dataclass(frozen=True)
class Finding:
    alert_type: str
    severity: str
    message: str


# Limits are intentionally illustrative. Mission teams must replace them with
# approved operating envelopes for the actual spacecraft and sensor calibration.
LIMITS: dict[str, tuple[float | None, float | None]] = {
    "temperature_c": (-20.0, 75.0),
    "voltage_v": (6.0, 8.5),
    "battery_soc_pct": (20.0, 100.0),
    "angular_rate_deg_s": (-10.0, 10.0),
    "comm_signal_dbm": (-120.0, -35.0),
}


def detect(session: Session, reading: TelemetryReading) -> Finding | None:
    # Preserve missing measurements as null in storage, but never invent a value
    # or use one as evidence for an alert.
    if reading.value is None:
        return None
    lower, upper = LIMITS.get(reading.metric, (None, None))
    if lower is not None and reading.value < lower:
        return Finding("operational_limit", "critical", f"{reading.metric} abaixo do limite ({reading.value:g} {reading.unit} < {lower:g}).")
    if upper is not None and reading.value > upper:
        return Finding("operational_limit", "critical", f"{reading.metric} acima do limite ({reading.value:g} {reading.unit} > {upper:g}).")

    history = session.scalars(
        select(TelemetryReading.value)
        .where(
            TelemetryReading.spacecraft_id == reading.spacecraft_id,
            TelemetryReading.component == reading.component,
            TelemetryReading.metric == reading.metric,
            TelemetryReading.timestamp < reading.timestamp,
            TelemetryReading.value.is_not(None),
        )
        .order_by(desc(TelemetryReading.timestamp), desc(TelemetryReading.id))
        .limit(30)
    ).all()

    # A sensor that repeats the same value five times is treated as stuck.
    if len(history) >= 4 and all(value == reading.value for value in history[:4]):
        return Finding("sensor_stuck", "warning", f"{reading.metric} repetiu o mesmo valor em cinco leituras consecutivas.")

    # Robust outlier check using the historical median and MAD. It is deliberately
    # disabled for short/flat baselines to avoid inventing a scale from noise-free data.
    if len(history) >= 10:
        center = median(history)
        mad = median([abs(value - center) for value in history])
        if mad > 0 and abs(reading.value - center) > 6.0 * 1.4826 * mad:
            return Finding("statistical_outlier", "warning", f"{reading.metric} desviou mais de seis MADs da mediana recente ({center:g} {reading.unit}).")
    return None


def record_finding(session: Session, reading: TelemetryReading, finding: Finding) -> Alert:
    fingerprint = f"{reading.spacecraft_id}:{reading.component}:{reading.metric}:{finding.alert_type}"
    alert = session.scalar(
        select(Alert).where(Alert.fingerprint == fingerprint, Alert.status == "active").limit(1)
    )
    if alert is None:
        alert = Alert(
            fingerprint=fingerprint,
            first_seen=reading.timestamp,
            last_seen=reading.timestamp,
            spacecraft_id=reading.spacecraft_id,
            subsystem=reading.subsystem,
            component=reading.component,
            metric=reading.metric,
            value=reading.value,
            unit=reading.unit,
            severity=finding.severity,
            alert_type=finding.alert_type,
            message=finding.message,
            status="active",
            occurrences=1,
        )
        session.add(alert)
    else:
        current_time = alert.last_seen
        incoming_time = reading.timestamp
        if current_time.tzinfo is None:
            current_time = current_time.replace(tzinfo=timezone.utc)
        if incoming_time.tzinfo is None:
            incoming_time = incoming_time.replace(tzinfo=timezone.utc)
        if incoming_time >= current_time:
            alert.last_seen = reading.timestamp
            alert.value = reading.value
            alert.message = finding.message
        alert.occurrences += 1
    return alert


def resolve_component_alerts(session: Session, reading: TelemetryReading) -> None:
    active = session.scalars(
        select(Alert).where(
            Alert.spacecraft_id == reading.spacecraft_id,
            Alert.component == reading.component,
            Alert.metric == reading.metric,
            Alert.status == "active",
            Alert.last_seen <= reading.timestamp,
        )
    ).all()
    for alert in active:
        alert.status = "resolved"
