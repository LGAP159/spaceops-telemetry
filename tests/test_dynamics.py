import random

import pytest

from spaceops.dynamics import DynamicsParameters, SpacecraftDynamics


def test_high_power_mode_couples_electrical_load_to_heat_and_battery():
    nominal = SpacecraftDynamics(random.Random(4), "nominal")
    high_power = SpacecraftDynamics(random.Random(4), "high_power")

    nominal_state = nominal.step(0, 120)
    high_power_state = high_power.step(0, 120)

    assert high_power_state.electrical_load_w > nominal_state.electrical_load_w
    assert high_power_state.temperature_c > nominal_state.temperature_c
    assert high_power_state.battery_soc_pct < nominal_state.battery_soc_pct
    assert high_power_state.solar_generation_w == nominal_state.solar_generation_w


def test_dynamic_parameters_reject_nonphysical_capacity():
    with pytest.raises(ValueError, match="positivas"):
        DynamicsParameters(heat_capacity_j_per_k=0)


def test_thermal_response_changes_with_heat_capacity():
    low_capacity = SpacecraftDynamics(
        random.Random(9), parameters=DynamicsParameters(heat_capacity_j_per_k=20)
    )
    high_capacity = SpacecraftDynamics(
        random.Random(9), parameters=DynamicsParameters(heat_capacity_j_per_k=80)
    )

    low = low_capacity.step(0, 120, extra_heat_w=12)
    high = high_capacity.step(0, 120, extra_heat_w=12)

    assert low.temperature_c > high.temperature_c


def test_orbital_phase_depends_on_simulated_time_not_requested_run_length():
    short_run = SpacecraftDynamics(random.Random(17))
    long_run = SpacecraftDynamics(random.Random(17))

    short_state = short_run.step(30, 60)
    long_state = long_run.step(30, 500)

    assert short_state == long_state
