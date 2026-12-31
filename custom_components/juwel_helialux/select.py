import logging
from homeassistant.components.select import SelectEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.helpers.entity import EntityCategory
from homeassistant.util import slugify
from .const import DOMAIN, CONF_TANK_NAME

_LOGGER = logging.getLogger(__name__)

async def async_setup_entry(hass, config_entry, async_add_entities):
    """Set up the Juwel Helialux select platform."""
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    tank_name = config_entry.data[CONF_TANK_NAME]
    profile_select = JuwelHelialuxProfileSelect(coordinator, tank_name)
    _LOGGER.debug("Created Profile Select entity: %s", profile_select)
    async_add_entities([profile_select])

class JuwelHelialuxProfileSelect(CoordinatorEntity, SelectEntity):
    """Select entity to allow choosing a profile from the Helialux controller."""

    def __init__(self, coordinator, tank_name):
        """Initialize the select entity."""
        super().__init__(coordinator)
        tank_slug = slugify(tank_name)
        self._attr_unique_id = f"{tank_slug}_profile_select"
        self._attr_icon = "mdi:format-list-bulleted"
        self._attr_entity_category = EntityCategory.CONFIG
        self._attr_options = []
        self._current_profile = None
        self._attr_has_entity_name = True 
        self._attr_translation_key = "profile"
        self._attr_device_info = coordinator.device_info  # CORRECT
        _LOGGER.debug("Device info for select entity %s: %s", self._attr_unique_id, self._attr_device_info)

    @property
    def available(self):
        """Do not offer a stale profile list as a writable selection."""
        return super().available and self.coordinator.profiles_available

    @property
    def options(self):
        """Return available profile options (clean names for display)."""
        return self.coordinator.data.get("available_profiles", [])

    @property
    def current_option(self):
        """Return the currently selected profile (clean name)."""
        return self.coordinator.data.get("current_profile", "offline")

    async def async_select_option(self, option: str):
        """Change the profile and read back controller state."""
        async def command():
            if not self.coordinator.profiles_available:
                raise HomeAssistantError("The controller profile list is unavailable")
            # Names or slot order may have changed on the controller since
            # the cached list was fetched. Validate before sending a command.
            self.coordinator.invalidate_profiles()
            profiles = await self.coordinator.async_read_profiles()
            clean_names = profiles["available_profiles"]
            full_names = profiles["full_profile_names"]
            if option not in clean_names or len(clean_names) != len(full_names):
                raise HomeAssistantError(f"Invalid or unavailable profile: {option}")
            full_name = full_names[clean_names.index(option)]
            await self.coordinator.helialux.set_profile(full_name, option)

        await self.coordinator.async_execute_command(command)

    async def async_added_to_hass(self):
        """Ensure options are updated when the entity is added."""
        await super().async_added_to_hass()
        self._update_options()
        self.async_write_ha_state()

    def _handle_coordinator_update(self):
        """Ensure Home Assistant doesn't reset the profile."""
        new_profile = self.coordinator.data.get("current_profile", "offline")
        
        if new_profile != self.current_option:
            _LOGGER.debug(f"Fixing HA state: {self.current_option} -> {new_profile}")
            self._attr_current_option = new_profile
            self.async_write_ha_state()

        self._update_options()
        super()._handle_coordinator_update()

    def _update_options(self):
        """Update the available profile options."""
        new_options = self.coordinator.data.get("available_profiles", [])
        if new_options != self._attr_options:
            self._attr_options = new_options
            self.async_write_ha_state()