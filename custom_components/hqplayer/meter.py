"""Asyncio TCP 4322 binary metering client for HQPlayer (stdlib only)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import functools
import logging
import math
import struct
import time

_LOGGER = logging.getLogger(__name__)

HEADER_STRUCT = struct.Struct("<IIIiffff")
DATA_STRUCT = struct.Struct("<ffff")

HEADER_SIZE = HEADER_STRUCT.size  # 32 bytes
DATA_SIZE = DATA_STRUCT.size  # 16 bytes

MAX_CHANNELS = 32
MAX_XFORM_LENGTH = 65536
_MIN_MAG_SQ = 1e-24
_AUTO_LOG_MAX_BW = 25000.0


@dataclass(slots=True)
class ChannelLevels:
    """Peak and RMS levels in dBFS for a single audio channel."""

    peak_max: float
    peak: float
    rms: float
    rms_max: float


@dataclass(slots=True)
class MeterFrame:
    """Parsed metering packet from HQPlayer port 4322."""

    version: int
    channels: int
    xform_length: int
    xform_bits: int
    bandwidth: float
    xform_time: float
    xform_gain: float
    levels: list[ChannelLevels]
    spectrum_db: list[float]
    channel_spectra_db: list[list[float]]
    timestamp: float


def validate_header(channels: int, xform_length: int) -> None:
    """Validate header dimensions to prevent oversized allocations."""
    if not (1 <= channels <= MAX_CHANNELS):
        raise ValueError(f"Invalid channel count: {channels}")
    if not (1 <= xform_length <= MAX_XFORM_LENGTH):
        raise ValueError(f"Invalid xform_length: {xform_length}")


@functools.lru_cache(maxsize=8)
def _get_float_struct(xlen: int) -> struct.Struct:
    """Cache compiled float array struct per xformLength."""
    return struct.Struct(f"<{xlen}f")


def _finite(val: float, fallback: float) -> float:
    """Return val when finite, otherwise fallback."""
    return val if math.isfinite(val) else fallback


def parse_meter_packet(
    header_bytes: bytes,
    payload_bytes: bytes,
    timestamp: float | None = None,
) -> MeterFrame:
    """Parse a 32-byte head_t and per-channel payload into a MeterFrame."""
    if len(header_bytes) != HEADER_SIZE:
        raise ValueError(
            f"Expected {HEADER_SIZE}-byte header, got {len(header_bytes)}"
        )

    ver, ch, xlen, xbits, bw, xtime, xgain, _res2 = HEADER_STRUCT.unpack(header_bytes)
    validate_header(ch, xlen)
    bw = _finite(bw, 0.0)
    xtime = _finite(xtime, 0.0)
    xgain = _finite(xgain, 1.0)

    stride = DATA_SIZE + 2 * xlen * 4
    expected_size = ch * stride
    if len(payload_bytes) != expected_size:
        raise ValueError(
            f"Expected {expected_size}-byte payload, got {len(payload_bytes)}"
        )

    float_struct = _get_float_struct(xlen)
    levels: list[ChannelLevels] = []
    max_mag_sq = [0.0] * xlen
    channel_spectra_db: list[list[float]] = []
    gain = xgain if xgain > 0.0 else 1.0
    gain_sq = gain * gain

    for c in range(ch):
        offset = c * stride
        pmax, pk, rms, rmax = DATA_STRUCT.unpack_from(payload_bytes, offset)
        levels.append(
            ChannelLevels(
                peak_max=_finite(pmax, -386.0),
                peak=_finite(pk, -386.0),
                rms=_finite(rms, -386.0),
                rms_max=_finite(rmax, -386.0),
            )
        )

        re_offset = offset + DATA_SIZE
        im_offset = re_offset + xlen * 4
        re_vals = float_struct.unpack_from(payload_bytes, re_offset)
        im_vals = float_struct.unpack_from(payload_bytes, im_offset)

        ch_db: list[float] = [0.0] * xlen
        for k in range(xlen):
            r = re_vals[k] if math.isfinite(re_vals[k]) else 0.0
            i = im_vals[k] if math.isfinite(im_vals[k]) else 0.0
            mag_sq = r * r + i * i
            if mag_sq > max_mag_sq[k]:
                max_mag_sq[k] = mag_sq
            ch_db[k] = 10.0 * math.log10(max(mag_sq * gain_sq, _MIN_MAG_SQ))
        channel_spectra_db.append(ch_db)

    spectrum_db = [
        10.0 * math.log10(max(m_sq * gain_sq, _MIN_MAG_SQ))
        for m_sq in max_mag_sq
    ]

    return MeterFrame(
        version=ver,
        channels=ch,
        xform_length=xlen,
        xform_bits=xbits,
        bandwidth=bw,
        xform_time=xtime,
        xform_gain=xgain,
        levels=levels,
        spectrum_db=spectrum_db,
        channel_spectra_db=channel_spectra_db,
        timestamp=time.monotonic() if timestamp is None else timestamp,
    )


def resolve_min_db(
    min_db: float | str, xform_bits: int, max_db: float = 0.0
) -> float:
    """Resolve 'auto' min_db from source bit depth or return explicit floor."""
    if min_db == "auto":
        if xform_bits < 0:
            resolved = -144.0
        elif xform_bits > 0:
            resolved = -min(144.0, max(96.0, float(xform_bits) * 6.0))
        else:
            resolved = -120.0
    else:
        resolved = float(min_db)

    if resolved >= max_db:
        return max_db - 60.0
    return resolved


def resolve_scale(scale: str, bandwidth: float) -> str:
    """Resolve 'auto' scale based on source Nyquist bandwidth."""
    if scale == "auto":
        return "log" if bandwidth <= _AUTO_LOG_MAX_BW else "linear"
    if scale in ("log", "linear"):
        return scale
    raise ValueError(f"Unsupported scale: {scale}")


def _quantize_db(db: float, min_db: float, max_db: float) -> int:
    """Quantize a dB value into uint8 (0..255) clamped to [min_db, max_db]."""
    span = max_db - min_db
    if span <= 0.0:
        return 0
    norm = (db - min_db) / span
    if norm <= 0.0:
        return 0
    if norm >= 1.0:
        return 255
    return int(round(norm * 255.0))


def downsample_and_quantize(
    spectrum_db: list[float],
    bandwidth: float,
    num_bins: int = 192,
    scale: str = "linear",
    min_db: float = -120.0,
    max_db: float = 0.0,
    min_freq: float = 20.0,
) -> bytes:
    """Resample FFT dB bins to num_bins (linear or log) and quantize to uint8."""
    if num_bins <= 0:
        raise ValueError(f"num_bins must be positive, got {num_bins}")
    src_len = len(spectrum_db)
    if src_len == 0 or bandwidth <= 0.0:
        return bytes(num_bins)

    if src_len == 1:
        q = _quantize_db(spectrum_db[0], min_db, max_db)
        return bytes([q] * num_bins)

    out = bytearray(num_bins)

    if scale == "linear":
        for out_idx in range(num_bins):
            i_lo = (out_idx * src_len) // num_bins
            i_hi = ((out_idx + 1) * src_len) // num_bins
            if i_hi <= i_lo:
                i_hi = min(i_lo + 1, src_len)
            peak_db = max(spectrum_db[i_lo:i_hi])
            out[out_idx] = _quantize_db(peak_db, min_db, max_db)
        return bytes(out)

    if scale != "log":
        raise ValueError(f"Unsupported scale: {scale}")

    f_min = min(max(min_freq, 1.0), bandwidth * 0.5)
    log_ratio = math.log(bandwidth / f_min)
    df = bandwidth / (src_len - 1)

    for out_idx in range(num_bins):
        f_lo = f_min * math.exp(log_ratio * (out_idx / num_bins))
        f_hi = f_min * math.exp(log_ratio * ((out_idx + 1) / num_bins))
        i_lo = max(0, min(src_len - 1, math.ceil(f_lo / df)))
        i_hi = max(0, min(src_len - 1, math.floor(f_hi / df)))

        if i_hi > i_lo:
            peak_db = max(spectrum_db[i_lo : i_hi + 1])
        else:
            f_center = math.sqrt(f_lo * f_hi)
            exact_idx = max(0.0, min(float(src_len - 1), f_center / df))
            idx0 = int(exact_idx)
            idx1 = min(idx0 + 1, src_len - 1)
            frac = exact_idx - idx0
            peak_db = spectrum_db[idx0] * (1.0 - frac) + spectrum_db[idx1] * frac

        out[out_idx] = _quantize_db(peak_db, min_db, max_db)

    return bytes(out)


class HQPlayerMeterManager:
    """Manages on-demand TCP 4322 connection and fans out frames to subscribers."""

    def __init__(
        self,
        host: str,
        port: int,
        timeout: float = 5.0,
        max_fps: float = 25.0,
    ) -> None:
        """Initialize the meter manager."""
        self.host = host
        self.port = port
        self.timeout = timeout
        self.max_fps = max_fps
        self._subscribers: set[Callable[[MeterFrame], None]] = set()
        self._task: asyncio.Task[None] | None = None
        self._writer: asyncio.StreamWriter | None = None

    @property
    def subscriber_count(self) -> int:
        """Return active subscriber count."""
        return len(self._subscribers)

    def subscribe(self, callback: Callable[[MeterFrame], None]) -> Callable[[], None]:
        """Register a frame callback; connects on first subscriber."""
        self._subscribers.add(callback)
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(
                self._run_loop(), name=f"hqplayer_meter_{self.host}_{self.port}"
            )

        def _unsubscribe() -> None:
            self._subscribers.discard(callback)
            if not self._subscribers:
                task = self._task
                self._task = None
                self._close_writer()
                if task is not None and not task.done():
                    task.cancel()

        return _unsubscribe

    async def async_stop(self) -> None:
        """Disconnect and stop background reader task."""
        self._subscribers.clear()
        task = self._task
        self._task = None
        self._close_writer()
        if task is not None:
            if not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    def _close_writer(self, writer: asyncio.StreamWriter | None = None) -> None:
        """Close active TCP writer if it matches (or unconditionally when None)."""
        target = self._writer if writer is None else (writer if self._writer is writer else None)
        if target is not None:
            try:
                target.close()
            except OSError:
                pass
            if self._writer is target:
                self._writer = None

    async def _run_loop(self) -> None:
        """Maintain TCP 4322 connection while subscribers exist."""
        backoff = 1.0
        min_interval = 1.0 / self.max_fps if self.max_fps > 0 else 0.0
        last_parse = 0.0
        current_task = asyncio.current_task()

        try:
            while self._subscribers and self._task is current_task:
                writer: asyncio.StreamWriter | None = None
                try:
                    reader, writer = await asyncio.wait_for(
                        asyncio.open_connection(self.host, self.port),
                        timeout=self.timeout,
                    )
                    if not self._subscribers or self._task is not current_task:
                        writer.close()
                        break
                    self._writer = writer
                    backoff = 1.0
                    _LOGGER.debug(
                        "Connected to HQPlayer meter stream %s:%s",
                        self.host,
                        self.port,
                    )

                    while self._subscribers and self._task is current_task:
                        header_bytes = await reader.readexactly(HEADER_SIZE)
                        _ver, ch, xlen, *_rest = HEADER_STRUCT.unpack(header_bytes)
                        validate_header(ch, xlen)
                        size_data = ch * (DATA_SIZE + 2 * xlen * 4)
                        payload_bytes = await reader.readexactly(size_data)

                        now = time.monotonic()
                        if min_interval > 0.0 and (now - last_parse) < min_interval:
                            continue
                        last_parse = now

                        frame = parse_meter_packet(
                            header_bytes, payload_bytes, timestamp=now
                        )
                        for cb in list(self._subscribers):
                            try:
                                cb(frame)
                            except Exception:
                                _LOGGER.exception("Error in HQPlayer meter subscriber")

                except asyncio.CancelledError:
                    raise
                except (asyncio.IncompleteReadError, OSError, TimeoutError, ValueError) as err:
                    if not self._subscribers or self._task is not current_task:
                        break
                    _LOGGER.debug(
                        "HQPlayer meter stream %s:%s disconnected (%s); retrying in %.1fs",
                        self.host,
                        self.port,
                        err,
                        backoff,
                    )
                finally:
                    if writer is not None:
                        self._close_writer(writer)

                if self._subscribers and self._task is current_task:
                    await asyncio.sleep(backoff)
                    backoff = min(backoff * 2.0, 10.0)
        except asyncio.CancelledError:
            pass
        finally:
            if self._task is current_task:
                self._close_writer()
