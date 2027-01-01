"""Support for Eight Sleep climate control."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from . import EightSleepBaseEntity, EightSleepConfigEntryData
from .const import DOMAIN
from .pyEight.eight import EightSleep
from .pyEight.user import EightUser
from .pyEight.util import heating_level_to_temp, temp_to_heating_level
from .util import convert_hass_temp_unit_to_pyeight_temp_unit
from homeassistant.helpers.restore_state import RestoreEntity


_LOGGER = logging.getLogger(__name__)

# Temperature mapping - the API uses -100 to 100 scale
# We map to standard Fahrenheit temperatures for better UX
MIN_TEMP_F = 55
MIN_TEMP_C = 13
MAX_TEMP_F = 110
MAX_TEMP_C = 43
TEMP_STEP = 1

# Duration for heating/cooling in seconds (2 hours)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the Eight Sleep climate platform."""
    config_entry_data: EightSleepConfigEntryData = hass.data[DOMAIN][entry.entry_id]
    eight = config_entry_data.api

    entities: list[ClimateEntity] = [
        EightSleepThermostat(
            entry,
            config_entry_data.user_coordinator,
            eight,
            user,
            "climate",
            hass,
        )
        for user in eight.users.values()
    ]

    # A Pod 5 pillow is its own temperature-controlled device. Only users whose
    # bed actually reported one get the entity; a pillow-less bed answers the
    # pillow route with an empty device list.
    entities.extend(
        EightSleepPillowThermostat(
            entry,
            config_entry_data.user_coordinator,
            eight,
            user,
            "pillow_climate",
            hass,
        )
        for user in eight.users.values()
        if user.has_pillow
    )

    async_add_entities(entities)


