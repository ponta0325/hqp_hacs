"""Unit tests for unified HQPTuner REST API client."""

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

if (
    "hqplayer.const" not in sys.modules
    or not hasattr(sys.modules["hqplayer.const"], "DEFAULT_LOAD_TIMEOUT")
):
    const_mod = types.ModuleType("hqplayer.const")
    const_mod.DEFAULT_HQPTUNER_PORT = 8092
    const_mod.DEFAULT_TIMEOUT = 5.0
    const_mod.DEFAULT_LOAD_TIMEOUT = 60.0
    sys.modules["hqplayer.const"] = const_mod

spec = importlib.util.spec_from_file_location("hqplayer.api", PKG_PATH / "api.py")
assert spec is not None and spec.loader is not None
api_mod = importlib.util.module_from_spec(spec)
sys.modules["hqplayer.api"] = api_mod
spec.loader.exec_module(api_mod)

HQPlayerState = api_mod.HQPlayerState
HQPTunerAuthError = api_mod.HQPTunerAuthError
HQPTunerClient = api_mod.HQPTunerClient
HQPTunerConnectionError = api_mod.HQPTunerConnectionError
HQPTunerError = api_mod.HQPTunerError
build_hqptuner_base_url = api_mod.build_hqptuner_base_url
build_signal_path = api_mod.build_signal_path
extract_hostname = api_mod.extract_hostname
format_signal_hz = api_mod.format_signal_hz
match_active_live_preset = api_mod.match_active_live_preset
parse_live_presets = api_mod.parse_live_presets
parse_profiles_from_config = api_mod.parse_profiles_from_config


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
    ) -> None:
        self.status = status
        self._text = text
        self.headers = _MockHeaders(headers)
        self.cookies: dict[str, object] = {}

    async def text(self) -> str:
        return self._text

    async def __aenter__(self) -> _MockResponse:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        pass


