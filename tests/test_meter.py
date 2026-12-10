"""Unit tests for HQPlayer TCP 4322 binary metering client."""

from __future__ import annotations

import asyncio
import importlib.util
import math
from pathlib import Path
import struct
import sys
import types
import unittest

# Load meter.py directly without requiring homeassistant package installed
ROOT = Path(__file__).resolve().parent.parent
PKG_PATH = ROOT / "custom_components" / "hqplayer"

if "hqplayer" not in sys.modules:
    pkg = types.ModuleType("hqplayer")
    pkg.__path__ = [str(PKG_PATH)]
    sys.modules["hqplayer"] = pkg

spec = importlib.util.spec_from_file_location("hqplayer.meter", PKG_PATH / "meter.py")
assert spec is not None and spec.loader is not None
meter_mod = importlib.util.module_from_spec(spec)
sys.modules["hqplayer.meter"] = meter_mod
spec.loader.exec_module(meter_mod)

HEADER_STRUCT = meter_mod.HEADER_STRUCT
DATA_STRUCT = meter_mod.DATA_STRUCT
HQPlayerMeterManager = meter_mod.HQPlayerMeterManager
downsample_and_quantize = meter_mod.downsample_and_quantize
parse_meter_packet = meter_mod.parse_meter_packet
resolve_min_db = meter_mod.resolve_min_db
resolve_scale = meter_mod.resolve_scale


def build_packet(
    *,
    version: int = 1,
    channels: int = 2,
    xform_length: int = 65,
    xform_bits: int = 16,
    bandwidth: float = 22050.0,
    xform_time: float = 0.02322,
    xform_gain: float = 2.0,
    levels: list[tuple[float, float, float, float]] | None = None,
    re_bins: list[list[float]] | None = None,
    im_bins: list[list[float]] | None = None,
) -> tuple[bytes, bytes]:
    """Build synthetic (header, payload) matching port 4322 binary format."""
    header = HEADER_STRUCT.pack(
        version,
        channels,
        xform_length,
        xform_bits,
        bandwidth,
        xform_time,
        xform_gain,
        0.0,
    )
    payload = bytearray()
    for c in range(channels):
        lv = (
            levels[c]
            if levels is not None
            else (-10.0 - c, -10.5 - c, -20.0 - c, -19.5 - c)
        )
        payload.extend(DATA_STRUCT.pack(*lv))
        re = re_bins[c] if re_bins is not None else [0.0] * xform_length
        im = im_bins[c] if im_bins is not None else [0.0] * xform_length
        payload.extend(struct.pack(f"<{xform_length}f", *re))
        payload.extend(struct.pack(f"<{xform_length}f", *im))
    return header, bytes(payload)


