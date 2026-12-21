"""Unit tests for HQPlayerDataUpdateCoordinator and entities."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta
import importlib.util
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parent.parent
PKG_PATH = ROOT / "custom_components" / "hqplayer"

# Minimal homeassistant stubs
if "homeassistant" not in sys.modules:
    sys.modules["homeassistant"] = types.ModuleType("homeassistant")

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

ha_uc = sys.modules.setdefault(
    "homeassistant.helpers.update_coordinator",
    types.ModuleType("homeassistant.helpers.update_coordinator"),
)
if not hasattr(ha_uc, "DataUpdateCoordinator"):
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

    ha_uc.DataUpdateCoordinator = DataUpdateCoordinator
    ha_uc.UpdateFailed = UpdateFailed

if not hasattr(ha_uc, "CoordinatorEntity"):
    class CoordinatorEntity:
        def __class_getitem__(cls, _item):
            return cls

        def __init__(self, coordinator):
            self.coordinator = coordinator

        @property
        def available(self) -> bool:
            return self.coordinator.last_update_success

    ha_uc.CoordinatorEntity = CoordinatorEntity

ha_dr = sys.modules.setdefault(
    "homeassistant.helpers.device_registry",
    types.ModuleType("homeassistant.helpers.device_registry"),
)
ha_dr.DeviceInfo = dict

ha_ep = sys.modules.setdefault(
    "homeassistant.helpers.entity_platform",
    types.ModuleType("homeassistant.helpers.entity_platform"),
)
ha_ep.AddEntitiesCallback = object

ha_components = sys.modules.setdefault(
    "homeassistant.components", types.ModuleType("homeassistant.components")
)

ha_select = types.ModuleType("homeassistant.components.select")

@dataclass(frozen=True, kw_only=True)
class SelectEntityDescription:
    key: str
    name: str | None = None
    icon: str | None = None

class SelectEntity:
    pass

ha_select.SelectEntity = SelectEntity
ha_select.SelectEntityDescription = SelectEntityDescription
sys.modules["homeassistant.components.select"] = ha_select
setattr(ha_components, "select", ha_select)

ha_sensor = types.ModuleType("homeassistant.components.sensor")

@dataclass(frozen=True, kw_only=True)
class SensorEntityDescription:
    key: str
    name: str | None = None
    icon: str | None = None

class SensorEntity:
    pass

ha_sensor.SensorEntity = SensorEntity
ha_sensor.SensorEntityDescription = SensorEntityDescription
sys.modules["homeassistant.components.sensor"] = ha_sensor
setattr(ha_components, "sensor", ha_sensor)

ha_button = types.ModuleType("homeassistant.components.button")

class ButtonEntity:
    pass

ha_button.ButtonEntity = ButtonEntity
sys.modules["homeassistant.components.button"] = ha_button
setattr(ha_components, "button", ha_button)

# Load hqplayer modules freshly for coordinator & entity tests
pkg = types.ModuleType("hqplayer")
pkg.__path__ = [str(PKG_PATH)]
pkg.HQPlayerConfigEntry = object
sys.modules["hqplayer"] = pkg

for mod_name, file_name in (
    ("hqplayer.const", "const.py"),
    ("hqplayer.api", "api.py"),
    ("hqplayer.meter", "meter.py"),
    ("hqplayer.coordinator", "coordinator.py"),
    ("hqplayer.entity", "entity.py"),
    ("hqplayer.select", "select.py"),
    ("hqplayer.sensor", "sensor.py"),
    ("hqplayer.button", "button.py"),
):
    spec = importlib.util.spec_from_file_location(mod_name, PKG_PATH / file_name)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)

api_mod = sys.modules["hqplayer.api"]
coord_mod = sys.modules["hqplayer.coordinator"]
select_mod = sys.modules["hqplayer.select"]
sensor_mod = sys.modules["hqplayer.sensor"]
button_mod = sys.modules["hqplayer.button"]

HQPlayerState = api_mod.HQPlayerState
HQPTunerError = api_mod.HQPTunerError
HQPlayerDataUpdateCoordinator = coord_mod.HQPlayerDataUpdateCoordinator


class FakeHQPTunerClient:
    """Fake HQPTunerClient for coordinator & entity unit tests."""

    def __init__(self) -> None:
        self.base_url = "http://127.0.0.1:8092"
        self.calls: list[tuple[str, object]] = []
        self.fail_fetch = False
        self.fail_next_write = False
        self.state = HQPlayerState(
            state="playing",
            active_chain="sdm",
            volume=-12.0,
            filter_1x="poly-sinc-aclean-gauss",
            filter_nx="poly-sinc-aclean-gauss",
            shaper="ASDM7EC-fast",
            output_mode="SDM (DSD)",
            matrix_profile="LANDER",
            junk_filter="none",
            config_profile="DR70",
            live_preset="aclean-gauss",
            filters_1x=["poly-sinc-aclean-gauss", "poly-sinc-ext2"],
            filters_nx=["poly-sinc-aclean-gauss", "poly-sinc-ext2"],
            shapers=["ASDM7EC-fast", "ASDM7EC-super"],
            output_modes=["[source]", "PCM", "SDM (DSD)"],
            matrix_profiles=["DX1", "LANDER"],
            junk_filters=["none", "18k lp"],
            config_profiles=["ADI-2", "DR70"],
            live_presets=["aclean-gauss", "aclean-ext2"],
            signal_path_playing=True,
            signal_path_stages=[
                {"stage": "source", "label": "Source", "value": "44.1 kHz / 16bit"},
                {"stage": "filter", "label": "Filter", "value": "poly-sinc-aclean-gauss"},
                {"stage": "output", "label": "Output", "value": "12.288 MHz / 1bit", "hero": True},
            ],
        )

    async def fetch_state(self) -> HQPlayerState:
        if self.fail_fetch:
            raise HQPTunerError("tuner unreachable")
        return self.state

    async def apply_live_preset(self, name: str) -> None:
        self.calls.append(("apply_live_preset", name))
        if self.fail_next_write:
            raise HQPTunerError("failed")
        self.state = HQPlayerState(**{**self.state.__dict__, "live_preset": name})

    async def load_config_profile(self, name: str) -> None:
        self.calls.append(("load_config_profile", name))
        self.state = HQPlayerState(**{**self.state.__dict__, "config_profile": name})

    async def set_filter_1x(self, name: str) -> None:
        self.calls.append(("set_filter_1x", name))
        self.state = HQPlayerState(**{**self.state.__dict__, "filter_1x": name})


class TestHQPlayerCoordinator(unittest.IsolatedAsyncioTestCase):
    """Tests for HQPTuner-based coordinator and immediate entities."""

    async def asyncSetUp(self) -> None:
        self.client = FakeHQPTunerClient()
        self.coord = HQPlayerDataUpdateCoordinator(
            object(), self.client, meter_host="127.0.0.1", meter_port=4322
        )
        self.coord.config_entry = types.SimpleNamespace(options={})
        self.coord.data = self.client.state
        self.notify_count = 0
        self.coord._listeners.append(self._on_update)

    def _on_update(self) -> None:
        self.notify_count += 1

    def test_polling_interval_and_meter_host(self) -> None:
        self.assertEqual(self.coord.update_interval, timedelta(seconds=3))
        self.assertEqual(self.coord.meter_host, "127.0.0.1")
        self.assertEqual(self.coord.meter_port, 4322)
        self.assertEqual(self.coord.meter_manager.host, "127.0.0.1")
        self.assertEqual(self.coord.meter_manager.port, 4322)

    async def test_update_data_and_failure_raises_update_failed(self) -> None:
        state = await self.coord._async_update_data()
        self.assertEqual(state.live_preset, "aclean-gauss")

        self.client.fail_fetch = True
        with self.assertRaises(ha_uc.UpdateFailed):
            await self.coord._async_update_data()

    async def test_select_executes_immediately_and_clears_busy(self) -> None:
        by_key = {d.key: d for d in select_mod.SELECT_DESCRIPTIONS}
        self.assertIn("live_preset", by_key)
        self.assertIn("config_profile", by_key)

        live_entity = select_mod.HQPlayerSelect(
            self.coord, "entry1", by_key["live_preset"]
        )
        await live_entity.async_select_option("aclean-ext2")
        self.assertEqual(self.client.calls, [("apply_live_preset", "aclean-ext2")])
        self.assertEqual(self.coord.refresh_calls, 1)
        self.assertEqual(self.coord.data.live_preset, "aclean-ext2")
        self.assertFalse(self.coord.busy)

        # Write error propagates and still clears busy flag
        self.client.fail_next_write = True
        with self.assertRaises(HQPTunerError):
            await live_entity.async_select_option("aclean-gauss")
        self.assertFalse(self.coord.busy)

    def test_no_apply_button_and_profile_sensor_present(self) -> None:
        self.assertFalse(hasattr(button_mod, "HQPlayerApplyButton"))
        self.assertTrue(hasattr(button_mod, "HQPlayerRefreshButton"))

        by_key = {d.key: d for d in sensor_mod.SENSOR_DESCRIPTIONS}
        self.assertIn("config_profile", by_key)
        self.assertEqual(by_key["config_profile"].value_fn(self.client.state), "DR70")

        self.assertIn("signal_path", by_key)
        sig_entity = sensor_mod.HQPlayerSensor(self.coord, "entry1", by_key["signal_path"])
        self.assertEqual(
            sig_entity.native_value,
            "44.1 kHz / 16bit → poly-sinc-aclean-gauss → 12.288 MHz / 1bit",
        )
        self.assertEqual(
            sig_entity.extra_state_attributes,
            {
                "playing": True,
                "stages": self.client.state.signal_path_stages,
            },
        )


if __name__ == "__main__":
    unittest.main()
