"""Offline regression tests for controller commands and entity behavior.

These use small HA interface doubles rather than a real HA runtime. The
controller protocol is simulated; no aquarium is contacted.
"""
import asyncio
import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "juwel_helialux"


class HomeAssistantError(Exception):
    pass


class UpdateFailed(Exception):
    pass


class Coordinator:
    def __init__(self, hass, logger, name, update_interval):
        self.hass = hass
        self.update_interval = update_interval
        self.last_update_success = True
        self.listeners = []

    async def async_refresh(self):
        try:
            self.data = await self._async_update_data()
        except UpdateFailed:
            self.last_update_success = False
        else:
            self.last_update_success = True
        for listener in self.listeners:
            listener()


class CoordinatorEntity:
    def __init__(self, coordinator):
        self.coordinator = coordinator
        self.subscribed = False
        self.reported_states = []

    @property
    def available(self):
        return self.coordinator.last_update_success

    async def async_added_to_hass(self):
        self.subscribed = True
        self.coordinator.listeners.append(self._handle_coordinator_update)

    def _handle_coordinator_update(self):
        self.async_write_ha_state()

    def async_write_ha_state(self):
        self.reported_states.append(
            "unavailable" if not self.available else getattr(self, "is_on", None)
        )


class Entity:
    @property
    def available(self):
        return True

    def async_write_ha_state(self):
        pass

    async def async_added_to_hass(self):
        pass


class Store:
    def __init__(self, *args):
        self.value = None

    async def async_load(self):
        return self.value

    async def async_save(self, value):
        self.value = value


def module(name, **attrs):
    result = types.ModuleType(name)
    result.__dict__.update(attrs)
    return result


# Load integration modules under an independent package without executing the
# real Home Assistant integration bootstrap. Keep doubles isolated from other
# suites via patch.dict.
package = module("_helialux_test", __path__=[str(ROOT)])
doubles = {
    "_helialux_test": package,
    "homeassistant": module("homeassistant", __path__=[]),
    "homeassistant.components": module("homeassistant.components", __path__=[]),
    "homeassistant.components.binary_sensor": module("homeassistant.components.binary_sensor", BinarySensorEntity=Entity),
    "homeassistant.components.light": module("homeassistant.components.light", LightEntity=Entity, ColorMode=types.SimpleNamespace(RGBW="rgbw")),
    "homeassistant.components.number": module("homeassistant.components.number", NumberEntity=Entity),
    "homeassistant.components.switch": module("homeassistant.components.switch", SwitchEntity=Entity),
    "homeassistant.components.select": module("homeassistant.components.select", SelectEntity=Entity),
    "homeassistant.components.sensor": module("homeassistant.components.sensor", SensorEntity=Entity, SensorStateClass=types.SimpleNamespace(MEASUREMENT="measurement"), SensorEntityDescription=lambda **kw: kw),
    "homeassistant.helpers": module("homeassistant.helpers", __path__=[]),
    "homeassistant.helpers.update_coordinator": module("homeassistant.helpers.update_coordinator", DataUpdateCoordinator=Coordinator, CoordinatorEntity=CoordinatorEntity, UpdateFailed=UpdateFailed),
    "homeassistant.helpers.entity_platform": module("homeassistant.helpers.entity_platform", AddEntitiesCallback=object),
    "homeassistant.helpers.entity": module("homeassistant.helpers.entity", EntityCategory=types.SimpleNamespace(CONFIG="config")),
    "homeassistant.helpers.device_registry": module("homeassistant.helpers.device_registry", DeviceInfo=dict),
    "homeassistant.helpers.storage": module("homeassistant.helpers.storage", Store=Store),
    "homeassistant.exceptions": module("homeassistant.exceptions", HomeAssistantError=HomeAssistantError),
    "homeassistant.config_entries": module("homeassistant.config_entries", ConfigEntry=object),
    "homeassistant.core": module("homeassistant.core", HomeAssistant=object, callback=lambda f: f),
    "homeassistant.const": module("homeassistant.const", UnitOfTime=types.SimpleNamespace(HOURS="h")),
    "homeassistant.util": module("homeassistant.util", slugify=lambda name: name.lower().replace(" ", "_")),
}

