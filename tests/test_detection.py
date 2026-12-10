from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from spaceops.database import Base
from spaceops.detection import detect
from spaceops.models import TelemetryReading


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
