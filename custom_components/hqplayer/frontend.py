"""Frontend registration for HQPlayer custom Lovelace cards."""

from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url, remove_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

URL_BASE = "/hqplayer_files"
JS_FILENAMES = (
    "hqplayer-spectrogram-card.js",
    "hqplayer-status-card.js",
)
_DATA_KEY = "hqplayer_frontend"


class HQPlayerFrontendRegistration:
    """Register static path and frontend JS modules for HQPlayer cards."""

    def __init__(self, hass: HomeAssistant, domain: str) -> None:
        """Initialize registration helper."""
        self.hass = hass
        self._domain = domain

    async def async_register(self) -> None:
        """Register static path and load JS modules via add_extra_js_url."""
        www_dir = Path(__file__).parent / "www"

        def _stat_files() -> dict[str, int]:
            result: dict[str, int] = {}
            for filename in JS_FILENAMES:
                js_file = www_dir / filename
                if js_file.is_file():
                    result[filename] = int(js_file.stat().st_mtime)
            return result

        mtimes = await self.hass.async_add_executor_job(_stat_files)
        if not mtimes:
            _LOGGER.error("No HQPlayer frontend JS files found in %s", www_dir)
            return

        state = self.hass.data.setdefault(_DATA_KEY, {})
        if not state.get("static_registered"):
            await self.hass.http.async_register_static_paths(
                [StaticPathConfig(URL_BASE, str(www_dir), cache_headers=False)]
            )
            state["static_registered"] = True

        js_urls: dict[str, str] = state.setdefault("js_urls", {})
        for filename, mtime in mtimes.items():
            js_url = f"{URL_BASE}/{filename}?v={mtime}"
            prev_url = js_urls.get(filename)
            if prev_url and prev_url != js_url:
                remove_extra_js_url(self.hass, prev_url)
            if prev_url != js_url:
                add_extra_js_url(self.hass, js_url)
                js_urls[filename] = js_url
                _LOGGER.info("Registered HQPlayer frontend JS: %s", js_url)

    async def async_unregister(self) -> None:
        """Remove frontend JS URLs when last integration entry is unloaded."""
        state = self.hass.data.get(_DATA_KEY)
        if not state:
            return
        js_urls: dict[str, str] = state.pop("js_urls", {})
        for js_url in js_urls.values():
            remove_extra_js_url(self.hass, js_url)
