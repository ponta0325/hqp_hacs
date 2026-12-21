"""The HQPlayer integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import HQPTunerClient, extract_hostname
from .const import (
    CONF_HQPTUNER_PASSWORD,
    CONF_HQPTUNER_PORT,
    CONF_HQPTUNER_URL,
    CONF_HQPTUNER_USERNAME,
    CONF_METER_HOST,
    CONF_METER_PORT,
    CONF_WEB_PASSWORD,
    CONF_WEB_USERNAME,
    DEFAULT_HQPTUNER_PORT,
    DEFAULT_METER_PORT,
    DEFAULT_METER_PORT_OFFSET,
    DEFAULT_PORT,
    DOMAIN,
    PLATFORMS,
)
from .coordinator import HQPlayerDataUpdateCoordinator
from .frontend import HQPlayerFrontendRegistration
from .websocket import async_register_websocket_commands

type HQPlayerConfigEntry = ConfigEntry[HQPlayerDataUpdateCoordinator]


def _resolve_connection_settings(
    entry: HQPlayerConfigEntry,
) -> tuple[str, int, str, str, str, int]:
    """Resolve HQPTuner and TCP 4322 meter settings with legacy v0.1.51 fallback."""
    legacy_host = str(entry.data.get(CONF_HOST, "")).strip()
    legacy_port = entry.data.get(CONF_PORT)

    hqptuner_url = str(
        entry.options.get(
            CONF_HQPTUNER_URL,
            entry.data.get(CONF_HQPTUNER_URL, legacy_host),
        )
    ).strip()
    hqptuner_port = int(
        entry.options.get(
            CONF_HQPTUNER_PORT,
            entry.data.get(CONF_HQPTUNER_PORT, DEFAULT_HQPTUNER_PORT),
        )
    )
    hqptuner_username = str(
        entry.options.get(
            CONF_HQPTUNER_USERNAME,
            entry.data.get(
                CONF_HQPTUNER_USERNAME,
                entry.options.get(CONF_WEB_USERNAME, ""),
            ),
        )
    ).strip()
    hqptuner_password = str(
        entry.options.get(
            CONF_HQPTUNER_PASSWORD,
            entry.data.get(
                CONF_HQPTUNER_PASSWORD,
                entry.options.get(CONF_WEB_PASSWORD, ""),
            ),
        )
    )

    default_meter_host = (
        extract_hostname(hqptuner_url) if hqptuner_url else legacy_host
    ) or "127.0.0.1"
    meter_host = str(
        entry.options.get(
            CONF_METER_HOST,
            entry.data.get(CONF_METER_HOST, default_meter_host),
        )
    ).strip() or default_meter_host

    default_meter_port = (
        int(legacy_port) + DEFAULT_METER_PORT_OFFSET
        if legacy_port is not None and legacy_port != DEFAULT_PORT
        else DEFAULT_METER_PORT
    )
    meter_port = int(
        entry.options.get(
            CONF_METER_PORT,
            entry.data.get(CONF_METER_PORT, default_meter_port),
        )
    )

    return (
        hqptuner_url,
        hqptuner_port,
        hqptuner_username,
        hqptuner_password,
        meter_host,
        meter_port,
    )


async def async_setup_entry(hass: HomeAssistant, entry: HQPlayerConfigEntry) -> bool:
    """Set up HQPlayer from a config entry."""
    (
        hqptuner_url,
        hqptuner_port,
        hqptuner_username,
        hqptuner_password,
        meter_host,
        meter_port,
    ) = _resolve_connection_settings(entry)

    client = HQPTunerClient(
        url=hqptuner_url,
        port=hqptuner_port,
        username=hqptuner_username,
        password=hqptuner_password,
        session=async_get_clientsession(hass),
    )
    coordinator = HQPlayerDataUpdateCoordinator(
        hass,
        client,
        meter_host=meter_host,
        meter_port=meter_port,
    )

    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    async_register_websocket_commands(hass)
    await HQPlayerFrontendRegistration(hass, DOMAIN).async_register()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_update_listener(
    hass: HomeAssistant, entry: HQPlayerConfigEntry
) -> None:
    """Reload integration when options are updated."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: HQPlayerConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await entry.runtime_data.meter_manager.async_stop()
        remaining = [
            e
            for e in hass.config_entries.async_entries(DOMAIN)
            if e.entry_id != entry.entry_id and getattr(e, "runtime_data", None) is not None
        ]
        if not remaining:
            await HQPlayerFrontendRegistration(hass, DOMAIN).async_unregister()
    return unload_ok
