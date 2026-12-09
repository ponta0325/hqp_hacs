"""The HQPlayer integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import HQPlayerClient
from .const import (
    CONF_WEB_PASSWORD,
    CONF_WEB_PORT,
    CONF_WEB_USERNAME,
    DEFAULT_PORT,
    DEFAULT_WEB_PORT,
    DOMAIN,
    PLATFORMS,
)
from .coordinator import HQPlayerDataUpdateCoordinator
from .frontend import HQPlayerFrontendRegistration
from .web_api import HQPlayerWebClient
from .websocket import async_register_websocket_commands

type HQPlayerConfigEntry = ConfigEntry[HQPlayerDataUpdateCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: HQPlayerConfigEntry) -> bool:
    """Set up HQPlayer from a config entry."""
    host = entry.data[CONF_HOST]
    port = entry.data.get(CONF_PORT, DEFAULT_PORT)
    web_port = entry.options.get(CONF_WEB_PORT, DEFAULT_WEB_PORT)
    web_username = entry.options.get(CONF_WEB_USERNAME, "")
    web_password = entry.options.get(CONF_WEB_PASSWORD, "")

    client = HQPlayerClient(host=host, port=port)
    web_client = (
        HQPlayerWebClient(
            host=host,
            port=web_port,
            username=web_username,
            password=web_password,
            session=async_get_clientsession(hass),
        )
        if web_username
        else None
    )
    coordinator = HQPlayerDataUpdateCoordinator(hass, client, web_client=web_client)

    await coordinator.async_config_entry_first_refresh()
    coordinator.start_subscription()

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
        await entry.runtime_data.stop_subscription()
        await entry.runtime_data.meter_manager.async_stop()
        await entry.runtime_data.client.disconnect()
        remaining = [
            e
            for e in hass.config_entries.async_entries(DOMAIN)
            if e.entry_id != entry.entry_id and getattr(e, "runtime_data", None) is not None
        ]
        if not remaining:
            await HQPlayerFrontendRegistration(hass, DOMAIN).async_unregister()
    return unload_ok
