"""Synthetic telemetry generation and controlled fault injection."""

from datetime import datetime, timedelta, timezone
import random

from spaceops.dynamics import SpacecraftDynamics
from spaceops.schemas import ReadingInput


def generate_readings(
    scenario: str,
    count: int = 60,
    seed: int = 7,
    operating_mode: str = "nominal",
) -> list[ReadingInput]:
    """Generate a physical-ish baseline, sensor noise, and one labeled fault."""
    rng = random.Random(seed)
    dynamics = SpacecraftDynamics(rng, operating_mode=operating_mode)
    start = datetime.now(timezone.utc) - timedelta(seconds=count - 1)
    fault_start = count // 3
    readings: list[ReadingInput] = []

    for step in range(count):
        fault_active = step >= fault_start and scenario != "normal"
        phase = max(0, step - fault_start)
        extra_heat = 32.0 if fault_active and scenario == "overheating" else 0.0
        state = dynamics.step(step, count, extra_heat_w=extra_heat)
        values = {
            "temperature_c": state.temperature_c,
            "voltage_v": state.voltage_v,
            "battery_soc_pct": state.battery_soc_pct,
            "angular_rate_deg_s": state.angular_rate_deg_s,
            "comm_signal_dbm": state.comm_signal_dbm,
        }

        # Faults perturb the evolving subsystem state, rather than replacing the
        # simulator with an unrelated random series.
        if fault_active:
            if scenario == "voltage_drop":
                values["voltage_v"] -= phase * 0.13
            elif scenario == "gradual_degradation":
                values["voltage_v"] -= min(2.5, phase * 0.075)
            elif scenario == "sensor_stuck":
                values["temperature_c"] = 28.4
            elif scenario == "comm_loss":
                values["comm_signal_dbm"] = -150.0 + rng.gauss(0.0, 0.4)

        specs = (
            ("THERMAL", "OBC", "temperature_c", "degC"),
            ("EPS", "PDU", "voltage_v", "V"),
            ("EPS", "BATTERY", "battery_soc_pct", "%"),
            ("ADCS", "IMU", "angular_rate_deg_s", "deg/s"),
            ("COMMS", "RADIO", "comm_signal_dbm", "dBm"),
        )
        for subsystem, component, metric, unit in specs:
            injected = fault_active and (
                (scenario in {"overheating", "sensor_stuck"} and metric == "temperature_c")
                or (scenario in {"voltage_drop", "gradual_degradation"} and metric == "voltage_v")
                or (scenario == "comm_loss" and metric == "comm_signal_dbm")
            )
            readings.append(
                ReadingInput(
                    timestamp=start + timedelta(seconds=step),
                    spacecraft_id="DEMO-01",
                    subsystem=subsystem,
                    component=component,
                    metric=metric,
                    value=values[metric],
                    unit=unit,
                    is_injected_fault=injected,
                    is_anomaly=injected,
                    scenario=scenario if injected else None,
                    operating_mode=operating_mode,
                    data_origin="synthetic",
                )
            )
    return readings
