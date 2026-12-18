"""Unit tests for HQPlayerDataUpdateCoordinator."""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
import sys
import types
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
PKG_PATH = ROOT / "custom_components" / "hqplayer"

# Minimal homeassistant stubs
if "homeassistant" not in sys.modules:
    ha_mod = types.ModuleType("homeassistant")
    sys.modules["homeassistant"] = ha_mod

if "homeassistant.core" not in sys.modules:
    ha_core = types.ModuleType("homeassistant.core")

    class HomeAssistant:  # pragma: no cover - stub
        pass

    ha_core.HomeAssistant = HomeAssistant
    sys.modules["homeassistant.core"] = ha_core

if "homeassistant.const" not in sys.modules:
    ha_const = types.ModuleType("homeassistant.const")

    class Platform:
        SELECT = "select"
        NUMBER = "number"
        SENSOR = "sensor"
        BUTTON = "button"

    ha_const.Platform = Platform
    sys.modules["homeassistant.const"] = ha_const

if "homeassistant.helpers" not in sys.modules:
    sys.modules["homeassistant.helpers"] = types.ModuleType("homeassistant.helpers")

if "homeassistant.helpers.update_coordinator" not in sys.modules:
    ha_uc = types.ModuleType("homeassistant.helpers.update_coordinator")

    class UpdateFailed(Exception):
        pass

    class DataUpdateCoordinator:
        def __init__(self, hass, logger, *, name: str, update_interval=None):
            self.hass = hass
            self.logger = logger
            self.name = name
            self.update_interval = update_interval
            self.data = None
            self.last_update_success = True
            self._listeners = []
            self.refresh_calls = 0

        def __class_getitem__(cls, _item):
            return cls

        def async_set_updated_data(self, data) -> None:
            self.data = data
            self.last_update_success = True
            self.async_update_listeners()

        def async_update_listeners(self) -> None:
            for cb in list(self._listeners):
                cb()

        async def async_refresh(self) -> None:
            self.refresh_calls += 1
            try:
                self.data = await self._async_update_data()
                self.last_update_success = True
            except UpdateFailed:
                self.last_update_success = False
            self.async_update_listeners()

        async def async_request_refresh(self) -> None:
            raise AssertionError("async_request_refresh should not be called")

    ha_uc.DataUpdateCoordinator = DataUpdateCoordinator
    ha_uc.UpdateFailed = UpdateFailed
    sys.modules["homeassistant.helpers.update_coordinator"] = ha_uc

# Ensure hqplayer package and submodules are loaded
if "hqplayer" not in sys.modules:
    pkg = types.ModuleType("hqplayer")
    pkg.__path__ = [str(PKG_PATH)]
    sys.modules["hqplayer"] = pkg

if (
    "hqplayer.const" not in sys.modules
    or not hasattr(sys.modules["hqplayer.const"], "DEFAULT_METER_PORT_OFFSET")
    or not hasattr(sys.modules["hqplayer.const"], "DEFAULT_HQPTUNER_PORT")
):
    spec = importlib.util.spec_from_file_location("hqplayer.const", PKG_PATH / "const.py")
    assert spec is not None and spec.loader is not None
    const_mod = importlib.util.module_from_spec(spec)
    sys.modules["hqplayer.const"] = const_mod
    spec.loader.exec_module(const_mod)

for mod_name, file_name in (
    ("hqplayer.api", "api.py"),
    ("hqplayer.meter", "meter.py"),
    ("hqplayer.web_api", "web_api.py"),
    ("hqplayer.coordinator", "coordinator.py"),
):
    if mod_name not in sys.modules:
        spec = importlib.util.spec_from_file_location(mod_name, PKG_PATH / file_name)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = mod
        spec.loader.exec_module(mod)

api_mod = sys.modules["hqplayer.api"]
web_mod = sys.modules["hqplayer.web_api"]
coord_mod = sys.modules["hqplayer.coordinator"]
HQPlayerState = api_mod.HQPlayerState
HQPlayerConnectionError = api_mod.HQPlayerConnectionError
HQPlayerCommandError = api_mod.HQPlayerCommandError
HQPTunerError = web_mod.HQPTunerError
HQPlayerDataUpdateCoordinator = coord_mod.HQPlayerDataUpdateCoordinator


