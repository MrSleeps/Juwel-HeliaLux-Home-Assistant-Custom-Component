import logging
from datetime import timedelta
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from aiohttp import ClientError
from .const import DOMAIN, CONF_TANK_HOST, CONF_TANK_NAME, CONF_TANK_PROTOCOL, CONF_UPDATE_INTERVAL
from .pyhelialux.pyHelialux import Controller as Helialux, HelialuxError
from homeassistant.exceptions import HomeAssistantError
import asyncio
from homeassistant.util import slugify

_LOGGER = logging.getLogger(__name__)

class JuwelHelialuxCoordinator(DataUpdateCoordinator):
    """Class to manage fetching data from the Juwel Helialux device."""

    def __init__(self, hass, tank_host, tank_protocol, tank_name, update_interval):
        super().__init__(
            hass,
            _LOGGER,
            name="Juwel Helialux Sensor",
            update_interval=timedelta(minutes=update_interval),
        )
        self.tank_host = tank_host
        self.tank_protocol = tank_protocol
        self.tank_name = tank_name  # Store original name
        self.tank_slug = slugify(tank_name)  # Store slugified version
        self._io_lock = asyncio.Lock()
        self._command_lock = asyncio.Lock()
        # Persistent number entities restore their values here, independent of
        # entity IDs and the replaceable controller data snapshot.
        self.simulation_settings = {
            "manual_color_simulation_duration": 12.0,
            "manual_daytime_simulation_duration": 1.0,
            "daytime_simulation_position": 12.0,
        }
        _LOGGER.debug("Initializing Coordinator - Tank Name: %s, Tank Slug: %s", tank_name, self.tank_slug)

        url = f"{self.tank_protocol}://{self.tank_host}"
        self.helialux = Helialux(url)
        self.data = {}  
        
        # Set default device info - use tank_slug for identifiers, tank_name for display
        self.device_info = {
            "identifiers": {(DOMAIN, self.tank_slug)},  # Use slug for identifier
            "name": tank_name,  # Use original name for display (NOT "tank_name" string!)
            "manufacturer": "Juwel",
            "model": "Helialux",
            "sw_version": "Unknown",
            "hw_version": "Unknown",
            "configuration_url": url,
            "connections": set(),
        }
        _LOGGER.debug("Device info created with name: %s", tank_name)

    def simulation_minutes(self, key):
        """Return a stored simulation setting in minutes."""
        minutes = int(self.simulation_settings[key] * 60)
        minimum = 0 if key == "daytime_simulation_position" else 1
        return max(minimum, min(1440, minutes))

    async def async_execute_command(self, command, *, settle=0.5):
        """Serialize commands with polling and read back device state."""
        async with self._command_lock:
            try:
                async with self._io_lock:
                    await command()
                    if settle:
                        await asyncio.sleep(settle)
            except HelialuxError as err:
                raise HomeAssistantError(str(err)) from err
            # Do not hold the I/O lock here: the refresh needs it too.
            await self.async_refresh()
            if not self.last_update_success:
                raise HomeAssistantError(
                    "Controller accepted the command, but its state could not be read back"
                )

    async def async_config_entry_first_refresh(self):
        """Fetch initial data and store device info."""
        await self.async_refresh()

        async with self._io_lock:
            device_info = await self.helialux.device_info()
        _LOGGER.debug("Fetched device info: %s", device_info)

        if device_info:
            self.device_info.update({
                "sw_version": device_info.get("firmware_version", "Unknown"),
                "hw_version": device_info.get("hardware_version", "Unknown"),
                "model": device_info.get("device_type", "Helialux"),
            })

    @property
    def profiles_available(self):
        """Whether the latest successful status update also read profiles."""
        return self.last_update_success and bool(
            (self.data or {}).get("profiles_available", False)
        )

    async def _async_update_data(self):
        """Update lighting status; retain cached profiles on isolated failure."""
        async with self._io_lock:
            try:
                status_data = await self.helialux.get_status()
            except (HelialuxError, ClientError, OSError) as err:
                raise UpdateFailed(f"{self.tank_host}: status request failed: {err!r}") from err

            # Never publish zero/off defaults on a failed or incomplete read.
            # The coordinator retains its previous data when UpdateFailed is raised.
            if (
                not isinstance(status_data, dict)
                or any(
                    type(status_data.get(key)) is not int
                    or not 0 <= status_data[key] <= 100
                    for key in ("currentWhite", "currentBlue", "currentGreen", "currentRed")
                )
                or any(
                    status_data.get(key) not in ("On", "Off")
                    for key in ("manualColorSimulationEnabled", "manualDaytimeSimulationEnabled")
                )
            ):
                raise UpdateFailed(f"{self.tank_host}: no usable lighting status")

            # Fetch profiles only after a valid status response. This is a
            # separate endpoint: a failure must not disable light control.
            profile_error = None
            try:
                profile_data = await self.helialux.get_profiles()
                if (
                    not isinstance(profile_data, dict)
                    or not isinstance(profile_data.get("available_profiles"), list)
                    or not isinstance(profile_data.get("full_profile_names"), list)
                    or len(profile_data["available_profiles"]) != len(profile_data["full_profile_names"])
                    or not all(
                        isinstance(name, str)
                        for key in ("available_profiles", "full_profile_names")
                        for name in profile_data[key]
                    )
                ):
                    raise HelialuxError("No usable profile list")
            except (HelialuxError, ClientError, OSError) as err:
                profile_error = err

        previous = self.data or {}
        if profile_error is not None:
            if previous.get("profiles_available") is not False:
                _LOGGER.warning("Could not fetch profiles from %s: %r", self.tank_host, profile_error)
            profile_data = {
                "available_profiles": previous.get("available_profiles", []),
                "full_profile_names": previous.get("full_profile_names", []),
            }
        elif previous.get("profiles_available") is False:
            _LOGGER.info("Profile list recovered from %s", self.tank_host)

        merged_data = {
            "current_profile": status_data.get("currentProfile", "offline"),
            "device_time": status_data.get("deviceTime", "00:00"),
            "white": status_data["currentWhite"],
            "blue": status_data["currentBlue"],
            "green": status_data["currentGreen"],
            "red": status_data["currentRed"],
            "manualColorSimulationEnabled": status_data["manualColorSimulationEnabled"],
            "manualDaytimeSimulationEnabled": status_data["manualDaytimeSimulationEnabled"],
            "available_profiles": profile_data["available_profiles"],
            "full_profile_names": profile_data["full_profile_names"],
            "profiles_available": profile_error is None,
        }
        _LOGGER.debug("Merged data: %s", merged_data)
        return merged_data
