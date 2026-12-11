"""Small, deterministic spacecraft subsystem dynamics for synthetic telemetry.

This model is intentionally educational: it captures simple coupling and
state evolution, not flight-quality thermal, power, attitude, or orbit physics.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import random


@dataclass(frozen=True)
class NominalState:
    temperature_c: float
    voltage_v: float
    battery_soc_pct: float
    angular_rate_deg_s: float
    comm_signal_dbm: float


class SpacecraftDynamics:
    """Euler-integrated thermal and battery states plus simple orbital effects."""

    def __init__(self, rng: random.Random, operating_mode: str = "nominal") -> None:
        self.rng = rng
        self.operating_mode = operating_mode
        self.temperature_c = 28.0
        self.battery_soc_pct = 86.0

    def step(self, index: int, sample_count: int, extra_heat_w: float = 0.0) -> NominalState:
        dt_seconds = 1.0
        orbital_phase = 2.0 * math.pi * index / max(sample_count, 1)
        sunlight = max(0.0, math.sin(orbital_phase + 0.25))
        workload = 0.6 + 0.22 * (1.0 + math.sin(3.0 * orbital_phase))
        mode_load_w = {"nominal": 0.0, "safe_mode": -0.8, "high_power": 1.2}.get(self.operating_mode, 0.0)
        electrical_load_w = 3.6 + workload + mode_load_w
        solar_input_w = 2.0 * sunlight

        # C*dT/dt = Q_internal + Q_solar - Q_dissipated.
        ambient_c = -35.0 + 5.0 * math.sin(orbital_phase)
        heat_capacity_j_per_k = 40.0
        internal_heat_w = 2.75 + workload * 0.9 + (0.35 if self.operating_mode == "high_power" else 0.0)
        solar_heat_w = 0.35 * sunlight
        dissipation_w_per_k = 0.055
        heat_out_w = dissipation_w_per_k * (self.temperature_c - ambient_c)
        self.temperature_c += dt_seconds * (internal_heat_w + solar_heat_w + extra_heat_w - heat_out_w) / heat_capacity_j_per_k
        temperature = self.temperature_c + self.rng.gauss(0.0, 0.22)

        # SOC integrates the net solar generation and electrical load.
        battery_capacity_wh = 44.4
        net_battery_w = electrical_load_w - solar_input_w
        self.battery_soc_pct = max(0.0, min(100.0, self.battery_soc_pct - net_battery_w * dt_seconds / (battery_capacity_wh * 3600.0) * 100.0))
        voltage = 7.55 + 0.003 * (self.battery_soc_pct - 86.0) - 0.025 * (electrical_load_w - 4.3) + self.rng.gauss(0.0, 0.025)
        angular_rate = 0.12 + 0.045 * math.sin(2.0 * orbital_phase) + self.rng.gauss(0.0, 0.045)
        comm_signal = -72.0 + 7.0 * math.sin(orbital_phase - 0.4) + self.rng.gauss(0.0, 1.2)

        return NominalState(
            temperature_c=temperature,
            voltage_v=voltage,
            battery_soc_pct=self.battery_soc_pct + self.rng.gauss(0.0, 0.08),
            angular_rate_deg_s=angular_rate,
            comm_signal_dbm=comm_signal,
        )
