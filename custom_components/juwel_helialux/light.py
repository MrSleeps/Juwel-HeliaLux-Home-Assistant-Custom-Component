import logging
from homeassistant.components.light import (
    LightEntity,
    ColorMode,
)
from datetime import timedelta
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify
from .const import DOMAIN, CONF_UPDATE_INTERVAL

_LOGGER = logging.getLogger(__name__)

async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
):
    """Set up the Juwel Helialux light platform."""
    coordinator = hass.data[DOMAIN][entry.entry_id]
    update_interval = entry.data.get(CONF_UPDATE_INTERVAL, 1)
    coordinator.update_interval = timedelta(seconds=15)

    _LOGGER.debug("Coordinator contents: %s", dir(coordinator))

    if not hasattr(coordinator, "helialux"):
        _LOGGER.error("Coordinator is missing the 'helialux' attribute!")
        return

    _LOGGER.debug("Coordinator initial data: %s", coordinator.data)

    tank_name = entry.title
    async_add_entities([JuwelHelialuxLight(coordinator, tank_name)])


class JuwelHelialuxLight(CoordinatorEntity, LightEntity):
    """Representation of a Juwel Helialux Light in Home Assistant."""

    def __init__(self, coordinator, tank_name):
        """Initialize the light entity."""
        super().__init__(coordinator)
        self._controller = coordinator.helialux
        tank_slug = slugify(tank_name)
        self._attr_unique_id = f"{tank_slug}_light"
        self.entity_id = f"light.{self._attr_unique_id}"
        self._attr_has_entity_name = True 
        self._attr_translation_key = "light_name"
        self._attr_supported_color_modes = {ColorMode.RGBW}
        self._attr_color_mode = ColorMode.RGBW
        self._last_nonzero = self.rgbw_color if self.is_on else None
        self._attr_device_info = coordinator.device_info  # CORRECT


    @property
    def is_on(self):
        """Return true if light is on (any RGBW value is greater than 0)."""
        if not self.coordinator.data:
            return False
        raw_red = self.coordinator.data.get("red", 0)
        raw_green = self.coordinator.data.get("green", 0)
        raw_blue = self.coordinator.data.get("blue", 0)
        raw_white = self.coordinator.data.get("white", 0)

        return raw_red > 0 or raw_green > 0 or raw_blue > 0 or raw_white > 0

    @property
    def rgbw_color(self):
        """Return RGBW color values converted to Home Assistant's scale (0-255)."""
        if not self.coordinator.data:
            return (0, 0, 0, 0)
        raw_red = self.coordinator.data.get("red", 0)
        raw_green = self.coordinator.data.get("green", 0)
        raw_blue = self.coordinator.data.get("blue", 0)
        raw_white = self.coordinator.data.get("white", 0)

        # If the light is off (all values are 0), return black
        if raw_red == 0 and raw_green == 0 and raw_blue == 0 and raw_white == 0:
            return (0, 0, 0, 0)

        # Convert from 0-100 scale to 0-255
        converted_red = round(raw_red * 255 / 100)
        converted_green = round(raw_green * 255 / 100)
        converted_blue = round(raw_blue * 255 / 100)
        converted_white = round(raw_white * 255 / 100)

        return (converted_red, converted_green, converted_blue, converted_white)

    @property
    def brightness(self):
        """Return the brightness of the light, based on the highest RGBW value."""
        if not self.coordinator.data:
            return 0

        raw_red = self.coordinator.data.get("red", 0)
        raw_green = self.coordinator.data.get("green", 0)
        raw_blue = self.coordinator.data.get("blue", 0)
        raw_white = self.coordinator.data.get("white", 0)

        # If the light is off (all values are 0), return brightness 0
        if raw_red == 0 and raw_green == 0 and raw_blue == 0 and raw_white == 0:
            return 0

        return max(self.rgbw_color)

    @callback
    def _handle_coordinator_update(self):
        if self.is_on:
            self._last_nonzero = self.rgbw_color
        super()._handle_coordinator_update()

    async def async_turn_on(self, **kwargs):
        """Preserve existing color/brightness unless explicitly changed."""
        async def command():
            previous = self.rgbw_color if self.is_on else self._last_nonzero
            rgbw = resolve_rgbw(previous, kwargs.get("rgbw_color"), kwargs.get("brightness"))
            duration = self.coordinator.simulation_minutes("manual_color_simulation_duration")
            red, green, blue, white = (round(value * 100 / 255) for value in rgbw)
            await self._controller.start_manual_color_simulation(duration)
            await self._controller.set_manual_color(white, blue, green, red)

        await self.coordinator.async_execute_command(command)

    async def async_turn_off(self, **kwargs):
        """Turn off the light for the configured manual simulation duration."""
        async def command():
            if self.is_on:
                self._last_nonzero = self.rgbw_color
            duration = self.coordinator.simulation_minutes("manual_color_simulation_duration")
            await self._controller.start_manual_color_simulation(duration)
            await self._controller.set_manual_color(0, 0, 0, 0)

        await self.coordinator.async_execute_command(command)


def resolve_rgbw(previous, requested_color=None, brightness=None):
    """Scale RGBW channels to the requested peak, retaining their ratios."""
    color = requested_color if requested_color is not None else previous
    if color is None:
        color = (255, 255, 255, 255)
    color = tuple(max(0, min(255, value)) for value in color)
    peak = max(color)
    if peak == 0:
        return (0, 0, 0, 0)
    if brightness is None:
        brightness = max(previous) if previous and requested_color is not None else peak
    brightness = max(0, min(255, brightness))
    return tuple(round(value * brightness / peak) for value in color)
