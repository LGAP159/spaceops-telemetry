from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import spaceops.maintenance as maintenance
from spaceops.database import Base
from spaceops.models import Alert, DetectorBaseline, DetectorMonitorState, SimulationRun, TelemetryReading


def test_retention_dry_run_and_apply_preserve_runs_with_active_alerts(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(maintenance, "initialize_database", lambda: None)
    monkeypatch.setattr(maintenance, "SessionLocal", sessions)
    old = datetime.now(timezone.utc) - timedelta(days=120)
    eligible_run_id = "eligible-run"
    active_run_id = "active-run"

    with sessions() as session:
        session.add_all([
            SimulationRun(
                run_id=eligible_run_id, scenario="normal", seed=1, sample_count=10,
                readings_generated=1, started_at=old, finished_at=old,
            ),
            SimulationRun(
                run_id=active_run_id, scenario="overheating", seed=2, sample_count=10,
                readings_generated=1, started_at=old, finished_at=old,
            ),
        ])
        session.add_all([
            TelemetryReading(
                timestamp=old, spacecraft_id="TEST", subsystem="EPS", component="PDU",
                metric="voltage_v", value=7.5, unit="V", data_origin="operational",
            ),
            TelemetryReading(
                timestamp=old, spacecraft_id="TEST", subsystem="EPS", component="BATTERY",
                metric="battery_soc_pct", value=80.0, unit="%", simulation_run_id=eligible_run_id,
            ),
            TelemetryReading(
                timestamp=old, spacecraft_id="TEST", subsystem="THERMAL", component="OBC",
                metric="temperature_c", value=80, unit="degC", simulation_run_id=active_run_id,
            ),
        ])
        session.add_all([
            Alert(
                fingerprint="resolved-old", first_seen=old, last_seen=old, spacecraft_id="TEST",
                subsystem="EPS", component="PDU", metric="voltage_v", value=5.0, unit="V",
                severity="warning", alert_type="operational_limit", message="resolved",
                status="resolved", resolved_at=old,
            ),
            Alert(
                fingerprint="active-run-alert", first_seen=old, last_seen=old, spacecraft_id="TEST",
                subsystem="THERMAL", component="OBC", metric="temperature_c", value=80,
                unit="degC", severity="critical", alert_type="operational_limit", message="active",
                status="active", simulation_run_id=active_run_id,
            ),
        ])
        baseline_key = "a" * 64
        session.add(DetectorBaseline(
            baseline_key=baseline_key, spacecraft_id="TEST", subsystem="THERMAL", component="OBC",
            metric="temperature_c", operating_mode="nominal", data_origin="operational",
            center=28.0, sigma=0.2, sample_count=10, training_start_at=old, training_end_at=old,
        ))
        session.add(DetectorMonitorState(
            baseline_key=baseline_key, ewma=28.0, cusum_positive=0.0, cusum_negative=0.0,
            observations=20, last_timestamp=old,
        ))
        active_baseline_key = "b" * 64
        session.add(DetectorBaseline(
            baseline_key=active_baseline_key, spacecraft_id="TEST", subsystem="THERMAL", component="OBC",
            metric="temperature_c", operating_mode="nominal", data_origin="synthetic",
            simulation_run_id=active_run_id, center=28.0, sigma=0.2, sample_count=10,
            training_start_at=old, training_end_at=old,
        ))
        session.add(DetectorMonitorState(
            baseline_key=active_baseline_key, ewma=28.0, cusum_positive=0.0, cusum_negative=0.0,
            observations=20, last_timestamp=old,
        ))
        session.commit()

    counts = maintenance.purge_old_data(90, apply=False)
    assert counts["standalone_readings"] == 1
    assert counts["resolved_standalone_alerts"] == 1
    assert counts["simulation_runs"] == 1
    assert counts["standalone_baselines"] == 1
    assert counts["standalone_monitor_states"] == 1
    with sessions() as session:
        assert session.scalar(select(SimulationRun).where(SimulationRun.run_id == eligible_run_id)) is not None
        assert session.scalar(select(DetectorBaseline).where(DetectorBaseline.baseline_key == baseline_key)) is not None

    maintenance.purge_old_data(90, apply=True)
    with sessions() as session:
        assert session.scalar(select(TelemetryReading).where(TelemetryReading.simulation_run_id.is_(None))) is None
        assert session.scalar(select(SimulationRun).where(SimulationRun.run_id == eligible_run_id)) is None
        assert session.scalar(select(SimulationRun).where(SimulationRun.run_id == active_run_id)) is not None
        assert session.scalar(select(Alert).where(Alert.fingerprint == "active-run-alert")) is not None
        assert session.scalar(select(DetectorBaseline).where(DetectorBaseline.baseline_key == active_baseline_key)) is not None
        assert session.scalar(select(DetectorMonitorState).where(DetectorMonitorState.baseline_key == active_baseline_key)) is not None
        assert session.scalar(select(DetectorBaseline).where(DetectorBaseline.baseline_key == baseline_key)) is None
    engine.dispose()
