"""The HQPlayer integration."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import HQPlayerClient
from .const import (
    CONF_HQPTUNER_PASSWORD,
    CONF_HQPTUNER_PORT,
    CONF_HQPTUNER_URL,
    CONF_HQPTUNER_USERNAME,
    CONF_WEB_PASSWORD,
    CONF_WEB_USERNAME,
    DEFAULT_HQPTUNER_PORT,
    DEFAULT_PORT,
    DOMAIN,
    PLATFORMS,
)
from .coordinator import HQPlayerDataUpdateCoordinator
from .frontend import HQPlayerFrontendRegistration
from .web_api import HQPTunerClient
from .websocket import async_register_websocket_commands

_LOGGER = logging.getLogger(__name__)

type HQPlayerConfigEntry = ConfigEntry[HQPlayerDataUpdateCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: HQPlayerConfigEntry) -> bool:
    """Set up HQPlayer from a config entry."""
    host = entry.data[CONF_HOST]
    port = entry.data.get(CONF_PORT, DEFAULT_PORT)

    if CONF_HQPTUNER_URL in entry.options:
        hqptuner_url = str(entry.options.get(CONF_HQPTUNER_URL, "")).strip()
    elif entry.options.get(CONF_WEB_USERNAME):
        hqptuner_url = f"http://{host}"
    else:
        hqptuner_url = ""
    hqptuner_port = int(entry.options.get(CONF_HQPTUNER_PORT, DEFAULT_HQPTUNER_PORT))
    hqptuner_username = str(
        entry.options.get(
            CONF_HQPTUNER_USERNAME, entry.options.get(CONF_WEB_USERNAME, "")
        )
    ).strip()
    hqptuner_password = str(
        entry.options.get(
            CONF_HQPTUNER_PASSWORD, entry.options.get(CONF_WEB_PASSWORD, "")
        )
    )

    client = HQPlayerClient(host=host, port=port)
    hqptuner_client: HQPTunerClient | None = None
    if hqptuner_url:
        try:
            hqptuner_client = HQPTunerClient(
                url=hqptuner_url,
                port=hqptuner_port,
                username=hqptuner_username,
                password=hqptuner_password,
                session=async_get_clientsession(hass),
            )
        except ValueError as err:
            _LOGGER.warning("Invalid HQPTuner URL configuration: %s", err)
    coordinator = HQPlayerDataUpdateCoordinator(
        hass, client, hqptuner_client=hqptuner_client
    )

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
