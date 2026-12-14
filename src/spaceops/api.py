import logging
import os
import hmac
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import desc, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from spaceops.database import get_session, initialize_database
from spaceops.detection import CONTROL_CHART_STABLE_METRICS, baseline_key_for, calibrate_baseline, detect, get_operational_limits, get_operational_limits_document, record_finding, resolve_component_alerts
from spaceops.models import Alert, DetectorBaseline, DetectorMonitorState, SimulationRun, TelemetryReading
from spaceops.schemas import (
    AlertOutput,
    DetectorCalibrationRequest,
    ReadingOutput,
    SimulationRequest,
    SimulationResponse,
    SimulationReplayOutput,
    SimulationRunOutput,
    TelemetryBatch,
)
from spaceops.simulator import generate_readings


logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("spaceops")
app = FastAPI(title="SpaceOps Telemetry", version="0.1.0", description="Ingestão e detecção de anomalias em telemetria simulada.")
STATIC_DIR = Path(__file__).resolve().parent / "static"
API_KEY = os.getenv("SPACEOPS_API_KEY", "").strip()
request_count = 0
request_seconds = 0.0
request_latency_max = 0.0
request_server_errors = 0
request_status_codes: dict[int, int] = {}
telemetry_received_total = 0
telemetry_ingested_total = 0
telemetry_duplicates_total = 0
telemetry_missing_values_total = 0
detector_findings_total = 0


@app.get("/", include_in_schema=False)
def mission_control():
    return FileResponse(STATIC_DIR / "index.html")


@app.on_event("startup")
def on_startup() -> None:
    initialize_database()


@app.middleware("http")
async def observe_requests(request: Request, call_next):
    global request_count, request_seconds, request_latency_max, request_server_errors
    started = perf_counter()
    status_code = 500
    try:
        public_paths = {"/", "/docs", "/docs/oauth2-redirect", "/openapi.json", "/redoc"}
        is_static_asset = request.url.path.startswith("/assets/")
        if API_KEY and request.url.path not in public_paths and not is_static_asset:
            provided_key = request.headers.get("X-API-Key", "")
            if not hmac.compare_digest(provided_key, API_KEY):
                status_code = 401
                return JSONResponse(status_code=401, content={"detail": "Chave de API ausente ou inválida."})
        response = await call_next(request)
        status_code = response.status_code
        return response
    except Exception:
        logger.exception("unhandled_request_error", extra={"path": request.url.path, "method": request.method})
        raise
    finally:
        elapsed = perf_counter() - started
        request_count += 1
        request_seconds += elapsed
        request_latency_max = max(request_latency_max, elapsed)
        request_status_codes[status_code] = request_status_codes.get(status_code, 0) + 1
        if status_code >= 500:
            request_server_errors += 1


def ingest_batch(session: Session, batch: TelemetryBatch) -> tuple[list[TelemetryReading], int, datetime | None, dict[str, int], datetime | None]:
    global telemetry_received_total, telemetry_ingested_total, telemetry_duplicates_total
    global telemetry_missing_values_total, detector_findings_total
    stored: list[TelemetryReading] = []
    alert_count = 0
    duplicate_count = 0
    missing_count = 0
    first_alert_at = None
    first_fault_alert_at = None
    confusion = {"true_positives": 0, "false_positives": 0, "true_negatives": 0, "false_negatives": 0}
    for item in batch.readings:
        duplicate = session.scalar(
            select(TelemetryReading.id).where(
                TelemetryReading.spacecraft_id == item.spacecraft_id,
                TelemetryReading.subsystem == item.subsystem,
                TelemetryReading.component == item.component,
                TelemetryReading.metric == item.metric,
                TelemetryReading.timestamp == item.timestamp,
            ).limit(1)
        )
        if duplicate is not None:
            duplicate_count += 1
            continue
        reading = TelemetryReading(**item.model_dump())
        missing_count += int(item.value is None)
        finding = detect(session, reading)
        session.add(reading)
        if finding:
            record_finding(session, reading, finding)
            alert_count += 1
            first_alert_at = first_alert_at or reading.timestamp
            first_fault_alert_at = first_fault_alert_at or (reading.timestamp if item.is_injected_fault else None)
        elif item.value is not None:
            resolve_component_alerts(session, reading)
        predicted = finding is not None
        truth = item.is_anomaly if item.is_anomaly is not None else item.is_injected_fault
        if truth and predicted:
            confusion["true_positives"] += 1
        elif truth:
            confusion["false_negatives"] += 1
        elif predicted:
            confusion["false_positives"] += 1
        else:
            confusion["true_negatives"] += 1
        # Make this reading and its alert visible to queries for the next sample
        # in the same batch (stuck-sensor history and alert deduplication).
        session.flush()
        stored.append(reading)
    session.commit()
    for reading in stored:
        session.refresh(reading)
    telemetry_received_total += len(batch.readings)
    telemetry_ingested_total += len(stored)
    telemetry_duplicates_total += duplicate_count
    telemetry_missing_values_total += missing_count
    detector_findings_total += alert_count
    return stored, alert_count, first_alert_at, confusion, first_fault_alert_at


