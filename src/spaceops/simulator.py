from datetime import datetime, timedelta, timezone
import random

from spaceops.schemas import ReadingInput


def generate_readings(scenario: str, count: int = 60, seed: int = 7) -> list[ReadingInput]:
    rng = random.Random(seed)
    start = datetime.now(timezone.utc) - timedelta(seconds=count - 1)
    fault_start = count // 3
    readings: list[ReadingInput] = []

    for step in range(count):
        timestamp = start + timedelta(seconds=step)
        fault_active = step >= fault_start and scenario != "normal"
        phase = max(0, step - fault_start)
        values = [
            ("THERMAL", "OBC", "temperature_c", 28.0 + rng.gauss(0, 0.7), "degC"),
            ("EPS", "PDU", "voltage_v", 7.55 + rng.gauss(0, 0.035), "V"),
            ("EPS", "BATTERY", "battery_soc_pct", 86.0 - step * 0.015 + rng.gauss(0, 0.12), "%"),
            ("ADCS", "IMU", "angular_rate_deg_s", 0.12 + rng.gauss(0, 0.07), "deg/s"),
            ("COMMS", "RADIO", "comm_signal_dbm", -72.0 + rng.gauss(0, 1.7), "dBm"),
        ]

        if fault_active:
            if scenario == "overheating":
                values[0] = (*values[0][:3], 28.0 + phase * 2.4 + rng.gauss(0, 0.7), "degC")
            elif scenario == "voltage_drop":
                values[1] = (*values[1][:3], 7.55 - phase * 0.13 + rng.gauss(0, 0.035), "V")
            elif scenario == "sensor_stuck":
                values[0] = (*values[0][:3], 28.4, "degC")
            elif scenario == "comm_loss":
                values[4] = (*values[4][:3], -150.0 + rng.gauss(0, 0.4), "dBm")
            elif scenario == "gradual_degradation":
                values[1] = (*values[1][:3], 7.55 - min(2.5, phase * 0.075) + rng.gauss(0, 0.035), "V")

        for subsystem, component, metric, value, unit in values:
            injected = fault_active and (
                (scenario == "overheating" and metric == "temperature_c")
                or (scenario in {"voltage_drop", "gradual_degradation"} and metric == "voltage_v")
                or (scenario == "sensor_stuck" and metric == "temperature_c")
                or (scenario == "comm_loss" and metric == "comm_signal_dbm")
            )
            readings.append(
                ReadingInput(
                    timestamp=timestamp,
                    spacecraft_id="DEMO-01",
                    subsystem=subsystem,
                    component=component,
                    metric=metric,
                    value=value,
                    unit=unit,
                    is_injected_fault=injected,
                    scenario=scenario if injected else None,
                )
            )
    return readings
