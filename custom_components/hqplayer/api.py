"""Async REST API client for HQPTuner (default Port 8092, stdlib + aiohttp session)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
import json
import logging
from typing import Any
from urllib.parse import quote, urlsplit

from .const import DEFAULT_HQPTUNER_PORT, DEFAULT_LOAD_TIMEOUT, DEFAULT_TIMEOUT

_LOGGER = logging.getLogger(__name__)

_LOGIN_COOKIE_NAME = "hqptuner_login"
_DSD_FLOOR = 2_822_400

_STATE_MAP = {
    "0": "stopped",
    "1": "paused",
    "2": "playing",
}


class HQPTunerError(Exception):
    """Base exception for HQPTuner REST API errors."""


class HQPTunerConnectionError(HQPTunerError):
    """Raised when HQPTuner is unreachable or times out."""


class HQPTunerAuthError(HQPTunerError):
    """Raised when HQPTuner requires login or rejects credentials."""


@dataclass
class HQPlayerState:
    """Snapshot of HQPlayer / HQPTuner state and available options."""

    state: str = "unknown"
    active_chain: str | None = None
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
    live_preset: str | None = None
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
    live_presets: list[str] = field(default_factory=list)
    signal_path_playing: bool = False
    signal_path_stages: list[dict[str, Any]] = field(default_factory=list)


def build_hqptuner_base_url(
    url: str, port: int | None = DEFAULT_HQPTUNER_PORT
) -> str:
    """Normalize an HQPTuner host/URL and optional port into a base URL."""
    raw = url.strip()
    if not raw:
        raise ValueError("HQPTuner URL must not be empty")
    if any(ch.isspace() or ord(ch) < 32 for ch in raw):
        raise ValueError(f"HQPTuner URL contains invalid whitespace: {url!r}")

    if "://" not in raw:
        if raw.count(":") > 1 and not raw.startswith("["):
            raw = f"[{raw}]"
        raw = f"http://{raw}"

    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Unsupported HQPTuner URL scheme: {parsed.scheme!r}")

    hostname = parsed.hostname
    if not hostname:
        raise ValueError(f"HQPTuner URL is missing a hostname: {url!r}")

    parsed_port = parsed.port
    if parsed_port is None and port is not None:
        effective_port = int(port)
        if not 1 <= effective_port <= 65535:
            raise ValueError(f"Invalid HQPTuner port: {port!r}")
    else:
        effective_port = parsed_port

    host_part = f"[{hostname}]" if ":" in hostname else hostname
    netloc = (
        f"{host_part}:{effective_port}" if effective_port is not None else host_part
    )
    base_path = parsed.path.rstrip("/")
    return f"{scheme}://{netloc}{base_path}"


def extract_hostname(url: str) -> str:
    """Extract hostname from a normalized or raw HQPTuner URL."""
    base = build_hqptuner_base_url(url, None)
    parsed = urlsplit(base)
    return parsed.hostname or ""


def parse_profiles_from_config(payload: dict[str, Any]) -> tuple[list[str], str | None]:
    """Extract (profiles, active_profile) from HQPTuner GET /api/config JSON."""
    if not isinstance(payload, dict):
        return [], None
    data = payload["data"] if isinstance(payload.get("data"), dict) else payload
    if not isinstance(data, dict):
        return [], None

    profiles_obj = data.get("profiles")
    options = (
        profiles_obj.get("options", []) if isinstance(profiles_obj, dict) else []
    )
    profiles: list[str] = []
    if isinstance(options, list):
        for opt in options:
            if not isinstance(opt, dict):
                continue
            name = str(opt.get("value", "")).strip()
            if name and name not in profiles:
                profiles.append(name)

    active_raw = data.get("active")
    if active_raw is None and isinstance(profiles_obj, dict):
        active_raw = profiles_obj.get("value")
    active = str(active_raw).strip() if active_raw is not None else ""
    active_name: str | None = active or None
    if active_name and active_name not in profiles:
        profiles.append(active_name)

    return profiles, active_name


def parse_live_presets(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract live preset records from GET /api/livepresets JSON."""
    if not isinstance(payload, dict):
        return []
    presets = payload.get("presets")
    if not isinstance(presets, list):
        return []
    return [p for p in presets if isinstance(p, dict) and p.get("name")]


