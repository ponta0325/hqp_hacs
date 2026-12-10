"""Home Assistant WebSocket API for HQPlayer real-time metering."""

from __future__ import annotations

import base64
import math
from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN
from .meter import (
    MeterFrame,
    downsample_and_quantize,
    resolve_min_db,
    resolve_scale,
)

_WS_REGISTERED_KEY = f"{DOMAIN}_ws_registered"


def async_register_websocket_commands(hass: HomeAssistant) -> None:
    """Register HQPlayer WebSocket commands once per Home Assistant instance."""
    if hass.data.get(_WS_REGISTERED_KEY):
        return
    websocket_api.async_register_command(hass, ws_subscribe_meter)
    hass.data[_WS_REGISTERED_KEY] = True


def _resolve_entry(hass: HomeAssistant, entry_id: str | None) -> ConfigEntry | None:
    """Resolve target HQPlayer ConfigEntry by ID or first loaded entry."""
    if entry_id:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is not None and entry.domain == DOMAIN and getattr(entry, "runtime_data", None) is not None:
            return entry
        return None

    for entry in hass.config_entries.async_entries(DOMAIN):
        if getattr(entry, "runtime_data", None) is not None:
            return entry
    return None


@websocket_api.websocket_command(
    {
        vol.Required("type"): "hqplayer/subscribe_meter",
        vol.Optional("entry_id"): str,
        vol.Optional("bins", default=384): vol.All(
            vol.Coerce(int), vol.Range(min=32, max=1025)
        ),
        vol.Optional("scale", default="auto"): vol.In(["auto", "log", "linear"]),
        vol.Optional("fps", default=15): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=30)
        ),
        vol.Optional("min_db", default="auto"): vol.Any(
            "auto",
            vol.All(vol.Coerce(float), vol.Range(min=-200.0, max=-10.0)),
        ),
        vol.Optional("max_db", default=0.0): vol.All(
            vol.Coerce(float), vol.Range(min=-60.0, max=24.0)
        ),
    }
)
@callback
def ws_subscribe_meter(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Subscribe to real-time HQPlayer spectrum and level meter frames."""
    entry = _resolve_entry(hass, msg.get("entry_id"))
    if entry is None:
        connection.send_error(
            msg["id"], "not_found", "HQPlayer integration not loaded"
        )
        return

    coordinator = entry.runtime_data
    meter_manager = getattr(coordinator, "meter_manager", None)
    if meter_manager is None:
        connection.send_error(
            msg["id"], "not_available", "HQPlayer meter manager unavailable"
        )
        return

    num_bins: int = msg["bins"]
    requested_scale: str = msg["scale"]
    fps: int = msg["fps"]
    requested_min_db: float | str = msg["min_db"]
    max_db: float = msg["max_db"]

    min_interval = 1.0 / fps
    last_sent = 0.0
    sub_id = msg["id"]

    def _on_frame(frame: MeterFrame) -> None:
        nonlocal last_sent
        if (frame.timestamp - last_sent) < min_interval:
            return
        last_sent = frame.timestamp

        effective_scale = resolve_scale(requested_scale, frame.bandwidth)
        effective_min_db = resolve_min_db(requested_min_db, frame.xform_bits, max_db)
        min_freq = 20.0 if effective_scale == "log" else 0.0

        left_db = (
            frame.channel_spectra_db[0]
            if frame.channel_spectra_db
            else frame.spectrum_db
        )
        right_db = (
            frame.channel_spectra_db[1]
            if len(frame.channel_spectra_db) > 1
            else left_db
        )
        quantized_l = downsample_and_quantize(
            left_db,
            frame.bandwidth,
            num_bins=num_bins,
            scale=effective_scale,
            min_db=effective_min_db,
            max_db=max_db,
            min_freq=min_freq,
        )
        quantized_r = downsample_and_quantize(
            right_db,
            frame.bandwidth,
            num_bins=num_bins,
            scale=effective_scale,
            min_db=effective_min_db,
            max_db=max_db,
            min_freq=min_freq,
        )

        connection.send_message(
            websocket_api.event_message(
                sub_id,
                {
                    "bw": frame.bandwidth,
                    "ch": frame.channels,
                    "bits": frame.xform_bits,
                    "scale": effective_scale,
                    "min_freq": min_freq,
                    "min_db": effective_min_db,
                    "max_db": max_db,
                    "bins_l": base64.b64encode(quantized_l).decode("ascii"),
                    "bins_r": base64.b64encode(quantized_r).decode("ascii"),
                    "levels": [
                        {
                            "p": round(
                                lv.peak if math.isfinite(lv.peak) else -386.0, 1
                            ),
                            "r": round(
                                lv.rms if math.isfinite(lv.rms) else -386.0, 1
                            ),
                        }
                        for lv in frame.levels
                    ],
                },
            )
        )

    unsub = meter_manager.subscribe(_on_frame)
    connection.subscriptions[sub_id] = unsub
    connection.send_result(sub_id)