with patch.dict(sys.modules, doubles):
    client = importlib.import_module("_helialux_test.pyhelialux.pyHelialux")
    coordinator = importlib.import_module("_helialux_test.coordinator")
    light = importlib.import_module("_helialux_test.light")
    switch = importlib.import_module("_helialux_test.switch")
    number = importlib.import_module("_helialux_test.number")
    sensor = importlib.import_module("_helialux_test.sensor")
    binary_sensor = importlib.import_module("_helialux_test.binary_sensor")
    select = importlib.import_module("_helialux_test.select")
    integration = importlib.import_module("_helialux_test.__init__")


class Response:
    def __init__(self, status):
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def text(self):
        return ""


class Session:
    closed = False

    def __init__(self, status=200):
        self.status = status
        self.requests = []

    def post(self, url, **kwargs):
        self.requests.append((url, kwargs))
        return Response(self.status)


class ClientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.controller = client.Controller("http://mock")

    async def test_every_command_reports_http_failure(self):
        self.controller._session = Session(503)
        cases = [
            ("set_manual_color", (10, 20, 30, 40)),
            ("start_manual_color_simulation", (60,)),
            ("stop_manual_color_simulation", ()),
            ("start_manual_daytime_simulation", (300,)),
            ("update_daytime_simulation_position", (300,)),
            ("stop_manual_daytime_simulation", ()),
            ("set_profile", ("P1 | Day", "Day")),
        ]
        for method, args in cases:
            with self.subTest(method=method), self.assertRaisesRegex(client.HelialuxError, "HTTP 503"):
                await getattr(self.controller, method)(*args)

    async def test_command_network_failure(self):
        session = Session()
        def fail(*args, **kwargs):
            raise OSError("offline")
        session.post = fail
        self.controller._session = session
        with self.assertRaisesRegex(client.HelialuxError, "offline"):
            await self.controller.set_manual_color(1, 2, 3, 4)

    async def test_payload_order_and_profile_schedule_unchanged(self):
        self.controller._session = Session()
        await self.controller.set_manual_color(11, 22, 33, 44)
        await self.controller.start_manual_color_simulation(90)
        await self.controller.set_profile("P2 | Night", "Night")
        self.assertEqual(self.controller._session.requests[0][1]["data"], {"action": 10, "ch1": 11, "ch2": 22, "ch3": 33, "ch4": 44})
        self.assertEqual(self.controller._session.requests[1][1]["data"]["ctime"], "01:30")
        self.assertEqual(self.controller._session.requests[2][1]["data"], {"key": "BU", **{f"s{i}": "P2 | Night" for i in range(7)}})

    def test_literal_parser_preserves_commas_and_trailing_commas(self):
        result = self.controller.parse_status_vars('brightness = [10, 20, 30, 40,]; profnames = ["Day, sunny", "Night",]; empty=[]; t=08;')
        self.assertEqual(result, {"brightness": [10, 20, 30, 40], "profnames": ["Day, sunny", "Night"], "empty": [], "t": 8})

    async def test_invalid_profile_response_is_not_empty_success(self):
        self.controller._wpvars = AsyncMock(return_value="<html>Unexpected</html>")
        with self.assertRaisesRegex(client.HelialuxError, "profile response"):
            await self.controller.get_profiles()

    async def test_read_errors_keep_endpoint_and_transport_reason(self):
        session = Session(503)
        session.get = lambda url: Response(session.status)
        self.controller._session = session
        with self.assertRaisesRegex(client.HelialuxError, "statusvars.js: HTTP 503"):
            await self.controller.get_status()
        session.status = 200
        with self.assertRaisesRegex(client.HelialuxError, "wpvars.js: empty response"):
            await self.controller.get_profiles()
        def fail(url):
            raise asyncio.TimeoutError()
        session.get = fail
        with self.assertRaisesRegex(client.HelialuxError, "statusvars.js: request timed out"):
            await self.controller.get_status()

    async def test_valid_status_and_profile_parsing(self):
        self.controller._statusvars = AsyncMock(return_value="brightness=[1,2,3,4];profile='Day';csimact=1;tsimact=0;tsimtime=90;")
        result = await self.controller.get_status()
        self.assertEqual(result["currentWhite"], 1)
        self.assertEqual(result["currentRed"], 4)
        self.assertEqual(result["deviceTime"], "01:30")
        self.controller._wpvars = AsyncMock(return_value='profnames=["Day, sunny","Night"];profsel=[1,0];')
        self.assertEqual((await self.controller.get_profiles())["full_profile_names"], ["P1 | Day, sunny", "P2 | Night"])

    async def test_invalid_status_response(self):
        self.controller._statusvars = AsyncMock(return_value="brightness=[1,2];")
        with self.assertRaisesRegex(client.HelialuxError, "status response"):
            await self.controller.get_status()