class _MockHQPTunerSession:
    def __init__(
        self,
        *,
        require_auth: bool = False,
        expected_user: str = "hqplayer",
        expected_pass: str = "secret",
        chain: str = "sdm",
        fail_optional: bool = False,
    ) -> None:
        self.require_auth = require_auth
        self.expected_user = expected_user
        self.expected_pass = expected_pass
        self.chain = chain
        self.fail_optional = fail_optional
        self.valid_cookie = "tok-xyz"
        self.requests: list[tuple[str, str, dict]] = []
        self.active_profile = "DR70"
        self.matrix_profile = "LANDER"
        self.volume = "-3.0"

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
                return _MockResponse(
                    200,
                    json.dumps({"host": "127.0.0.1"}),
                    {"Set-Cookie": f"hqptuner_login={self.valid_cookie}; Path=/"},
                )
            return _MockResponse(
                401,
                json.dumps({"code": "login_refused", "detail": "bad creds"}),
            )

        if self.require_auth and f"hqptuner_login={self.valid_cookie}" not in cookie_hdr:
            return _MockResponse(
                401,
                json.dumps({"code": "login_required", "detail": "login required"}),
            )

        if url.endswith("/api/health"):
            return _MockResponse(200, json.dumps({"reachable": True, "ready": True}))

        if url.endswith("/api/status"):
            mode_str = "SDM (DSD)" if self.chain == "sdm" else "PCM"
            return _MockResponse(
                200,
                json.dumps(
                    {
                        "data": {
                            "status": {
                                "state": "2",
                                "active_mode": mode_str,
                                "active_rate": "12288000" if self.chain == "sdm" else "705600",
                                "active_bits": "1" if self.chain == "sdm" else "20",
                                "active_filter": "poly-sinc-aclean-gauss",
                                "active_shaper": "ASDM7EC-fast" if self.chain == "sdm" else "LNS15",
                                "apod": "0",
                                "clips": "1",
                                "filter_junk": "0",
                            },
                            "metadata": {"samplerate": "44100", "bits": "16", "sdm": "0"},
                        }
                    }
                ),
            )

        if url.endswith("/api/state"):
            return _MockResponse(
                200,
                json.dumps(
                    {
                        "data": {
                            "state": "2",
                            "mode": "2" if self.chain == "sdm" else "1",
                            "filter1x": "0",
                            "filterNx": "0",
                            "shaper": "0",
                            "filter_junk": "1",
                            "matrix_profile": self.matrix_profile,
                            "active_chain": self.chain,
                            "volume": self.volume,
                        }
                    }
                ),
            )

        if url.endswith("/api/enumerations"):
            return _MockResponse(
                200,
                json.dumps(
                    {
                        "data": {
                            "modes": [
                                {"index": "0", "name": "[source]", "value": "-1"},
                                {"index": "1", "name": "PCM", "value": "0"},
                                {"index": "2", "name": "SDM (DSD)", "value": "1"},
                            ],
                            "filters": [
                                {
                                    "index": "0",
                                    "name": "poly-sinc-aclean-gauss",
                                    "value": "77" if self.chain == "sdm" else "45",
                                },
                                {
                                    "index": "1",
                                    "name": "poly-sinc-ext2",
                                    "value": "78" if self.chain == "sdm" else "24",
                                },
                            ],
                            "shapers": [
                                {
                                    "index": "0",
                                    "name": "ASDM7EC-fast" if self.chain == "sdm" else "LNS15",
                                    "value": "24" if self.chain == "sdm" else "9",
                                }
                            ],
                            "rates": [{"index": "0", "rate": "0"}],
                            "junk_filters": [
                                {"index": "0", "name": "none", "value": "0"},
                                {"index": "1", "name": "18k lp", "value": "8"},
                            ],
                        }
                    }
                ),
            )

        if url.endswith("/api/volume") and method == "GET":
            return _MockResponse(
                200,
                json.dumps(
                    {
                        "volume": self.volume,
                        "min": "-60.0",
                        "max": "0.0",
                        "enabled": "1",
                        "adaptive": "1",
                    }
                ),
            )

        if url.endswith("/api/matrix") and method == "GET":
            if self.fail_optional:
                return _MockResponse(503, json.dumps({"code": "no_http_client", "detail": "no creds"}))
            return _MockResponse(
                200,
                json.dumps(
                    {
                        "data": {
                            "live_profiles": ["DX1", "LANDER"],
                            "live_active": self.matrix_profile,
                        }
                    }
                ),
            )

        if url.endswith("/api/config") and method == "GET":
            if self.fail_optional:
                return _MockResponse(503, json.dumps({"code": "no_http_client", "detail": "no creds"}))
            return _MockResponse(
                200,
                json.dumps(
                    {
                        "data": {
                            "active": self.active_profile,
                            "profiles": {
                                "value": self.active_profile,
                                "options": [
                                    {"value": "", "label": "(no preset)"},
                                    {"value": "ADI-2", "label": "ADI-2"},
                                    {"value": "DR70", "label": "DR70"},
                                ],
                            },
                        }
                    }
                ),
            )

        if url.endswith("/api/livepresets") and method == "GET":
            if self.fail_optional:
                return _MockResponse(500, json.dumps({"code": "store_corrupt", "detail": "bad"}))
            return _MockResponse(
                200,
                json.dumps(
                    {
                        "presets": [
                            {
                                "name": "aclean-gauss",
                                "chain": "sdm",
                                "names": {
                                    "mode": "SDM (DSD)",
                                    "oversampling1x": "poly-sinc-aclean-gauss",
                                    "oversampling": "poly-sinc-aclean-gauss",
                                },
                            },
                            {
                                "name": "pcm-ext2",
                                "chain": "pcm",
                                "names": {
                                    "mode": "PCM",
                                    "filter1x": "poly-sinc-ext2",
                                },
                            },
                        ]
                    }
                ),
            )

        if url.endswith("/api/config/live") and method == "POST":
            return _MockResponse(200, json.dumps({"ok": True}))

        if url.endswith("/api/matrix/profile") and method == "POST":
            self.matrix_profile = (kwargs.get("json") or {}).get("name", "")
            return _MockResponse(200, json.dumps({"name": self.matrix_profile}))

        if url.endswith("/api/volume") and method == "POST":
            self.volume = (kwargs.get("json") or {}).get("level", self.volume)
            return _MockResponse(200, json.dumps({"volume": self.volume}))

        if url.endswith("/api/profile/load") and method == "POST":
            self.active_profile = (kwargs.get("json") or {}).get("name", "")
            return _MockResponse(200, json.dumps({"name": self.active_profile}))

        if "/api/livepresets/" in url and url.endswith("/apply") and method == "POST":
            return _MockResponse(200, json.dumps({"ok": True}))

        return _MockResponse(404, json.dumps({"code": "route_unknown", "detail": "404"}))


