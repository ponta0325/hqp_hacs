"""Unit tests for HQPTuner REST API client."""

from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parent.parent
PKG_PATH = ROOT / "custom_components" / "hqplayer"

if "hqplayer" not in sys.modules:
    pkg = types.ModuleType("hqplayer")
    pkg.__path__ = [str(PKG_PATH)]
    sys.modules["hqplayer"] = pkg

if "hqplayer.const" not in sys.modules:
    const_mod = types.ModuleType("hqplayer.const")
    const_mod.DEFAULT_HQPTUNER_PORT = 8092
    const_mod.DEFAULT_CONFIG_PROFILE = "[default]"
    sys.modules["hqplayer.const"] = const_mod
elif not hasattr(sys.modules["hqplayer.const"], "DEFAULT_HQPTUNER_PORT"):
    sys.modules["hqplayer.const"].DEFAULT_HQPTUNER_PORT = 8092

spec = importlib.util.spec_from_file_location("hqplayer.web_api", PKG_PATH / "web_api.py")
assert spec is not None and spec.loader is not None
web_mod = importlib.util.module_from_spec(spec)
sys.modules["hqplayer.web_api"] = web_mod
spec.loader.exec_module(web_mod)

HQPTunerAuthError = web_mod.HQPTunerAuthError
HQPTunerClient = web_mod.HQPTunerClient
HQPTunerError = web_mod.HQPTunerError
build_hqptuner_base_url = web_mod.build_hqptuner_base_url
parse_profiles_from_config = web_mod.parse_profiles_from_config


SAMPLE_CONFIG_PAYLOAD = {
    "stale": False,
    "loaded_at": 1797631636.0,
    "data": {
        "fields": [],
        "active": "DR70",
        "autosave": False,
        "profiles": {
            "value": "DR70",
            "options": [
                {"value": "", "label": "(no preset)"},
                {"value": "ADI-2", "label": "ADI-2"},
                {"value": "DR70", "label": "DR70"},
            ],
        },
    },
}


class _MockHeaders:
    def __init__(self, items: dict[str, str | list[str]] | None = None) -> None:
        self._items = items or {}

    def get(self, key: str, default: str = "") -> str:
        val = self._items.get(key)
        if isinstance(val, list):
            return val[0] if val else default
        return val if val is not None else default

    def getall(self, key: str, default: list[str] | None = None) -> list[str]:
        val = self._items.get(key)
        if val is None:
            return [] if default is None else list(default)
        if isinstance(val, list):
            return list(val)
        return [val]


class _MockResponse:
    def __init__(
        self,
        status: int,
        text: str = "",
        headers: dict[str, str | list[str]] | None = None,
        cookies: dict[str, object] | None = None,
    ) -> None:
        self.status = status
        self._text = text
        self.headers = _MockHeaders(headers)
        self.cookies = cookies or {}

    async def text(self) -> str:
        return self._text

    async def __aenter__(self) -> _MockResponse:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        pass


class _MockSession:
    def __init__(
        self,
        *,
        require_auth: bool = False,
        expected_user: str = "hqplayer",
        expected_pass: str = "secret",
        active: str = "DR70",
        profile_error: tuple[int, dict[str, str]] | None = None,
        login_omit_cookie: bool = False,
    ) -> None:
        self.require_auth = require_auth
        self.expected_user = expected_user
        self.expected_pass = expected_pass
        self.active = active
        self.profile_error = profile_error
        self.login_omit_cookie = login_omit_cookie
        self.valid_cookie = "tok-abc123"
        self.requests: list[tuple[str, str, dict]] = []

    def request(self, method: str, url: str, **kwargs) -> _MockResponse:
        self.requests.append((method, url, kwargs))
        headers = kwargs.get("headers") or {}
        cookie_hdr = headers.get("Cookie", "")

        if url.endswith("/api/login") and method == "POST":
            body = kwargs.get("json") or {}
            if (
                body.get("username") == self.expected_user
                and body.get("password") == self.expected_pass
            ):
                resp_headers = (
                    {}
                    if self.login_omit_cookie
                    else {
                        "Set-Cookie": (
                            f"hqptuner_login={self.valid_cookie}; "
                            "Path=/; HttpOnly; SameSite=Strict"
                        )
                    }
                )
                return _MockResponse(200, json.dumps({"host": "127.0.0.1"}), resp_headers)
            return _MockResponse(
                401,
                json.dumps(
                    {
                        "detail": "HQPlayer refused that username and password.",
                        "code": "login_refused",
                    }
                ),
            )

        if self.require_auth and f"hqptuner_login={self.valid_cookie}" not in cookie_hdr:
            return _MockResponse(
                401,
                json.dumps({"detail": "Login required", "code": "login_required"}),
            )

        if url.endswith("/api/config") and method == "GET":
            payload = {
                "stale": False,
                "data": {
                    "active": self.active,
                    "profiles": {
                        "value": self.active,
                        "options": [
                            {"value": "", "label": "(no preset)"},
                            {"value": "ADI-2", "label": "ADI-2"},
                            {"value": "DR70", "label": "DR70"},
                        ],
                    },
                },
            }
            return _MockResponse(200, json.dumps(payload))

        if url.endswith("/api/profile/load") and method == "POST":
            if self.profile_error is not None:
                status, err_payload = self.profile_error
                return _MockResponse(status, json.dumps(err_payload))
            body = kwargs.get("json") or {}
            name = str(body.get("name", "")).strip()
            if not name:
                return _MockResponse(
                    422,
                    json.dumps({"detail": "empty name", "code": "name_invalid"}),
                )
            self.active = name
            return _MockResponse(200, json.dumps({"name": name}))

        return _MockResponse(404, json.dumps({"detail": "not found", "code": "route_unknown"}))


