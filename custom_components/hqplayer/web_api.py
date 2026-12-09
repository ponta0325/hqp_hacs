"""Async HTTP Digest client for HQPlayer Embedded Web UI (Port 8088, stdlib only)."""

from __future__ import annotations

import asyncio
import hashlib
import html
import os
import re
from typing import Any

from .const import DEFAULT_CONFIG_PROFILE, DEFAULT_WEB_PORT

_CHALLENGE_PAIR_RE = re.compile(r'(\w+)\s*=\s*(?:"([^"]*)"|([^\s,]+))')
_PROFILE_SELECT_RE = re.compile(
    r'<select\b[^>]*\bname=["\']profile["\'][^>]*>(.*?)</select>',
    re.S | re.I,
)
_OPTION_RE = re.compile(
    r'<option\b[^>]*\bvalue=["\']([^"\']*)["\'][^>]*>(.*?)</option>',
    re.S | re.I,
)


class HQPlayerWebError(Exception):
    """Base exception for HQPlayer Web API errors."""


class HQPlayerWebAuthError(HQPlayerWebError):
    """Raised when HTTP Digest authentication fails."""


def parse_digest_challenge(auth_header: str) -> dict[str, str] | None:
    """Parse WWW-Authenticate Digest header into key-value pairs."""
    if not auth_header or not auth_header.lower().startswith("digest "):
        return None
    params: dict[str, str] = {}
    for match in _CHALLENGE_PAIR_RE.finditer(auth_header[7:]):
        key = match.group(1).lower()
        val = match.group(2) if match.group(2) is not None else match.group(3)
        params[key] = val
    if "realm" not in params or "nonce" not in params:
        return None
    return params


def build_digest_header(
    username: str,
    password: str,
    method: str,
    uri: str,
    challenge: dict[str, str],
    nc: str = "00000001",
    cnonce: str | None = None,
) -> str:
    """Build an HTTP Digest Authorization header (MD5 or SHA-256, qop=auth or legacy)."""
    realm = challenge["realm"]
    nonce = challenge["nonce"]
    algorithm = challenge.get("algorithm", "MD5").upper()
    qop_raw = challenge.get("qop", "")
    qop_opts = [q.strip().lower() for q in qop_raw.split(",") if q.strip()]
    use_auth = "auth" in qop_opts

    if algorithm == "SHA-256":
        hash_fn = hashlib.sha256
    else:
        hash_fn = hashlib.md5

    def _h(data: str) -> str:
        return hash_fn(data.encode("utf-8")).hexdigest()

    ha1 = _h(f"{username}:{realm}:{password}")
    ha2 = _h(f"{method.upper()}:{uri}")

    if cnonce is None:
        cnonce = os.urandom(8).hex()

    if use_auth:
        response = _h(f"{ha1}:{nonce}:{nc}:{cnonce}:auth:{ha2}")
    else:
        response = _h(f"{ha1}:{nonce}:{ha2}")

    parts = [
        f'username="{username}"',
        f'realm="{realm}"',
        f'nonce="{nonce}"',
        f'uri="{uri}"',
        f'algorithm={algorithm}',
        f'response="{response}"',
    ]
    if use_auth:
        parts.append("qop=auth")
        parts.append(f"nc={nc}")
        parts.append(f'cnonce="{cnonce}"')
    if "opaque" in challenge:
        parts.append(f'opaque="{challenge["opaque"]}"')

    return "Digest " + ", ".join(parts)


def parse_profiles_from_html(body: str) -> list[str]:
    """Extract configuration profile names from HQPlayer /config HTML."""
    select_match = _PROFILE_SELECT_RE.search(body)
    if not select_match:
        return []
    profiles: list[str] = []
    for opt_match in _OPTION_RE.finditer(select_match.group(1)):
        raw_val = html.unescape(opt_match.group(1))
        name = DEFAULT_CONFIG_PROFILE if raw_val == "" else raw_val
        if name not in profiles:
            profiles.append(name)
    return profiles


class HQPlayerWebClient:
    """Async HTTP Digest client for HQPlayer Embedded Web UI (Port 8088)."""

    def __init__(
        self,
        host: str,
        port: int = DEFAULT_WEB_PORT,
        username: str = "",
        password: str = "",
        session: Any = None,
        timeout: float = 10.0,
    ) -> None:
        """Initialize the Web UI client."""
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self._session = session
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        """Return True when Web UI credentials are configured."""
        return bool(self.username)

    async def _digest_request(
        self,
        method: str,
        path: str,
        data: dict[str, str] | None = None,
    ) -> tuple[int, str]:
        """Send an HTTP request with automatic HTTP Digest challenge-response."""
        if self._session is None:
            raise HQPlayerWebError("HTTP client session is not initialized")

        url = f"http://{self.host}:{self.port}{path}"
        kwargs: dict[str, Any] = {"allow_redirects": False}
        if data is not None:
            kwargs["data"] = data

        async def _send_once(req_kwargs: dict[str, Any]) -> tuple[int, str, str]:
            async with self._session.request(method, url, **req_kwargs) as resp:
                body_text = await resp.text()
                return resp.status, body_text, resp.headers.get("WWW-Authenticate", "")

        try:
            status, body, www_auth = await asyncio.wait_for(
                _send_once(kwargs), timeout=self.timeout
            )
        except Exception as err:
            raise HQPlayerWebError(
                f"Failed to connect to HQPlayer Web UI at {url}: {err}"
            ) from err

        if status != 401:
            return status, body

        challenge = parse_digest_challenge(www_auth)
        if challenge is None:
            raise HQPlayerWebAuthError(
                "HQPlayer Web UI rejected request without valid Digest challenge"
            )

        auth_header = build_digest_header(
            self.username,
            self.password,
            method,
            path,
            challenge,
        )
        retry_kwargs = dict(kwargs)
        retry_kwargs["headers"] = {"Authorization": auth_header}

        try:
            status2, body2, _ = await asyncio.wait_for(
                _send_once(retry_kwargs), timeout=self.timeout
            )
        except Exception as err:
            raise HQPlayerWebError(
                f"Failed to connect to HQPlayer Web UI at {url}: {err}"
            ) from err

        if status2 == 401:
            raise HQPlayerWebAuthError(
                "HTTP Digest authentication failed for HQPlayer Web UI"
            )
        return status2, body2

    async def get_profiles(self) -> list[str]:
        """Fetch available configuration profiles from GET /config."""
        status, body = await self._digest_request("GET", "/config")
        if status >= 400:
            raise HQPlayerWebError(f"GET /config returned HTTP {status}")
        return parse_profiles_from_html(body)

    async def load_profile(self, profile_name: str) -> None:
        """Switch active HQPlayer configuration profile via POST /config/profile/load."""
        form_val = "" if profile_name == DEFAULT_CONFIG_PROFILE else profile_name
        status, _body = await self._digest_request(
            "POST",
            "/config/profile/load",
            data={"profile": form_val, "profile_name": ""},
        )
        if status >= 400:
            raise HQPlayerWebError(
                f"POST /config/profile/load returned HTTP {status}"
            )