class FakeClient:
    """Fake HQPlayerClient for coordinator unit tests."""

    def __init__(self) -> None:
        self.host = "127.0.0.1"
        self.port = 4321
        self.options_invalidated = 0
        self.disconnected = 0
        self.calls: list[tuple[str, object]] = []
        self.fetch_calls: list[dict[str, object]] = []
        self.state = HQPlayerState(
            state="playing",
            volume=-12.0,
            filter_1x="IIR",
            filter_nx="poly-sinc-gauss-long",
            shaper="LNS15",
            output_mode="PCM",
            matrix_profile="LANDER",
            input_sample_rate="44100",
            input_format="PCM",
            input_bits="16bit",
            output_sample_rate="768000",
            output_format="PCM",
            output_bits="32bit",
            apod=0,
            clips=0,
        )
        self.fail_fetch = False
        self.fail_next_set = False

    def invalidate_options_cache(self) -> None:
        self.options_invalidated += 1

    async def disconnect(self) -> None:
        self.disconnected += 1

    async def fetch_light_state(self, _current, **kwargs):
        self.fetch_calls.append(kwargs)
        if self.fail_fetch:
            raise HQPlayerConnectionError("offline")
        return self.state

    def apply_status_metrics(self, status_el: ET.Element, current):
        return api_mod.HQPlayerClient.apply_status_metrics(
            api_mod.HQPlayerClient("127.0.0.1"), status_el, current
        )

    async def set_filters(self, name_1x=None, name_nx=None) -> None:
        self.calls.append(("set_filters", (name_1x, name_nx)))
        if self.fail_next_set:
            raise HQPlayerCommandError("failed")
        if name_1x is not None:
            self.state = HQPlayerState(**{**self.state.__dict__, "filter_1x": name_1x})
        if name_nx is not None:
            self.state = HQPlayerState(**{**self.state.__dict__, "filter_nx": name_nx})

    async def set_shaper(self, name: str) -> None:
        self.calls.append(("set_shaper", name))
        if self.fail_next_set:
            raise HQPlayerCommandError("failed")
        self.state = HQPlayerState(**{**self.state.__dict__, "shaper": name})

    async def set_matrix_profile(self, name: str) -> None:
        self.calls.append(("set_matrix_profile", name))
        if self.fail_next_set:
            raise HQPlayerCommandError("failed")
        self.state = HQPlayerState(**{**self.state.__dict__, "matrix_profile": name})


class FakeHQPTunerClient:
    """Fake HQPTunerClient for coordinator unit tests."""

    def __init__(self) -> None:
        self.configured = True
        self.profiles = ["ADI-2", "DR70"]
        self.active: str | None = "DR70"
        self.fail_get = False
        self.loaded: list[str] = []

    async def get_profiles(self) -> tuple[list[str], str | None]:
        if self.fail_get:
            raise HQPTunerError("tuner down")
        return list(self.profiles), self.active

    async def load_profile(self, profile_name: str) -> None:
        self.loaded.append(profile_name)
        self.active = profile_name


