from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import spaceops.api as api
from spaceops.database import Base, get_session


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(api, "initialize_database", lambda: None)
    for name in (
        "telemetry_received_total", "telemetry_ingested_total", "telemetry_duplicates_total",
        "telemetry_missing_values_total", "detector_findings_total",
    ):
        monkeypatch.setattr(api, name, 0)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    testing_sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def session_override():
        with testing_sessions() as session:
            yield session

    api.app.dependency_overrides[get_session] = session_override
    with TestClient(api.app) as test_client:
        yield test_client
    api.app.dependency_overrides.clear()
    engine.dispose()


def reading(timestamp: datetime, value, metric="temperature_c"):
    return {
        "timestamp": timestamp.isoformat(),
        "spacecraft_id": "TEST-01",
        "subsystem": "THERMAL",
        "component": "OBC",
        "metric": metric,
        "value": value,
        "unit": "degC" if metric == "temperature_c" else "V",
    }


def test_duplicate_missing_and_out_of_order_readings_are_handled(client):
    base = datetime.now(timezone.utc).replace(microsecond=0)
    records = [reading(base + timedelta(seconds=offset), 28.4) for offset in (2, 3, 4, 5)]
    records.append(reading(base + timedelta(seconds=1), 28.4))  # Late event-time sample.
    records.append(reading(base + timedelta(seconds=6), None))

    response = client.post("/telemetry", json={"readings": records})

    assert response.status_code == 201
    assert len(response.json()) == 6
    assert client.get("/alerts?status=active").json() == []
    stored = client.get("/telemetry?component=OBC&limit=20").json()
    assert len(stored) == 6
    assert any(item["value"] is None for item in stored)
    assert all(datetime.fromisoformat(item["timestamp"]).tzinfo is not None for item in stored)

    duplicate = client.post("/telemetry", json={"readings": [records[1]]})
    assert duplicate.status_code == 201
    assert duplicate.json() == []
    counters = client.get("/metrics").json()
    assert counters["telemetry_readings_total"] == 6
    assert counters["telemetry_duplicates_total"] == 1
    assert counters["telemetry_missing_values_total"] == 1


def test_missing_reading_does_not_resolve_an_active_alert(client):
    now = datetime.now(timezone.utc)
    high = client.post("/telemetry", json={"readings": [reading(now, 82.0)]})
    missing = client.post("/telemetry", json={"readings": [reading(now + timedelta(seconds=1), None)]})

    assert high.status_code == 201
    assert missing.status_code == 201
    alerts = client.get("/alerts?status=active").json()
    assert len(alerts) == 1


def test_late_normal_reading_does_not_resolve_a_newer_alert(client):
    now = datetime.now(timezone.utc)
    response = client.post("/telemetry", json={"readings": [
        reading(now + timedelta(seconds=2), 82.0),
        reading(now + timedelta(seconds=1), 28.0),
    ]})

    assert response.status_code == 201
    alerts = client.get("/alerts?status=active").json()
    assert len(alerts) == 1
    assert alerts[0]["value"] == 82.0


def test_naive_timestamp_is_rejected(client):
    payload = reading(datetime.now(), 30.0)

    response = client.post("/telemetry", json={"readings": [payload]})

    assert response.status_code == 422


def test_non_finite_telemetry_value_is_rejected(client):
    payload = reading(datetime.now(timezone.utc), "NaN")

    response = client.post("/telemetry", json={"readings": [payload]})

    assert response.status_code == 422


def test_dashboard_and_prometheus_metrics_are_served(client):
    page = client.get("/")
    metrics = client.get("/metrics/prometheus")

    assert page.status_code == 200
    assert "Simulador de falhas" in page.text
    assert metrics.status_code == 200
    assert "spaceops_http_requests_total" in metrics.text
    assert "spaceops_telemetry_duplicates_total" in metrics.text


def test_simulator_returns_labeled_detection_metrics(client):
    response = client.post("/simulator/run", json={"scenario": "comm_loss", "count": 10, "seed": 7})

    assert response.status_code == 200
    result = response.json()
    assert result["readings_generated"] == 70
    assert result["true_positives"] == 7
    assert result["precision"] == 1.0
    assert result["recall"] == 1.0
    assert result["detection_latency_seconds"] == 0.0


def test_detector_calibration_endpoint_freezes_baseline_until_explicit_replacement(client):
    start = datetime.now(timezone.utc).replace(microsecond=0)
    samples = [reading(start + timedelta(seconds=index), 28.0 + index * 0.1) for index in range(10)]
    assert client.post("/telemetry", json={"readings": samples}).status_code == 201
    calibration = {
        "spacecraft_id": "TEST-01", "subsystem": "THERMAL", "component": "OBC",
        "metric": "temperature_c", "operating_mode": "nominal", "data_origin": "unknown",
        "start": start.isoformat(), "end": (start + timedelta(seconds=9)).isoformat(),
        "min_samples": 10,
    }

    response = client.post("/detectors/calibrate", json=calibration)

    assert response.status_code == 201
    baseline = response.json()
    assert baseline["sample_count"] == 10
    assert baseline["monitor_state"] is None

    shifted = client.post("/telemetry", json={"readings": [reading(start + timedelta(seconds=10), 30.5)]})
    assert shifted.status_code == 201
    baseline_state = client.get("/detectors/baselines").json()[0]
    assert baseline_state["center"] == baseline["center"]
    assert baseline_state["monitor_state"]["observations"] == 1

    conflict = client.post("/detectors/calibrate", json=calibration)
    assert conflict.status_code == 409
    calibration["replace"] = True
    replaced = client.post("/detectors/calibrate", json=calibration)
    assert replaced.status_code == 201
    assert replaced.json()["monitor_state"] is None


def test_nominal_simulation_does_not_raise_control_chart_false_alarms(client):
    response = client.post("/simulator/run", json={"scenario": "normal", "count": 90, "seed": 7})

    assert response.status_code == 200
    assert response.json()["false_positives"] == 0
    assert client.get("/alerts?status=active").json() == []


def test_overheating_replay_labels_the_coupled_power_symptom(client):
    response = client.post("/simulator/run", json={"scenario": "overheating", "count": 90, "seed": 7})

    assert response.status_code == 200
    result = response.json()
    assert result["true_positives"] > 60
    assert result["false_positives"] == 0


def test_health_returns_503_when_database_fails(client):
    class UnavailableSession:
        def execute(self, *_args, **_kwargs):
            raise SQLAlchemyError("simulated database outage")

    def unavailable_session():
        yield UnavailableSession()

    api.app.dependency_overrides[get_session] = unavailable_session
    response = client.get("/health")

    assert response.status_code == 503
    assert response.json()["detail"] == "Banco de dados indisponível."
