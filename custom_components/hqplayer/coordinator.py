"""DataUpdateCoordinator for HQPlayer (via HQPTuner REST API + TCP 4322 meter)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
import logging

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import HQPlayerState, HQPTunerClient, HQPTunerError
from .const import DEFAULT_METER_PORT, DEFAULT_SCAN_INTERVAL, DOMAIN
from .meter import HQPlayerMeterManager

_LOGGER = logging.getLogger(__name__)


class HQPlayerDataUpdateCoordinator(DataUpdateCoordinator[HQPlayerState]):
    """Coordinator that polls HQPTuner REST API and runs immediate commands."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: HQPTunerClient,
        *,
        meter_host: str,
        meter_port: int = DEFAULT_METER_PORT,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=DEFAULT_SCAN_INTERVAL),
        )
        self.client = client
        self.meter_host = meter_host
        self.meter_port = meter_port
        self.meter_manager = HQPlayerMeterManager(
            host=meter_host,
            port=meter_port,
        )
        self._busy_count = 0
        self._cmd_lock = asyncio.Lock()

    @property
    def busy(self) -> bool:
        """Return True while an immediate command and post-command refresh are in progress."""
        return self._busy_count > 0

    async def async_execute_command(
        self,
        action: Callable[[], Awaitable[None]],
    ) -> None:
        """Execute an immediate HQPTuner command and refresh state right after."""
        self._busy_count += 1
        self.async_update_listeners()
        try:
            async with self._cmd_lock:
                await action()
                await self.async_refresh()
        finally:
            self._busy_count -= 1
            self.async_update_listeners()

    async def _async_update_data(self) -> HQPlayerState:
        """Fetch latest state and enumerations from HQPTuner."""
        try:
            return await self.client.fetch_state()
        except HQPTunerError as err:
            raise UpdateFailed(f"Error communicating with HQPTuner: {err}") from err
