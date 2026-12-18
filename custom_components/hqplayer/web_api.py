"""Async REST API client for HQPTuner (default Port 8092, stdlib only)."""

from __future__ import annotations

import asyncio
from http.cookies import SimpleCookie
import json
from typing import Any
from urllib.parse import urlsplit

from .const import DEFAULT_HQPTUNER_PORT

_LOGIN_COOKIE_NAME = "hqptuner_login"


class HQPTunerError(Exception):
    """Base exception for HQPTuner REST API errors."""


class HQPTunerAuthError(HQPTunerError):
    """Raised when HQPTuner requires login or rejects credentials."""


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


class HQPTunerClient:
    """Async HTTP client for HQPTuner REST API (default Port 8092)."""

    def __init__(
        self,
        url: str,
        port: int | None = DEFAULT_HQPTUNER_PORT,
        username: str = "",
        password: str = "",
        session: Any = None,
        timeout: float = 10.0,
        load_timeout: float = 60.0,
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
            raise HQPTunerError("HTTP client session is not initialized")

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
            raise HQPTunerError(
                f"Failed to connect to HQPTuner at {url}: {err}"
            ) from err

    async def _login(self) -> None:
        """Authenticate against POST /api/login and store session cookie."""
        if not self.username:
            raise HQPTunerAuthError(
                "HQPTuner requires authentication; configure username and password in Options"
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
            raise HQPTunerError("HTTP client session is not initialized")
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

    async def get_profiles(self) -> tuple[list[str], str | None]:
        """Fetch available presets and active preset from GET /api/config."""
        payload = await self._request_json("GET", "/api/config", timeout=self.timeout)
        return parse_profiles_from_config(payload)

    async def load_profile(self, profile_name: str) -> None:
        """Switch active HQPTuner preset via POST /api/profile/load."""
        name = profile_name.strip()
        if not name:
            raise HQPTunerError("Configuration profile name must not be empty")
        await self._request_json(
            "POST",
            "/api/profile/load",
            json_body={"name": name},
            timeout=self.load_timeout,
        )
