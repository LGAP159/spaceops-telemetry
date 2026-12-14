from spaceops.simulator import generate_readings


def test_simulator_is_reproducible_and_marks_fault_readings():
    first = generate_readings("comm_loss", count=12, seed=31)
    second = generate_readings("comm_loss", count=12, seed=31)

    assert [(r.metric, r.value, r.is_injected_fault) for r in first] == [
        (r.metric, r.value, r.is_injected_fault) for r in second
    ]
    assert len(first) == 12 * 7
    injected = [reading for reading in first if reading.is_injected_fault]
    assert injected
    assert all(reading.metric == "comm_signal_dbm" for reading in injected)


def test_normal_scenario_has_no_injected_faults():
    readings = generate_readings("normal", count=10, seed=1)

    assert len(readings) == 70
    assert not any(reading.is_injected_fault for reading in readings)


def test_simulator_emits_coupled_power_telemetry():
    readings = generate_readings("overheating", count=60, seed=1)
    by_metric = {}
    for reading in readings:
        by_metric.setdefault(reading.metric, []).append(reading)

    assert len(by_metric["electrical_load_w"]) == 60
    assert len(by_metric["solar_generation_w"]) == 60
    assert all(0.0 <= reading.value <= 5.5 for reading in by_metric["solar_generation_w"])
    assert by_metric["electrical_load_w"][0].value < by_metric["electrical_load_w"][-1].value


def test_overheating_labels_coupled_load_as_symptom_not_injected_root_cause():
    readings = generate_readings("overheating", count=90, seed=7)
    propagated = [
        reading for reading in readings
        if reading.metric == "electrical_load_w" and reading.is_anomaly
    ]

    assert propagated
    assert all(not reading.is_injected_fault for reading in propagated)
    assert all(reading.scenario == "overheating" for reading in propagated)
