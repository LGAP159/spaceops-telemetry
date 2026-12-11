"""Explainable detection rules and per-component operational envelopes."""

from dataclasses import dataclass
from datetime import timezone
from functools import lru_cache
from pathlib import Path
from statistics import mean, median, pstdev
import tomllib
from uuid import uuid4

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from spaceops.models import Alert, TelemetryReading


@dataclass(frozen=True)
class Finding:
    alert_type: str
    severity: str
    message: str


LIMITS_FILE = Path(__file__).with_name("operational_limits.toml")
NOISE_FLOORS = {
    "temperature_c": 0.22,
    "voltage_v": 0.025,
    "battery_soc_pct": 0.08,
    "angular_rate_deg_s": 0.045,
    "comm_signal_dbm": 1.2,
}


@lru_cache(maxsize=1)
def _limits_config() -> dict:
    with LIMITS_FILE.open("rb") as handle:
        return tomllib.load(handle)


def get_operational_limits(
    subsystem: str,
    component: str,
    operating_mode: str,
    metric: str,
) -> tuple[float | None, float | None]:
    """Return component/mode limits, falling back to the illustrative defaults."""
    defaults = _limits_config().get("defaults", {}).get(metric, {})
    override = (
        _limits_config()
        .get("overrides", {})
        .get(subsystem, {})
        .get(component, {})
        .get(operating_mode, {})
        .get(metric, {})
    )
    return override.get("lower", defaults.get("lower")), override.get("upper", defaults.get("upper"))


def get_operational_limits_document() -> dict:
    """Return the active limits document for the API and operator tooling."""
    return _limits_config()


# Compatibility alias for the benchmark's default-mode reference detector.
LIMITS = {
    metric: (limits.get("lower"), limits.get("upper"))
    for metric, limits in _limits_config().get("defaults", {}).items()
}


def statistical_findings(history: list[float], current: float, metric: str) -> list[Finding]:
    """Evaluate EWMA and two-sided CUSUM against an initial nominal baseline.

    The first ten observations establish the baseline; later values are treated
    as a sequential stream. Noise floors prevent zero-variance baselines from
    producing infinite standardized residuals.
    """
    if len(history) < 10:
        return []
    baseline = history[:10]
    center = mean(baseline)
    sigma = max(pstdev(baseline), NOISE_FLOORS.get(metric, 1e-6))
    stream = history[10:] + [current]
    if not stream:
        return []

    findings: list[Finding] = []
    smoothing = 0.2
    ewma = center
    for value in stream:
        ewma = smoothing * value + (1.0 - smoothing) * ewma
    ewma_limit = 3.0 * sigma * ((smoothing / (2.0 - smoothing)) * (1.0 - (1.0 - smoothing) ** (2 * len(stream)))) ** 0.5
    if abs(ewma - center) > ewma_limit:
        findings.append(Finding("ewma_shift", "warning", f"{metric} EWMA saiu da faixa de controle ({ewma:g}; centro {center:g} {metric})."))

    positive = 0.0
    negative = 0.0
    allowance = 0.5
    for value in stream:
        standardized = (value - center) / sigma
        positive = max(0.0, positive + standardized - allowance)
        negative = min(0.0, negative + standardized + allowance)
    if positive > 5.0 or negative < -5.0:
        direction = "subida" if positive > 5.0 else "queda"
        findings.append(Finding("cusum_shift", "warning", f"CUSUM detectou uma {direction} persistente em {metric} (centro {center:g} {metric})."))
    return findings