@app.get("/health")
def health(session: Session = Depends(get_session)):
    try:
        session.execute(text("SELECT 1"))
        return {"status": "ok", "database": "ok", "time": datetime.now(timezone.utc)}
    except SQLAlchemyError as exc:
        logger.exception("database_health_check_failed")
        raise HTTPException(status_code=503, detail="Banco de dados indisponível.") from exc


@app.get("/metrics")
def metrics(session: Session = Depends(get_session)):
    return {
        "requests_total": request_count,
        "requests_server_errors_total": request_server_errors,
        "http_responses_by_status": request_status_codes,
        "request_latency_seconds_total": round(request_seconds, 6),
        "request_latency_seconds_avg": round(request_seconds / request_count, 6) if request_count else 0.0,
        "request_latency_seconds_max": round(request_latency_max, 6),
        "telemetry_received_total": telemetry_received_total,
        "telemetry_ingested_total": telemetry_ingested_total,
        "telemetry_duplicates_total": telemetry_duplicates_total,
        "telemetry_missing_values_total": telemetry_missing_values_total,
        "detector_findings_total": detector_findings_total,
        "telemetry_readings_total": session.scalar(select(func.count()).select_from(TelemetryReading)) or 0,
        "active_alerts": session.scalar(select(func.count()).select_from(Alert).where(Alert.status == "active")) or 0,
        "detector_baselines_total": session.scalar(select(func.count()).select_from(DetectorBaseline)) or 0,
    }


@app.get("/metrics/prometheus", response_class=PlainTextResponse)
def prometheus_metrics(session: Session = Depends(get_session)):
    values = metrics(session)
    lines = [
        "# HELP spaceops_http_requests_total Total de requisições HTTP.",
        "# TYPE spaceops_http_requests_total counter",
        f"spaceops_http_requests_total {values['requests_total']}",
        "# HELP spaceops_http_server_errors_total Respostas HTTP 5xx.",
        "# TYPE spaceops_http_server_errors_total counter",
        f"spaceops_http_server_errors_total {values['requests_server_errors_total']}",
        "# HELP spaceops_http_request_duration_seconds_sum Soma das durações das requisições.",
        "# TYPE spaceops_http_request_duration_seconds_sum counter",
        f"spaceops_http_request_duration_seconds_sum {values['request_latency_seconds_total']}",
        "# HELP spaceops_http_request_duration_seconds_max Maior duração de requisição observada.",
        "# TYPE spaceops_http_request_duration_seconds_max gauge",
        f"spaceops_http_request_duration_seconds_max {values['request_latency_seconds_max']}",
        "# HELP spaceops_telemetry_readings_total Leituras persistidas.",
        "# TYPE spaceops_telemetry_readings_total counter",
        f"spaceops_telemetry_readings_total {values['telemetry_readings_total']}",
        "# HELP spaceops_telemetry_duplicates_total Leituras duplicadas ignoradas.",
        "# TYPE spaceops_telemetry_duplicates_total counter",
        f"spaceops_telemetry_duplicates_total {values['telemetry_duplicates_total']}",
        "# HELP spaceops_telemetry_missing_values_total Leituras persistidas sem valor numérico.",
        "# TYPE spaceops_telemetry_missing_values_total counter",
        f"spaceops_telemetry_missing_values_total {values['telemetry_missing_values_total']}",
        "# HELP spaceops_detector_findings_total Amostras que dispararam uma regra.",
        "# TYPE spaceops_detector_findings_total counter",
        f"spaceops_detector_findings_total {values['detector_findings_total']}",
        "# HELP spaceops_alerts_active Alertas ativos no banco.",
        "# TYPE spaceops_alerts_active gauge",
        f"spaceops_alerts_active {values['active_alerts']}",
        "# HELP spaceops_detector_baselines_total Baselines fixas calibradas para os detectores.",
        "# TYPE spaceops_detector_baselines_total gauge",
        f"spaceops_detector_baselines_total {values['detector_baselines_total']}",
    ]
    return "\n".join(lines) + "\n"


