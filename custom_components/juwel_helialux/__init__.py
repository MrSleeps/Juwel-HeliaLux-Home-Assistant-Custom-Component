from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from .coordinator import JuwelHelialuxCoordinator 
from .const import (
    DOMAIN,
    CONF_TANK_HOST,
    CONF_TANK_PROTOCOL,
    CONF_UPDATE_INTERVAL_SECONDS,
    DEFAULT_UPDATE_INTERVAL_SECONDS,
)
from homeassistant.util import slugify
import logging

_LOGGER = logging.getLogger(__name__)

def _poll_seconds(entry: ConfigEntry) -> int:
    """Poll interval in seconds.

    entry.data is checked first because the options flow mirrors the submitted
    values into it with async_update_entry() before async_create_entry() stores
    them as options. That first write already notifies the update listener, so
    reading the options first would reload with the previous value.
    """
    seconds = entry.data.get(
        CONF_UPDATE_INTERVAL_SECONDS,
        entry.options.get(CONF_UPDATE_INTERVAL_SECONDS, DEFAULT_UPDATE_INTERVAL_SECONDS),
    )
    return int(seconds)


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the entry so a changed poll interval takes effect at once."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_setup(hass, config):
    """Set up the Juwel Helialux integration."""
    hass.data.setdefault(DOMAIN, {})
    _LOGGER.debug("Juwel Helialux integration initialized")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up a config entry for the Juwel Helialux integration."""
    _LOGGER.debug("Setting up config entry: %s", entry.entry_id)

    hass.data.setdefault(DOMAIN, {})

    tank_name = entry.data.get("tank_name", "Default Tank")
    tank_host = entry.data[CONF_TANK_HOST]
    tank_protocol = entry.data.get(CONF_TANK_PROTOCOL, "http")
    update_interval_seconds = _poll_seconds(entry)

    _LOGGER.debug(f"Config entry tank_name: {tank_name}")
    _LOGGER.debug(f"Config entry data: {entry.data}")

    # Create the coordinator - pass the actual tank_name
    coordinator = JuwelHelialuxCoordinator(
        hass, tank_host, tank_protocol, tank_name, update_interval_seconds
    )
    await coordinator.async_config_entry_first_refresh()
    hass.data[DOMAIN][entry.entry_id] = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    _LOGGER.debug("Forwarding setup for platforms")
    try:
        await hass.config_entries.async_forward_entry_setups(
            entry, ["sensor", "light", "select", "binary_sensor", "number", "switch"]
        )
        _LOGGER.debug("Platform setup forwarded successfully.")
    except Exception as e:
        _LOGGER.error("Error forwarding platform setup: %s", e)

    return True


async def async_unload_entry(hass, entry):
    """Handle removal of a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(
        entry, ["sensor", "light", "select", "binary_sensor", "number", "switch"]
    )

    if unload_ok:
        coordinator = hass.data[DOMAIN].pop(entry.entry_id, None)
        if coordinator is not None:
            # Without this every reload leaks the aiohttp session and Home
            # Assistant logs "Unclosed client session".
            await coordinator.helialux.close()
        _LOGGER.debug("Config entry unloaded and coordinator removed")
    else:
        _LOGGER.warning("Failed to unload some platforms for config entry: %s", entry.entry_id)

    return unload_ok