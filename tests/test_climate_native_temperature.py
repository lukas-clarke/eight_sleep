"""The climate entities provide Home Assistant's native temperature API.

Home Assistant 2026.11 renamed the climate temperature properties to
`native_current_temperature`, `native_target_temperature` and
`native_temperature_unit`. It logs a deprecation warning for a class that
provides only the old names, and stops reading them in 2027.11. The old names
stay as aliases for Home Assistant before 2026.11; a class providing both is
not reported.
"""

from unittest.mock import MagicMock

import pytest
from homeassistant.const import UnitOfTemperature

from custom_components.eight_sleep.climate import (
    EightSleepPillowThermostat,
    EightSleepThermostat,
)


@pytest.mark.parametrize(
    ("cls", "names"),
    [
        (
            EightSleepThermostat,
            ("temperature_unit", "current_temperature", "target_temperature"),
        ),
        (EightSleepPillowThermostat, ("temperature_unit", "target_temperature")),
    ],
)
def test_each_temperature_property_has_a_native_version(cls, names):
    for name in names:
        assert f"native_{name}" in vars(cls), f"{cls.__name__} lacks native_{name}"
        assert name in vars(cls), f"{cls.__name__} lacks the {name} alias"


def test_the_thermostat_aliases_return_the_native_values():
    entity = MagicMock()
    entity.native_temperature_unit = UnitOfTemperature.CELSIUS
    entity.native_current_temperature = 29.0
    entity.native_target_temperature = 31.0

    assert EightSleepThermostat.temperature_unit.fget(entity) == "°C"
    assert EightSleepThermostat.current_temperature.fget(entity) == 29.0
    assert EightSleepThermostat.target_temperature.fget(entity) == 31.0


def test_the_pillow_aliases_return_the_native_values():
    entity = MagicMock()
    entity.native_temperature_unit = UnitOfTemperature.FAHRENHEIT
    entity.native_target_temperature = 75.0

    assert EightSleepPillowThermostat.temperature_unit.fget(entity) == "°F"
    assert EightSleepPillowThermostat.target_temperature.fget(entity) == 75.0