@app.post("/telemetry", response_model=list[ReadingOutput], status_code=201)
def ingest_telemetry(batch: TelemetryBatch, session: Session = Depends(get_session)):
    try:
        stored, _, _, _, _ = ingest_batch(session, batch)
        logger.info("telemetry_ingested", extra={"readings": len(stored)})
        return stored
    except SQLAlchemyError as exc:
        session.rollback()
        logger.exception("telemetry_ingestion_failed")
        raise HTTPException(status_code=503, detail="Não foi possível persistir a telemetria.") from exc


@app.get("/telemetry", response_model=list[ReadingOutput])
def query_telemetry(
    start: datetime | None = None,
    end: datetime | None = None,
    subsystem: str | None = None,
    component: str | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    session: Session = Depends(get_session),
):
    statement = select(TelemetryReading)
    if start:
        statement = statement.where(TelemetryReading.timestamp >= start)
    if end:
        statement = statement.where(TelemetryReading.timestamp <= end)
    if subsystem:
        statement = statement.where(TelemetryReading.subsystem == subsystem)
    if component:
        statement = statement.where(TelemetryReading.component == component)
    return session.scalars(statement.order_by(desc(TelemetryReading.timestamp), desc(TelemetryReading.id)).limit(limit)).all()


@app.get("/alerts", response_model=list[AlertOutput])
def query_alerts(
    status: str | None = Query(default=None, pattern="^(active|resolved)$"),
    severity: str | None = Query(default=None, pattern="^(warning|critical)$"),
    correlation_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    session: Session = Depends(get_session),
):
    statement = select(Alert)
    if status:
        statement = statement.where(Alert.status == status)
    if severity:
        statement = statement.where(Alert.severity == severity)
    if correlation_id:
        statement = statement.where(Alert.correlation_id == correlation_id)
    return session.scalars(statement.order_by(desc(Alert.last_seen), desc(Alert.id)).limit(limit)).all()


@app.get("/components")
def component_states(session: Session = Depends(get_session)):
    readings = session.scalars(select(TelemetryReading).order_by(desc(TelemetryReading.timestamp), desc(TelemetryReading.id)).limit(1000)).all()
    grouped: dict[tuple[str, str], dict] = {}
    for reading in readings:
        key = (reading.subsystem, reading.component)
        component = grouped.setdefault(key, {"spacecraft_id": reading.spacecraft_id, "subsystem": reading.subsystem, "component": reading.component, "latest_timestamp": reading.timestamp, "measurements": {}})
        component["measurements"].setdefault(reading.metric, {"value": reading.value, "unit": reading.unit, "timestamp": reading.timestamp})
    active = session.scalars(select(Alert).where(Alert.status == "active")).all()
    alert_components = {(alert.subsystem, alert.component) for alert in active}
    result = []
    for (subsystem, component_name), component in grouped.items():
        component["status"] = "alert" if (subsystem, component_name) in alert_components else "nominal"
        result.append(component)
    return result


@app.get("/simulator/scenarios")
def scenarios():
    return {
        "scenarios": ["normal", "overheating", "voltage_drop", "sensor_stuck", "comm_loss", "gradual_degradation"],
        "note": "Limites e sinais são sintéticos e servem apenas para demonstração.",
        "operating_modes": ["nominal", "safe_mode", "high_power"],
    }


