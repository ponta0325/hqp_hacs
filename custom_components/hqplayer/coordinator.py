"""DataUpdateCoordinator for HQPlayer."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
import logging
import xml.etree.ElementTree as ET

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import HQPlayerClient, HQPlayerConnectionError, HQPlayerState
from .const import DEFAULT_METER_PORT_OFFSET, DOMAIN
from .meter import HQPlayerMeterManager
from .web_api import HQPTunerClient, HQPTunerError

_LOGGER = logging.getLogger(__name__)

_STATE_GETTERS: dict[str, Callable[[HQPlayerState], str | None]] = {
    "filter_1x": lambda s: s.filter_1x,
    "filter_nx": lambda s: s.filter_nx,
    "shaper": lambda s: s.shaper,
    "matrix_profile": lambda s: s.matrix_profile,
    "junk_filter": lambda s: s.junk_filter,
}


class HQPlayerDataUpdateCoordinator(DataUpdateCoordinator[HQPlayerState]):
    """Coordinator that manages HQPlayer Control API state and commands."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: HQPlayerClient,
        hqptuner_client: HQPTunerClient | None = None,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=None,
        )
        self.client = client
        self.hqptuner_client = hqptuner_client
        self.meter_manager = HQPlayerMeterManager(
            host=client.host,
            port=client.port + DEFAULT_METER_PORT_OFFSET,
        )
        self._busy_count = 0
        self._cmd_lock = asyncio.Lock()
        self.pending_changes: dict[str, str] = {}
        self._stop_event = asyncio.Event()
        self._sub_task: asyncio.Task[None] | None = None
        self._external_refresh_task: asyncio.Task[None] | None = None
        self._sub_was_disconnected = False

    def start_subscription(self) -> None:
        """Start background <Status subscribe="1"/> listener for live metrics."""
        if self._sub_task is not None and not self._sub_task.done():
            return
        self._stop_event.clear()
        self._sub_task = self.hass.async_create_background_task(
            self.client.subscribe_status(
                self._handle_status_push,
                self._stop_event,
                on_connect=self._handle_subscription_connect,
                on_disconnect=self._handle_subscription_disconnect,
            ),
            name=f"{DOMAIN}_status_subscription",
        )

    async def stop_subscription(self) -> None:
        """Stop background <Status subscribe="1"/> listener."""
        self._stop_event.set()
        for task_attr in ("_sub_task", "_external_refresh_task"):
            task = getattr(self, task_attr)
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                setattr(self, task_attr, None)

    async def _handle_subscription_disconnect(self) -> None:
        """Mark entities unavailable when status subscription drops."""
        self._sub_was_disconnected = True
        self.client.invalidate_options_cache()
        await self.client.disconnect()
        if self.last_update_success:
            self.last_update_success = False
            self.async_update_listeners()

    async def _handle_subscription_connect(self) -> None:
        """Refresh full state when status subscription reconnects after a drop."""
        if not self._sub_was_disconnected:
            return
        self.client.invalidate_options_cache()
        await self.async_refresh()
        self._sub_was_disconnected = not self.last_update_success

    def _schedule_external_refresh(self) -> None:
        """Schedule a debounced full/light refresh when external changes arrive."""
        if self._external_refresh_task is not None and not self._external_refresh_task.done():
            return

        async def _debounced_refresh() -> None:
            await asyncio.sleep(0.5)
            if not self._stop_event.is_set() and not self.busy:
                await self.async_refresh()

        if hasattr(self.hass, "async_create_background_task"):
            self._external_refresh_task = self.hass.async_create_background_task(
                _debounced_refresh(),
                name=f"{DOMAIN}_external_refresh",
            )
        else:
            self._external_refresh_task = asyncio.create_task(_debounced_refresh())

    async def _handle_status_push(self, status_el: ET.Element) -> None:
        """Update playback metrics (apod, clips, I/O rates) on <Status> push."""
        if self.busy or self.data is None:
            return
        prev = self.data
        updated = self.client.apply_status_metrics(status_el, prev)
        if updated == prev:
            return
        mode_changed = updated.output_format != prev.output_format
        dsp_changed = (
            updated.active_filter != prev.active_filter
            or updated.active_shaper != prev.active_shaper
            or updated.junk_filter != prev.junk_filter
        )
        self.async_set_updated_data(updated)
        if mode_changed:
            self.client.invalidate_options_cache()
        if mode_changed or dsp_changed:
            self._schedule_external_refresh()

    @property
    def busy(self) -> bool:
        """Return True while a command and post-command refresh are in progress."""
        return self._busy_count > 0

    def stage_change(self, key: str, option: str) -> None:
        """Stage a select option change to be sent on Apply (unstage if reverting)."""
        getter = _STATE_GETTERS.get(key)
        if (
            getter is not None
            and self.data is not None
            and getter(self.data) == option
        ):
            self.pending_changes.pop(key, None)
        else:
            self.pending_changes[key] = option
        self.async_update_listeners()

    async def async_apply_pending(self) -> None:
        """Send all staged select changes in order and wait until reflected."""
        if not self.pending_changes:
            return
        changes = dict(self.pending_changes)

        async def _send_all() -> None:
            if "filter_1x" in changes or "filter_nx" in changes:
                await self.client.set_filters(
                    name_1x=changes.get("filter_1x"),
                    name_nx=changes.get("filter_nx"),
                )
            if "shaper" in changes:
                await self.client.set_shaper(changes["shaper"])
            if "matrix_profile" in changes:
                await self.client.set_matrix_profile(changes["matrix_profile"])
            if "junk_filter" in changes:
                await self.client.set_junk_filter(changes["junk_filter"])

        def _verify_all(state: HQPlayerState) -> bool:
            return all(_STATE_GETTERS[k](state) == v for k, v in changes.items())

        try:
            await self.async_execute_command(_send_all, verify=_verify_all)
        finally:
            if self.data is not None:
                for k, v in changes.items():
                    if (
                        _STATE_GETTERS[k](self.data) == v
                        and self.pending_changes.get(k) == v
                    ):
                        self.pending_changes.pop(k, None)
            self.async_update_listeners()

    async def async_load_config_profile(self, profile_name: str) -> bool:
        """Load an HQPTuner configuration profile via REST API and refresh state."""
        if self.hqptuner_client is None or not self.hqptuner_client.configured:
            raise HQPTunerError("HQPTuner is not configured")

        async def _load_and_invalidate() -> None:
            assert self.hqptuner_client is not None
            await self.hqptuner_client.load_profile(profile_name)
            self.client.invalidate_options_cache()
            await self.client.disconnect()

        ok = await self.async_execute_command(
            _load_and_invalidate,
            verify=lambda s: s.config_profile == profile_name,
            timeout=15.0,
            retry_on_error=True,
        )
        if ok:
            self.pending_changes.clear()
            self.async_update_listeners()
        return ok

    async def async_execute_command(
        self,
        action: Callable[[], Awaitable[None]],
        verify: Callable[[HQPlayerState], bool] | None = None,
        timeout: float = 10.0,
        retry_on_error: bool = False,
    ) -> bool:
        """Execute a command and poll every 500ms until status matches (or timeout)."""
        self._busy_count += 1
        self.async_update_listeners()
        try:
            async with self._cmd_lock:
                await action()
                loop = asyncio.get_running_loop()
                deadline = loop.time() + timeout
                while True:
                    await asyncio.sleep(0.5)
                    await self.async_refresh()
                    if self.last_update_success and (
                        verify is None
                        or (self.data is not None and verify(self.data))
                    ):
                        return True
                    if not self.last_update_success and not retry_on_error:
                        return False
                    if loop.time() >= deadline:
                        _LOGGER.warning(
                            "Timed out waiting for HQPlayer state verification after %.1fs",
                            timeout,
                        )
                        return False
        finally:
            self._busy_count -= 1
            self.async_update_listeners()

    async def _async_update_data(self) -> HQPlayerState:
        """Fetch latest state from HQPlayer and profiles from HQPTuner if configured."""
        use_hqptuner = (
            self.hqptuner_client is not None and self.hqptuner_client.configured
        )
        try:
            state = await self.client.fetch_light_state(
                self.data,
                include_config_profiles=not use_hqptuner,
            )
        except HQPlayerConnectionError as err:
            self.client.invalidate_options_cache()
            raise UpdateFailed(f"Error communicating with HQPlayer: {err}") from err

        if use_hqptuner:
            assert self.hqptuner_client is not None
            try:
                config_profiles, config_profile = (
                    await self.hqptuner_client.get_profiles()
                )
            except HQPTunerError as err:
                _LOGGER.warning("Failed to fetch profiles from HQPTuner: %s", err)
                if self.data is not None:
                    config_profiles = list(self.data.config_profiles)
                    config_profile = self.data.config_profile
                else:
                    config_profiles = []
                    config_profile = None
            return replace(
                state,
                config_profiles=config_profiles,
                config_profile=config_profile,
            )
        return state