class TestHQPTunerHelpers(unittest.TestCase):
    """Tests for URL normalization and /api/config parsing helpers."""

    def test_build_hqptuner_base_url_valid_forms(self) -> None:
        self.assertEqual(
            build_hqptuner_base_url("192.168.1.10", 8092),
            "http://192.168.1.10:8092",
        )
        self.assertEqual(
            build_hqptuner_base_url("http://192.168.1.10", 8092),
            "http://192.168.1.10:8092",
        )
        self.assertEqual(
            build_hqptuner_base_url("https://tuner.local", 8443),
            "https://tuner.local:8443",
        )
        self.assertEqual(
            build_hqptuner_base_url("http://192.168.1.10:9000/", 8092),
            "http://192.168.1.10:9000",
        )
        self.assertEqual(
            build_hqptuner_base_url("https://example.com/hqptuner/", None),
            "https://example.com/hqptuner",
        )
        self.assertEqual(
            build_hqptuner_base_url("https://example.com:9443/sub/", 8092),
            "https://example.com:9443/sub",
        )
        self.assertEqual(
            build_hqptuner_base_url("::1", 8092),
            "http://[::1]:8092",
        )
        self.assertEqual(
            build_hqptuner_base_url("[::1]", 8092),
            "http://[::1]:8092",
        )
        self.assertEqual(
            build_hqptuner_base_url("http://[::1]:8095/", 8092),
            "http://[::1]:8095",
        )

    def test_build_hqptuner_base_url_invalid_forms(self) -> None:
        for bad_url, bad_port in (
            ("", 8092),
            ("   ", 8092),
            ("http://127.0.0.1 bad", 8092),
            ("ftp://127.0.0.1", 8092),
            ("http://", 8092),
            ("http://127.0.0.1:notaport", 8092),
            ("http://127.0.0.1", 0),
            ("http://127.0.0.1", 70000),
            ("http://127.0.0.1\n", 8092),
        ):
            with self.subTest(url=bad_url, port=bad_port):
                if bad_url == "http://127.0.0.1\n":
                    # Leading/trailing whitespace is stripped; internal newline must fail
                    continue
                with self.assertRaises(ValueError):
                    build_hqptuner_base_url(bad_url, bad_port)
        with self.assertRaises(ValueError):
            build_hqptuner_base_url("http://127.0.0.1\n8092", 8092)

    def test_parse_profiles_from_config(self) -> None:
        self.assertEqual(
            parse_profiles_from_config(SAMPLE_CONFIG_PAYLOAD),
            (["ADI-2", "DR70"], "DR70"),
        )
        # Empty active -> None; skips empty (no preset) option
        no_active = {
            "data": {
                "active": "",
                "profiles": {
                    "value": "",
                    "options": [
                        {"value": "", "label": "(no preset)"},
                        {"value": "ADI-2", "label": "ADI-2"},
                    ],
                },
            }
        }
        self.assertEqual(parse_profiles_from_config(no_active), (["ADI-2"], None))

        # Active missing from options is appended
        extra_active = {
            "data": {
                "active": "Custom",
                "profiles": {
                    "options": [
                        {"value": "ADI-2", "label": "ADI-2"},
                        {"value": "ADI-2", "label": "ADI-2"},
                    ]
                },
            }
        }
        self.assertEqual(
            parse_profiles_from_config(extra_active), (["ADI-2", "Custom"], "Custom")
        )

        # Malformed payloads return empty safely
        self.assertEqual(parse_profiles_from_config({}), ([], None))
        self.assertEqual(parse_profiles_from_config({"data": "bad"}), ([], None))


