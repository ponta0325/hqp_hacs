"""Unit tests for HQPlayerControl API asyncio TCP 4321 client."""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
import sys
import types
import unittest
import xml.etree.ElementTree as ET

# Load api.py directly without requiring homeassistant package installed
ROOT = Path(__file__).resolve().parent.parent
PKG_PATH = ROOT / "custom_components" / "hqplayer"

pkg = types.ModuleType("hqplayer")
pkg.__path__ = [str(PKG_PATH)]
sys.modules["hqplayer"] = pkg

const_mod = types.ModuleType("hqplayer.const")
const_mod.DEFAULT_PORT = 4321
const_mod.DEFAULT_TIMEOUT = 2.0
const_mod.DEFAULT_CONFIG_PROFILE = "[default]"
sys.modules["hqplayer.const"] = const_mod

spec = importlib.util.spec_from_file_location("hqplayer.api", PKG_PATH / "api.py")
assert spec is not None and spec.loader is not None
api_mod = importlib.util.module_from_spec(spec)
sys.modules["hqplayer.api"] = api_mod
spec.loader.exec_module(api_mod)

HQPlayerClient = api_mod.HQPlayerClient
HQPlayerCommandError = api_mod.HQPlayerCommandError
HQPlayerConnectionError = api_mod.HQPlayerConnectionError
HQPlayerState = api_mod.HQPlayerState