def match_active_live_preset(
    presets: list[dict[str, Any]],
    *,
    active_chain: str | None,
    output_mode: str | None,
    filter_1x: str | None,
    filter_nx: str | None,
    shaper: str | None,
    junk_filter: str | None,
    preferred_name: str | None = None,
) -> str | None:
    """Match current live DSP settings against saved HQPTuner live presets."""
    current_by_field = {
        "mode": output_mode,
        "filter1x": filter_1x,
        "oversampling1x": filter_1x,
        "filter": filter_nx,
        "oversampling": filter_nx,
        "dither": shaper,
        "modulator": shaper,
        "junk_filter": junk_filter,
    }
    matches: list[tuple[int, str]] = []
    for preset in presets:
        name = str(preset.get("name", "")).strip()
        if not name:
            continue
        chain = preset.get("chain")
        if chain and active_chain and str(chain).lower() != active_chain.lower():
            continue
        names_map = preset.get("names")
        if not isinstance(names_map, dict) or not names_map:
            continue
        matched_count = 0
        all_match = True
        for field_key, expected in names_map.items():
            if field_key not in current_by_field:
                continue
            actual = current_by_field[field_key]
            if actual is None or str(actual) != str(expected):
                all_match = False
                break
            matched_count += 1
        if all_match and matched_count > 0:
            matches.append((matched_count, name))

    if not matches:
        return None
    if preferred_name and any(name == preferred_name for _, name in matches):
        return preferred_name
    matches.sort(key=lambda item: item[0], reverse=True)
    return matches[0][1]


def _mode_name_to_form_value(name: str) -> str:
    """Translate HQPlayer mode display name to HQPTuner live-lane form value."""
    low = name.strip().lower()
    if low == "pcm":
        return "pcm"
    if low.startswith("sdm") or "dsd" in low:
        return "sdm"
    if low in ("[source]", "source", "auto"):
        return "auto"
    return low


def _extract_login_cookie(resp: Any) -> str | None:
    """Extract hqptuner_login cookie value from an aiohttp-like response."""
    cookies = getattr(resp, "cookies", None)
    if cookies is not None:
        morsel = cookies.get(_LOGIN_COOKIE_NAME)
        if morsel is not None:
            val = getattr(morsel, "value", str(morsel))
            if val:
                return str(val)

    headers = getattr(resp, "headers", None)
    if headers is None:
        return None

    raw_headers: list[str] = []
    getall = getattr(headers, "getall", None)
    if callable(getall):
        raw_headers = list(getall("Set-Cookie", []))
    else:
        single = headers.get("Set-Cookie", "")
        if single:
            raw_headers = [single]

    for header in raw_headers:
        jar = SimpleCookie()
        try:
            jar.load(header)
        except Exception:
            continue
        morsel = jar.get(_LOGIN_COOKIE_NAME)
        if morsel is not None and morsel.value:
            return morsel.value
    return None


def _extract_error_detail(body: str) -> str:
    """Extract code/detail summary from an HQPTuner JSON error body."""
    if not body:
        return ""
    try:
        parsed = json.loads(body)
    except ValueError:
        return body.strip()[:200]
    if not isinstance(parsed, dict):
        return body.strip()[:200]
    code = parsed.get("code")
    detail = parsed.get("detail")
    if code and detail:
        return f"{code}: {detail}"
    if detail:
        return str(detail)
    if code:
        return str(code)
    return ""


def _parse_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _is_truthy(value: Any) -> bool:
    """Return True for HQPTuner boolean/flag representations."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "on", "yes")
    return False


def format_signal_hz(rate: Any) -> str:
    """Format sample rate in Hz as MHz / kHz / Hz (matching SignalPath.js)."""
    num = _parse_float(rate)
    if not num or num <= 0:
        return "—"
    if num >= 1_000_000:
        return f"{num / 1_000_000:.3f}".rstrip("0").rstrip(".") + " MHz"
    if num >= 1_000:
        return f"{num / 1_000:.3f}".rstrip("0").rstrip(".") + " kHz"
    return f"{int(round(num))} Hz"


def _form_field_map(payload: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Index form fields from /api/config or /api/matrix by field name."""
    if not isinstance(payload, dict):
        return {}
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if not isinstance(data, dict):
        return {}
    fields = data.get("fields")
    if not isinstance(fields, list):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for item in fields:
        if isinstance(item, dict) and item.get("name"):
            out[str(item["name"])] = item
    return out


