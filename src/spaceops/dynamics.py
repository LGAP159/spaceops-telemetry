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
    electrical_load_w: float
    solar_generation_w: float


@dataclass(frozen=True)
class DynamicsParameters:
    """Illustrative parameters collected in one place for calibration studies."""

    heat_capacity_j_per_k: float = 40.0
    heat_dissipation_w_per_k: float = 0.055
    internal_heat_fraction: float = 0.62
    thermal_load_coupling_w_per_k: float = 0.035
    solar_absorbed_heat_w: float = 0.35
    solar_array_peak_power_w: float = 5.2
    battery_capacity_wh: float = 44.4
    orbital_period_s: float = 5400.0
    electrical_load_sensor_noise_w: float = 0.04
    solar_generation_sensor_noise_w: float = 0.08

    def __post_init__(self) -> None:
        positive = (
            self.heat_capacity_j_per_k,
            self.heat_dissipation_w_per_k,
            self.solar_array_peak_power_w,
            self.battery_capacity_wh,
            self.orbital_period_s,
        )
        if any(not math.isfinite(value) or value <= 0 for value in positive):
            raise ValueError("Capacidade térmica, dissipação, geração solar e bateria precisam ser positivas.")
        if not 0.0 <= self.internal_heat_fraction <= 1.0:
            raise ValueError("internal_heat_fraction precisa estar entre 0 e 1.")
        if not math.isfinite(self.thermal_load_coupling_w_per_k) or self.thermal_load_coupling_w_per_k < 0:
            raise ValueError("thermal_load_coupling_w_per_k não pode ser negativo.")
        if not math.isfinite(self.solar_absorbed_heat_w) or self.solar_absorbed_heat_w < 0:
            raise ValueError("solar_absorbed_heat_w não pode ser negativo.")
        if any(
            not math.isfinite(value) or value < 0
            for value in (self.electrical_load_sensor_noise_w, self.solar_generation_sensor_noise_w)
        ):
            raise ValueError("O ruído dos sensores de potência não pode ser negativo.")


class SpacecraftDynamics:
    """Euler-integrated thermal and battery states with explicit power coupling."""

    def __init__(
        self,
        rng: random.Random,
        operating_mode: str = "nominal",
        parameters: DynamicsParameters | None = None,
    ) -> None:
        self.rng = rng
        self.operating_mode = operating_mode
        self.parameters = parameters or DynamicsParameters()
        mode_load_w = {"nominal": 0.0, "safe_mode": -0.8, "high_power": 1.2}.get(operating_mode, 0.0)
        initial_load_w = 3.6 + 0.82 + mode_load_w
        initial_sunlight = max(0.0, math.sin(0.25))
        initial_ambient_c = -35.0
        initial_heat_in_w = (
            initial_load_w * self.parameters.internal_heat_fraction
            + self.parameters.solar_absorbed_heat_w * initial_sunlight
        )
        self.temperature_c = initial_ambient_c + initial_heat_in_w / self.parameters.heat_dissipation_w_per_k
        self.battery_soc_pct = 86.0

    def step(self, index: int, sample_count: int, extra_heat_w: float = 0.0) -> NominalState:
        dt_seconds = 1.0
        # Orbital phase advances in simulated seconds, independent of the UI's
        # chosen sample count. A short demo is therefore a short arc, not a
        # fictitious complete orbit.
        orbital_phase = 2.0 * math.pi * (index * dt_seconds) / self.parameters.orbital_period_s
        sunlight = max(0.0, math.sin(orbital_phase + 0.25))
        workload = 0.82
        mode_load_w = {"nominal": 0.0, "safe_mode": -0.8, "high_power": 1.2}.get(self.operating_mode, 0.0)
        thermal_feedback_w = max(0.0, self.temperature_c - 28.0) * self.parameters.thermal_load_coupling_w_per_k
        electrical_load_w = 3.6 + workload + mode_load_w + thermal_feedback_w
        solar_generation_w = self.parameters.solar_array_peak_power_w * sunlight

        # C*dT/dt = heat from electrical load + absorbed sunlight + fault heat - dissipation.
        ambient_c = -35.0 + 5.0 * math.sin(orbital_phase)
        internal_heat_w = electrical_load_w * self.parameters.internal_heat_fraction
        solar_heat_w = self.parameters.solar_absorbed_heat_w * sunlight
        heat_out_w = self.parameters.heat_dissipation_w_per_k * (self.temperature_c - ambient_c)
        self.temperature_c += dt_seconds * (
            internal_heat_w + solar_heat_w + extra_heat_w - heat_out_w
        ) / self.parameters.heat_capacity_j_per_k
        temperature = self.temperature_c + self.rng.gauss(0.0, 0.22)

        # SOC integrates generation minus load; temperature feeds back into load.
        net_battery_w = solar_generation_w - electrical_load_w
        self.battery_soc_pct = max(0.0, min(
            100.0,
            self.battery_soc_pct + net_battery_w * dt_seconds
            / (self.parameters.battery_capacity_wh * 3600.0) * 100.0,
        ))
        voltage = 7.55 + 0.003 * (self.battery_soc_pct - 86.0) - 0.025 * (electrical_load_w - 4.3) + self.rng.gauss(0.0, 0.025)
        angular_rate = 0.12 + 0.045 * math.sin(2.0 * orbital_phase) + self.rng.gauss(0.0, 0.045)
        comm_signal = -72.0 + 7.0 * math.sin(orbital_phase - 0.4) + self.rng.gauss(0.0, 1.2)

        return NominalState(
            temperature_c=temperature,
            voltage_v=voltage,
            battery_soc_pct=self.battery_soc_pct + self.rng.gauss(0.0, 0.08),
            angular_rate_deg_s=angular_rate,
            comm_signal_dbm=comm_signal,
            electrical_load_w=electrical_load_w + self.rng.gauss(0.0, self.parameters.electrical_load_sensor_noise_w),
            solar_generation_w=max(
                0.0,
                solar_generation_w + self.rng.gauss(0.0, self.parameters.solar_generation_sensor_noise_w),
            ),
        )