class TestHQPTunerHelpers(unittest.TestCase):
    """Tests for URL normalization, profile parsing, and live preset matching."""

    def test_build_url_and_extract_hostname(self) -> None:
        self.assertEqual(build_hqptuner_base_url("192.168.1.10", 8092), "http://192.168.1.10:8092")
        self.assertEqual(build_hqptuner_base_url("https://tuner.local/sub/", 8443), "https://tuner.local:8443/sub")
        self.assertEqual(build_hqptuner_base_url("::1", 8092), "http://[::1]:8092")
        self.assertEqual(extract_hostname("http://192.168.1.10:8092"), "192.168.1.10")
        self.assertEqual(extract_hostname("https://[::1]:8092"), "::1")

        for bad_url, bad_port in (("", 8092), ("ftp://host", 8092), ("http://", 8092), ("http://h", 0)):
            with self.assertRaises(ValueError):
                build_hqptuner_base_url(bad_url, bad_port)

    def test_parse_profiles_and_live_presets(self) -> None:
        profiles, active = parse_profiles_from_config(
            {
                "data": {
                    "active": "DR70",
                    "profiles": {
                        "options": [
                            {"value": "", "label": "(no preset)"},
                            {"value": "ADI-2"},
                            {"value": "DR70"},
                        ]
                    },
                }
            }
        )
        self.assertEqual(profiles, ["ADI-2", "DR70"])
        self.assertEqual(active, "DR70")

        presets = parse_live_presets(
            {
                "presets": [
                    {
                        "name": "p1",
                        "chain": "sdm",
                        "names": {"mode": "SDM (DSD)", "oversampling1x": "poly-sinc-gauss"},
                    },
                    {
                        "name": "p2",
                        "chain": "sdm",
                        "names": {
                            "mode": "SDM (DSD)",
                            "oversampling1x": "poly-sinc-gauss",
                            "modulator": "ASDM7EC-fast",
                        },
                    },
                ]
            }
        )
        self.assertEqual(
            match_active_live_preset(
                presets,
                active_chain="sdm",
                output_mode="SDM (DSD)",
                filter_1x="poly-sinc-gauss",
                filter_nx="poly-sinc-gauss",
                shaper="ASDM7EC-fast",
                junk_filter="none",
            ),
            "p2",
        )
        self.assertEqual(
            match_active_live_preset(
                presets,
                active_chain="sdm",
                output_mode="SDM (DSD)",
                filter_1x="poly-sinc-gauss",
                filter_nx="poly-sinc-gauss",
                shaper="ASDM7EC-fast",
                junk_filter="none",
                preferred_name="p1",
            ),
            "p1",
        )

    def test_format_signal_hz_and_build_signal_path_variants(self) -> None:
        self.assertEqual(format_signal_hz(44100), "44.1 kHz")
        self.assertEqual(format_signal_hz(11289600), "11.29 MHz")
        self.assertEqual(format_signal_hz(12288000), "12.288 MHz")
        self.assertEqual(format_signal_hz(0), "—")

        cfg = {
            "data": {
                "file": {
                    "direct_sdm": "0",
                    "integrator": "5",
                    "sdm_conversion": "2",
                    "noise_filter": "12",
                    "pcm_conversion": "12",
                    "volume_fixed": "0",
                    "fixed_volume_enabled": "0",
                },
                "fields": [
                    {"name": "integrator", "options": [{"value": "5", "label": "IIR4"}]},
                    {"name": "sdm_conversion", "options": [{"value": "2", "label": "XFi"}]},
                    {"name": "noise_filter", "options": [{"value": "12", "label": "high-order"}]},
                    {"name": "pcm_conversion", "options": [{"value": "12", "label": "poly-sinc"}]},
                ],
            }
        }
        mx_on_both = {
            "data": {
                "fields": [
                    {"name": "enabled", "value": True},
                    {"name": "post_bauer_enabled", "value": True},
                    {"name": "post_loudness_enabled", "value": True},
                ]
            }
        }

        # 1. PCM -> SDM with Matrix + DSP + Correction
        playing, stages = build_signal_path(
            raw_state="2",
            status_attrs={
                "active_rate": "12288000",
                "active_bits": "1",
                "active_filter": "poly-sinc-gauss",
                "active_shaper": "ASDM7EC-fast",
                "correction": "1",
            },
            meta_attrs={"samplerate": "48000", "bits": "24", "sdm": "0"},
            config_p=cfg,
            matrix_p=mx_on_both,
            volume_enabled=True,
            vol_min=-60.0,
            vol_max=0.0,
        )
        self.assertTrue(playing)
        self.assertEqual(
            [(s["stage"], s["value"]) for s in stages],
            [
                ("source", "48 kHz / 24bit"),
                ("matrix", "On"),
                ("dsp", "On"),
                ("filter", "poly-sinc-gauss"),
                ("shaper", "ASDM7EC-fast"),
                ("correction", "On"),
                ("output", "12.288 MHz / 1bit"),
            ],
        )
        self.assertEqual(stages[4]["label"], "Modulator")

        # 2. Loudness suppressed when volume is pinned -> only Crossfeed shown
        _, stages_pinned = build_signal_path(
            raw_state="2",
            status_attrs={
                "active_rate": "768000",
                "active_bits": "24",
                "active_filter": "IIR",
                "active_shaper": "LNS15",
                "correction": "0",
            },
            meta_attrs={"samplerate": "44100", "bits": "16", "sdm": "0"},
            config_p=cfg,
            matrix_p=mx_on_both,
            volume_enabled=False,
            vol_min=-12.0,
            vol_max=0.0,
        )
        self.assertEqual([s["stage"] for s in stages_pinned], ["source", "matrix", "crossfeed", "filter", "shaper", "output"])
        self.assertEqual(stages_pinned[4]["label"], "Dither")

        # 3. DSD -> SDM
        _, stages_dsd_sdm = build_signal_path(
            raw_state="2",
            status_attrs={"active_rate": "11289600", "active_bits": "1", "correction": "0"},
            meta_attrs={"samplerate": "2822400", "bits": "1", "sdm": "1"},
            config_p=cfg,
            matrix_p=None,
            volume_enabled=True,
            vol_min=-60.0,
            vol_max=0.0,
        )
        self.assertEqual(
            [(s["stage"], s["value"]) for s in stages_dsd_sdm],
            [
                ("source", "2.822 MHz / 1bit"),
                ("sdm-integrator", "IIR4"),
                ("sdm-conversion", "XFi"),
                ("output", "11.29 MHz / 1bit"),
            ],
        )

        # 4. DSD -> PCM
        _, stages_dsd_pcm = build_signal_path(
            raw_state="2",
            status_attrs={
                "active_rate": "352800",
                "active_bits": "24",
                "active_filter": "poly-sinc",
                "active_shaper": "LNS15",
                "correction": "0",
            },
            meta_attrs={"samplerate": "2822400", "bits": "1", "sdm": "1"},
            config_p=cfg,
            matrix_p=None,
            volume_enabled=True,
            vol_min=-60.0,
            vol_max=0.0,
        )
        self.assertEqual(
            [s["stage"] for s in stages_dsd_pcm],
            ["source", "noise-filter", "pcm-conversion", "filter", "shaper", "output"],
        )

        # 5. Direct SDM bit-perfect pass-through collapses to 3 chips
        cfg_direct = {"data": {"file": {**cfg["data"]["file"], "direct_sdm": "1"}, "fields": []}}
        _, stages_direct = build_signal_path(
            raw_state="2",
            status_attrs={"active_rate": "11289600", "active_bits": "1", "correction": "1"},
            meta_attrs={"samplerate": "2822400", "bits": "1", "sdm": "1"},
            config_p=cfg_direct,
            matrix_p=mx_on_both,
            volume_enabled=True,
            vol_min=-60.0,
            vol_max=0.0,
        )
        self.assertEqual(
            [(s["stage"], s["value"]) for s in stages_direct],
            [
                ("source", "2.822 MHz / 1bit"),
                ("direct-sdm", "Bit-perfect"),
                ("output", "11.29 MHz / 1bit"),
            ],
        )

        # 6. Idle state
        playing_idle, stages_idle = build_signal_path(
            raw_state="0",
            status_attrs={"active_rate": "12288000", "active_filter": "IIR", "active_shaper": "ASDM7EC-fast"},
            meta_attrs={"samplerate": "44100", "bits": "16", "sdm": "0"},
            config_p=cfg,
            matrix_p=None,
            volume_enabled=True,
            vol_min=-60.0,
            vol_max=0.0,
        )
        self.assertFalse(playing_idle)
        self.assertEqual(stages_idle[0]["value"], "—")
        self.assertEqual(stages_idle[-1]["value"], "—")
        self.assertTrue(stages_idle[-1]["hero"])