def _resolve_form_label(
    fields_by_name: dict[str, dict[str, Any]],
    file_map: dict[str, Any],
    key: str,
) -> str:
    """Resolve current form value and map through field options to human label."""
    field_entry = fields_by_name.get(key)
    raw = file_map.get(key)
    if raw in (None, "") and field_entry is not None:
        raw = field_entry.get("value")
    if raw in (None, ""):
        return ""
    raw_str = str(raw)
    if field_entry is not None:
        options = field_entry.get("options")
        if isinstance(options, list):
            for opt in options:
                if isinstance(opt, dict) and str(opt.get("value", "")) == raw_str:
                    label = opt.get("label")
                    if label not in (None, ""):
                        return str(label)
    return raw_str


def build_signal_path(
    *,
    raw_state: Any,
    status_attrs: dict[str, Any],
    meta_attrs: dict[str, Any],
    config_p: dict[str, Any] | None,
    matrix_p: dict[str, Any] | None,
    volume_enabled: bool,
    vol_min: float | None,
    vol_max: float | None,
    fallback_filter: str | None = None,
    fallback_shaper: str | None = None,
) -> tuple[bool, list[dict[str, Any]]]:
    """Build HQPTuner SignalPath stages in physical processing order."""
    playing = str(raw_state) == "2"

    in_sr = meta_attrs.get("samplerate")
    in_sr_num = _parse_float(in_sr) or 0.0
    in_bits = meta_attrs.get("bits")
    source_val = (
        f"{format_signal_hz(in_sr)} / {in_bits or '?'}bit"
        if playing and in_sr_num > 0
        else "—"
    )

    out_sr = status_attrs.get("active_rate")
    out_sr_num = _parse_float(out_sr) or 0.0
    out_bits_num = _parse_int(status_attrs.get("active_bits"))
    if playing and out_sr_num > 0:
        if out_bits_num:
            output_val = f"{format_signal_hz(out_sr)} / {out_bits_num}bit"
        elif out_sr_num >= _DSD_FLOOR:
            output_val = f"{format_signal_hz(out_sr)} / 1bit"
        else:
            output_val = format_signal_hz(out_sr)
    else:
        output_val = "—"

    source_stage: dict[str, Any] = {
        "stage": "source",
        "label": "Source",
        "value": source_val,
    }
    output_stage: dict[str, Any] = {
        "stage": "output",
        "label": "Output",
        "value": output_val,
        "hero": True,
    }

    dsd_in = _is_truthy(meta_attrs.get("sdm")) or (in_sr_num >= _DSD_FLOOR)
    sdm_out = out_sr_num >= _DSD_FLOOR

    cfg_data = (
        config_p.get("data")
        if isinstance(config_p, dict) and isinstance(config_p.get("data"), dict)
        else (config_p if isinstance(config_p, dict) else {})
    )
    file_map = cfg_data.get("file") if isinstance(cfg_data.get("file"), dict) else {}
    cfg_fields = _form_field_map(config_p)
    mx_fields = _form_field_map(matrix_p)

    direct_sdm_raw = file_map.get("direct_sdm")
    if direct_sdm_raw is None and "direct_sdm" in cfg_fields:
        direct_sdm_raw = cfg_fields["direct_sdm"].get("value")
    if dsd_in and sdm_out and _is_truthy(direct_sdm_raw):
        return playing, [
            source_stage,
            {"stage": "direct-sdm", "label": "Direct SDM", "value": "Bit-perfect"},
            output_stage,
        ]

    stages: list[dict[str, Any]] = [source_stage]

    matrix_raw = mx_fields["enabled"].get("value") if "enabled" in mx_fields else file_map.get("matrix_enabled")
    matrix_on = _is_truthy(matrix_raw)
    if matrix_on:
        stages.append({"stage": "matrix", "label": "Matrix", "value": "On"})
        cf_on = _is_truthy(mx_fields.get("post_bauer_enabled", {}).get("value"))
        loud_raw = _is_truthy(mx_fields.get("post_loudness_enabled", {}).get("value"))
        vol_fixed = _is_truthy(file_map.get("volume_fixed")) or _is_truthy(
            file_map.get("fixed_volume_enabled")
        )
        zero_range = vol_min is not None and vol_max is not None and vol_min == 0 and vol_max == 0
        volume_pinned = (not volume_enabled) or vol_fixed or zero_range
        loud_on = loud_raw and not volume_pinned
        if cf_on and loud_on:
            stages.append({"stage": "dsp", "label": "DSP", "value": "On"})
        elif cf_on:
            stages.append({"stage": "crossfeed", "label": "Crossfeed", "value": "On"})
        elif loud_on:
            stages.append({"stage": "loudness", "label": "Loudness", "value": "On"})

    active_filter = str(status_attrs.get("active_filter") or fallback_filter or "")
    active_shaper = str(status_attrs.get("active_shaper") or fallback_shaper or "")

    if dsd_in and sdm_out:
        stages.append(
            {
                "stage": "sdm-integrator",
                "label": "Remodulator structure",
                "value": _resolve_form_label(cfg_fields, file_map, "integrator") or "—",
            }
        )
        stages.append(
            {
                "stage": "sdm-conversion",
                "label": "Rate conversion",
                "value": _resolve_form_label(cfg_fields, file_map, "sdm_conversion") or "—",
            }
        )
    elif dsd_in:
        stages.append(
            {
                "stage": "noise-filter",
                "label": "Noise filter",
                "value": _resolve_form_label(cfg_fields, file_map, "noise_filter") or "—",
            }
        )
        stages.append(
            {
                "stage": "pcm-conversion",
                "label": "Decimation filter",
                "value": _resolve_form_label(cfg_fields, file_map, "pcm_conversion") or "—",
            }
        )
        stages.append(
            {"stage": "filter", "label": "Filter", "value": active_filter or "—"}
        )
        stages.append(
            {"stage": "shaper", "label": "Dither", "value": active_shaper or "—"}
        )
    else:
        stages.append(
            {"stage": "filter", "label": "Filter", "value": active_filter or "—"}
        )
        stages.append(
            {
                "stage": "shaper",
                "label": "Modulator" if sdm_out else "Dither",
                "value": active_shaper or "—",
            }
        )

    if str(status_attrs.get("correction")) == "1":
        stages.append({"stage": "correction", "label": "Correction", "value": "On"})

    stages.append(output_stage)
    return playing, stages