class EightSleepThermostat(EightSleepBaseEntity, ClimateEntity, RestoreEntity):
    """Representation of an Eight Sleep Thermostat device."""

    _attr_has_entity_name = True
    _attr_name = "Climate"
    _attr_hvac_modes = [HVACMode.HEAT_COOL, HVACMode.OFF]
    _attr_target_temperature_step = TEMP_STEP
    # ClimateEntity only provides this default from HA 2026.12.
    _attr_native_target_temperature: float | None = None
    _attr_supported_features = (
        ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
        | ClimateEntityFeature.TARGET_TEMPERATURE
    )
    _enable_turn_on_off_backwards_compatibility = False

    def __init__(
        self,
        entry: ConfigEntry,
        coordinator: DataUpdateCoordinator,
        eight: EightSleep,
        user: EightUser,
        sensor: str,
        hass: HomeAssistant,
    ) -> None:
        """Initialize the thermostat."""
        super().__init__(entry, coordinator, eight, user, sensor)
        # Serialize on/off/set-level API calls so a concurrent "off" + "set
        # temperature" pair cannot reorder at the Eight Sleep server.
        self._command_lock = asyncio.Lock()
        self._pending_hvac_mode: HVACMode | None = None
        self._pending_hvac_mode_request_id = 0
        self._pending_hvac_mode_request_complete = False
        self._hvac_mode_task: asyncio.Task[Any] | None = None
        self._hvac_mode_task_mode: HVACMode | None = None
        self._hass = hass
        # A setpoint requested while the side was off, applied on the next turn-on.
        self._off_setpoint: float | None = None
        # Set temperature ranges based on Home Assistant config
        if self.native_temperature_unit == UnitOfTemperature.CELSIUS:
            self._attr_min_temp = MIN_TEMP_C
            self._attr_max_temp = MAX_TEMP_C
        else:
            self._attr_min_temp = MIN_TEMP_F
            self._attr_max_temp = MAX_TEMP_F

        # device data seems to be more up-to-date than user data
        # Only initialize target temperature from API if the device is currently ON.
        if user.bed_state_type != "off":
            heating_level_key = f"{user.corrected_side_for_key}TargetHeatingLevel"
            heating_level = self._eight.device_data.get(heating_level_key)
            if heating_level is not None:
                try:
                    # Ensure heating_level is treated as a number
                    numeric_heating_level = float(heating_level)
                    unit = convert_hass_temp_unit_to_pyeight_temp_unit(self.native_temperature_unit)
                    self._attr_native_target_temperature = heating_level_to_temp(numeric_heating_level, unit)
                except ValueError:
                    _LOGGER.warning(f"Could not convert heating level '{heating_level}' to a number for key {heating_level_key}")

    async def async_added_to_hass(self) -> None:
        """Handle entity added to Home Assistant and restore previous temperature."""
        await super().async_added_to_hass()
        # Restore last known target temperature if available
        last_state = await self.async_get_last_state()
        if last_state:
            temp = last_state.attributes.get(ATTR_TEMPERATURE)
            if temp is not None:
                try:
                    self._attr_native_target_temperature = float(temp)
                    _LOGGER.debug(
                        "Restored target temperature %s from previous state",
                        self._attr_native_target_temperature,
                    )
                except (ValueError, TypeError):
                    _LOGGER.warning("Failed to restore target temperature from state: %s", temp)

    @property
    def native_temperature_unit(self) -> str:
        """Return the unit Home Assistant is configured for."""
        return self._hass.config.units.temperature_unit

    @property
    def native_current_temperature(self) -> float | None:
        """Return the current temperature."""
        # device data seems to be more up-to-date than user data
        heating_level_key = f"{self._user_obj.corrected_side_for_key}HeatingLevel"
        heating_level = self._eight.device_data.get(heating_level_key)
        if heating_level is not None:
            try:
                numeric_heating_level = float(heating_level)
                unit = convert_hass_temp_unit_to_pyeight_temp_unit(self.native_temperature_unit)
                return heating_level_to_temp(numeric_heating_level, unit)
            except ValueError:
                _LOGGER.warning(f"Could not convert heating level '{heating_level}' to a number for key {heating_level_key}")
                return None
        return None

    @property
    def _api_hvac_mode(self) -> HVACMode:
        """Return the operation mode reported by the API."""
        if self._user_obj and self._user_obj.bed_state_type != "off":
            return HVACMode.HEAT_COOL
        return HVACMode.OFF

    @property
    def hvac_mode(self) -> HVACMode:
        """Return current operation mode."""
        if (pending_hvac_mode := self._pending_hvac_mode) is not None:
            return pending_hvac_mode
        return self._api_hvac_mode

    @property
    def hvac_action(self) -> HVACAction | None:
        """Return the current running hvac operation."""
        if not self._user_obj:
            return None

        if self.hvac_mode == HVACMode.OFF:
            return HVACAction.OFF

        if self._user_obj.now_heating:
            return HVACAction.HEATING
        if self._user_obj.now_cooling:
            return HVACAction.COOLING

        return HVACAction.IDLE

    @property
    def native_target_temperature(self) -> float | None:
        """Return the temperature we try to reach."""
        # If the device is OFF, show the last known user/autopilot target
        # instead of the API's reported "0" (27C).
        # When OFF, prefer the stored target temperature; if none, fall back to Autopilot schedule
        if self.hvac_mode == HVACMode.OFF:
            if self._attr_native_target_temperature is not None:
                _LOGGER.debug(f"Target Temp (OFF): Returning stored value {self._attr_native_target_temperature}")
                return self._attr_native_target_temperature
            # Try Autopilot temperature via user helper
            if self._user_obj:
                autopilot_temp = self._user_obj.get_autopilot_target_temp(
                    unit=convert_hass_temp_unit_to_pyeight_temp_unit(self.native_temperature_unit)
                )
                if autopilot_temp is not None:
                    _LOGGER.debug(f"Target Temp (OFF): Returning Autopilot value {autopilot_temp}")
                    return autopilot_temp
            # Fallback to stored (may be None)
            _LOGGER.debug("Target Temp (OFF): No stored or Autopilot value, returning None")
            return None

        # Otherwise, trust the API (which handles Autopilot changes)
        heating_level_key = f"{self._user_obj.corrected_side_for_key}TargetHeatingLevel"
        raw_target_temp = self._eight.device_data.get(heating_level_key)
        if raw_target_temp is not None:
            try:
                numeric_raw_target_temp = float(raw_target_temp)
                unit = convert_hass_temp_unit_to_pyeight_temp_unit(self.native_temperature_unit)
                return heating_level_to_temp(numeric_raw_target_temp, unit)
            except ValueError:
                _LOGGER.warning(f"Could not convert target heating level '{raw_target_temp}' to a number for key {heating_level_key}")
                # Fall through to return self._attr_native_target_temperature
        return self._attr_native_target_temperature

    # Home Assistant reads these names before 2026.12. From 2026.12 on, a class
    # providing both the native and the old name gets no deprecation warning.
    temperature_unit = native_temperature_unit
    current_temperature = native_current_temperature
    target_temperature = native_target_temperature

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        if (
            self._pending_hvac_mode is not None
            and self._pending_hvac_mode_request_complete
            and self._pending_hvac_mode == self._api_hvac_mode
        ):
            self._record_pending_hvac_mode(None)

        # When ON, sync the API's target temperature to our local storage
        # so we persist Autopilot changes if the user turns the device off.
        # Skip while a power command is pending: stale API values must not clobber a
        # setpoint the user just requested.
        if self._pending_hvac_mode is None and self._api_hvac_mode != HVACMode.OFF:
            # Turned on outside Home Assistant: a setpoint stored while off is stale.
            self._off_setpoint = None
            heating_level_key = f"{self._user_obj.corrected_side_for_key}TargetHeatingLevel"
            raw_target_temp = self._eight.device_data.get(heating_level_key)
            if raw_target_temp is not None:
                try:
                    numeric_raw_target_temp = float(raw_target_temp)
                    unit = convert_hass_temp_unit_to_pyeight_temp_unit(self.native_temperature_unit)
                    new_target = heating_level_to_temp(numeric_raw_target_temp, unit)
                    if self._attr_native_target_temperature != new_target:
                        _LOGGER.debug(
                            "Syncing Autopilot/External change: %s -> %s",
                            self._attr_native_target_temperature,
                            new_target,
                        )
                        self._attr_native_target_temperature = new_target
                except ValueError:
                    pass
        super()._handle_coordinator_update()

    def _record_pending_hvac_mode(self, hvac_mode: HVACMode | None) -> int:
        """Remember the last requested power state until the API confirms it."""
        # `turn_on_side()`/`turn_off_side()` do not update `bed_state_type` locally, so the
        # requested state must remain authoritative until a coordinator update confirms it.
        self._pending_hvac_mode = hvac_mode
        self._pending_hvac_mode_request_id += 1
        self._pending_hvac_mode_request_complete = False
        return self._pending_hvac_mode_request_id

    def _should_defer_temperature(self) -> bool:
        """Return True when a setpoint should be stored without powering the side on."""
        # Apple HomeKit turns a thermostat off by sending an "off" mode together with a target
        # temperature. When the side is off (or was just commanded off), remember the setpoint
        # for the next power-on instead of sending a time-based temperature override.
        if self._pending_hvac_mode is not None:
            return self._pending_hvac_mode == HVACMode.OFF
        return self._user_obj is not None and self._user_obj.bed_state_type == "off"

    async def _async_apply_heating_level(self, temperature: float) -> None:
        """Push a target temperature to the API without changing power state."""
        self._attr_native_target_temperature = temperature

        unit = convert_hass_temp_unit_to_pyeight_temp_unit(self.native_temperature_unit)
        level = temp_to_heating_level(temperature, unit)

        # No duration: a setpoint from the thermostat should not expire and
        # fall back to the schedule after a fixed time.
        await self._user_obj.set_heating_level(level, power_on=False)
        await self._eight.update_device_data()
        # Refresh state
        await self.coordinator.async_refresh()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set HVAC mode (heat_cool or off)."""
        if not self._user_obj:
            return

        # HomeKit may send the same mode through both `set_hvac_mode` and
        # `set_temperature`. Let both service calls wait for one API command.
        if (
            self._hvac_mode_task is not None
            and self._hvac_mode_task_mode == hvac_mode
        ):
            await asyncio.shield(self._hvac_mode_task)
            return
        if self._pending_hvac_mode == hvac_mode:
            return

        # Record the intent synchronously so a concurrent `async_set_temperature`
        # sees it before deciding whether to send a temperature override.
        request_id = self._record_pending_hvac_mode(hvac_mode)
        task = self.hass.async_create_task(
            self._async_set_hvac_mode(hvac_mode, request_id)
        )
        self._hvac_mode_task = task
        self._hvac_mode_task_mode = hvac_mode
        try:
            await task
        finally:
            if self._hvac_mode_task is task:
                self._hvac_mode_task = None
                self._hvac_mode_task_mode = None

    async def _async_set_hvac_mode(
        self, hvac_mode: HVACMode, request_id: int
    ) -> None:
        """Send a serialized HVAC mode command."""
        power_command_succeeded = False
        try:
            async with self._command_lock:
                if hvac_mode == HVACMode.OFF:
                    await self._user_obj.turn_off_side()
                else:
                    await self._user_obj.turn_on_side()
                power_command_succeeded = True
                if request_id == self._pending_hvac_mode_request_id:
                    self._pending_hvac_mode_request_complete = True

                if hvac_mode != HVACMode.OFF and self._off_setpoint is not None:
                    # Only a temperature set while the side was off. Re-sending the
                    # last level the API reported would hold it all night instead of
                    # letting Autopilot run, since a setpoint no longer expires.
                    setpoint, self._off_setpoint = self._off_setpoint, None
                    _LOGGER.debug("Turn On: applying %s set while off", setpoint)
                    await self._async_apply_heating_level(setpoint)

            # Refresh state
            await self.coordinator.async_request_refresh()
        finally:
            if (
                not power_command_succeeded
                and request_id == self._pending_hvac_mode_request_id
            ):
                self._record_pending_hvac_mode(None)

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set new target temperature."""
        if not self._user_obj:
            return

        requested_hvac_mode = kwargs.get(ATTR_HVAC_MODE)
        temperature = kwargs.get(ATTR_TEMPERATURE)
        # HomeKit turns a tile off with two concurrent calls: "off" and the
        # temperature it was displaying. Recognise that echo now, before awaiting:
        # an "off" still in flight and the same value that was on screen.
        off_echo = (
            self._hvac_mode_task is not None
            and self._hvac_mode_task_mode == HVACMode.OFF
            and not self._pending_hvac_mode_request_complete
            and temperature == self._attr_native_target_temperature
        )
        if temperature is not None and (
            temperature < self.min_temp or temperature > self.max_temp
        ):
            _LOGGER.warning(
                "Temperature %s out of range (min: %s, max: %s)",
                temperature,
                self.min_temp,
                self.max_temp,
            )
            temperature = None

        if temperature is not None:
            self._attr_native_target_temperature = temperature

        if requested_hvac_mode is not None:
            if requested_hvac_mode != HVACMode.OFF and temperature is not None:
                # The temperature sent with the turn-on supersedes one set while off.
                self._off_setpoint = None
            await self.async_set_hvac_mode(requested_hvac_mode)
            self.async_write_ha_state()
            if requested_hvac_mode == HVACMode.OFF:
                return

        if temperature is None:
            return

        async with self._command_lock:
            if self._should_defer_temperature():
                _LOGGER.debug("Set Temperature (OFF): storing %s without powering on", temperature)
                if not off_echo:
                    self._off_setpoint = temperature
                self.async_write_ha_state()
                return
            await self._async_apply_heating_level(temperature)