class MockHQPlayerServer:
    """Mock HQPlayer TCP 4321 XML server matching hqplayer_tcp_4321_protocol_spec.md."""

    def __init__(self) -> None:
        self.mode = "0"  # 0=PCM, 1=SDM (DSD)
        self.volume = -12.0
        self.filter = "1"
        self.filter_1x = "1"
        self.filter_nx = "1"
        self.shaper = "10"
        self.rate = "768000"
        self.matrix = "LANDER"
        self.junk_filter = "3"
        self.config_profile = ""
        self.commands: list[tuple[str, dict[str, str]]] = []
        self.fail_next_tags: set[str] = set()
        self.drop_after_subscribe: bool = False
        self.server: asyncio.Server | None = None
        self.port: int = 0

    async def start(self) -> None:
        self.server = await asyncio.start_server(self._handle_client, "127.0.0.1", 0)
        sock = self.server.sockets[0]
        self.port = sock.getsockname()[1]

    async def stop(self) -> None:
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                text = line.decode("utf-8").strip()
                if not text:
                    continue
                root = ET.fromstring(text)
                if root.tag == "Status" and root.attrib.get("subscribe") == "1":
                    self.commands.append((root.tag, dict(root.attrib)))
                    if self.drop_after_subscribe:
                        self.drop_after_subscribe = False
                        break
                    continue
                resp = self._dispatch(root)
                writer.write((resp + "\n").encode("utf-8"))
                await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()

    def _dispatch(self, root: ET.Element) -> str:
        tag = root.tag
        self.commands.append((tag, dict(root.attrib)))
        if tag in self.fail_next_tags:
            self.fail_next_tags.remove(tag)
            return f'<{tag} result="Error"/>'
        active_mode_str = "SDM (DSD)" if self.mode == "1" else "PCM"
        if tag == "Status":
            return (
                f'<Status active_mode="{active_mode_str}" active_rate="{self.rate}" '
                f'active_filter="poly-sinc-gauss-long" active_shaper="LNS15" '
                f'state="2" volume="{self.volume:.1f}">'
                '<metadata samplerate="44100" bits="16" channels="2"/>'
                "</Status>"
            )
        if tag == "State":
            return (
                f'<State active_mode="{self.mode}" active_rate="{self.rate}" '
                f'filter="{self.filter}" filter1x="{self.filter}" filterNx="{self.filter}" '
                f'filter_junk="{self.junk_filter}" '
                f'matrix_profile="{self.matrix}" mode="{self.mode}" rate="{self.rate}" '
                f'shaper="{self.shaper}" state="2" volume="{self.volume:.1f}"/>'
            )
        if tag == "GetFilters":
            return (
                "<GetFilters>"
                '<FiltersItem index="0" name="IIR" value="64"/>'
                '<FiltersItem index="1" name="poly-sinc-gauss-long" value="48"/>'
                "</GetFilters>"
            )
        if tag == "GetShapers":
            if self.mode == "1":
                return (
                    "<GetShapers>"
                    '<ShapersItem index="25" name="ASDM7EC-super" value="20"/>'
                    '<ShapersItem index="24" name="ASDM5EC" value="19"/>'
                    "</GetShapers>"
                )
            return (
                "<GetShapers>"
                '<ShapersItem index="10" name="LNS15" value="20"/>'
                '<ShapersItem index="11" name="NS9" value="21"/>'
                "</GetShapers>"
            )
        if tag == "GetModes":
            return (
                "<GetModes>"
                '<ModesItem index="0" name="[source]" value="-1"/>'
                '<ModesItem index="1" name="PCM" value="0"/>'
                '<ModesItem index="2" name="SDM (DSD)" value="1"/>'
                "</GetModes>"
            )
        if tag == "GetRates":
            if self.mode == "1":
                return (
                    "<GetRates>"
                    '<RatesItem name="Auto" value="0"/>'
                    '<RatesItem name="11289600" value="11289600"/>'
                    '<RatesItem name="22579200" value="22579200"/>'
                    "</GetRates>"
                )
            return (
                "<GetRates>"
                '<RatesItem name="Auto" value="0"/>'
                '<RatesItem name="384000" value="384000"/>'
                '<RatesItem name="768000" value="768000"/>'
                "</GetRates>"
            )
        if tag == "ConfigurationList":
            return (
                f'<ConfigurationList active="{self.config_profile}" result="OK">'
                '<ConfigurationItem name="ADI-2"/>'
                '<ConfigurationItem name="DR70"/>'
                "</ConfigurationList>"
            )
        if tag == "GetJunkFilters":
            return (
                "<GetJunkFilters>"
                '<JunkFiltersItem index="0" name="none" value="0"/>'
                '<JunkFiltersItem index="1" name="18k lp" value="8"/>'
                '<JunkFiltersItem index="3" name="20k lp" value="1"/>'
                "</GetJunkFilters>"
            )
        if tag == "MatrixListProfiles":
            return (
                "<MatrixListProfiles>"
                '<MatrixProfile name="DX1"/>'
                '<MatrixProfile name="LANDER"/>'
                "</MatrixListProfiles>"
            )
        if tag == "MatrixGetProfile":
            return f'<MatrixGetProfile result="OK" value="{self.matrix}"/>'
        if tag == "VolumeRange":
            return '<VolumeRange adaptive="0" enabled="1" max="0.0" min="-60.0"/>'
        if tag == "SetMode":
            val = root.attrib["value"]
            self.mode = "1" if val == "2" else ("0" if val == "1" else val)
            if self.mode == "1":
                self.shaper = "20"
                self.rate = "11289600"
            return '<SetMode result="OK"/>'
        if tag == "Volume":
            self.volume = float(root.attrib["value"])
            return '<Volume result="OK"/>'
        if tag == "SetFilter":
            self.filter_nx = root.attrib["value"]
            self.filter_1x = root.attrib.get("value1x", self.filter_nx)
            return '<SetFilter result="OK"/>'
        if tag == "MatrixSetProfile":
            self.matrix = root.attrib["value"]
            return '<MatrixSetProfile result="OK"/>'
        if tag == "SetJunkFilter":
            self.junk_filter = root.attrib["value"]
            return '<SetJunkFilter result="OK"/>'
        return f'<{tag} result="OK"/>'