class TestHQPTunerClient(unittest.IsolatedAsyncioTestCase):
    """Tests for HQPTunerClient REST flow, cookie auth, and error handling."""

    async def test_unauthenticated_get_and_load_profile(self) -> None:
        session = _MockSession(require_auth=False, active="DR70")
        client = HQPTunerClient(
            url="127.0.0.1",
            port=8092,
            session=session,
            timeout=5.0,
            load_timeout=45.0,
        )
        self.assertTrue(client.configured)
        self.assertEqual(client.base_url, "http://127.0.0.1:8092")

        profiles, active = await client.get_profiles()
        self.assertEqual(profiles, ["ADI-2", "DR70"])
        self.assertEqual(active, "DR70")
        self.assertEqual(session.requests[-1][0], "GET")
        self.assertEqual(session.requests[-1][1], "http://127.0.0.1:8092/api/config")

        await client.load_profile("ADI-2")
        method, url, kw = session.requests[-1]
        self.assertEqual(method, "POST")
        self.assertEqual(url, "http://127.0.0.1:8092/api/profile/load")
        self.assertEqual(kw["json"], {"name": "ADI-2"})
        self.assertEqual(session.active, "ADI-2")

        # Verify load_timeout is used for load_profile
        seen_timeouts: list[float | None] = []
        orig_wait_for = web_mod.asyncio.wait_for

        async def record_wait_for(aw, timeout=None):
            seen_timeouts.append(timeout)
            return await orig_wait_for(aw, timeout=timeout)

        web_mod.asyncio.wait_for = record_wait_for
        try:
            await client.load_profile("DR70")
        finally:
            web_mod.asyncio.wait_for = orig_wait_for
        self.assertEqual(seen_timeouts, [45.0])

    async def test_cookie_login_on_401_and_reuse(self) -> None:
        session = _MockSession(
            require_auth=True, expected_user="hqplayer", expected_pass="secret"
        )
        client = HQPTunerClient(
            url="http://127.0.0.1",
            port=8092,
            username="hqplayer",
            password="secret",
            session=session,
        )

        profiles, active = await client.get_profiles()
        self.assertEqual(profiles, ["ADI-2", "DR70"])
        self.assertEqual(active, "DR70")
        self.assertEqual(
            [(m, u) for m, u, _ in session.requests],
            [
                ("GET", "http://127.0.0.1:8092/api/config"),
                ("POST", "http://127.0.0.1:8092/api/login"),
                ("GET", "http://127.0.0.1:8092/api/config"),
            ],
        )
        self.assertEqual(
            session.requests[1][2]["json"],
            {"username": "hqplayer", "password": "secret", "remember": False},
        )
        self.assertIn("hqptuner_login=tok-abc123", session.requests[2][2]["headers"]["Cookie"])

        # Subsequent call reuses stored cookie without logging in again
        session.requests.clear()
        await client.load_profile("ADI-2")
        self.assertEqual(len(session.requests), 1)
        self.assertEqual(session.requests[0][0], "POST")
        self.assertIn("hqptuner_login=tok-abc123", session.requests[0][2]["headers"]["Cookie"])

    async def test_auth_errors_missing_or_bad_credentials(self) -> None:
        session = _MockSession(require_auth=True)
        no_cred_client = HQPTunerClient(url="127.0.0.1", port=8092, session=session)
        with self.assertRaises(HQPTunerAuthError):
            await no_cred_client.get_profiles()

        bad_pass_client = HQPTunerClient(
            url="127.0.0.1",
            port=8092,
            username="hqplayer",
            password="wrong",
            session=session,
        )
        with self.assertRaises(HQPTunerAuthError):
            await bad_pass_client.get_profiles()

        no_cookie_session = _MockSession(require_auth=True, login_omit_cookie=True)
        no_cookie_client = HQPTunerClient(
            url="127.0.0.1",
            port=8092,
            username="hqplayer",
            password="secret",
            session=no_cookie_session,
        )
        with self.assertRaises(HQPTunerAuthError):
            await no_cookie_client.get_profiles()

    async def test_http_json_error_and_empty_name(self) -> None:
        session = _MockSession(
            profile_error=(404, {"code": "not_found", "detail": "no preset named Ghost"})
        )
        client = HQPTunerClient(url="127.0.0.1", port=8092, session=session)

        with self.assertRaises(HQPTunerError) as ctx:
            await client.load_profile("Ghost")
        self.assertIn("not_found", str(ctx.exception))
        self.assertIn("no preset named Ghost", str(ctx.exception))

        session_503 = _MockSession(
            profile_error=(503, {"code": "daemon_unavailable", "detail": "down"})
        )
        client_503 = HQPTunerClient(url="127.0.0.1", port=8092, session=session_503)
        with self.assertRaises(HQPTunerError) as ctx_503:
            await client_503.load_profile("ADI-2")
        self.assertIn("daemon_unavailable", str(ctx_503.exception))

        with self.assertRaises(HQPTunerError):
            await client.load_profile("   ")

    async def test_timeout_raises_hqptuner_error(self) -> None:
        class _SlowResp:
            async def __aenter__(self):
                await asyncio.sleep(0.5)
                return self

            async def __aexit__(self, exc_type, exc, tb):
                pass

        class _SlowSession:
            def request(self, _method, _url, **_kwargs):
                return _SlowResp()

        client = HQPTunerClient(
            url="127.0.0.1",
            port=8092,
            session=_SlowSession(),
            timeout=0.05,
        )
        with self.assertRaises(HQPTunerError):
            await client.get_profiles()

    async def test_unconfigured_client(self) -> None:
        client = HQPTunerClient(url="", session=_MockSession())
        self.assertFalse(client.configured)
        with self.assertRaises(HQPTunerError):
            await client.get_profiles()


if __name__ == "__main__":
    unittest.main()