class FakeController:
    def __init__(self):
        self.channels = [0, 0, 0, 0]
        self.manual = False
        self.duration = None
        self.reads = 0
        self.daytime = False
        self.position = None
        self.profile = "Day"

    async def get_status(self):
        self.reads += 1
        return {"currentWhite": self.channels[0], "currentBlue": self.channels[1], "currentGreen": self.channels[2], "currentRed": self.channels[3], "manualColorSimulationEnabled": "On" if self.manual else "Off", "manualDaytimeSimulationEnabled": "On" if self.daytime else "Off", "currentProfile": self.profile}

    async def get_profiles(self):
        return {"available_profiles": ["Day", "Night"], "full_profile_names": ["P1 | Day", "P2 | Night"]}

    async def start_manual_color_simulation(self, duration):
        self.manual = True
        self.duration = duration

    async def set_manual_color(self, *channels):
        self.channels = list(channels)

    async def stop_manual_color_simulation(self):
        self.manual = False

    def nr_mins_to_formatted(self, minutes):
        return f"{minutes // 60:02d}:{minutes % 60:02d}"

    async def start_manual_daytime_simulation(self, target_minutes, duration):
        self.daytime = True
        self.position = target_minutes
        self.duration = duration

    async def update_daytime_simulation_position(self, target_minutes, duration):
        await self.start_manual_daytime_simulation(target_minutes, duration)

    async def stop_manual_daytime_simulation(self):
        self.daytime = False

    async def set_profile(self, full_name, option):
        self.profile = option


class EntityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.coordinator = coordinator.JuwelHelialuxCoordinator(None, "mock", "http", "Tank", 1)
        self.controller = FakeController()
        self.coordinator.helialux = self.controller
        retry_delay = patch.object(coordinator, "STATUS_RETRY_DELAY", 0)
        retry_delay.start()
        self.addCleanup(retry_delay.stop)

    async def test_light_commands_read_back_and_preserve_last_color(self):
        entity = light.JuwelHelialuxLight(self.coordinator, "Tank")
        await entity.async_turn_on(rgbw_color=(255, 0, 0, 0))
        self.assertTrue(entity.is_on)
        await entity.async_turn_on(brightness=128)
        self.assertEqual(self.controller.channels, [0, 0, 0, 50])
        await entity.async_turn_off()
        self.assertFalse(entity.is_on)
        await entity.async_turn_on()
        self.assertEqual(self.controller.channels, [0, 0, 0, 50])

    async def test_failed_command_is_reported_and_not_optimistic(self):
        entity = light.JuwelHelialuxLight(self.coordinator, "Tank")
        self.controller.start_manual_color_simulation = AsyncMock(side_effect=client.HelialuxError("offline"))
        with self.assertRaisesRegex(HomeAssistantError, "offline"):
            await entity.async_turn_on()
        self.assertFalse(entity.is_on)
        self.assertEqual(self.controller.reads, 0)

    async def test_failed_readback_is_reported_after_command(self):
        entity = light.JuwelHelialuxLight(self.coordinator, "Tank")
        self.controller.get_status = AsyncMock(return_value=None)
        with self.assertRaisesRegex(HomeAssistantError, "could not be read back"):
            await entity.async_turn_on(rgbw_color=(255, 0, 0, 0))
        self.assertEqual(self.controller.channels, [0, 0, 0, 100])

    async def test_simulation_does_not_suspend_status_reads(self):
        entity = switch.HelialuxManualColorSimulationSwitch(self.coordinator, "Tank", "tank")
        await entity.async_turn_on()
        self.assertTrue(entity.is_on)
        self.assertEqual(self.controller.duration, 720)
        await self.coordinator.async_refresh()
        self.assertEqual(self.controller.reads, 2)
        await entity.async_turn_off()
        self.assertFalse(entity.is_on)

    async def test_duration_restored_and_used_independent_of_entity_id(self):
        entry = types.SimpleNamespace(entry_id="test", data={})
        helper = number.HelialuxColorSimulationDuration(None, self.coordinator, entry, "Tank", "tank")
        helper.entity_id = "number.renamed"
        helper._store.value = {"value": 1.5}
        await helper.async_added_to_hass()
        await self.coordinator.async_refresh()
        entity = light.JuwelHelialuxLight(self.coordinator, "Tank")
        await entity.async_turn_on()
        self.assertEqual(self.controller.duration, 90)
        with self.assertRaises(HomeAssistantError):
            await helper.async_set_native_value(float("nan"))

    async def test_daytime_simulation_position_and_duration(self):
        self.coordinator.simulation_settings["manual_daytime_simulation_duration"] = 1.5
        self.coordinator.simulation_settings["daytime_simulation_position"] = 8.25
        entity = switch.HelialuxManualDaytimeSimulationSwitch(self.coordinator, "Tank", "tank")
        await entity.async_turn_on()
        self.assertTrue(entity.is_on)
        self.assertEqual((self.controller.position, self.controller.duration), (495, "01:30"))
        entry = types.SimpleNamespace(entry_id="test", data={})
        helper = number.HelialuxDaytimeSimulationPosition(None, self.coordinator, entry, "Tank", "tank")
        await helper.async_set_native_value(9.5)
        self.assertEqual(self.controller.position, 570)
        await entity.async_turn_off()
        self.assertFalse(entity.is_on)

    async def test_profile_reads_back_and_invalid_selection_fails(self):
        await self.coordinator.async_refresh()
        entity = select.JuwelHelialuxProfileSelect(self.coordinator, "Tank")
        await entity.async_select_option("Night")
        self.assertEqual(entity.current_option, "Night")
        with self.assertRaises(HomeAssistantError):
            await entity.async_select_option("Missing")

    async def test_status_outage_retains_last_confirmed_state_and_recovers(self):
        """Reproduce the 20:48 false off/on while simulation stays active."""
        self.controller.channels = [64, 90, 21, 21]
        self.controller.manual = True
        await self.coordinator.async_refresh()
        entity = light.JuwelHelialuxLight(self.coordinator, "Tank")
        sim = switch.HelialuxManualColorSimulationSwitch(self.coordinator, "Tank", "tank")
        binary = binary_sensor.ManualColorSimulationBinarySensor(self.coordinator, "tank")
        binary.name = "Simulation"
        day_sim = switch.HelialuxManualDaytimeSimulationSwitch(self.coordinator, "Tank", "tank")
        profile = select.JuwelHelialuxProfileSelect(self.coordinator, "Tank")
        for e in (entity, sim, binary, day_sim, profile):
            await e.async_added_to_hass()
        original = self.coordinator.data.copy()
        status = await self.controller.get_status()
        profiles = self.controller.get_profiles
        self.controller.get_profiles = AsyncMock(wraps=profiles)
        self.controller.get_status = AsyncMock(side_effect=[None, None, status])

        await self.coordinator.async_refresh()
        self.assertEqual(self.coordinator.data, original)
        self.assertEqual(self.controller.get_profiles.await_count, 0)
        self.assertTrue(self.controller.manual)
        for e in (entity, sim, binary, day_sim, profile):
            self.assertFalse(e.available)
            self.assertEqual(e.reported_states[-1], "unavailable")

        await self.coordinator.async_refresh()
        self.assertTrue(entity.available)
        self.assertTrue(entity.is_on)
        self.assertTrue(sim.is_on)
        self.assertTrue(binary.is_on)
        self.assertTrue(profile.available)
        self.assertEqual(entity.reported_states, ["unavailable", True])
        self.assertEqual(sim.reported_states, ["unavailable", True])

    async def test_single_status_failure_retries_without_unavailability(self):
        self.controller.channels = [64, 90, 21, 21]
        self.controller.manual = True
        await self.coordinator.async_refresh()
        entity = light.JuwelHelialuxLight(self.coordinator, "Tank")
        await entity.async_added_to_hass()
        status = await self.controller.get_status()
        self.controller.get_status = AsyncMock(side_effect=[client.HelialuxError("timeout"), status])
        await self.coordinator.async_refresh()
        self.assertEqual(self.controller.get_status.await_count, 2)
        self.assertTrue(entity.available)
        self.assertEqual(entity.reported_states, [True])

    async def test_profile_cache_expires_and_revalidates_before_selection(self):
        self.controller.get_profiles = AsyncMock(wraps=self.controller.get_profiles)
        with patch.object(coordinator, "monotonic", return_value=100) as clock:
            await self.coordinator.async_refresh()
            await self.coordinator.async_refresh()
            self.assertEqual(self.controller.get_profiles.await_count, 1)
            clock.return_value = 401
            await self.coordinator.async_refresh()
            self.assertEqual(self.controller.get_profiles.await_count, 2)
            self.controller.get_profiles.return_value = {
                "available_profiles": ["Night", "Day"],
                "full_profile_names": ["P1 | Night", "P2 | Day"],
            }
            self.controller.set_profile = AsyncMock(wraps=self.controller.set_profile)
            picker = select.JuwelHelialuxProfileSelect(self.coordinator, "Tank")
            await picker.async_select_option("Night")
            self.controller.set_profile.assert_awaited_once_with("P1 | Night", "Night")
            self.assertEqual(picker.options, ["Night", "Day"])

    async def test_local_number_entities_do_not_poll_on_setup_or_periodically(self):
        entry = types.SimpleNamespace(entry_id="test", data={"tank_name": "Tank"})
        hass = types.SimpleNamespace(data={number.DOMAIN: {"test": self.coordinator}})
        added = []
        def add(entities, update_before_add=False):
            self.assertFalse(update_before_add)
            added.extend(entities)
        await number.async_setup_entry(hass, entry, add)
        self.assertEqual(len(added), 3)
        for entity in added:
            self.assertFalse(entity._attr_should_poll)
            await entity.async_added_to_hass()
        self.assertEqual(self.controller.reads, 0)

    async def test_initial_status_failure_and_invalid_status_do_not_publish_defaults(self):
        for value in (None, {}, {"currentWhite": 12}, client.HelialuxError("malformed")):
            with self.subTest(value=value):
                self.controller.get_status = AsyncMock(
                    side_effect=value if isinstance(value, Exception) else None,
                    return_value=value,
                )
                await self.coordinator.async_refresh()
                self.assertFalse(self.coordinator.last_update_success)
                self.assertEqual(self.coordinator.data, {})

    async def test_local_position_setting_remains_available_offline(self):
        self.controller.daytime = True
        await self.coordinator.async_refresh()
        self.controller.get_status = AsyncMock(return_value=None)
        self.controller.update_daytime_simulation_position = AsyncMock()
        await self.coordinator.async_refresh()
        entry = types.SimpleNamespace(entry_id="test", data={})
        helper = number.HelialuxDaytimeSimulationPosition(None, self.coordinator, entry, "Tank", "tank")
        self.assertTrue(helper.available)
        await helper.async_set_native_value(9.5)
        self.assertEqual(helper.native_value, 9.5)
        self.assertEqual(self.coordinator.simulation_minutes("daytime_simulation_position"), 570)
        self.controller.update_daytime_simulation_position.assert_not_awaited()

    async def test_profile_outage_isolated_and_recovers(self):
        await self.coordinator.async_refresh()
        entity = light.JuwelHelialuxLight(self.coordinator, "Tank")
        profiles = sensor.JuwelHelialuxProfilesSensor(self.coordinator, "Tank", "profiles")
        picker = select.JuwelHelialuxProfileSelect(self.coordinator, "Tank")
        current = sensor.JuwelHelialuxAttributeSensor(self.coordinator, "Tank", "current_profile")
        self.controller.channels = [25, 50, 0, 0]
        self.controller.profile = "Night"
        original_profiles = self.controller.get_profiles
        self.controller.get_profiles = AsyncMock(return_value=None)
        self.coordinator.invalidate_profiles()
        with self.assertLogs(coordinator._LOGGER, level="WARNING") as logs:
            await self.coordinator.async_refresh()
            await self.coordinator.async_refresh()
        self.assertEqual(len(logs.records), 1)
        self.assertTrue(entity.available)
        self.assertTrue(current.available)
        self.assertEqual(current.state, "Night")
        self.assertTrue(entity.is_on)
        self.assertFalse(profiles.available)
        self.assertFalse(picker.available)
        self.assertEqual(picker.options, ["Day", "Night"])
        with self.assertRaisesRegex(HomeAssistantError, "profile list is unavailable"):
            await picker.async_select_option("Day")

        await entity.async_turn_on(brightness=128)
        self.assertTrue(entity.available)
        self.assertEqual(self.controller.channels, [25, 50, 0, 0])
        self.controller.get_profiles = original_profiles
        await self.coordinator.async_refresh()
        self.assertTrue(profiles.available)
        self.assertTrue(picker.available)

    async def test_profile_exception_and_malformed_list_leave_status_available(self):
        self.controller.channels = [10, 20, 30, 40]
        for value in (client.HelialuxError("bad profile"), OSError("timeout"), {}, {"available_profiles": ["Day"], "full_profile_names": []}):
            with self.subTest(value=value):
                self.controller.get_profiles = AsyncMock(
                    side_effect=value if isinstance(value, Exception) else None,
                    return_value=value,
                )
                await self.coordinator.async_refresh()
                self.assertTrue(self.coordinator.last_update_success)
                self.assertFalse(self.coordinator.profiles_available)
                self.assertEqual(self.coordinator.data["red"], 40)

    async def test_combined_sensor_registers_listener(self):
        entity = sensor.JuwelHelialuxSensor(self.coordinator, "Tank")
        entity.name = "Combined Sensor"
        await entity.async_added_to_hass()
        self.assertTrue(entity.subscribed)

    async def test_poll_waits_until_command_finishes(self):
        started, finish = asyncio.Event(), asyncio.Event()
        async def command():
            started.set()
            await finish.wait()
        task = asyncio.create_task(self.coordinator.async_execute_command(command, settle=0))
        await started.wait()
        poll = asyncio.create_task(self.coordinator.async_refresh())
        await asyncio.sleep(0)
        self.assertEqual(self.controller.reads, 0)
        finish.set()
        await asyncio.wait_for(asyncio.gather(task, poll), 1)
        self.assertEqual(self.controller.reads, 2)

    def test_color_only_preserves_brightness_and_black_is_valid(self):
        self.assertEqual(light.resolve_rgbw((128, 0, 0, 0), (0, 255, 0, 0)), (0, 128, 0, 0))
        self.assertEqual(light.resolve_rgbw((128, 0, 0, 0), (0, 0, 0, 0)), (0, 0, 0, 0))