class TestHQPlayerClient(unittest.IsolatedAsyncioTestCase):
    """Tests for HQPlayerClient."""

    async def asyncSetUp(self) -> None:
        self.server = MockHQPlayerServer()
        await self.server.start()
        self.client = HQPlayerClient("127.0.0.1", self.server.port, timeout=2.0)

    async def asyncTearDown(self) -> None:
        await self.client.disconnect()
        await self.server.stop()

    async def test_fetch_full_state_and_dynamic_mode_switch(self) -> None:
        state = await self.client.fetch_full_state()
        self.assertEqual(state.state, "playing")
        self.assertEqual(state.volume, -12.0)
        self.assertEqual(state.output_mode, "PCM")
        self.assertEqual(state.filter_1x, "poly-sinc-gauss-long")
        self.assertEqual(state.shapers, ["LNS15", "NS9"])
        self.assertEqual(state.sample_rates, ["Auto", "384000", "768000"])
        self.assertEqual(state.matrix_profiles, ["DX1", "LANDER"])
        self.assertEqual(state.matrix_profile, "LANDER")
        self.assertEqual(state.junk_filters, ["none", "18k lp", "20k lp"])
        self.assertEqual(state.junk_filter, "20k lp")
        self.assertEqual(state.config_profiles, ["[default]", "ADI-2", "DR70"])
        self.assertEqual(state.config_profile, "[default]")
        self.assertEqual(state.active_filter, "poly-sinc-gauss-long")
        self.assertEqual(state.active_shaper, "LNS15")

        # Switch output mode to SDM (DSD), change matrix profile, junk filter, and volume
        await self.client.set_output_mode("SDM (DSD)")
        await self.client.set_matrix_profile("DX1")
        await self.client.set_junk_filter("18k lp")
        await self.client.set_volume(-6.5)

        state2 = await self.client.fetch_full_state()
        self.assertEqual(state2.output_mode, "SDM (DSD)")
        self.assertEqual(state2.matrix_profile, "DX1")
        self.assertEqual(state2.junk_filter, "18k lp")
        self.assertEqual(self.server.junk_filter, "1")
        self.assertEqual(state2.volume, -6.5)
        self.assertEqual(state2.shapers, ["ASDM7EC-super", "ASDM5EC"])
        self.assertEqual(state2.sample_rates, ["Auto", "11289600", "22579200"])

    async def test_connection_error_on_unreachable_port(self) -> None:
        bad_client = HQPlayerClient("127.0.0.1", 1, timeout=0.5)
        with self.assertRaises(HQPlayerConnectionError):
            await bad_client.connect()

    async def test_set_filters_single_command_and_no_cache_pollution_on_error(self) -> None:
        await self.client.fetch_full_state()
        self.server.commands.clear()

        await self.client.set_filters(name_1x="IIR", name_nx="poly-sinc-gauss-long")
        set_filter_cmds = [c for c in self.server.commands if c[0] == "SetFilter"]
        self.assertEqual(len(set_filter_cmds), 1)
        self.assertEqual(set_filter_cmds[0][1], {"value": "1", "value1x": "0"})
        self.assertEqual(self.client._current_filter_1x_idx, "0")
        self.assertEqual(self.client._current_filter_nx_idx, "1")

        # Next SetFilter fails -> internal indices must remain unchanged
        self.server.fail_next_tags.add("SetFilter")
        with self.assertRaises(HQPlayerCommandError):
            await self.client.set_filters(name_1x="poly-sinc-gauss-long")
        self.assertEqual(self.client._current_filter_1x_idx, "0")
        self.assertEqual(self.client._current_filter_nx_idx, "1")

    async def test_setter_error_raises_command_error(self) -> None:
        await self.client.fetch_full_state()
        self.server.fail_next_tags.add("Volume")
        with self.assertRaises(HQPlayerCommandError):
            await self.client.set_volume(-5.0)

    async def test_set_matrix_profile_escapes_xml(self) -> None:
        name = 'Room & "A" <1>'
        await self.client.set_matrix_profile(name)
        self.assertEqual(self.server.matrix, name)

    async def test_set_matrix_profile_tolerates_empty_playlist_error(self) -> None:
        # Case 1: MatrixSetProfile returns Error, but MatrixGetProfile confirms update
        self.server.fail_next_tags.add("MatrixSetProfile")
        self.server.matrix = "Umi"
        await self.client.set_matrix_profile("Umi")

        # Case 2: MatrixSetProfile returns Error and MatrixGetProfile does not match
        self.server.fail_next_tags.add("MatrixSetProfile")
        with self.assertRaises(HQPlayerCommandError):
            await self.client.set_matrix_profile("DX1")

    async def test_apply_status_metrics_clears_missing_metadata_and_detects_no_change(self) -> None:
        base = HQPlayerState(
            state="playing",
            input_sample_rate="44100",
            input_format="PCM",
            input_bits="16bit",
            output_sample_rate="768000",
            output_format="PCM",
            output_bits="32bit",
            apod=0,
            clips=0,
        )
        same_el = ET.fromstring(
            '<Status state="2" active_rate="768000" active_mode="PCM" active_bits="32" apod="0" clips="0">'
            '<metadata samplerate="44100" bits="16" sdm="0"/>'
            "</Status>"
        )
        self.assertEqual(self.client.apply_status_metrics(same_el, base), base)

        stopped_el = ET.fromstring('<Status state="1" apod="0" clips="0"/>')
        stopped = self.client.apply_status_metrics(stopped_el, base)
        self.assertEqual(stopped.state, "paused")
        self.assertIsNone(stopped.input_sample_rate)
        self.assertIsNone(stopped.input_format)
        self.assertIsNone(stopped.input_bits)
        self.assertIsNone(stopped.output_sample_rate)

        active_el = ET.fromstring(
            '<Status state="2" active_filter="poly-sinc-ext2" active_shaper="ASDM7EC-fast" apod="1" clips="0"/>'
        )
        updated = self.client.apply_status_metrics(active_el, base)
        self.assertEqual(updated.active_filter, "poly-sinc-ext2")
        self.assertEqual(updated.active_shaper, "ASDM7EC-fast")

    async def test_subscribe_status_callbacks_on_disconnect_and_reconnect(self) -> None:
        self.server.drop_after_subscribe = True
        stop_event = asyncio.Event()
        events: list[str] = []

        async def on_connect() -> None:
            events.append("connect")
            if events.count("connect") >= 2:
                stop_event.set()

        async def on_disconnect() -> None:
            events.append("disconnect")

        async def on_status(_el: ET.Element) -> None:
            pass

        # Speed up reconnect backoff for test
        orig_wait_for = asyncio.wait_for

        async def fast_wait_for(aw, timeout=None):
            if timeout == 5.0:
                return await orig_wait_for(aw, timeout=0.05)
            return await orig_wait_for(aw, timeout=timeout)

        old_wait_for = api_mod.asyncio.wait_for
        api_mod.asyncio.wait_for = fast_wait_for
        try:
            await asyncio.wait_for(
                self.client.subscribe_status(
                    on_status,
                    stop_event,
                    on_connect=on_connect,
                    on_disconnect=on_disconnect,
                ),
                timeout=3.0,
            )
        finally:
            api_mod.asyncio.wait_for = old_wait_for

        self.assertEqual(events, ["connect", "disconnect", "connect"])

    async def test_skip_config_profiles_and_xml_size_limit(self) -> None:
        state = await self.client.fetch_full_state(include_config_profiles=False)
        self.assertEqual(state.config_profiles, [])
        self.assertIsNone(state.config_profile)
        self.server.commands.clear()
        await self.client.fetch_light_state(state, include_config_profiles=False)
        self.assertFalse(
            any(cmd == "ConfigurationList" for cmd, _ in self.server.commands)
        )

        # Oversized XML stream triggers ValueError in _read_xml_element
        reader = asyncio.StreamReader()
        reader.feed_data(b"<Status>" + b"A" * (api_mod._MAX_XML_BYTES + 16))
        reader.feed_eof()
        with self.assertRaises(ValueError):
            await self.client._read_xml_element(reader)


if __name__ == "__main__":
    unittest.main()