@app.get("/operational-limits")
def operational_limits(operating_mode: str = Query(default="nominal", min_length=1, max_length=80)):
    document = get_operational_limits_document()
    limits = {}
    metric_components = {
        "temperature_c": ("THERMAL", "OBC"),
        "voltage_v": ("EPS", "PDU"),
        "battery_soc_pct": ("EPS", "BATTERY"),
        "angular_rate_deg_s": ("ADCS", "IMU"),
        "comm_signal_dbm": ("COMMS", "RADIO"),
        "electrical_load_w": ("EPS", "PDU"),
        "solar_generation_w": ("EPS", "SOLAR_ARRAY"),
    }
    for metric, (subsystem, component) in metric_components.items():
        lower, upper = get_operational_limits(subsystem, component, operating_mode, metric)
        limits[metric] = {"lower": lower, "upper": upper, "unit": document["defaults"].get(metric, {}).get("unit")}
    return {"operating_mode": operating_mode, "limits": limits}


def _baseline_payload(baseline: DetectorBaseline, state: DetectorMonitorState | None = None) -> dict:
    return {
        "baseline_key": baseline.baseline_key,
        "spacecraft_id": baseline.spacecraft_id,
        "subsystem": baseline.subsystem,
        "component": baseline.component,
        "metric": baseline.metric,
        "operating_mode": baseline.operating_mode,
        "data_origin": baseline.data_origin,
        "source_dataset": baseline.source_dataset,
        "source_channel": baseline.source_channel,
        "simulation_run_id": baseline.simulation_run_id,
        "center": baseline.center,
        "sigma": baseline.sigma,
        "sample_count": baseline.sample_count,
        "training_start_at": baseline.training_start_at,
        "training_end_at": baseline.training_end_at,
        "calibrated_at": baseline.calibrated_at,
        "monitor_state": None if state is None else {
            "ewma": state.ewma,
            "cusum_positive": state.cusum_positive,
            "cusum_negative": state.cusum_negative,
            "observations": state.observations,
            "last_timestamp": state.last_timestamp,
        },
    }


@app.post("/detectors/calibrate", status_code=201)
def calibrate_detector(request: DetectorCalibrationRequest, session: Session = Depends(get_session)):
    if request.end <= request.start:
        raise HTTPException(status_code=422, detail="end precisa ser posterior a start.")
    statement = select(TelemetryReading).where(
        TelemetryReading.spacecraft_id == request.spacecraft_id,
        TelemetryReading.subsystem == request.subsystem,
        TelemetryReading.component == request.component,
        TelemetryReading.metric == request.metric,
        TelemetryReading.operating_mode == request.operating_mode,
        TelemetryReading.data_origin == request.data_origin,
        TelemetryReading.source_dataset == request.source_dataset,
        TelemetryReading.source_channel == request.source_channel,
        TelemetryReading.simulation_run_id == request.simulation_run_id,
        TelemetryReading.timestamp >= request.start,
        TelemetryReading.timestamp <= request.end,
        TelemetryReading.value.is_not(None),
        TelemetryReading.is_injected_fault.is_(False),
        (TelemetryReading.is_anomaly.is_(False) | TelemetryReading.is_anomaly.is_(None)),
    ).order_by(TelemetryReading.timestamp, TelemetryReading.id)
    samples = session.scalars(statement).all()
    if len(samples) < request.min_samples:
        raise HTTPException(
            status_code=422,
            detail=f"A janela contém {len(samples)} amostras nominais válidas; são necessárias {request.min_samples}.",
        )
    try:
        baseline, changed = calibrate_baseline(session, request, samples, replace=request.replace)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not changed:
        raise HTTPException(
            status_code=409,
            detail="Já existe baseline para este contexto. Envie replace=true para recalibrar e reiniciar o estado sequencial.",
        )
    session.commit()
    state = session.get(DetectorMonitorState, baseline.baseline_key)
    return _baseline_payload(baseline, state)


@app.get("/detectors/baselines")
def list_detector_baselines(
    limit: int = Query(default=100, ge=1, le=1000),
    session: Session = Depends(get_session),
):
    baselines = session.scalars(
        select(DetectorBaseline).order_by(desc(DetectorBaseline.calibrated_at)).limit(limit)
    ).all()
    return [
        _baseline_payload(baseline, session.get(DetectorMonitorState, baseline.baseline_key))
        for baseline in baselines
    ]


