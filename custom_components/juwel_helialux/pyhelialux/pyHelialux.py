# Original pyHelialux by moretea (https://github.com/moretea/pyHelialux)
# Updated to work with Home Assistant by MrSleeps (https://github.com/MrSleeps/pyHelialuxHomeAssistant)

import ast
import aiohttp
import asyncio
import logging
import re

_LOGGER = logging.getLogger(__name__)

# Code added by @gehrausundspiel
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=10)

# Only parse literal assignments; never execute the controller's JavaScript.
_STRING = r"""(?:'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")"""
_VALUE = rf"(?:{_STRING}|\d+)"
STATUS_VARS_REGEX = re.compile(
    rf"(?<![\w$])(?P<name>[a-zA-Z_$][\w$]*)\s*=\s*"
    rf"(?P<value>{_VALUE}|\[\s*(?:{_VALUE}\s*(?:,\s*{_VALUE}\s*)*,?\s*)?\])\s*;"
)


class HelialuxError(RuntimeError):
    """Controller communication or response error."""


class Controller:
    """Base Representation of a HeliaLux SmartController"""

    def __init__(self, url):
        self._url = url
        self._session = None  # Initialize the session as None

    async def _get_session(self):
        """Create or reuse an aiohttp session."""
        if self._session is None or self._session.closed:
            # Code added by @gehrausundspiel
            self._session = aiohttp.ClientSession(timeout=REQUEST_TIMEOUT)
        return self._session

    # Code added by @gehrausundspiel
    async def close(self):
        """Close the underlying aiohttp session, if open."""
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None    

    def nr_mins_to_formatted(self,duration):
        """Take a duration in minutes, and return an HH:MM formatted string."""
        hours = int(duration / 60)
        minutes = duration % 60
        return "%02d:%02d" % (hours, minutes)

    def normalize_brightness(self, val):
        """Normalize brightness from HA's 0-255 to Helialux's 0-100 scale."""
        # Remove any existing normalization
        if val > 100:  # If value is already in 0-255 range
            return min(100, max(0, round((val / 255) * 100)))
        return min(100, max(0, round(val)))  # If value is already in 0-100 range

    def parse_devvars(self,string):
        try:
            # Extract the 'info' array using regex
            match = re.search(r"info\s*=\s*\[([^\]]+)\];", string)
            if match:
                # Extract and clean values inside brackets
                info_str = match.group(1)
                info = [item.strip().strip("'") for item in info_str.split(",")]
                return {"info": info}
            else:
                _LOGGER.error("info array not found in devvars.js")
                return {}
        except Exception as e:
            _LOGGER.error(f"Error parsing devvars.js: {e}")
            return {}
        
    def parse_status_vars(self,status_vars):
        """Extract the variables and their values from a minimal javascript file."""
        output = {}
        for match in STATUS_VARS_REGEX.finditer(status_vars):
            try:
                value = match["value"]
                def parse_literal(token):
                    return int(token) if token.isdecimal() else ast.literal_eval(token)

                output[match["name"]] = (
                    [parse_literal(token) for token in re.findall(_VALUE, value)]
                    if value.startswith("[")
                    else parse_literal(value)
                )
            except (ValueError, SyntaxError) as err:
                raise HelialuxError(f"Invalid controller variable: {match['name']}") from err
        return output

    async def _read_vars(self, filename):
        """Fetch a read-only endpoint, preserving the failure reason."""
        session = await self._get_session()
        url = f"{self._url}/{filename}"
        try:
            async with session.get(url) as response:
                if response.status != 200:
                    raise HelialuxError(f"{filename}: HTTP {response.status}")
                content = await response.text()
                if not content.strip():
                    raise HelialuxError(f"{filename}: empty response")
                return content
        except asyncio.TimeoutError as err:
            raise HelialuxError(f"{filename}: request timed out") from err
        except (aiohttp.ClientError, OSError, UnicodeError) as err:
            raise HelialuxError(f"{filename}: {type(err).__name__}: {err}") from err

    async def _statusvars(self):
        """Fetch statusvars.js asynchronously."""
        return await self._read_vars("statusvars.js")

    async def _wpvars(self):
        """Fetch wpvars.js asynchronously."""
        return await self._read_vars("wpvars.js")

    async def _fetch_vars(self, filename):
        """Generic function to fetch and parse a JavaScript-based variable file."""
        session = await self._get_session()
        url = f"{self._url}/{filename}"
        try:
            async with session.get(url) as response:
                if response.status == 200:
                    content = await response.text()
                    _LOGGER.debug(f"Raw {filename} content: {content}")  # Log raw file contents
                    return content  # Do not parse, just return raw text
                else:
                    _LOGGER.error(f"Failed to fetch {filename}: {response.status}")
                    return None
        except Exception as e:
            _LOGGER.error(f"Error fetching {filename}: {e}")
            return None

    async def get_status(self):
        """Fetch the current status from the controller."""
        statusvars_text = await self._statusvars()
        _LOGGER.debug("Raw statusvars.js text: %s", statusvars_text)

        if statusvars_text:
            statusvars = self.parse_status_vars(statusvars_text)
            _LOGGER.debug("Parsed statusvars: %s", statusvars)

            brightness = statusvars.get("brightness")
            if (
                not isinstance(brightness, list)
                or len(brightness) < 4
                or any(type(value) is not int or not 0 <= value <= 100 for value in brightness[:4])
                or any(statusvars.get(key) not in (0, 1) for key in ("csimact", "tsimact"))
                or type(statusvars.get("tsimtime")) is not int
            ):
                raise HelialuxError("Invalid controller status response")

            return {
                "currentProfile": statusvars.get("profile", "offline"),  # Use .get() to avoid KeyError
                "currentWhite": statusvars["brightness"][0],
                "currentBlue": statusvars["brightness"][1],
                "currentGreen": statusvars["brightness"][2],
                "currentRed": statusvars["brightness"][3],
                "manualColorSimulationEnabled": "On" if statusvars["csimact"] == 1 else "Off",
                "manualDaytimeSimulationEnabled": "On" if statusvars["tsimact"] == 1 else "Off",
                "deviceTime": self.nr_mins_to_formatted(statusvars["tsimtime"]),
            }
        else:
            return None

    async def get_profiles(self):
        """Fetch the profile information from the controller."""
        wpvars_text = await self._wpvars()
        _LOGGER.debug("Raw wpvars.js text: %s", wpvars_text)

        if wpvars_text:
            wpvars = self.parse_status_vars(wpvars_text)
            _LOGGER.debug("Parsed wpvars: %s", wpvars)

            # Clean profile names (without prefixes) for display
            clean_profile_names = wpvars.get("profnames")
            if not isinstance(clean_profile_names, list) or not all(
                isinstance(name, str) for name in clean_profile_names
            ):
                raise HelialuxError("Invalid controller profile response")
            # Full profile names (with prefixes) for device communication
            full_profile_names = [f"P{i+1} | {name}" for i, name in enumerate(clean_profile_names)]
            profile_selection = wpvars.get("profsel", [])
            if not isinstance(profile_selection, list):
                raise HelialuxError("Invalid controller profile selection")

            # Debug the profile names
            _LOGGER.debug("Clean profile names: %s", clean_profile_names)
            _LOGGER.debug("Full profile names: %s", full_profile_names)
            _LOGGER.debug("Profile selection: %s", profile_selection)

            # Map clean profile names to their selection status
            profiles = {name: bool(selection) for name, selection in zip(clean_profile_names, profile_selection)}
            _LOGGER.debug(f"Profile names with selection status: {profiles}")

            return {
                "available_profiles": clean_profile_names,  # Clean names for display
                "full_profile_names": full_profile_names,   # Full names for device communication
                "current_profile": next(
                    (name for name, selected in profiles.items() if selected), "offline"
                ),  # Return the current active profile, default to 'offline'
            }
        else:
            return None

    async def device_info(self):
        """Fetch and return device hardware information."""
        devvars_text = await self._fetch_vars("devvars.js")
        _LOGGER.debug(f"Raw devvars.js content: {devvars_text}")  # Debug log
        try:
            statusvars_text = await self._statusvars()
        except HelialuxError as err:
            _LOGGER.debug("Could not fetch optional device status metadata: %s", err)
            statusvars_text = None
        _LOGGER.debug(f"Raw statusvars.js content: {statusvars_text}")  # Debug log

        if not devvars_text:
            _LOGGER.error("Failed to retrieve devvars.js content.")
            return {}

        parsed_devvars = self.parse_devvars(devvars_text)
        parsed_statusvars = self.parse_status_vars(statusvars_text) if statusvars_text else {}
        _LOGGER.debug(f"Parsed devvars.js: {parsed_devvars}")  # Debug log

        if "info" not in parsed_devvars:
            _LOGGER.error("Missing key in parsed data: 'info'")
            return {}

        try:
            device_type = f"{parsed_devvars['info'][0]} {parsed_statusvars.get('lamp', 'Unknown')}"
            device_info = {
                "device_type": device_type if len(parsed_devvars["info"]) > 0 else "Unknown",
                "hardware_version": parsed_devvars["info"][1].lstrip('V') if len(parsed_devvars["info"]) > 1 else "Unknown",
                "firmware_version": parsed_devvars["info"][2].lstrip('V') if len(parsed_devvars["info"]) > 2 else "Unknown",
                "ip_address": parsed_devvars["info"][3] if len(parsed_devvars["info"]) > 3 else "Unknown",
                "mac_address": parsed_devvars["info"][4] if len(parsed_devvars["info"]) > 4 else "Unknown",
                "light_channels": parsed_statusvars.get("lamp", "Unknown"),
            }
            _LOGGER.debug(f"Device info: {device_info}")  # Debug log
            return device_info
        except KeyError as e:
            _LOGGER.error(f"Missing key in parsed data: {e}")
            return {}

    async def _post_command(self, path, data, operation, *, headers=None):
        """Send a command and report transport and HTTP errors to the caller."""
        try:
            session = await self._get_session()
            async with session.post(
                f"{self._url}/{path}", data=data, headers=headers
            ) as response:
                await response.text()
                if response.status != 200:
                    raise HelialuxError(f"{operation}: HTTP {response.status}")
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as err:
            raise HelialuxError(f"{operation}: {err}") from err

    async def set_manual_color(self, white, blue, green, red):
        """Set manual color using the controller's 0–100 channel scale."""
        params = {
            "action": 10,
            "ch1": min(100, max(0, round(white))),
            "ch2": min(100, max(0, round(blue))),
            "ch3": min(100, max(0, round(green))),
            "ch4": min(100, max(0, round(red))),
        }
        await self._post_command("stat", params, "Set manual color")

    async def start_manual_color_simulation(self, duration=60):
        """Start manual color simulation."""
        await self._post_command(
            "stat", {"action": 14, "cswi": "true", "ctime": self.nr_mins_to_formatted(duration)},
            "Start manual color simulation",
        )

    async def stop_manual_color_simulation(self):
        """Stop manual color simulation and reset manual color."""
        await self._post_command(
            "stat", {"action": 14, "cswi": "false"}, "Stop manual color simulation"
        )
        await self._post_command("stat", {"action": 10}, "Reset manual color")

    async def set_profile(self, profile_name, friendly_profile_name):
        """Set the selected profile for every day, preserving existing behavior."""
        data = {"key": "BU", **{f"s{i}": profile_name for i in range(7)}}
        await self._post_command(
            "week.html", data, "Set profile",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        return True

    async def start_manual_daytime_simulation(self, target_minutes, duration="01:00"):
        """Start daytime simulation at a specified time and duration."""
        await self._post_command(
            "stat", {
                "action": 12, "ch5": target_minutes, "tswi": "true",
                "ttime": duration, "cswi": "false", "ctime": "01:00", "pwdWarn": 0,
            }, "Start daytime simulation",
        )

    async def update_daytime_simulation_position(self, target_minutes, duration="01:00"):
        """Update the position using the same controller command as start."""
        await self.start_manual_daytime_simulation(target_minutes, duration)

    async def stop_manual_daytime_simulation(self):
        """Stop daytime simulation."""
        await self._post_command(
            "stat", {
                "action": 12, "tswi": "false", "ttime": "01:00",
                "cswi": "false", "ctime": "01:00", "pwdWarn": 0,
            }, "Stop daytime simulation",
        )