class SetupTests(unittest.IsolatedAsyncioTestCase):
    async def test_configured_interval_and_unload(self):
        for data_interval, options, expected in ((None, {}, 1), (2, {}, 2), (2, {"update_interval": 3}, 3)):
            with self.subTest(data_interval=data_interval, options=options):
                data = {"tank_host": "mock", "tank_name": "Tank"}
                if data_interval is not None:
                    data["update_interval"] = data_interval
                entry = types.SimpleNamespace(entry_id="test", data=data, options=options,
                    async_on_unload=lambda callback: None, add_update_listener=lambda callback: callback)
                hass = types.SimpleNamespace(data={}, config_entries=types.SimpleNamespace(
                    async_forward_entry_setups=AsyncMock(), async_unload_platforms=AsyncMock(return_value=True),
                    async_reload=AsyncMock()))
                with patch.object(coordinator.JuwelHelialuxCoordinator, "async_config_entry_first_refresh", new_callable=AsyncMock):
                    await integration.async_setup_entry(hass, entry)
                active = hass.data[number.DOMAIN]["test"]
                self.assertEqual(active.update_interval.total_seconds(), expected * 60)
                active.helialux.close = AsyncMock()
                await integration.async_reload_entry(hass, entry)
                hass.config_entries.async_reload.assert_awaited_once_with("test")
                await integration.async_unload_entry(hass, entry)
                active.helialux.close.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