@app.get("/simulations", response_model=list[SimulationRunOutput])
def list_simulations(
    limit: int = Query(default=20, ge=1, le=100),
    session: Session = Depends(get_session),
):
    return session.scalars(
        select(SimulationRun).order_by(desc(SimulationRun.finished_at)).limit(limit)
    ).all()


@app.get("/simulations/{run_id}/replay", response_model=SimulationReplayOutput)
def replay_simulation(run_id: str, session: Session = Depends(get_session)):
    run = session.get(SimulationRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Execução de simulação não encontrada.")
    readings = session.scalars(
        select(TelemetryReading)
        .where(TelemetryReading.simulation_run_id == run_id)
        .order_by(TelemetryReading.timestamp, TelemetryReading.id)
    ).all()
    alerts = session.scalars(
        select(Alert)
        .where(Alert.simulation_run_id == run_id)
        .order_by(Alert.first_seen, Alert.id)
    ).all()
    return {"run": run, "readings": readings, "alerts": alerts}


@app.post("/simulator/run", response_model=SimulationResponse)
def run_simulation(request: SimulationRequest, session: Session = Depends(get_session)):
    generated = generate_readings(request.scenario, request.count, request.seed, request.operating_mode)
    run_id = str(uuid4())
    generated = [reading.model_copy(update={"simulation_run_id": run_id}) for reading in generated]
    fault_started_at = next((reading.timestamp for reading in generated if reading.is_injected_fault), None)
    batch = TelemetryBatch(readings=generated)
    try:
        run = SimulationRun(
            run_id=run_id,
            scenario=request.scenario,
            operating_mode=request.operating_mode,
            data_origin="synthetic",
            seed=request.seed,
            sample_count=request.count,
            readings_generated=len(generated),
            started_at=generated[0].timestamp,
            fault_started_at=fault_started_at,
            finished_at=generated[-1].timestamp,
        )
        session.add(run)
        session.flush()
        nominal_by_context: dict[str, list] = {}
        for reading in generated:
            if reading.value is None or reading.is_injected_fault or reading.is_anomaly is True:
                continue
            if reading.metric not in CONTROL_CHART_STABLE_METRICS:
                continue
            nominal_by_context.setdefault(baseline_key_for(reading), []).append(reading)
        for nominal_samples in nominal_by_context.values():
            if len(nominal_samples) >= 10:
                calibrate_baseline(session, nominal_samples[0], nominal_samples[:10])
        _, alerts_opened, first_alert_at, confusion, first_fault_alert_at = ingest_batch(session, batch)
        tp = confusion["true_positives"]
        fp = confusion["false_positives"]
        tn = confusion["true_negatives"]
        fn = confusion["false_negatives"]
        precision = tp / (tp + fp) if tp + fp else None
        recall = tp / (tp + fn) if tp + fn else None
        f1 = (
            None
            if precision is None or recall is None
            else (2 * precision * recall / (precision + recall) if precision + recall else 0.0)
        )
        false_alarm_rate = fp / (fp + tn) if fp + tn else None
        run.true_positives = tp
        run.false_positives = fp
        run.true_negatives = tn
        run.false_negatives = fn
        run.precision = precision
        run.recall = recall
        run.f1 = f1
        run.false_alarm_rate = false_alarm_rate
        run.detection_latency_seconds = (
            (first_fault_alert_at - fault_started_at).total_seconds()
            if first_fault_alert_at is not None and fault_started_at is not None
            else None
        )
        session.commit()
        return SimulationResponse(
            run_id=run_id,
            scenario=request.scenario,
            operating_mode=request.operating_mode,
            readings_generated=len(generated),
            alerts_opened_or_updated=alerts_opened,
            **confusion,
            precision=precision,
            recall=recall,
            f1=f1,
            false_alarm_rate=false_alarm_rate,
            first_alert_at=first_alert_at,
            fault_started_at=fault_started_at,
            detection_latency_seconds=run.detection_latency_seconds,
        )
    except SQLAlchemyError as exc:
        session.rollback()
        logger.exception("simulation_persistence_failed", extra={"scenario": request.scenario})
        raise HTTPException(status_code=503, detail="Não foi possível persistir a simulação.") from exc


app.mount("/assets", StaticFiles(directory=str(STATIC_DIR)), name="assets")
