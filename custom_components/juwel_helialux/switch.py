import logging
from homeassistant.components.switch import SwitchEntity
from homeassistant.util import slugify
from .const import DOMAIN
import asyncio

_LOGGER = logging.getLogger(__name__)

async def async_setup_entry(hass, entry, async_add_entities):
    """Set up switches for Helialux via config entry."""
    coordinator = hass.data[DOMAIN][entry.entry_id]
    tank_name = entry.data["tank_name"]
    tank_id = slugify(tank_name)

    switches = [
        HelialuxManualColorSimulationSwitch(coordinator, tank_name, tank_id),
        HelialuxManualDaytimeSimulationSwitch(coordinator, tank_name, tank_id)
    ]

    async_add_entities(switches, update_before_add=True)


class HelialuxSwitch(SwitchEntity):
    """Base class for Helialux switches."""

    def __init__(self, coordinator, tank_name, tank_id, attribute):
        self.coordinator = coordinator
        self.tank_name = tank_name
        self.tank_id = tank_id
        self._state = False
        self._attr_device_info = coordinator.device_info
        self._attr_has_entity_name = True 
        self._attr_translation_key = attribute
        self._attr_unique_id = f"{tank_id}_{attribute}" 
        self.entity_id = f"switch.{tank_id}_{attribute}"
        self._update_state()

    async def async_turn_on(self, **kwargs):
        """Turn the switch on."""
        raise NotImplementedError

    async def async_turn_off(self, **kwargs):
        """Turn the switch off."""
        raise NotImplementedError

    @property
    def is_on(self):
        """Return True if switch is on."""
        return self._state

    async def async_update(self):
        """Update switch state from coordinator."""
        await self.coordinator.async_refresh()
        self._update_state()

    def _update_state(self):
        """Update internal state from coordinator data."""
        raise NotImplementedError


class HelialuxManualColorSimulationSwitch(HelialuxSwitch):
    """Switch for manual color simulation."""

    def __init__(self, coordinator, tank_name, tank_id):
        super().__init__(coordinator, tank_name, tank_id, "manual_color_simulation")

    async def async_turn_on(self, **kwargs):
        """Start simulation without interrupting periodic status polling."""
        async def command():
            duration = self.coordinator.simulation_minutes("manual_color_simulation_duration")
            await self.coordinator.helialux.start_manual_color_simulation(duration)

        await self.coordinator.async_execute_command(command)
        self._update_state()
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs):
        """Stop manual color simulation and refresh actual state."""
        await self.coordinator.async_execute_command(
            self.coordinator.helialux.stop_manual_color_simulation
        )
        self._update_state()
        self.async_write_ha_state()

    def _update_state(self):
        """Update the switch state based on coordinator data."""
        self._state = self.coordinator.data.get("manualColorSimulationEnabled") == "On"


class HelialuxManualDaytimeSimulationSwitch(HelialuxSwitch):
    """Switch for manual daytime simulation (simulates time of day in fast motion)."""

    def __init__(self, coordinator, tank_name, tank_id):
        super().__init__(coordinator, tank_name, tank_id, "manual_daytime_simulation")

    async def async_turn_on(self, **kwargs):
        """Start simulation at the stored position and duration."""
        async def command():
            target = self.coordinator.simulation_minutes("daytime_simulation_position")
            duration = self.coordinator.simulation_minutes("manual_daytime_simulation_duration")
            controller = self.coordinator.helialux
            if self.coordinator.data.get("manualDaytimeSimulationEnabled") == "On":
                await controller.stop_manual_daytime_simulation()
                await asyncio.sleep(2)
            await controller.start_manual_daytime_simulation(
                target_minutes=target,
                duration=controller.nr_mins_to_formatted(duration),
            )

        await self.coordinator.async_execute_command(command, settle=1)
        self._update_state()
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs):
        """Stop daytime simulation and refresh actual state."""
        await self.coordinator.async_execute_command(
            self.coordinator.helialux.stop_manual_daytime_simulation, settle=1
        )
        self._update_state()
        self.async_write_ha_state()

    def _update_state(self):
        """Update the switch state based on coordinator data."""
        old_state = self._state
        raw_value = self.coordinator.data.get("manualDaytimeSimulationEnabled")
        self._state = raw_value == "On"
        
        if old_state != self._state:
            _LOGGER.debug(f"Daytime simulation state changed: {old_state} -> {self._state} (raw value: {raw_value})")