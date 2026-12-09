"""Unit tests for HQPlayer Embedded Port 8088 HTTP Digest client."""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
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
    const_mod.DEFAULT_WEB_PORT = 8088
    const_mod.DEFAULT_CONFIG_PROFILE = "[default]"
    sys.modules["hqplayer.const"] = const_mod

spec = importlib.util.spec_from_file_location("hqplayer.web_api", PKG_PATH / "web_api.py")
assert spec is not None and spec.loader is not None
web_mod = importlib.util.module_from_spec(spec)
sys.modules["hqplayer.web_api"] = web_mod
spec.loader.exec_module(web_mod)

HQPlayerWebAuthError = web_mod.HQPlayerWebAuthError
HQPlayerWebClient = web_mod.HQPlayerWebClient
HQPlayerWebError = web_mod.HQPlayerWebError
build_digest_header = web_mod.build_digest_header
parse_digest_challenge = web_mod.parse_digest_challenge
parse_profiles_from_html = web_mod.parse_profiles_from_html


SAMPLE_CONFIG_HTML = """
<form method="post">
<div class="item">
<h3>Profiles</h3>
<br><select name="profile">
<option value="">[default]</option>
<option value="ADI-2">ADI-2</option>
<option value="DR70">DR70</option>
</select>
</div>
<div class="item">
<h3>Profile name</h3>
<br><input type="text" name="profile_name"/>
</div>
<br><input formaction="/config/profile/load" type="submit" value="Load"/>
</form>
"""


class _MockResponse:
    def __init__(self, status: int, text: str = "", headers: dict[str, str] | None = None):
        self.status = status
        self._text = text
        self.headers = headers or {}

    async def text(self) -> str:
        return self._text

    async def __aenter__(self) -> _MockResponse:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        pass


class _MockSession:
    def __init__(self, expected_user: str = "hqplayer", expected_pass: str = "secret") -> None:
        self.expected_user = expected_user
        self.expected_pass = expected_pass
        self.requests: list[tuple[str, str, dict]] = []
        self.nonce = "ca90697a384a1c760fbde7db06aa0682"
        self.realm = "com.signalyst.hqplayer.embedded"
        self.opaque = "7a84918314724be4669f8ac5d564e88d"

    def request(self, method: str, url: str, **kwargs) -> _MockResponse:
        self.requests.append((method, url, kwargs))
        headers = kwargs.get("headers") or {}
        auth = headers.get("Authorization", "")
        if not auth:
            return _MockResponse(
                401,
                "Authentication is required",
                {
                    "WWW-Authenticate": (
                        f'Digest realm="{self.realm}", qop="auth", algorithm=MD5, '
                        f'nonce="{self.nonce}", opaque="{self.opaque}", charset=UTF-8'
                    )
                },
            )

        # Verify Digest response
        if f'username="{self.expected_user}"' not in auth:
            return _MockResponse(401, "Bad user")

        parsed = parse_digest_challenge(auth)
        assert parsed is not None
        ha1 = hashlib.md5(
            f"{self.expected_user}:{self.realm}:{self.expected_pass}".encode()
        ).hexdigest()
        ha2 = hashlib.md5(f"{method}:{parsed['uri']}".encode()).hexdigest()
        expected_resp = hashlib.md5(
            f"{ha1}:{self.nonce}:{parsed['nc']}:{parsed['cnonce']}:auth:{ha2}".encode()
        ).hexdigest()
        if parsed.get("response") != expected_resp:
            return _MockResponse(401, "Bad digest")

        if url.endswith("/config"):
            return _MockResponse(200, SAMPLE_CONFIG_HTML)
        if url.endswith("/config/profile/load"):
            return _MockResponse(302, "")
        return _MockResponse(404, "Not found")


class TestWebApiHelpers(unittest.TestCase):
    """Tests for Digest auth and HTML parsing helpers."""

    def test_parse_digest_challenge_and_build_header(self) -> None:
        hdr = (
            'Digest realm="com.signalyst.hqplayer.embedded", qop="auth", '
            'algorithm=MD5, nonce="abc123", opaque="xyz789", charset=UTF-8'
        )
        parsed = parse_digest_challenge(hdr)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["realm"], "com.signalyst.hqplayer.embedded")
        self.assertEqual(parsed["nonce"], "abc123")
        self.assertEqual(parsed["opaque"], "xyz789")

        auth = build_digest_header(
            "hqplayer", "pass123", "POST", "/config/profile/load", parsed, cnonce="deadbeef"
        )
        self.assertTrue(auth.startswith("Digest "))
        self.assertIn('username="hqplayer"', auth)
        self.assertIn('uri="/config/profile/load"', auth)
        self.assertIn('opaque="xyz789"', auth)
        self.assertIn("qop=auth", auth)

        # SHA-256 support
        sha_ch = {"realm": "r", "nonce": "n", "algorithm": "SHA-256", "qop": "auth"}
        auth_sha = build_digest_header("u", "p", "GET", "/config", sha_ch, cnonce="01")
        self.assertIn("algorithm=SHA-256", auth_sha)

    def test_parse_profiles_from_html(self) -> None:
        self.assertEqual(
            parse_profiles_from_html(SAMPLE_CONFIG_HTML),
            ["[default]", "ADI-2", "DR70"],
        )
        self.assertEqual(parse_profiles_from_html("<html></html>"), [])


class TestHQPlayerWebClient(unittest.IsolatedAsyncioTestCase):
    """Tests for HQPlayerWebClient Digest flow and profile loading."""

    async def test_get_profiles_and_load_profile(self) -> None:
        session = _MockSession("hqplayer", "secret")
        client = HQPlayerWebClient(
            host="127.0.0.1",
            port=8088,
            username="hqplayer",
            password="secret",
            session=session,
        )
        self.assertTrue(client.configured)

        profiles = await client.get_profiles()
        self.assertEqual(profiles, ["[default]", "ADI-2", "DR70"])

        await client.load_profile("ADI-2")
        last_method, last_url, last_kw = session.requests[-1]
        self.assertEqual(last_method, "POST")
        self.assertEqual(last_url, "http://127.0.0.1:8088/config/profile/load")
        self.assertEqual(last_kw["data"], {"profile": "ADI-2", "profile_name": ""})

        await client.load_profile("[default]")
        self.assertEqual(
            session.requests[-1][2]["data"], {"profile": "", "profile_name": ""}
        )

    async def test_bad_credentials_raises_auth_error(self) -> None:
        session = _MockSession("hqplayer", "secret")
        client = HQPlayerWebClient(
            host="127.0.0.1",
            port=8088,
            username="hqplayer",
            password="wrong",
            session=session,
        )
        with self.assertRaises(HQPlayerWebAuthError):
            await client.load_profile("ADI-2")

    async def test_timeout_raises_web_error(self) -> None:
        class _SlowResp:
            async def __aenter__(self):
                await asyncio.sleep(0.5)
                return self

            async def __aexit__(self, exc_type, exc, tb):
                pass

        class _SlowSession:
            def request(self, _method, _url, **_kwargs):
                return _SlowResp()

        client = HQPlayerWebClient(
            host="127.0.0.1",
            port=8088,
            username="hqplayer",
            password="secret",
            session=_SlowSession(),
            timeout=0.05,
        )
        with self.assertRaises(HQPlayerWebError):
            await client.get_profiles()


if __name__ == "__main__":
    unittest.main()
