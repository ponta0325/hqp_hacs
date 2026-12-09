"""Asyncio TCP 4321 XML-over-TCP client for HQPlayer Control API."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
import logging
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr

from .const import DEFAULT_CONFIG_PROFILE, DEFAULT_PORT, DEFAULT_TIMEOUT

_LOGGER = logging.getLogger(__name__)

_STATE_MAP = {
    "0": "stopped",
    "1": "paused",
    "2": "playing",
}
_MAX_XML_BYTES = 1_048_576


class HQPlayerError(Exception):
    """Base exception for HQPlayer API errors."""


class HQPlayerConnectionError(HQPlayerError):
    """Raised when connection to HQPlayer fails or drops."""


class HQPlayerCommandError(HQPlayerError):
    """Raised when HQPlayer returns a non-OK command result."""


@dataclass
class HQPlayerState:
    """Snapshot of HQPlayer engine state and available options."""

    state: str = "unknown"
    volume: float | None = None
    volume_min: float | None = None
    volume_max: float | None = None
    volume_enabled: bool = True
    filter_1x: str | None = None
    filter_nx: str | None = None
    shaper: str | None = None
    output_mode: str | None = None
    sample_rate: str | None = None
    matrix_profile: str | None = None
    junk_filter: str | None = None
    config_profile: str | None = None
    input_sample_rate: str | None = None
    output_sample_rate: str | None = None
    input_format: str | None = None
    input_bits: str | None = None
    output_format: str | None = None
    output_bits: str | None = None
    active_filter: str | None = None
    active_shaper: str | None = None
    apod: int | None = None
    clips: int | None = None

    filters_1x: list[str] = field(default_factory=list)
    filters_nx: list[str] = field(default_factory=list)
    shapers: list[str] = field(default_factory=list)
    output_modes: list[str] = field(default_factory=list)
    sample_rates: list[str] = field(default_factory=list)
    matrix_profiles: list[str] = field(default_factory=list)
    junk_filters: list[str] = field(default_factory=list)
    config_profiles: list[str] = field(default_factory=list)


class HQPlayerClient:
    """Asyncio client for HQPlayer Control API (TCP 4321 / XML-over-TCP)."""

    def __init__(
        self,
        host: str,
        port: int = DEFAULT_PORT,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        """Initialize the client."""
        self.host = host
        self.port = port
        self.timeout = timeout
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._lock = asyncio.Lock()

        # Name <-> value / index mappings populated from Get* commands
        self._filter_name_to_val: dict[str, str] = {}
        self._filter_id_to_name: dict[str, str] = {}
        self._current_filter_1x_idx: str | None = None
        self._current_filter_nx_idx: str | None = None
        self._shaper_name_to_val: dict[str, str] = {}
        self._shaper_id_to_name: dict[str, str] = {}
        self._mode_name_to_val: dict[str, str] = {}
        self._mode_id_to_name: dict[str, str] = {}
        self._rate_name_to_val: dict[str, str] = {}
        self._rate_id_to_name: dict[str, str] = {}
        self._junk_filter_name_to_val: dict[str, str] = {}
        self._junk_filter_val_to_name: dict[str, str] = {}
        self._options_loaded = False

    @property
    def connected(self) -> bool:
        """Return True if socket is currently open."""
        return self._writer is not None and not self._writer.is_closing()

    async def connect(self) -> None:
        """Open TCP connection to HQPlayer."""
        if self.connected:
            return
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port),
                timeout=self.timeout,
            )
        except (OSError, TimeoutError) as err:
            self._reader = None
            self._writer = None
            raise HQPlayerConnectionError(
                f"Failed to connect to {self.host}:{self.port}: {err}"
            ) from err

    async def disconnect(self) -> None:
        """Close TCP connection."""
        if self._writer is not None:
            try:
                self._writer.close()
                await self._writer.wait_closed()
            except OSError:
                pass
            finally:
                self._reader = None
                self._writer = None

    async def _send_command(
        self, xml_command: str, *, check_result: bool = False
    ) -> ET.Element:
        """Send an XML command and read a single complete XML response element."""
        async with self._lock:
            payload = f'<?xml version="1.0" encoding="UTF-8"?>{xml_command}\n'.encode(
                "utf-8"
            )
            last_err: Exception | None = None
            for attempt in range(2):
                was_connected = self.connected
                if not was_connected:
                    await self.connect()

                assert self._reader is not None
                assert self._writer is not None

                try:
                    self._writer.write(payload)
                    await asyncio.wait_for(self._writer.drain(), timeout=self.timeout)
                    resp = await asyncio.wait_for(
                        self._read_xml_element(self._reader),
                        timeout=self.timeout,
                    )
                    result = resp.attrib.get("result")
                    if result not in (None, "OK"):
                        _LOGGER.warning(
                            "HQPlayer command %s returned: %s",
                            xml_command,
                            ET.tostring(resp, encoding="unicode"),
                        )
                        if check_result:
                            detail = (resp.text or "").strip()
                            msg = (
                                f"HQPlayer command {xml_command} failed with result={result!r}"
                            )
                            if detail:
                                msg += f" ({detail})"
                            raise HQPlayerCommandError(msg)
                    return resp
                except (OSError, TimeoutError, EOFError, ET.ParseError, ValueError) as err:
                    await self.disconnect()
                    last_err = err
                    if was_connected and attempt == 0:
                        _LOGGER.debug(
                            "Reconnecting after idle socket error (%s): %s",
                            xml_command,
                            err,
                        )
                        continue
                    break

            raise HQPlayerConnectionError(
                f"Communication error with {self.host}:{self.port}: {last_err}"
            ) from last_err

    @staticmethod
    async def _read_xml_element(reader: asyncio.StreamReader) -> ET.Element:
        """Read from stream until a complete root XML element is parsed."""
        parser = ET.XMLPullParser(events=("start", "end"))
        depth = 0
        total_bytes = 0
        root: ET.Element | None = None

        while True:
            chunk = await reader.read(4096)
            if not chunk:
                raise EOFError("Connection closed by HQPlayer")
            total_bytes += len(chunk)
            if total_bytes > _MAX_XML_BYTES:
                raise ValueError("XML response exceeded maximum size")
            parser.feed(chunk)
            for event, elem in parser.read_events():
                if event == "start":
                    if depth == 0:
                        root = elem
                    depth += 1
                elif event == "end":
                    depth -= 1
                    if depth == 0 and root is not None:
                        return root

    @staticmethod
    def _parse_int(value: str | None) -> int | None:
        """Safely parse an int attribute."""
        if value is None or value == "":
            return None
        try:
            return int(value)
        except ValueError:
            return None

    @staticmethod
    def _parse_float(value: str | None) -> float | None:
        """Safely parse a float attribute."""
        if value is None or value == "":
            return None
        try:
            return float(value)
        except ValueError:
            return None

    async def get_status(self) -> ET.Element:
        """Fetch raw Status XML element."""
        return await self._send_command("<Status/>")

    async def get_state(self) -> ET.Element:
        """Fetch raw State XML element."""
        return await self._send_command("<State/>")

    async def get_filters(self) -> tuple[list[str], list[str]]:
        """Fetch available filters (<FiltersItem>)."""
        resp = await self._send_command("<GetFilters/>")
        names: list[str] = []
        n2k: dict[str, str] = {}
        k2n: dict[str, str] = {}
        for child in resp.findall(".//FiltersItem"):
            name = child.attrib.get("name")
            idx = child.attrib.get("index")
            if name and idx is not None:
                names.append(name)
                n2k[name] = idx
                k2n[idx] = name
        self._filter_name_to_val = n2k
        self._filter_id_to_name = k2n
        return names, list(names)

    async def get_shapers(self) -> list[str]:
        """Fetch available shapers / modulators (<ShapersItem>)."""
        resp = await self._send_command("<GetShapers/>")
        names: list[str] = []
        n2k: dict[str, str] = {}
        k2n: dict[str, str] = {}
        for child in resp.findall(".//ShapersItem"):
            name = child.attrib.get("name")
            idx = child.attrib.get("index")
            if name and idx is not None:
                names.append(name)
                n2k[name] = idx
                k2n[idx] = name
        self._shaper_name_to_val = n2k
        self._shaper_id_to_name = k2n
        return names

    async def get_output_modes(self) -> list[str]:
        """Fetch available output modes (<ModesItem>)."""
        resp = await self._send_command("<GetModes/>")
        names: list[str] = []
        n2k: dict[str, str] = {}
        k2n: dict[str, str] = {}
        for child in resp.findall(".//ModesItem"):
            name = child.attrib.get("name")
            idx = child.attrib.get("index")
            if name and idx is not None:
                names.append(name)
                n2k[name] = idx
                k2n[idx] = name
        self._mode_name_to_val = n2k
        self._mode_id_to_name = k2n
        return names

    async def get_sample_rates(self) -> list[str]:
        """Fetch available sample rates (<RatesItem>)."""
        resp = await self._send_command("<GetRates/>")
        names: list[str] = []
        n2k: dict[str, str] = {}
        k2n: dict[str, str] = {}
        for child in resp.findall(".//RatesItem"):
            name = child.attrib.get("name")
            val = child.attrib.get("value")
            if name and val is not None:
                names.append(name)
                n2k[name] = val
                k2n[val] = name
        self._rate_name_to_val = n2k
        self._rate_id_to_name = k2n
        return names

    async def get_matrix_profiles(self) -> list[str]:
        """Fetch available matrix profiles (<MatrixListProfiles/>) sorted A-Z."""
        resp = await self._send_command("<MatrixListProfiles/>")
        profiles = [
            child.attrib["name"]
            for child in resp.findall("MatrixProfile")
            if child.attrib.get("name")
        ]
        return sorted(profiles, key=str.casefold)

    async def get_matrix_profile(self) -> str | None:
        """Fetch currently active matrix profile (<MatrixGetProfile/>)."""
        resp = await self._send_command("<MatrixGetProfile/>")
        return resp.attrib.get("value")

    async def get_junk_filters(self) -> list[str]:
        """Fetch available playback/junk filters (<JunkFiltersItem>)."""
        resp = await self._send_command("<GetJunkFilters/>")
        names: list[str] = []
        n2v: dict[str, str] = {}
        v2n: dict[str, str] = {}
        for child in resp.findall(".//JunkFiltersItem"):
            name = child.attrib.get("name")
            idx = child.attrib.get("index")
            if name and idx is not None:
                names.append(name)
                n2v[name] = idx
                v2n[idx] = name
        self._junk_filter_name_to_val = n2v
        self._junk_filter_val_to_name = v2n
        return names

    async def get_configuration_list(self) -> tuple[list[str], str | None]:
        """Fetch configuration profiles and active profile (<ConfigurationList/>)."""
        try:
            resp = await self._send_command("<ConfigurationList/>", check_result=True)
        except HQPlayerError:
            return [], None
        active_raw = resp.attrib.get("active", "")
        active_name = DEFAULT_CONFIG_PROFILE if active_raw == "" else active_raw
        items = [
            child.attrib["name"]
            for child in resp.findall("ConfigurationItem")
            if child.attrib.get("name")
        ]
        profiles = list(dict.fromkeys([DEFAULT_CONFIG_PROFILE, *items]))
        if active_name not in profiles:
            profiles.append(active_name)
        return profiles, active_name

    async def get_volume_range(self) -> tuple[float | None, float | None, bool]:
        """Fetch volume range and enabled flag (<VolumeRange/>)."""
        resp = await self._send_command("<VolumeRange/>")
        return (
            self._parse_float(resp.attrib.get("min")),
            self._parse_float(resp.attrib.get("max")),
            resp.attrib.get("enabled", "1") == "1",
        )

    def invalidate_options_cache(self) -> None:
        """Mark cached option lists as stale so the next poll refreshes them."""
        self._options_loaded = False

    def apply_status_metrics(
        self, status_el: ET.Element, current: HQPlayerState
    ) -> HQPlayerState:
        """Update playback state, I/O sample rates/formats, apod, and clips from <Status>."""
        s_attrs = status_el.attrib
        meta = status_el.find("metadata")
        meta_attrs = meta.attrib if meta is not None else {}

        raw_state = s_attrs.get("state")
        state_str = (
            _STATE_MAP.get(raw_state, raw_state)
            if raw_state is not None
            else current.state
        )
        input_sr = meta_attrs.get("samplerate")
        input_bits_raw = meta_attrs.get("bits")
        input_bits = f"{input_bits_raw}bit" if input_bits_raw else None
        sdm = meta_attrs.get("sdm")
        input_fmt = "DSD" if sdm == "1" else ("PCM" if sdm == "0" else None)
        output_sr = s_attrs.get("active_rate")
        output_fmt = s_attrs.get("active_mode")
        active_bits = s_attrs.get("active_bits")
        output_bits = f"{active_bits}bit" if active_bits else None
        apod = self._parse_int(s_attrs.get("apod"))
        clips = self._parse_int(s_attrs.get("clips"))
        active_filter = s_attrs.get("active_filter")
        active_shaper = s_attrs.get("active_shaper")
        junk_val = s_attrs.get("filter_junk")

        return replace(
            current,
            state=state_str,
            junk_filter=(
                self._junk_filter_val_to_name.get(junk_val, junk_val)
                if junk_val is not None
                else current.junk_filter
            ),
            input_sample_rate=input_sr,
            input_format=input_fmt,
            input_bits=input_bits,
            output_sample_rate=output_sr,
            output_format=output_fmt,
            output_bits=output_bits,
            active_filter=active_filter if active_filter else current.active_filter,
            active_shaper=active_shaper if active_shaper else current.active_shaper,
            apod=apod if apod is not None else current.apod,
            clips=clips if clips is not None else current.clips,
        )

    async def subscribe_status(
        self,
        on_status: Callable[[ET.Element], Awaitable[None]],
        stop_event: asyncio.Event,
        *,
        on_connect: Callable[[], Awaitable[None]] | None = None,
        on_disconnect: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        """Maintain a dedicated <Status subscribe="1"/> stream until stopped."""
        while not stop_event.is_set():
            writer: asyncio.StreamWriter | None = None
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(self.host, self.port),
                    timeout=self.timeout,
                )
                writer.write(
                    b'<?xml version="1.0" encoding="UTF-8"?><Status subscribe="1"/>\n'
                )
                await asyncio.wait_for(writer.drain(), timeout=self.timeout)
                if on_connect is not None:
                    await on_connect()
                while not stop_event.is_set():
                    elem = await self._read_xml_element(reader)
                    if elem.tag == "Status":
                        await on_status(elem)
            except asyncio.CancelledError:
                raise
            except (OSError, TimeoutError, EOFError, ET.ParseError, ValueError) as err:
                _LOGGER.debug("Status subscription disconnected: %s", err)
                if not stop_event.is_set() and on_disconnect is not None:
                    await on_disconnect()
            finally:
                if writer is not None:
                    try:
                        writer.close()
                        await writer.wait_closed()
                    except OSError:
                        pass

            if not stop_event.is_set():
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=5.0)
                except TimeoutError:
                    pass

    async def fetch_light_state(
        self,
        current: HQPlayerState | None,
        *,
        include_config_profiles: bool = True,
    ) -> HQPlayerState:
        """Fetch only lightweight state (<Status/>, <State/>, Matrix, VolumeRange)."""
        if not self._options_loaded or current is None:
            return await self.fetch_full_state(
                include_config_profiles=include_config_profiles
            )

        status_el = await self.get_status()
        state_el = await self.get_state()
        matrix_current = await self.get_matrix_profile()
        config_profiles, config_profile = (
            await self.get_configuration_list()
            if include_config_profiles
            else ([], None)
        )
        vol_min, vol_max, vol_enabled = await self.get_volume_range()

        return self._build_state(
            status_el=status_el,
            state_el=state_el,
            filters_1x=current.filters_1x,
            filters_nx=current.filters_nx,
            shapers=current.shapers,
            output_modes=current.output_modes,
            sample_rates=current.sample_rates,
            matrix_profiles=current.matrix_profiles,
            matrix_current=matrix_current,
            junk_filters=current.junk_filters,
            config_profiles=config_profiles or current.config_profiles,
            config_profile=config_profile,
            vol_min=vol_min,
            vol_max=vol_max,
            vol_enabled=vol_enabled,
        )

    async def fetch_full_state(
        self, *, include_config_profiles: bool = True
    ) -> HQPlayerState:
        """Fetch current status, engine state, and all dynamic option lists."""
        status_el = await self.get_status()
        state_el = await self.get_state()
        filters_1x, filters_nx = await self.get_filters()
        shapers = await self.get_shapers()
        output_modes = await self.get_output_modes()
        sample_rates = await self.get_sample_rates()
        matrix_profiles = await self.get_matrix_profiles()
        matrix_current = await self.get_matrix_profile()
        junk_filters = await self.get_junk_filters()
        config_profiles, config_profile = (
            await self.get_configuration_list()
            if include_config_profiles
            else ([], None)
        )
        vol_min, vol_max, vol_enabled = await self.get_volume_range()
        self._options_loaded = True

        return self._build_state(
            status_el=status_el,
            state_el=state_el,
            filters_1x=filters_1x,
            filters_nx=filters_nx,
            shapers=shapers,
            output_modes=output_modes,
            sample_rates=sample_rates,
            matrix_profiles=matrix_profiles,
            matrix_current=matrix_current,
            junk_filters=junk_filters,
            config_profiles=config_profiles,
            config_profile=config_profile,
            vol_min=vol_min,
            vol_max=vol_max,
            vol_enabled=vol_enabled,
        )

    def _build_state(
        self,
        *,
        status_el: ET.Element,
        state_el: ET.Element,
        filters_1x: list[str],
        filters_nx: list[str],
        shapers: list[str],
        output_modes: list[str],
        sample_rates: list[str],
        matrix_profiles: list[str],
        matrix_current: str | None,
        junk_filters: list[str],
        config_profiles: list[str],
        config_profile: str | None,
        vol_min: float | None,
        vol_max: float | None,
        vol_enabled: bool,
    ) -> HQPlayerState:
        """Assemble HQPlayerState from XML elements and option lists."""

        s_attrs = status_el.attrib
        st_attrs = state_el.attrib
        meta = status_el.find("metadata")
        meta_attrs = meta.attrib if meta is not None else {}

        raw_state = st_attrs.get("state") or s_attrs.get("state", "unknown")
        state_str = _STATE_MAP.get(raw_state, raw_state)

        filter_1x_val = st_attrs.get("filter1x") or st_attrs.get("filter")
        filter_nx_val = st_attrs.get("filterNx") or st_attrs.get("filter")
        self._current_filter_1x_idx = filter_1x_val
        self._current_filter_nx_idx = filter_nx_val
        shaper_val = st_attrs.get("shaper")
        mode_val = st_attrs.get("mode") or st_attrs.get("active_mode")
        rate_val = st_attrs.get("rate")
        junk_val = st_attrs.get("filter_junk") or s_attrs.get("filter_junk")

        input_sr = meta_attrs.get("samplerate")
        input_bits_raw = meta_attrs.get("bits")
        input_bits = f"{input_bits_raw}bit" if input_bits_raw else None
        sdm = meta_attrs.get("sdm")
        input_fmt = "DSD" if sdm == "1" else ("PCM" if sdm == "0" else None)
        output_sr = s_attrs.get("active_rate") or st_attrs.get("active_rate")
        output_fmt = s_attrs.get("active_mode")
        active_bits = s_attrs.get("active_bits")
        output_bits = f"{active_bits}bit" if active_bits else None

        return HQPlayerState(
            state=state_str,
            volume=self._parse_float(
                st_attrs.get("volume") or s_attrs.get("volume")
            ),
            volume_min=vol_min,
            volume_max=vol_max,
            volume_enabled=vol_enabled,
            filter_1x=(
                self._filter_id_to_name.get(filter_1x_val, filter_1x_val)
                if filter_1x_val is not None
                else s_attrs.get("active_filter")
            ),
            filter_nx=(
                self._filter_id_to_name.get(filter_nx_val, filter_nx_val)
                if filter_nx_val is not None
                else s_attrs.get("active_filter")
            ),
            shaper=(
                self._shaper_id_to_name.get(shaper_val, shaper_val)
                if shaper_val is not None
                else s_attrs.get("active_shaper")
            ),
            output_mode=(
                s_attrs.get("active_mode")
                or (
                    self._mode_id_to_name.get(mode_val, mode_val)
                    if mode_val is not None
                    else None
                )
            ),
            sample_rate=(
                self._rate_id_to_name.get(rate_val, rate_val)
                if rate_val is not None
                else output_sr
            ),
            matrix_profile=matrix_current or st_attrs.get("matrix_profile"),
            junk_filter=(
                self._junk_filter_val_to_name.get(junk_val, junk_val)
                if junk_val is not None
                else None
            ),
            config_profile=config_profile,
            input_sample_rate=input_sr,
            output_sample_rate=output_sr,
            input_format=input_fmt,
            input_bits=input_bits,
            output_format=output_fmt,
            output_bits=output_bits,
            active_filter=s_attrs.get("active_filter") or None,
            active_shaper=s_attrs.get("active_shaper") or None,
            apod=self._parse_int(s_attrs.get("apod")),
            clips=self._parse_int(s_attrs.get("clips")),
            filters_1x=filters_1x,
            filters_nx=filters_nx,
            shapers=shapers,
            output_modes=output_modes,
            sample_rates=sample_rates,
            matrix_profiles=matrix_profiles,
            junk_filters=junk_filters,
            config_profiles=config_profiles,
        )

    async def set_volume(self, volume_db: float) -> None:
        """Set volume in dB."""
        await self._send_command(
            f'<Volume value="{volume_db:.1f}"/>', check_result=True
        )

    async def set_filters(
        self, name_1x: str | None = None, name_nx: str | None = None
    ) -> None:
        """Set 1x and/or Nx filters in one <SetFilter/> command."""
        if name_1x is None and name_nx is None:
            return
        idx_1x = (
            self._filter_name_to_val.get(name_1x, name_1x)
            if name_1x is not None
            else self._current_filter_1x_idx
        )
        idx_nx = (
            self._filter_name_to_val.get(name_nx, name_nx)
            if name_nx is not None
            else self._current_filter_nx_idx
        )
        if idx_1x is None:
            idx_1x = idx_nx
        if idx_nx is None:
            idx_nx = idx_1x
        await self._send_command(
            f"<SetFilter value={quoteattr(str(idx_nx))} value1x={quoteattr(str(idx_1x))}/>",
            check_result=True,
        )
        self._current_filter_1x_idx = idx_1x
        self._current_filter_nx_idx = idx_nx

    async def set_filter_1x(self, name: str) -> None:
        """Set 1x filter independently (<SetFilter value="{nx}" value1x="{1x}"/>)."""
        await self.set_filters(name_1x=name)

    async def set_filter_nx(self, name: str) -> None:
        """Set Nx filter independently (<SetFilter value="{nx}" value1x="{1x}"/>)."""
        await self.set_filters(name_nx=name)

    async def set_shaper(self, name: str) -> None:
        """Set shaper / modulator by name (<SetShaping value="{index}"/>)."""
        val = self._shaper_name_to_val.get(name, name)
        await self._send_command(
            f"<SetShaping value={quoteattr(str(val))}/>", check_result=True
        )

    async def set_output_mode(self, name: str) -> None:
        """Set output mode by name (maps to HQPlayer index)."""
        val = self._mode_name_to_val.get(name, name)
        await self._send_command(
            f"<SetMode value={quoteattr(str(val))}/>", check_result=True
        )
        self.invalidate_options_cache()

    async def set_sample_rate(self, name: str) -> None:
        """Set output sample rate by name (maps to HQPlayer value)."""
        val = self._rate_name_to_val.get(name, name)
        await self._send_command(
            f"<SetRate value={quoteattr(str(val))}/>", check_result=True
        )

    async def set_matrix_profile(self, name: str) -> None:
        """Set matrix profile (<MatrixSetProfile value="..."/>).

        When HQPlayer is stopped with an empty playlist, MatrixSetProfile
        updates the active profile but still returns result="Error" due to
        clPlaylist::GetTrackFile(). Verify via MatrixGetProfile before failing.
        """
        try:
            await self._send_command(
                f"<MatrixSetProfile value={quoteattr(name)}/>", check_result=True
            )
        except HQPlayerCommandError:
            if await self.get_matrix_profile() == name:
                _LOGGER.debug(
                    "MatrixSetProfile(%r) returned Error but profile is active; ignoring",
                    name,
                )
                return
            raise

    async def set_junk_filter(self, name: str) -> None:
        """Set playback/junk filter by name (<SetJunkFilter value="..."/>)."""
        val = self._junk_filter_name_to_val.get(name, name)
        await self._send_command(
            f"<SetJunkFilter value={quoteattr(str(val))}/>", check_result=True
        )
