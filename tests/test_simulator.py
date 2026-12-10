from spaceops.simulator import generate_readings


def test_simulator_is_reproducible_and_marks_fault_readings():
    first = generate_readings("comm_loss", count=12, seed=31)
    second = generate_readings("comm_loss", count=12, seed=31)

    assert [(r.metric, r.value, r.is_injected_fault) for r in first] == [
        (r.metric, r.value, r.is_injected_fault) for r in second
    ]
    assert len(first) == 12 * 5
    injected = [reading for reading in first if reading.is_injected_fault]
    assert injected
    assert all(reading.metric == "comm_signal_dbm" for reading in injected)


def test_normal_scenario_has_no_injected_faults():
    readings = generate_readings("normal", count=10, seed=1)

    assert len(readings) == 50
    assert not any(reading.is_injected_fault for reading in readings)
