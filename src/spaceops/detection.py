"""Explainable detection rules and per-component operational envelopes."""

from dataclasses import dataclass
from datetime import timezone
from functools import lru_cache
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import mean, median, pstdev
import tomllib
from typing import Iterable
from uuid import uuid4

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from spaceops.models import Alert, DetectorBaseline, DetectorMonitorState, TelemetryReading, utc_now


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
    "electrical_load_w": 0.12,
    "solar_generation_w": 0.1,
}
MIN_CALIBRATION_SAMPLES = 10
EWMA_LAMBDA = 0.2
CUSUM_ALLOWANCE = 0.5
CUSUM_THRESHOLD = 5.0
# Raw solar, battery, attitude and link signals have expected orbital profiles.
# The demo only auto-enables scalar charts on these two near-stationary signals;
# other streams can be calibrated explicitly after detrending/phase modelling.
CONTROL_CHART_STABLE_METRICS = frozenset({"temperature_c", "electrical_load_w"})


@dataclass(frozen=True)
class ControlChartState:
    ewma: float
    cusum_positive: float = 0.0
    cusum_negative: float = 0.0
    observations: int = 0


DETECTOR_CONTEXT_FIELDS = (
    "spacecraft_id",
    "subsystem",
    "component",
    "metric",
    "operating_mode",
    "data_origin",
    "source_dataset",
    "source_channel",
    "simulation_run_id",
)


def detector_context(source) -> dict:
    """Return the identity that keeps calibrations isolated by data stream."""
    return {
        "spacecraft_id": source.spacecraft_id,
        "subsystem": source.subsystem,
        "component": source.component,
        "metric": source.metric,
        "operating_mode": getattr(source, "operating_mode", None) or "nominal",
        "data_origin": getattr(source, "data_origin", None) or "unknown",
        "source_dataset": getattr(source, "source_dataset", None),
        "source_channel": getattr(source, "source_channel", None),
        "simulation_run_id": getattr(source, "simulation_run_id", None),
    }