class TestHQPlayerCoordinator(unittest.IsolatedAsyncioTestCase):
    """Tests for HQPlayerDataUpdateCoordinator."""

    async def asyncSetUp(self) -> None:
        self.client = FakeClient()
        self.coord = HQPlayerDataUpdateCoordinator(object(), self.client)
        self.coord.data = self.client.state
        self.notify_count = 0
        self.coord._listeners.append(self._on_update)

    def _on_update(self) -> None:
        self.notify_count += 1

    async def test_no_periodic_polling(self) -> None:
        self.assertIsNone(self.coord.update_interval)

    async def test_status_push_skips_when_busy_or_unchanged(self) -> None:
        same_el = ET.fromstring(
            '<Status state="2" active_rate="768000" active_mode="PCM" active_bits="32" apod="0" clips="0">'
            '<metadata samplerate="44100" bits="16" sdm="0"/>'
            "</Status>"
        )
        await self.coord._handle_status_push(same_el)
        self.assertEqual(self.notify_count, 0)

        changed_el = ET.fromstring(
            '<Status state="2" active_rate="768000" active_mode="PCM" active_bits="32" apod="3" clips="1">'
            '<metadata samplerate="44100" bits="16" sdm="0"/>'
            "</Status>"
        )
        # Busy -> skipped
        self.coord._busy_count = 1
        await self.coord._handle_status_push(changed_el)
        self.assertEqual(self.notify_count, 0)
        self.assertEqual(self.coord.data.apod, 0)

        # Not busy -> updated and notified
        self.coord._busy_count = 0
        await self.coord._handle_status_push(changed_el)
        self.assertEqual(self.notify_count, 1)
        self.assertEqual(self.coord.data.apod, 3)
        self.assertEqual(self.coord.data.clips, 1)

    async def test_disconnect_and_reconnect_lifecycle(self) -> None:
        await self.coord._handle_subscription_disconnect()
        self.assertFalse(self.coord.last_update_success)
        self.assertEqual(self.client.options_invalidated, 1)
        self.assertEqual(self.client.disconnected, 1)

        await self.coord._handle_subscription_connect()
        self.assertTrue(self.coord.last_update_success)
        self.assertEqual(self.client.options_invalidated, 2)
        self.assertEqual(self.coord.refresh_calls, 1)

    async def test_stage_change_reverts_pending_when_matching_applied(self) -> None:
        self.coord.stage_change("filter_1x", "poly-sinc-gauss-long")
        self.assertEqual(self.coord.pending_changes, {"filter_1x": "poly-sinc-gauss-long"})

        # Reverting to currently applied value removes pending
        self.coord.stage_change("filter_1x", "IIR")
        self.assertEqual(self.coord.pending_changes, {})

    async def test_apply_pending_batches_filters_and_keeps_unapplied_on_failure(self) -> None:
        self.coord.stage_change("filter_1x", "poly-sinc-gauss-long")
        self.coord.stage_change("filter_nx", "IIR")
        self.coord.stage_change("matrix_profile", "DX1")

        # Speed up sleep in async_execute_command
        orig_sleep = coord_mod.asyncio.sleep

        async def fast_sleep(_delay: float) -> None:
            await orig_sleep(0)

        coord_mod.asyncio.sleep = fast_sleep
        try:
            await self.coord.async_apply_pending()
        finally:
            coord_mod.asyncio.sleep = orig_sleep

        self.assertEqual(
            self.client.calls,
            [
                ("set_filters", ("poly-sinc-gauss-long", "IIR")),
                ("set_matrix_profile", "DX1"),
            ],
        )
        self.assertEqual(self.coord.pending_changes, {})
        self.assertEqual(self.coord.refresh_calls, 1)

        # If command fails, pending_changes must be preserved
        self.coord.stage_change("shaper", "NS9")
        self.client.fail_next_set = True
        with self.assertRaises(HQPlayerCommandError):
            await self.coord.async_apply_pending()
        self.assertEqual(self.coord.pending_changes, {"shaper": "NS9"})

    async def test_execute_command_retry_on_error(self) -> None:
        attempts = 0
        recover_on_attempt: int | None = 2
        self.client.fail_fetch = True

        async def noop() -> None:
            pass

        orig_sleep = coord_mod.asyncio.sleep

        async def fast_sleep(_delay: float) -> None:
            nonlocal attempts
            attempts += 1
            if recover_on_attempt is not None and attempts >= recover_on_attempt:
                self.client.fail_fetch = False
            await orig_sleep(0)

        coord_mod.asyncio.sleep = fast_sleep
        try:
            ok = await self.coord.async_execute_command(
                noop, verify=lambda s: s.state == "playing", timeout=5.0, retry_on_error=True
            )
            self.assertTrue(ok)
            self.assertGreaterEqual(attempts, 2)

            # Without retry_on_error, returns False immediately on failed refresh
            recover_on_attempt = None
            self.client.fail_fetch = True
            ok_no_retry = await self.coord.async_execute_command(
                noop, verify=lambda s: s.state == "playing", timeout=5.0, retry_on_error=False
            )
            self.assertFalse(ok_no_retry)
        finally:
            coord_mod.asyncio.sleep = orig_sleep

    async def test_update_data_fetches_profiles_from_hqptuner_and_preserves_on_error(
        self,
    ) -> None:
        # Without HQPTuner, TCP 4321 fetches ConfigurationList as fallback
        await self.coord._async_update_data()
        self.assertEqual(
            self.client.fetch_calls,
            [{"include_config_profiles": True}],
        )

        # With HQPTuner configured, TCP 4321 skips ConfigurationList
        self.client.fetch_calls.clear()
        tuner = FakeHQPTunerClient()
        coord = HQPlayerDataUpdateCoordinator(object(), self.client, hqptuner_client=tuner)

        state = await coord._async_update_data()
        self.assertEqual(state.config_profiles, ["ADI-2", "DR70"])
        self.assertEqual(state.config_profile, "DR70")
        self.assertEqual(
            self.client.fetch_calls,
            [{"include_config_profiles": False}],
        )

        # Transient HQPTuner error must preserve previous profiles without raising
        coord.data = state
        tuner.fail_get = True
        state2 = await coord._async_update_data()
        self.assertEqual(state2.config_profiles, ["ADI-2", "DR70"])
        self.assertEqual(state2.config_profile, "DR70")

    def test_config_profile_sensor_description(self) -> None:
        # Minimal stubs for importing sensor.py without homeassistant installed
        ha_components = sys.modules.setdefault(
            "homeassistant.components", types.ModuleType("homeassistant.components")
        )
        ha_sensor = types.ModuleType("homeassistant.components.sensor")

        class SensorEntity:
            pass

        from dataclasses import dataclass

        @dataclass(frozen=True, kw_only=True)
        class SensorEntityDescription:
            key: str
            name: str | None = None
            icon: str | None = None

        ha_sensor.SensorEntity = SensorEntity
        ha_sensor.SensorEntityDescription = SensorEntityDescription
        sys.modules.setdefault("homeassistant.components.sensor", ha_sensor)
        setattr(ha_components, "sensor", ha_sensor)

        ha_ep = types.ModuleType("homeassistant.helpers.entity_platform")
        ha_ep.AddEntitiesCallback = object
        sys.modules.setdefault("homeassistant.helpers.entity_platform", ha_ep)

        ha_dr = types.ModuleType("homeassistant.helpers.device_registry")
        ha_dr.DeviceInfo = dict
        sys.modules.setdefault("homeassistant.helpers.device_registry", ha_dr)

        ha_uc = sys.modules["homeassistant.helpers.update_coordinator"]
        if not hasattr(ha_uc, "CoordinatorEntity"):
            class CoordinatorEntity:
                def __class_getitem__(cls, _item):
                    return cls

                def __init__(self, coordinator):
                    self.coordinator = coordinator

            ha_uc.CoordinatorEntity = CoordinatorEntity

        pkg = sys.modules["hqplayer"]
        if not hasattr(pkg, "HQPlayerConfigEntry"):
            pkg.HQPlayerConfigEntry = object

        if "hqplayer.entity" not in sys.modules:
            ent_spec = importlib.util.spec_from_file_location(
                "hqplayer.entity", PKG_PATH / "entity.py"
            )
            assert ent_spec is not None and ent_spec.loader is not None
            ent_mod = importlib.util.module_from_spec(ent_spec)
            sys.modules["hqplayer.entity"] = ent_mod
            ent_spec.loader.exec_module(ent_mod)

        sens_spec = importlib.util.spec_from_file_location(
            "hqplayer.sensor", PKG_PATH / "sensor.py"
        )
        assert sens_spec is not None and sens_spec.loader is not None
        sens_mod = importlib.util.module_from_spec(sens_spec)
        sys.modules["hqplayer.sensor"] = sens_mod
        sens_spec.loader.exec_module(sens_mod)

        by_key = {d.key: d for d in sens_mod.SENSOR_DESCRIPTIONS}
        self.assertIn("config_profile", by_key)
        desc = by_key["config_profile"]
        self.assertEqual(desc.name, "Configuration Profile")
        self.assertEqual(desc.icon, "mdi:cog-outline")
        self.assertEqual(desc.value_fn(HQPlayerState(config_profile="DR70")), "DR70")
        self.assertIsNone(desc.value_fn(HQPlayerState(config_profile=None)))

    async def test_load_config_profile_uses_hqptuner_and_disconnects_tcp(self) -> None:
        tuner = FakeHQPTunerClient()
        coord = HQPlayerDataUpdateCoordinator(object(), self.client, hqptuner_client=tuner)
        coord.data = HQPlayerState(
            **{
                **self.client.state.__dict__,
                "config_profiles": ["ADI-2", "DR70"],
                "config_profile": "DR70",
            }
        )
        coord.pending_changes["filter_1x"] = "IIR"

        orig_sleep = coord_mod.asyncio.sleep

        async def fast_sleep(_delay: float) -> None:
            await orig_sleep(0)

        coord_mod.asyncio.sleep = fast_sleep
        try:
            ok = await coord.async_load_config_profile("ADI-2")
        finally:
            coord_mod.asyncio.sleep = orig_sleep

        self.assertTrue(ok)
        self.assertEqual(tuner.loaded, ["ADI-2"])
        self.assertEqual(self.client.options_invalidated, 1)
        self.assertEqual(self.client.disconnected, 1)
        self.assertEqual(coord.data.config_profile, "ADI-2")
        self.assertEqual(coord.pending_changes, {})


if __name__ == "__main__":
    unittest.main()
