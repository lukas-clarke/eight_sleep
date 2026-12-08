"""The climate entities report temperatures through Home Assistant's native API.

Home Assistant 2026.12 deprecated `temperature_unit`, `current_temperature` and
`target_temperature` in favor of their `native_*` versions, and stops reading the
old names in 2027.11. Older versions read only the old names, so the entities
provide both.
"""

import importlib
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import custom_components.eight_sleep.climate as climate
from custom_components.eight_sleep.climate import (
    EightSleepPillowThermostat,
    EightSleepThermostat,
)


def hass_in(unit):
    return SimpleNamespace(
        config=SimpleNamespace(units=SimpleNamespace(temperature_unit=unit))
    )


def test_defining_the_entities_logs_no_deprecation(caplog):
    with caplog.at_level(logging.WARNING):
        importlib.reload(climate)

    assert "deprecated" not in caplog.text


def test_the_thermostat_serves_both_names():
    entity = MagicMock()
    entity._hass = hass_in("°C")
    entity.hvac_mode = "heat_cool"
    entity._user_obj.corrected_side_for_key = "left"
    entity._eight.device_data = {"leftHeatingLevel": 0, "leftTargetHeatingLevel": 0}

    unit = EightSleepThermostat.native_temperature_unit.fget(entity)
    current = EightSleepThermostat.native_current_temperature.fget(entity)
    target = EightSleepThermostat.native_target_temperature.fget(entity)

    assert unit == "°C"
    assert current is not None
    assert target is not None
    assert EightSleepThermostat.temperature_unit.fget(entity) == unit
    assert EightSleepThermostat.current_temperature.fget(entity) == current
    assert EightSleepThermostat.target_temperature.fget(entity) == target


def test_the_pillow_serves_both_names():
    entity = MagicMock()
    entity._hass = hass_in("°F")
    entity._unit = "f"
    entity._user_obj.pillow_level = 0

    unit = EightSleepPillowThermostat.native_temperature_unit.fget(entity)
    target = EightSleepPillowThermostat.native_target_temperature.fget(entity)

    assert unit == "°F"
    assert target is not None
    assert EightSleepPillowThermostat.temperature_unit.fget(entity) == unit
    assert EightSleepPillowThermostat.target_temperature.fget(entity) == target