def baseline_key_for(source) -> str:
    context = detector_context(source)
    encoded = json.dumps(context, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return sha256(encoded.encode("utf-8")).hexdigest()


def estimate_baseline(values: Iterable[float], metric: str) -> tuple[float, float, int]:
    """Estimate a nominal mean/scale once; callers own the calibration split."""
    clean_values = [float(value) for value in values if math.isfinite(float(value))]
    if len(clean_values) < MIN_CALIBRATION_SAMPLES:
        raise ValueError(f"Calibração requer pelo menos {MIN_CALIBRATION_SAMPLES} amostras nominais válidas.")
    center = mean(clean_values)
    sigma = max(pstdev(clean_values), NOISE_FLOORS.get(metric, 1e-6))
    return center, sigma, len(clean_values)


def calibrate_baseline(
    session: Session,
    context_source,
    samples: Iterable,
    *,
    replace: bool = False,
) -> tuple[DetectorBaseline, bool]:
    """Persist a fixed baseline from an explicitly selected nominal segment."""
    expected_key = baseline_key_for(context_source)
    usable = [
        sample for sample in samples
        if baseline_key_for(sample) == expected_key
        if sample.value is not None
        and not getattr(sample, "is_injected_fault", False)
        and getattr(sample, "is_anomaly", None) is not True
        and math.isfinite(float(sample.value))
    ]
    usable.sort(key=lambda sample: sample.timestamp)
    center, sigma, sample_count = estimate_baseline(
        (sample.value for sample in usable), context_source.metric
    )
    key = baseline_key_for(context_source)
    existing = session.get(DetectorBaseline, key)
    if existing is not None and not replace:
        return existing, False

    if existing is not None:
        state = session.get(DetectorMonitorState, key)
        if state is not None:
            session.delete(state)
        baseline = existing
    else:
        baseline = DetectorBaseline(baseline_key=key, **detector_context(context_source))
        session.add(baseline)

    baseline.center = center
    baseline.sigma = sigma
    baseline.sample_count = sample_count
    baseline.training_start_at = usable[0].timestamp
    baseline.training_end_at = usable[-1].timestamp
    session.flush()
    return baseline, True


def control_chart_step(
    center: float,
    sigma: float,
    current: float,
    metric: str,
    state: ControlChartState | None = None,
) -> tuple[ControlChartState, list[Finding]]:
    """Advance EWMA and two-sided CUSUM by one sample using a frozen baseline."""
    sigma = max(float(sigma), NOISE_FLOORS.get(metric, 1e-6))
    previous = state or ControlChartState(ewma=center)
    ewma = EWMA_LAMBDA * current + (1.0 - EWMA_LAMBDA) * previous.ewma
    standardized = (current - center) / sigma
    cusum_positive = max(0.0, previous.cusum_positive + standardized - CUSUM_ALLOWANCE)
    cusum_negative = min(0.0, previous.cusum_negative + standardized + CUSUM_ALLOWANCE)
    observations = previous.observations + 1
    findings: list[Finding] = []

    control_width = 3.0 * sigma * math.sqrt(
        (EWMA_LAMBDA / (2.0 - EWMA_LAMBDA))
        * (1.0 - (1.0 - EWMA_LAMBDA) ** (2 * observations))
    )
    if abs(ewma - center) > control_width:
        findings.append(Finding(
            "ewma_shift", "warning",
            f"{metric} EWMA saiu da faixa de controle ({ewma:g}; centro {center:g} {metric}).",
        ))
    if cusum_positive > CUSUM_THRESHOLD or cusum_negative < -CUSUM_THRESHOLD:
        direction = "subida" if cusum_positive > CUSUM_THRESHOLD else "queda"
        findings.append(Finding(
            "cusum_shift", "warning",
            f"CUSUM detectou uma {direction} persistente em {metric} (centro {center:g} {metric}).",
        ))
    return ControlChartState(ewma, cusum_positive, cusum_negative, observations), findings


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


def _advance_monitor(session: Session, reading: TelemetryReading) -> list[Finding]:
    key = baseline_key_for(reading)
    baseline = session.get(DetectorBaseline, key)
    if baseline is None or reading.timestamp <= baseline.training_end_at:
        return []

    monitor = session.get(DetectorMonitorState, key)
    if monitor is not None and reading.timestamp <= monitor.last_timestamp:
        # A late event is stored and evaluated by hard rules, but cannot move a
        # sequential chart backwards in event time.
        return []
    previous = None if monitor is None else ControlChartState(
        ewma=monitor.ewma,
        cusum_positive=monitor.cusum_positive,
        cusum_negative=monitor.cusum_negative,
        observations=monitor.observations,
    )
    next_state, findings = control_chart_step(
        baseline.center, baseline.sigma, float(reading.value), reading.metric, previous
    )
    if monitor is None:
        session.add(DetectorMonitorState(
            baseline_key=key,
            ewma=next_state.ewma,
            cusum_positive=next_state.cusum_positive,
            cusum_negative=next_state.cusum_negative,
            observations=next_state.observations,
            last_timestamp=reading.timestamp,
        ))
    else:
        monitor.ewma = next_state.ewma
        monitor.cusum_positive = next_state.cusum_positive
        monitor.cusum_negative = next_state.cusum_negative
        monitor.observations = next_state.observations
        monitor.last_timestamp = reading.timestamp
        monitor.updated_at = utc_now()
    return findings


def detect(session: Session, reading: TelemetryReading) -> Finding | None:
    # Preserve missing measurements as null in storage, but never invent a value
    # or use one as evidence for an alert.
    if reading.value is None:
        return None

    sequential = _advance_monitor(session, reading)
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

    expected_solar_eclipse = reading.metric == "solar_generation_w" and reading.value == 0.0
    if (
        len(history) >= 4
        and all(value == reading.value for value in history[-4:])
        and not expected_solar_eclipse
    ):
        return Finding("sensor_stuck", "warning", f"{reading.metric} repetiu o mesmo valor em cinco leituras consecutivas.")

    # CUSUM is a stronger signal for a persistent shift; EWMA catches a smoothed
    # displacement sooner. The baseline and accumulators are persisted separately
    # from the recent history used by sensor-stuck and robust-MAD rules.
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