class HQPTunerClient:
    """Unified async HTTP client for HQPTuner REST API (default Port 8092)."""

    def __init__(
        self,
        url: str,
        port: int | None = DEFAULT_HQPTUNER_PORT,
        username: str = "",
        password: str = "",
        session: Any = None,
        timeout: float = DEFAULT_TIMEOUT,
        load_timeout: float = DEFAULT_LOAD_TIMEOUT,
    ) -> None:
        """Initialize the HQPTuner client."""
        self.url = url
        self.port = port
        self.username = username
        self.password = password
        self._session = session
        self.timeout = timeout
        self.load_timeout = load_timeout
        self.base_url = build_hqptuner_base_url(self.url, self.port) if self.url else ""
        self._login_cookie: str | None = None

        # Cached name -> domain mappings from /api/enumerations
        self._active_chain: str | None = None
        self._filter_name_to_value: dict[str, str] = {}
        self._filter_idx_to_name: dict[str, str] = {}
        self._shaper_name_to_value: dict[str, str] = {}
        self._shaper_idx_to_name: dict[str, str] = {}
        self._mode_idx_to_name: dict[str, str] = {}
        self._junk_name_to_idx: dict[str, str] = {}
        self._junk_idx_to_name: dict[str, str] = {}
        self._last_live_preset: str | None = None

    @property
    def configured(self) -> bool:
        """Return True when an HQPTuner base URL is configured."""
        return bool(self.base_url)

    async def _send_once(
        self,
        method: str,
        url: str,
        *,
        json_body: dict[str, Any] | None = None,
        timeout: float,
    ) -> tuple[int, str, str | None]:
        """Execute a single HTTP request with timeout and optional login cookie."""
        if self._session is None:
            raise HQPTunerConnectionError("HTTP client session is not initialized")

        kwargs: dict[str, Any] = {"allow_redirects": False}
        if self._login_cookie:
            kwargs["headers"] = {"Cookie": f"{_LOGIN_COOKIE_NAME}={self._login_cookie}"}
        if json_body is not None:
            kwargs["json"] = json_body

        async def _do_request() -> tuple[int, str, str | None]:
            async with self._session.request(method, url, **kwargs) as resp:
                body_text = await resp.text()
                cookie = _extract_login_cookie(resp)
                return resp.status, body_text, cookie

        try:
            return await asyncio.wait_for(_do_request(), timeout=timeout)
        except Exception as err:
            raise HQPTunerConnectionError(
                f"Failed to connect to HQPTuner at {url}: {err}"
            ) from err

    async def _login(self) -> None:
        """Authenticate against POST /api/login and store session cookie."""
        if not self.username:
            raise HQPTunerAuthError(
                "HQPTuner requires authentication; configure username and password"
            )

        login_url = f"{self.base_url}/api/login"
        status, body, cookie = await self._send_once(
            "POST",
            login_url,
            json_body={
                "username": self.username,
                "password": self.password,
                "remember": False,
            },
            timeout=self.timeout,
        )
        if status in (401, 403):
            detail = _extract_error_detail(body)
            msg = f"HQPTuner login failed (HTTP {status})"
            if detail:
                msg += f": {detail}"
            raise HQPTunerAuthError(msg)
        if status >= 400:
            detail = _extract_error_detail(body)
            msg = f"POST /api/login returned HTTP {status}"
            if detail:
                msg += f": {detail}"
            raise HQPTunerError(msg)
        if not cookie:
            raise HQPTunerAuthError(
                "HQPTuner login succeeded without returning a session cookie"
            )
        self._login_cookie = cookie

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Send an HTTP request and parse JSON response, logging in on 401 once."""
        if self._session is None:
            raise HQPTunerConnectionError("HTTP client session is not initialized")
        if not self.base_url:
            raise HQPTunerError("HQPTuner URL is not configured")

        url = f"{self.base_url}{path}"
        eff_timeout = self.timeout if timeout is None else timeout
        status, body, _cookie = await self._send_once(
            method, url, json_body=json_body, timeout=eff_timeout
        )

        if status == 401:
            self._login_cookie = None
            await self._login()
            status, body, _cookie = await self._send_once(
                method, url, json_body=json_body, timeout=eff_timeout
            )
            if status == 401:
                raise HQPTunerAuthError(
                    "HQPTuner rejected authenticated request (HTTP 401)"
                )

        if status >= 400:
            detail = _extract_error_detail(body)
            msg = f"{method} {path} returned HTTP {status}"
            if detail:
                msg += f": {detail}"
            raise HQPTunerError(msg)

        try:
            parsed = json.loads(body)
        except ValueError as err:
            raise HQPTunerError(f"{method} {path} returned invalid JSON: {err}") from err
        if not isinstance(parsed, dict):
            raise HQPTunerError(f"{method} {path} returned non-object JSON payload")
        return parsed

    async def get_health(self) -> dict[str, Any]:
        """Fetch GET /api/health."""
        return await self._request_json("GET", "/api/health", timeout=self.timeout)

    async def get_profiles(self) -> tuple[list[str], str | None]:
        """Fetch available presets and active preset from GET /api/config."""
        payload = await self._request_json("GET", "/api/config", timeout=self.timeout)
        return parse_profiles_from_config(payload)

    async def fetch_state(self) -> HQPlayerState:
        """Fetch full HQPlayer state, enumerations, profiles, and live presets."""
        status_p, state_p, enums_p, volume_p = await asyncio.gather(
            self._request_json("GET", "/api/status"),
            self._request_json("GET", "/api/state"),
            self._request_json("GET", "/api/enumerations"),
            self._request_json("GET", "/api/volume"),
        )

        async def _optional(path: str) -> dict[str, Any] | None:
            try:
                return await self._request_json("GET", path)
            except HQPTunerAuthError:
                raise
            except HQPTunerError as err:
                _LOGGER.debug("Optional HQPTuner endpoint %s unavailable: %s", path, err)
                return None

        matrix_p, config_p, live_p = await asyncio.gather(
            _optional("/api/matrix"),
            _optional("/api/config"),
            _optional("/api/livepresets"),
        )

        return self._assemble_state(
            status_p=status_p,
            state_p=state_p,
            enums_p=enums_p,
            volume_p=volume_p,
            matrix_p=matrix_p,
            config_p=config_p,
            live_p=live_p,
        )

    def _assemble_state(
        self,
        *,
        status_p: dict[str, Any],
        state_p: dict[str, Any],
        enums_p: dict[str, Any],
        volume_p: dict[str, Any],
        matrix_p: dict[str, Any] | None,
        config_p: dict[str, Any] | None,
        live_p: dict[str, Any] | None,
    ) -> HQPlayerState:
        """Assemble HQPlayerState and refresh cached enumeration lookup tables."""
        status_wrap = status_p.get("data") if isinstance(status_p.get("data"), dict) else status_p
        s_attrs = status_wrap.get("status") if isinstance(status_wrap.get("status"), dict) else {}
        meta_attrs = status_wrap.get("metadata") if isinstance(status_wrap.get("metadata"), dict) else {}

        st_attrs = state_p.get("data") if isinstance(state_p.get("data"), dict) else state_p
        en_data = enums_p.get("data") if isinstance(enums_p.get("data"), dict) else enums_p

        output_modes: list[str] = []
        mode_idx_to_name: dict[str, str] = {}
        for item in en_data.get("modes") or []:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            idx = item.get("index")
            if name and idx is not None:
                output_modes.append(str(name))
                mode_idx_to_name[str(idx)] = str(name)
        self._mode_idx_to_name = mode_idx_to_name

        filters: list[str] = []
        filter_name_to_val: dict[str, str] = {}
        filter_idx_to_name: dict[str, str] = {}
        for item in en_data.get("filters") or []:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            idx = item.get("index")
            val = item.get("value")
            if name and idx is not None:
                name_s = str(name)
                filters.append(name_s)
                filter_idx_to_name[str(idx)] = name_s
                if val is not None:
                    filter_name_to_val[name_s] = str(val)
        self._filter_name_to_value = filter_name_to_val
        self._filter_idx_to_name = filter_idx_to_name

        shapers: list[str] = []
        shaper_name_to_val: dict[str, str] = {}
        shaper_idx_to_name: dict[str, str] = {}
        for item in en_data.get("shapers") or []:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            idx = item.get("index")
            val = item.get("value")
            if name and idx is not None:
                name_s = str(name)
                shapers.append(name_s)
                shaper_idx_to_name[str(idx)] = name_s
                if val is not None:
                    shaper_name_to_val[name_s] = str(val)
        self._shaper_name_to_value = shaper_name_to_val
        self._shaper_idx_to_name = shaper_idx_to_name

        sample_rates: list[str] = []
        for item in en_data.get("rates") or []:
            if not isinstance(item, dict):
                continue
            rate = item.get("rate")
            if rate is not None:
                sample_rates.append("Auto" if str(rate) == "0" else str(rate))

        junk_filters: list[str] = []
        junk_name_to_idx: dict[str, str] = {}
        junk_idx_to_name: dict[str, str] = {}
        for item in en_data.get("junk_filters") or []:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            idx = item.get("index")
            if name and idx is not None:
                name_s = str(name)
                junk_filters.append(name_s)
                junk_name_to_idx[name_s] = str(idx)
                junk_idx_to_name[str(idx)] = name_s
        self._junk_name_to_idx = junk_name_to_idx
        self._junk_idx_to_name = junk_idx_to_name

        raw_state = st_attrs.get("state")
        if raw_state is None:
            raw_state = s_attrs.get("state", "unknown")
        state_str = _STATE_MAP.get(str(raw_state), str(raw_state))

        active_chain_raw = st_attrs.get("active_chain")
        active_chain = str(active_chain_raw).lower() if active_chain_raw else None
        if active_chain not in ("pcm", "sdm"):
            am = str(s_attrs.get("active_mode") or "").lower()
            if am.startswith("sdm") or "dsd" in am:
                active_chain = "sdm"
            elif am == "pcm":
                active_chain = "pcm"
            else:
                active_chain = None
        self._active_chain = active_chain

        f1x_idx = st_attrs.get("filter1x") if st_attrs.get("filter1x") is not None else st_attrs.get("filter")
        fnx_idx = st_attrs.get("filterNx") if st_attrs.get("filterNx") is not None else st_attrs.get("filter")
        shaper_idx = st_attrs.get("shaper")
        mode_idx = st_attrs.get("mode")
        junk_idx = st_attrs.get("filter_junk") if st_attrs.get("filter_junk") is not None else s_attrs.get("filter_junk")

        filter_1x = (
            filter_idx_to_name.get(str(f1x_idx), str(f1x_idx))
            if f1x_idx is not None
            else (s_attrs.get("active_filter") or None)
        )
        filter_nx = (
            filter_idx_to_name.get(str(fnx_idx), str(fnx_idx))
            if fnx_idx is not None
            else (s_attrs.get("active_filter") or None)
        )
        shaper = (
            shaper_idx_to_name.get(str(shaper_idx), str(shaper_idx))
            if shaper_idx is not None
            else (s_attrs.get("active_shaper") or None)
        )
        output_mode = (
            mode_idx_to_name.get(str(mode_idx))
            if mode_idx is not None
            else None
        ) or (s_attrs.get("active_mode") or None)
        junk_filter = (
            junk_idx_to_name.get(str(junk_idx), str(junk_idx))
            if junk_idx is not None
            else None
        )

        vol = _parse_float(volume_p.get("volume") or st_attrs.get("volume") or s_attrs.get("volume"))
        vol_min = _parse_float(volume_p.get("min"))
        vol_max = _parse_float(volume_p.get("max"))
        vol_enabled_raw = volume_p.get("enabled")
        vol_enabled = str(vol_enabled_raw) == "1" if vol_enabled_raw is not None else True

        matrix_profiles: list[str] = []
        matrix_profile: str | None = None
        if isinstance(matrix_p, dict):
            m_data = matrix_p.get("data") if isinstance(matrix_p.get("data"), dict) else matrix_p
            raw_live_profiles = m_data.get("live_profiles") or []
            if isinstance(raw_live_profiles, list):
                matrix_profiles = sorted(
                    {str(p) for p in raw_live_profiles if p},
                    key=str.casefold,
                )
            live_active = m_data.get("live_active")
            if live_active:
                matrix_profile = str(live_active)
        if not matrix_profile and st_attrs.get("matrix_profile"):
            matrix_profile = str(st_attrs["matrix_profile"])
        if matrix_profile and matrix_profile not in matrix_profiles:
            matrix_profiles = sorted([*matrix_profiles, matrix_profile], key=str.casefold)

        config_profiles, config_profile = (
            parse_profiles_from_config(config_p) if config_p is not None else ([], None)
        )

        live_records = parse_live_presets(live_p) if live_p is not None else []
        live_presets = [str(r["name"]) for r in live_records]
        live_preset = match_active_live_preset(
            live_records,
            active_chain=active_chain,
            output_mode=output_mode,
            filter_1x=filter_1x,
            filter_nx=filter_nx,
            shaper=shaper,
            junk_filter=junk_filter,
            preferred_name=self._last_live_preset,
        )
        if live_preset != self._last_live_preset:
            self._last_live_preset = live_preset

        input_sr = str(meta_attrs["samplerate"]) if meta_attrs.get("samplerate") is not None else None
        input_bits_raw = meta_attrs.get("bits")
        input_bits = f"{input_bits_raw}bit" if input_bits_raw not in (None, "") else None
        sdm = meta_attrs.get("sdm")
        input_fmt = "DSD" if str(sdm) == "1" else ("PCM" if str(sdm) == "0" else None)

        output_sr = (
            str(s_attrs["active_rate"])
            if s_attrs.get("active_rate") not in (None, "")
            else (
                str(st_attrs["active_rate"])
                if st_attrs.get("active_rate") not in (None, "")
                else None
            )
        )
        output_fmt = str(s_attrs["active_mode"]) if s_attrs.get("active_mode") else None
        active_bits = s_attrs.get("active_bits")
        output_bits = f"{active_bits}bit" if active_bits not in (None, "") else None

        signal_path_playing, signal_path_stages = build_signal_path(
            raw_state=raw_state,
            status_attrs=s_attrs,
            meta_attrs=meta_attrs,
            config_p=config_p,
            matrix_p=matrix_p,
            volume_enabled=vol_enabled,
            vol_min=vol_min,
            vol_max=vol_max,
            fallback_filter=filter_1x,
            fallback_shaper=shaper,
        )

        return HQPlayerState(
            state=state_str,
            active_chain=active_chain,
            volume=vol,
            volume_min=vol_min,
            volume_max=vol_max,
            volume_enabled=vol_enabled,
            filter_1x=filter_1x,
            filter_nx=filter_nx,
            shaper=shaper,
            output_mode=output_mode,
            sample_rate=output_sr,
            matrix_profile=matrix_profile,
            junk_filter=junk_filter,
            config_profile=config_profile,
            live_preset=live_preset,
            input_sample_rate=input_sr,
            output_sample_rate=output_sr,
            input_format=input_fmt,
            input_bits=input_bits,
            output_format=output_fmt,
            output_bits=output_bits,
            active_filter=s_attrs.get("active_filter") or None,
            active_shaper=s_attrs.get("active_shaper") or None,
            apod=_parse_int(s_attrs.get("apod")),
            clips=_parse_int(s_attrs.get("clips")),
            filters_1x=filters,
            filters_nx=list(filters),
            shapers=shapers,
            output_modes=output_modes,
            sample_rates=sample_rates,
            matrix_profiles=matrix_profiles,
            junk_filters=junk_filters,
            config_profiles=config_profiles,
            live_presets=live_presets,
            signal_path_playing=signal_path_playing,
            signal_path_stages=signal_path_stages,
        )

    async def set_live_fields(self, fields: dict[str, str]) -> None:
        """Apply live-lane fields immediately via POST /api/config/live."""
        await self._request_json(
            "POST",
            "/api/config/live",
            json_body={"fields": fields},
            timeout=self.timeout,
        )

    async def set_output_mode(self, name: str) -> None:
        """Switch output mode immediately via POST /api/config/live."""
        await self.set_live_fields({"mode": _mode_name_to_form_value(name)})

    async def set_filter_1x(self, name: str) -> None:
        """Switch 1x filter immediately via POST /api/config/live."""
        if self._active_chain == "sdm":
            field_name = "oversampling1x"
        elif self._active_chain == "pcm":
            field_name = "filter1x"
        else:
            raise HQPTunerError("Cannot set 1x filter while output mode is [source]")
        val = self._filter_name_to_value.get(name, name)
        await self.set_live_fields({field_name: val})

    async def set_filter_nx(self, name: str) -> None:
        """Switch Nx filter immediately via POST /api/config/live."""
        if self._active_chain == "sdm":
            field_name = "oversampling"
        elif self._active_chain == "pcm":
            field_name = "filter"
        else:
            raise HQPTunerError("Cannot set Nx filter while output mode is [source]")
        val = self._filter_name_to_value.get(name, name)
        await self.set_live_fields({field_name: val})

    async def set_shaper(self, name: str) -> None:
        """Switch shaper / modulator immediately via POST /api/config/live."""
        if self._active_chain == "sdm":
            field_name = "modulator"
        elif self._active_chain == "pcm":
            field_name = "dither"
        else:
            raise HQPTunerError("Cannot set shaper while output mode is [source]")
        val = self._shaper_name_to_value.get(name, name)
        await self.set_live_fields({field_name: val})

    async def set_junk_filter(self, name: str) -> None:
        """Switch playback / junk filter immediately via POST /api/config/live."""
        idx = self._junk_name_to_idx.get(name, name)
        await self.set_live_fields({"junk_filter": idx})

    async def set_matrix_profile(self, name: str) -> None:
        """Switch matrix profile immediately via POST /api/matrix/profile."""
        await self._request_json(
            "POST",
            "/api/matrix/profile",
            json_body={"action": "switch", "name": name},
            timeout=self.timeout,
        )

    async def set_volume(self, volume_db: float) -> None:
        """Set playback volume immediately via POST /api/volume."""
        await self._request_json(
            "POST",
            "/api/volume",
            json_body={"level": f"{volume_db:.1f}"},
            timeout=self.timeout,
        )

    async def load_config_profile(self, profile_name: str) -> None:
        """Switch active HQPTuner configuration profile via POST /api/profile/load."""
        name = profile_name.strip()
        if not name:
            raise HQPTunerError("Configuration profile name must not be empty")
        await self._request_json(
            "POST",
            "/api/profile/load",
            json_body={"name": name},
            timeout=self.load_timeout,
        )

    async def apply_live_preset(self, preset_name: str) -> None:
        """Apply a saved HQPTuner live preset via POST /api/livepresets/{name}/apply."""
        name = preset_name.strip()
        if not name:
            raise HQPTunerError("Live preset name must not be empty")
        encoded = quote(name, safe="")
        await self._request_json(
            "POST",
            f"/api/livepresets/{encoded}/apply",
            timeout=self.timeout,
        )
        self._last_live_preset = name