class EightSleepPillowThermostat(EightSleepBaseEntity, ClimateEntity):
    """The Pod 5 pillow, which heats and cools independently of the pod.

    Deliberately simpler than EightSleepThermostat: the pillow reports the same
    `currentDeviceLevel` as the pod in the samples gathered so far, so exposing
    it as `native_current_temperature` would show a reading that is not the pillow's.
    Only the target and on/off are surfaced, which is what the API actually
    attributes to the pillow.
    """

    _attr_has_entity_name = True
    _attr_name = "Pillow"
    _attr_hvac_modes = [HVACMode.HEAT_COOL, HVACMode.OFF]
    _attr_target_temperature_step = TEMP_STEP
    _attr_supported_features = (
        ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
        | ClimateEntityFeature.TARGET_TEMPERATURE
    )
    _enable_turn_on_off_backwards_compatibility = False

    def __init__(
        self,
        entry: ConfigEntry,
        coordinator: DataUpdateCoordinator,
        eight: EightSleep,
        user: EightUser,
        sensor: str,
        hass: HomeAssistant,
    ) -> None:
        """Initialize the pillow thermostat."""
        super().__init__(entry, coordinator, eight, user, sensor)
        self._hass = hass
        # Serialize on/off against set-temperature so the two cannot reorder at
        # the Eight Sleep server, same reasoning as the pod thermostat.
        self._command_lock = asyncio.Lock()

    @property
    def _unit(self) -> str:
        return convert_hass_temp_unit_to_pyeight_temp_unit(
            self._hass.config.units.temperature_unit
        )

    @property
    def native_temperature_unit(self) -> str:
        """Return the unit Home Assistant is configured for."""
        return self._hass.config.units.temperature_unit

    @property
    def min_temp(self) -> float:
        """Return the minimum settable temperature."""
        if self.native_temperature_unit == UnitOfTemperature.CELSIUS:
            return MIN_TEMP_C
        return MIN_TEMP_F

    @property
    def max_temp(self) -> float:
        """Return the maximum settable temperature."""
        if self.native_temperature_unit == UnitOfTemperature.CELSIUS:
            return MAX_TEMP_C
        return MAX_TEMP_F

    @property
    def available(self) -> bool:
        """Only available while the bed keeps reporting a pillow."""
        return bool(super().available and self._user_obj and self._user_obj.has_pillow)

    @property
    def hvac_mode(self) -> HVACMode:
        """Return HEAT_COOL while the pillow is active, OFF otherwise."""
        if self._user_obj and self._user_obj.pillow_is_on:
            return HVACMode.HEAT_COOL
        return HVACMode.OFF

    @property
    def hvac_action(self) -> HVACAction | None:
        """Return whether the pillow is heating, cooling or idle."""
        if not self._user_obj or not self._user_obj.pillow_is_on:
            return HVACAction.OFF
        level = self._user_obj.pillow_level
        if level is None or level == 0:
            return HVACAction.IDLE
        return HVACAction.HEATING if level > 0 else HVACAction.COOLING

    @property
    def native_target_temperature(self) -> float | None:
        """Return the pillow's target temperature."""
        if not self._user_obj:
            return None
        level = self._user_obj.pillow_level
        if level is None:
            return None
        return heating_level_to_temp(level, self._unit)

    # Home Assistant reads these names before 2026.12, see EightSleepThermostat.
    temperature_unit = native_temperature_unit
    target_temperature = native_target_temperature

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the raw API values behind the translated ones."""
        if not self._user_obj:
            return {}
        return {
            "pillow_level": self._user_obj.pillow_level,
            "pillow_state": self._user_obj.pillow_state,
        }

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Turn the pillow on or off."""
        async with self._command_lock:
            if hvac_mode == HVACMode.OFF:
                await self._user_obj.turn_off_pillow()
            else:
                await self._user_obj.turn_on_pillow()
        await self.coordinator.async_request_refresh()

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set the pillow's target temperature."""
        if (target := kwargs.get(ATTR_TEMPERATURE)) is None:
            return
        level = temp_to_heating_level(int(target), self._unit)
        async with self._command_lock:
            await self._user_obj.set_pillow_level(level)
        await self.coordinator.async_request_refresh()
