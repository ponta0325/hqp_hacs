"""Frontend registration for HQPlayer Spectrogram Lovelace card."""

from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url, remove_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

URL_BASE = "/hqplayer_files"
JS_FILENAME = "hqplayer-spectrogram-card.js"
_DATA_KEY = "hqplayer_frontend"


class HQPlayerFrontendRegistration:
    """Register static path and frontend JS module for HQPlayer Spectrogram card."""

    def __init__(self, hass: HomeAssistant, domain: str) -> None:
        """Initialize registration helper."""
        self.hass = hass
        self._domain = domain

    async def async_register(self) -> None:
        """Register static path and load JS module via add_extra_js_url."""
        www_dir = Path(__file__).parent / "www"
        js_file = www_dir / JS_FILENAME

        def _stat_js() -> int | None:
            if not js_file.is_file():
                return None
            return int(js_file.stat().st_mtime)

        mtime = await self.hass.async_add_executor_job(_stat_js)
        if mtime is None:
            _LOGGER.error("HQPlayer spectrogram JS not found at %s", js_file)
            return

        state = self.hass.data.setdefault(_DATA_KEY, {})
        if not state.get("static_registered"):
            await self.hass.http.async_register_static_paths(
                [StaticPathConfig(URL_BASE, str(www_dir), cache_headers=False)]
            )
            state["static_registered"] = True

        js_url = f"{URL_BASE}/{JS_FILENAME}?v={mtime}"
        prev_url = state.get("js_url")
        if prev_url and prev_url != js_url:
            remove_extra_js_url(self.hass, prev_url)

        if prev_url != js_url:
            add_extra_js_url(self.hass, js_url)
            state["js_url"] = js_url
            _LOGGER.info("Registered HQPlayer frontend JS: %s", js_url)

    async def async_unregister(self) -> None:
        """Remove frontend JS URL when last integration entry is unloaded."""
        state = self.hass.data.get(_DATA_KEY)
        if not state:
            return
        js_url = state.pop("js_url", None)
        if js_url:
            remove_extra_js_url(self.hass, js_url)