class TestHQPTunerClient(unittest.IsolatedAsyncioTestCase):
    """Tests for unified HQPTunerClient."""

    async def test_fetch_state_and_immediate_writes_sdm_and_pcm(self) -> None:
        session = _MockHQPTunerSession(chain="sdm")
        client = HQPTunerClient(url="127.0.0.1", port=8092, session=session, load_timeout=45.0)

        state = await client.fetch_state()
        self.assertEqual(state.state, "playing")
        self.assertEqual(state.active_chain, "sdm")
        self.assertEqual(state.output_mode, "SDM (DSD)")
        self.assertEqual(state.filter_1x, "poly-sinc-aclean-gauss")
        self.assertEqual(state.shaper, "ASDM7EC-fast")
        self.assertEqual(state.junk_filter, "18k lp")
        self.assertEqual(state.matrix_profile, "LANDER")
        self.assertEqual(state.config_profile, "DR70")
        self.assertEqual(state.config_profiles, ["ADI-2", "DR70"])
        self.assertEqual(state.live_presets, ["aclean-gauss", "pcm-ext2"])
        self.assertEqual(state.live_preset, "aclean-gauss")
        self.assertEqual(state.volume, -3.0)
        self.assertTrue(state.volume_enabled)

        # SDM writes use oversampling1x/oversampling/modulator with enum values
        await client.set_filter_1x("poly-sinc-ext2")
        self.assertEqual(session.requests[-1][2]["json"], {"fields": {"oversampling1x": "78"}})
        await client.set_filter_nx("poly-sinc-ext2")
        self.assertEqual(session.requests[-1][2]["json"], {"fields": {"oversampling": "78"}})
        await client.set_shaper("ASDM7EC-fast")
        self.assertEqual(session.requests[-1][2]["json"], {"fields": {"modulator": "24"}})

        # PCM chain writes use filter1x/filter/dither with enum values
        pcm_session = _MockHQPTunerSession(chain="pcm")
        pcm_client = HQPTunerClient(url="127.0.0.1", port=8092, session=pcm_session)
        await pcm_client.fetch_state()
        await pcm_client.set_filter_1x("poly-sinc-ext2")
        self.assertEqual(pcm_session.requests[-1][2]["json"], {"fields": {"filter1x": "24"}})
        await pcm_client.set_filter_nx("poly-sinc-ext2")
        self.assertEqual(pcm_session.requests[-1][2]["json"], {"fields": {"filter": "24"}})
        await pcm_client.set_shaper("LNS15")
        self.assertEqual(pcm_session.requests[-1][2]["json"], {"fields": {"dither": "9"}})

        # Other immediate writers
        await client.set_output_mode("PCM")
        self.assertEqual(session.requests[-1][2]["json"], {"fields": {"mode": "pcm"}})
        await client.set_junk_filter("18k lp")
        self.assertEqual(session.requests[-1][2]["json"], {"fields": {"junk_filter": "1"}})
        await client.set_matrix_profile("DX1")
        self.assertEqual(session.requests[-1][2]["json"], {"action": "switch", "name": "DX1"})
        await client.set_volume(-12.5)
        self.assertEqual(session.requests[-1][2]["json"], {"level": "-12.5"})
        await client.apply_live_preset("a/b preset")
        self.assertEqual(
            session.requests[-1][1],
            "http://127.0.0.1:8092/api/livepresets/a%2Fb%20preset/apply",
        )

        # load_config_profile uses load_timeout
        seen_timeouts: list[float | None] = []
        orig_wait_for = api_mod.asyncio.wait_for

        async def record_wait_for(aw, timeout=None):
            seen_timeouts.append(timeout)
            return await orig_wait_for(aw, timeout=timeout)

        api_mod.asyncio.wait_for = record_wait_for
        try:
            await client.load_config_profile("ADI-2")
        finally:
            api_mod.asyncio.wait_for = orig_wait_for
        self.assertEqual(seen_timeouts, [45.0])

    async def test_optional_endpoints_degrade_gracefully_and_auth_works(self) -> None:
        session = _MockHQPTunerSession(fail_optional=True)
        client = HQPTunerClient(url="127.0.0.1", port=8092, session=session)
        state = await client.fetch_state()
        self.assertEqual(state.state, "playing")
        self.assertEqual(state.config_profiles, [])
        self.assertEqual(state.live_presets, [])
        self.assertEqual(state.matrix_profile, "LANDER")

        auth_session = _MockHQPTunerSession(require_auth=True)
        auth_client = HQPTunerClient(
            url="127.0.0.1",
            port=8092,
            username="hqplayer",
            password="secret",
            session=auth_session,
        )
        health = await auth_client.get_health()
        self.assertTrue(health["ready"])

        bad_client = HQPTunerClient(
            url="127.0.0.1",
            port=8092,
            username="hqplayer",
            password="wrong",
            session=auth_session,
        )
        with self.assertRaises(HQPTunerAuthError):
            await bad_client.get_health()

    async def test_connection_timeout_raises_connection_error(self) -> None:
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
        with self.assertRaises(HQPTunerConnectionError):
            await client.get_health()


if __name__ == "__main__":
    unittest.main()