def detect(session: Session, reading: TelemetryReading) -> Finding | None:
    # Preserve missing measurements as null in storage, but never invent a value
    # or use one as evidence for an alert.
    if reading.value is None:
        return None

    mode = reading.operating_mode or "nominal"
    origin = reading.data_origin or "unknown"
    lower, upper = get_operational_limits(
        reading.subsystem, reading.component, mode, reading.metric
    )
    if lower is not None and reading.value < lower:
        return Finding("operational_limit", "critical", f"{reading.metric} abaixo do limite ({reading.value:g} {reading.unit} < {lower:g}) no modo {mode}.")
    if upper is not None and reading.value > upper:
        return Finding("operational_limit", "critical", f"{reading.metric} acima do limite ({reading.value:g} {reading.unit} > {upper:g}) no modo {mode}.")

    history_desc = session.scalars(
        select(TelemetryReading.value)
        .where(
            TelemetryReading.spacecraft_id == reading.spacecraft_id,
            TelemetryReading.component == reading.component,
            TelemetryReading.metric == reading.metric,
            TelemetryReading.operating_mode == mode,
            TelemetryReading.data_origin == origin,
            TelemetryReading.source_dataset == reading.source_dataset,
            TelemetryReading.source_channel == reading.source_channel,
            # A replay uses only its own past, avoiding contamination by old runs.
            TelemetryReading.simulation_run_id == reading.simulation_run_id,
            TelemetryReading.timestamp < reading.timestamp,
            TelemetryReading.value.is_not(None),
        )
        .order_by(desc(TelemetryReading.timestamp), desc(TelemetryReading.id))
        .limit(60)
    ).all()
    history = list(reversed(history_desc))

    if len(history) >= 4 and all(value == reading.value for value in history[-4:]):
        return Finding("sensor_stuck", "warning", f"{reading.metric} repetiu o mesmo valor em cinco leituras consecutivas.")

    sequential = statistical_findings(history, reading.value, reading.metric)
    # CUSUM is a stronger signal for a persistent shift; EWMA catches a smoothed
    # displacement sooner. Keep MAD as the robust single-point reference.
    for alert_type in ("cusum_shift", "ewma_shift"):
        finding = next((item for item in sequential if item.alert_type == alert_type), None)
        if finding:
            return finding
    if len(history) >= 10:
        window = history[-30:]
        center = median(window)
        mad = median([abs(value - center) for value in window])
        if mad > 0 and abs(reading.value - center) > 6.0 * 1.4826 * mad:
            return Finding("statistical_outlier", "warning", f"{reading.metric} desviou mais de seis MADs da mediana recente ({center:g} {reading.unit}).")
    return None


def record_finding(session: Session, reading: TelemetryReading, finding: Finding) -> Alert:
    mode = reading.operating_mode or "nominal"
    origin = reading.data_origin or "unknown"
    fingerprint = f"{reading.spacecraft_id}:{reading.component}:{reading.metric}:{finding.alert_type}"
    if reading.simulation_run_id:
        fingerprint = f"{reading.simulation_run_id}:{fingerprint}"
    elif mode != "nominal" or origin != "unknown" or reading.source_dataset or reading.source_channel:
        fingerprint = f"{mode}:{origin}:{reading.source_dataset or '-'}:{reading.source_channel or '-'}:{fingerprint}"
    alert = session.scalar(
        select(Alert).where(Alert.fingerprint == fingerprint, Alert.status == "active").limit(1)
    )
    if alert is None:
        alert = Alert(
            fingerprint=fingerprint,
            correlation_id=str(uuid4()),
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
            simulation_run_id=reading.simulation_run_id,
            operating_mode=mode,
            data_origin=origin,
            source_dataset=reading.source_dataset,
            source_channel=reading.source_channel,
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
            Alert.simulation_run_id == reading.simulation_run_id,
            Alert.operating_mode == (reading.operating_mode or "nominal"),
            Alert.data_origin == (reading.data_origin or "unknown"),
            Alert.source_dataset == reading.source_dataset,
            Alert.source_channel == reading.source_channel,
        )
    ).all()
    for alert in active:
        alert.status = "resolved"
        alert.resolved_at = reading.timestamp
        alert.resolution_reason = "Leitura válida retornou à faixa operacional."