class MockMeterServer:
    """Mock HQPlayer TCP 4322 binary streaming server."""

    def __init__(self) -> None:
        self.server: asyncio.Server | None = None
        self.port: int = 0
        self.writers: list[asyncio.StreamWriter] = []
        self.connect_count = 0
        self.disconnect_count = 0
        self.connected_event = asyncio.Event()
        self.disconnected_event = asyncio.Event()

    async def start(self) -> None:
        self.server = await asyncio.start_server(self._handle_client, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        for w in list(self.writers):
            w.close()
        self.writers.clear()
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.connect_count += 1
        self.writers.append(writer)
        self.connected_event.set()
        try:
            await reader.read(1)
        except Exception:
            pass
        finally:
            if writer in self.writers:
                self.writers.remove(writer)
            self.disconnect_count += 1
            self.disconnected_event.set()
            writer.close()

    async def send_packet(self, header: bytes, payload: bytes) -> None:
        for w in list(self.writers):
            w.write(header + payload)
            await w.drain()

    async def drop_all(self) -> None:
        for w in list(self.writers):
            w.close()
            await w.wait_closed()
        self.writers.clear()


class TestMeterParsing(unittest.TestCase):
    """Tests for binary packet parsing, scale resolution, and quantization."""

    def test_parse_meter_packet_44k_and_192k(self) -> None:
        xlen = 1025
        re_ch0 = [0.0] * xlen
        im_ch0 = [0.0] * xlen
        re_ch1 = [0.0] * xlen
        im_ch1 = [0.0] * xlen

        # ch0 has 0.5 at bin 10, ch1 has 0.25+j0.25 at bin 50
        re_ch0[10] = 0.5
        re_ch1[50] = 0.25
        im_ch1[50] = 0.25

        header, payload = build_packet(
            channels=2,
            xform_length=xlen,
            xform_bits=16,
            bandwidth=22050.0,
            xform_gain=2.0,
            levels=[(-6.0, -7.5, -18.0, -17.0), (-8.0, -9.0, -20.0, -19.0)],
            re_bins=[re_ch0, re_ch1],
            im_bins=[im_ch0, im_ch1],
        )

        frame = parse_meter_packet(header, payload, timestamp=1.23)
        self.assertEqual(frame.version, 1)
        self.assertEqual(frame.channels, 2)
        self.assertEqual(frame.xform_length, 1025)
        self.assertEqual(frame.xform_bits, 16)
        self.assertAlmostEqual(frame.bandwidth, 22050.0)
        self.assertEqual(len(frame.levels), 2)
        self.assertAlmostEqual(frame.levels[0].peak, -7.5)
        self.assertAlmostEqual(frame.levels[1].rms, -20.0)

        # Bin 10: mag=0.5, * xgain(2.0) = 1.0 => 0.0 dBFS
        self.assertAlmostEqual(frame.spectrum_db[10], 0.0, places=4)
        # Bin 50: mag_sq=(0.25^2+0.25^2)=0.125, * gain^2(4)=0.5 => -3.0103 dBFS
        self.assertAlmostEqual(
            frame.spectrum_db[50], 10.0 * math.log10(0.5), places=3
        )
        # Per-channel spectra remain separated
        self.assertEqual(len(frame.channel_spectra_db), 2)
        self.assertAlmostEqual(frame.channel_spectra_db[0][10], 0.0, places=4)
        self.assertLess(frame.channel_spectra_db[0][50], -200.0)
        self.assertLess(frame.channel_spectra_db[1][10], -200.0)
        self.assertAlmostEqual(
            frame.channel_spectra_db[1][50], 10.0 * math.log10(0.5), places=3
        )

        # 192 kHz Hi-Res float packet
        header_hi, payload_hi = build_packet(
            channels=2,
            xform_length=xlen,
            xform_bits=-32,
            bandwidth=96000.0,
            xform_gain=2.0,
        )
        frame_hi = parse_meter_packet(header_hi, payload_hi)
        self.assertEqual(frame_hi.xform_bits, -32)
        self.assertAlmostEqual(frame_hi.bandwidth, 96000.0)

    def test_parse_invalid_header_or_payload_raises(self) -> None:
        with self.assertRaises(ValueError):
            parse_meter_packet(b"\x00" * 10, b"")

        bad_header = HEADER_STRUCT.pack(1, 0, 1025, 16, 22050.0, 0.02, 2.0, 0.0)
        with self.assertRaises(ValueError):
            parse_meter_packet(bad_header, b"")

        good_header, _ = build_packet(channels=2, xform_length=65)
        with self.assertRaises(ValueError):
            parse_meter_packet(good_header, b"\x00" * 10)

    def test_resolve_scale(self) -> None:
        self.assertEqual(resolve_scale("auto", 22050.0), "log")
        self.assertEqual(resolve_scale("auto", 24000.0), "log")
        self.assertEqual(resolve_scale("auto", 44100.0), "linear")
        self.assertEqual(resolve_scale("auto", 96000.0), "linear")
        self.assertEqual(resolve_scale("log", 96000.0), "log")
        self.assertEqual(resolve_scale("linear", 22050.0), "linear")
        with self.assertRaises(ValueError):
            resolve_scale("invalid", 22050.0)

    def test_resolve_min_db(self) -> None:
        self.assertEqual(resolve_min_db("auto", 16), -96.0)
        self.assertEqual(resolve_min_db("auto", 20), -120.0)
        self.assertEqual(resolve_min_db("auto", 24), -144.0)
        self.assertEqual(resolve_min_db("auto", 32), -144.0)
        self.assertEqual(resolve_min_db("auto", -32), -144.0)
        self.assertEqual(resolve_min_db("auto", 0), -120.0)
        self.assertEqual(resolve_min_db(-110.0, 16), -110.0)
        self.assertEqual(resolve_min_db(10.0, 16, max_db=0.0), -60.0)

    def test_downsample_and_quantize_linear_and_log(self) -> None:
        spectrum = [-120.0] * 1025
        # Put a 0 dB tone around 1 kHz (bin ~46 at 22050 Hz / 1024)
        spectrum[46] = 0.0

        lin = downsample_and_quantize(
            spectrum, 22050.0, num_bins=192, scale="linear", min_db=-120.0, max_db=0.0
        )
        self.assertEqual(len(lin), 192)
        self.assertTrue(all(0 <= b <= 255 for b in lin))
        self.assertEqual(max(lin), 255)
        self.assertEqual(min(lin), 0)

        log_q = downsample_and_quantize(
            spectrum, 22050.0, num_bins=192, scale="log", min_db=-120.0, max_db=0.0
        )
        self.assertEqual(len(log_q), 192)
        self.assertTrue(all(0 <= b <= 255 for b in log_q))
        self.assertGreater(max(log_q), 200)

    def test_parse_sanitizes_nan_and_inf(self) -> None:
        nan = float("nan")
        inf = float("inf")
        xlen = 17
        re_ch0 = [0.0] * xlen
        im_ch0 = [0.0] * xlen
        re_ch0[3] = nan
        im_ch0[3] = inf
        header, payload = build_packet(
            channels=1,
            xform_length=xlen,
            bandwidth=nan,
            xform_gain=inf,
            levels=[(nan, inf, -inf, nan)],
            re_bins=[re_ch0],
            im_bins=[im_ch0],
        )
        frame = parse_meter_packet(header, payload)
        self.assertEqual(frame.bandwidth, 0.0)
        self.assertEqual(frame.xform_gain, 1.0)
        self.assertEqual(frame.levels[0].peak, -386.0)
        self.assertEqual(frame.levels[0].rms, -386.0)
        self.assertTrue(all(math.isfinite(v) for v in frame.spectrum_db))


class TestMeterManager(unittest.IsolatedAsyncioTestCase):
    """Tests for HQPlayerMeterManager lifecycle, fan-out, and reconnection."""

    async def test_lazy_connect_fanout_and_disconnect(self) -> None:
        server = MockMeterServer()
        await server.start()
        try:
            mgr = HQPlayerMeterManager("127.0.0.1", server.port, max_fps=0.0)
            self.assertEqual(server.connect_count, 0)

            got_a: list = []
            got_b: list = []
            unsub_a = mgr.subscribe(got_a.append)
            await asyncio.wait_for(server.connected_event.wait(), timeout=2.0)
            self.assertEqual(server.connect_count, 1)

            unsub_b = mgr.subscribe(got_b.append)
            header, payload = build_packet(channels=2, xform_length=33)
            await server.send_packet(header, payload)

            for _ in range(40):
                if got_a and got_b:
                    break
                await asyncio.sleep(0.02)

            self.assertEqual(len(got_a), 1)
            self.assertEqual(len(got_b), 1)
            self.assertEqual(got_a[0].xform_length, 33)

            # Removing one subscriber keeps connection alive
            unsub_a()
            await asyncio.sleep(0.05)
            self.assertEqual(server.disconnect_count, 0)

            # Removing last subscriber closes connection
            unsub_b()
            await asyncio.wait_for(server.disconnected_event.wait(), timeout=2.0)
            self.assertEqual(server.disconnect_count, 1)

            await mgr.async_stop()
        finally:
            await server.stop()

    async def test_reconnect_on_server_drop(self) -> None:
        server = MockMeterServer()
        await server.start()
        try:
            mgr = HQPlayerMeterManager("127.0.0.1", server.port, max_fps=0.0)
            got: list = []
            unsub = mgr.subscribe(got.append)
            await asyncio.wait_for(server.connected_event.wait(), timeout=2.0)
            self.assertEqual(server.connect_count, 1)

            # Drop connection from server side; manager should reconnect after 1s backoff
            server.connected_event.clear()
            await server.drop_all()
            await asyncio.wait_for(server.connected_event.wait(), timeout=3.0)
            self.assertEqual(server.connect_count, 2)

            header, payload = build_packet(channels=2, xform_length=17)
            await server.send_packet(header, payload)
            for _ in range(40):
                if got:
                    break
                await asyncio.sleep(0.02)
            self.assertEqual(len(got), 1)
            self.assertEqual(got[0].xform_length, 17)

            unsub()
            await mgr.async_stop()
        finally:
            await server.stop()

    async def test_rapid_resubscribe_race(self) -> None:
        server = MockMeterServer()
        await server.start()
        try:
            mgr = HQPlayerMeterManager("127.0.0.1", server.port, max_fps=0.0)
            got: list = []
            unsub1 = mgr.subscribe(got.append)
            unsub1()
            unsub2 = mgr.subscribe(got.append)

            await asyncio.wait_for(server.connected_event.wait(), timeout=2.0)
            header, payload = build_packet(channels=2, xform_length=17)
            await server.send_packet(header, payload)
            for _ in range(40):
                if got:
                    break
                await asyncio.sleep(0.02)
            self.assertGreaterEqual(len(got), 1)
            unsub2()
            await mgr.async_stop()
        finally:
            await server.stop()


if __name__ == "__main__":
    unittest.main()
