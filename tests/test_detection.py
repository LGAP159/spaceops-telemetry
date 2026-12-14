from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from spaceops.database import Base
from spaceops.detection import calibrate_baseline, detect
from spaceops.models import DetectorBaseline, DetectorMonitorState, TelemetryReading


def make_session() -> Session:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return Session(engine)


def test_operational_limit_detects_overheating():
    session = make_session()
    reading = TelemetryReading(
        timestamp=datetime.now(timezone.utc), spacecraft_id="TEST", subsystem="THERMAL",
        component="OBC", metric="temperature_c", value=80.0, unit="degC",
    )

    finding = detect(session, reading)

    assert finding is not None
    assert finding.alert_type == "operational_limit"
    assert finding.severity == "critical"
    session.close()


def test_repeated_identical_values_detect_a_stuck_sensor():
    session = make_session()
    now = datetime.now(timezone.utc)
    for offset in range(4):
        session.add(TelemetryReading(
            timestamp=now - timedelta(seconds=4 - offset), spacecraft_id="TEST", subsystem="THERMAL",
            component="OBC", metric="temperature_c", value=28.4, unit="degC",
        ))
    session.flush()
    current = TelemetryReading(
        timestamp=now, spacecraft_id="TEST", subsystem="THERMAL", component="OBC",
        metric="temperature_c", value=28.4, unit="degC",
    )

    finding = detect(session, current)

    assert finding is not None
    assert finding.alert_type == "sensor_stuck"
    session.close()


def test_control_charts_keep_calibration_fixed_and_advance_incrementally():
    session = make_session()
    start = datetime.now(timezone.utc).replace(microsecond=0)
    samples = [TelemetryReading(
        timestamp=start + timedelta(seconds=offset), spacecraft_id="TEST", subsystem="THERMAL",
        component="OBC", metric="temperature_c", value=28.4, unit="degC",
        operating_mode="nominal", data_origin="operational",
    ) for offset in range(10)]
    session.add_all(samples)
    session.flush()
    baseline, created = calibrate_baseline(session, samples[0], samples)
    assert created
    original_center = baseline.center
    original_sigma = baseline.sigma

    first_shift = TelemetryReading(
        timestamp=start + timedelta(seconds=10), spacecraft_id="TEST", subsystem="THERMAL",
        component="OBC", metric="temperature_c", value=29.4, unit="degC",
        operating_mode="nominal", data_origin="operational",
    )
    detect(session, first_shift)
    session.add(first_shift)
    session.flush()
    state = session.get(DetectorMonitorState, baseline.baseline_key)
    assert state is not None and state.observations == 1
    first_ewma = state.ewma

    second_shift = TelemetryReading(
        timestamp=start + timedelta(seconds=11), spacecraft_id="TEST", subsystem="THERMAL",
        component="OBC", metric="temperature_c", value=29.4, unit="degC",
        operating_mode="nominal", data_origin="operational",
    )
    detect(session, second_shift)
    session.add(second_shift)
    session.flush()
    state = session.get(DetectorMonitorState, baseline.baseline_key)
    assert state.observations == 2
    assert state.ewma > first_ewma

    late = TelemetryReading(
        timestamp=start + timedelta(seconds=10, microseconds=500000), spacecraft_id="TEST",
        subsystem="THERMAL", component="OBC", metric="temperature_c", value=40.0,
        unit="degC", operating_mode="nominal", data_origin="operational",
    )
    detect(session, late)
    session.refresh(baseline)
    session.refresh(state)
    assert baseline.center == original_center
    assert baseline.sigma == original_sigma
    assert state.observations == 2
    assert state.last_timestamp == second_shift.timestamp
    session.close()


def test_calibration_excludes_labeled_fault_samples():
    session = make_session()
    start = datetime.now(timezone.utc).replace(microsecond=0)
    samples = [TelemetryReading(
        timestamp=start + timedelta(seconds=offset), spacecraft_id="TEST", subsystem="THERMAL",
        component="OBC", metric="temperature_c", value=28.4, unit="degC",
        is_injected_fault=offset == 9, is_anomaly=offset == 9,
    ) for offset in range(10)]

    try:
        calibrate_baseline(session, samples[0], samples)
    except ValueError as exc:
        assert "pelo menos 10" in str(exc)
    else:
        raise AssertionError("A calibração deveria rejeitar menos de 10 amostras nominais.")
    assert session.query(DetectorBaseline).count() == 0
    session.close()


def test_solar_zero_during_eclipse_is_not_mistaken_for_a_stuck_sensor():
    session = make_session()
    now = datetime.now(timezone.utc)
    for offset in range(4):
        session.add(TelemetryReading(
            timestamp=now - timedelta(seconds=4 - offset), spacecraft_id="TEST", subsystem="EPS",
            component="SOLAR_ARRAY", metric="solar_generation_w", value=0.0, unit="W",
        ))
    session.flush()
    current = TelemetryReading(
        timestamp=now, spacecraft_id="TEST", subsystem="EPS", component="SOLAR_ARRAY",
        metric="solar_generation_w", value=0.0, unit="W",
    )

    assert detect(session, current) is None
    session.close()
