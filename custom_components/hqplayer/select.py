"""Select entities for HQPlayer."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HQPlayerConfigEntry
from .api import HQPlayerClient, HQPlayerState
from .const import CONF_ALLOWED_FILTERS, CONF_ALLOWED_SHAPERS
from .coordinator import HQPlayerDataUpdateCoordinator
from .entity import HQPlayerEntity


@dataclass(frozen=True, kw_only=True)
class HQPlayerSelectDescription(SelectEntityDescription):
    """Describes an HQPlayer select entity."""

    options_fn: Callable[[HQPlayerState], list[str]]
    current_fn: Callable[[HQPlayerState], str | None]
    select_fn: Callable[[HQPlayerClient, str], Awaitable[None]]


SELECT_DESCRIPTIONS: tuple[HQPlayerSelectDescription, ...] = (
    HQPlayerSelectDescription(
        key="filter_1x",
        name="Filter 1x",
        icon="mdi:sine-wave",
        options_fn=lambda s: s.filters_1x,
        current_fn=lambda s: s.filter_1x,
        select_fn=lambda c, v: c.set_filter_1x(v),
    ),
    HQPlayerSelectDescription(
        key="filter_nx",
        name="Filter Nx",
        icon="mdi:sine-wave",
        options_fn=lambda s: s.filters_nx,
        current_fn=lambda s: s.filter_nx,
        select_fn=lambda c, v: c.set_filter_nx(v),
    ),
    HQPlayerSelectDescription(
        key="shaper",
        name="Shaper / Modulator",
        icon="mdi:waveform",
        options_fn=lambda s: s.shapers,
        current_fn=lambda s: s.shaper,
        select_fn=lambda c, v: c.set_shaper(v),
    ),
    HQPlayerSelectDescription(
        key="output_mode",
        name="Output Mode",
        icon="mdi:audio-video",
        options_fn=lambda s: s.output_modes,
        current_fn=lambda s: s.output_mode,
        select_fn=lambda c, v: c.set_output_mode(v),
    ),
    HQPlayerSelectDescription(
        key="matrix_profile",
        name="Matrix Profile",
        icon="mdi:matrix",
        options_fn=lambda s: s.matrix_profiles,
        current_fn=lambda s: s.matrix_profile,
        select_fn=lambda c, v: c.set_matrix_profile(v),
    ),
    HQPlayerSelectDescription(
        key="junk_filter",
        name="Playback Filter",
        icon="mdi:filter-outline",
        options_fn=lambda s: s.junk_filters,
        current_fn=lambda s: s.junk_filter,
        select_fn=lambda c, v: c.set_junk_filter(v),
    ),
)

CONFIG_PROFILE_DESCRIPTION = HQPlayerSelectDescription(
    key="config_profile",
    name="Configuration Profile",
    icon="mdi:cog-outline",
    options_fn=lambda s: s.config_profiles,
    current_fn=lambda s: s.config_profile,
    select_fn=lambda c, v: c.set_output_mode(v),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HQPlayerConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up HQPlayer select entities."""
    coordinator = entry.runtime_data
    descriptions: list[HQPlayerSelectDescription] = list(SELECT_DESCRIPTIONS)
    if coordinator.web_client is not None and coordinator.web_client.configured:
        descriptions.append(CONFIG_PROFILE_DESCRIPTION)
    async_add_entities(
        HQPlayerSelect(coordinator, entry.entry_id, description)
        for description in descriptions
    )


class HQPlayerSelect(HQPlayerEntity, SelectEntity):
    """Representation of an HQPlayer dynamic select entity."""

    entity_description: HQPlayerSelectDescription

    def __init__(
        self,
        coordinator: HQPlayerDataUpdateCoordinator,
        entry_id: str,
        description: HQPlayerSelectDescription,
    ) -> None:
        """Initialize the select entity."""
        super().__init__(coordinator, entry_id, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        """Return False while a command and status refresh are in progress."""
        return super().available and not self.coordinator.busy

    @property
    def options(self) -> list[str]:
        """Return dynamic list of available options."""
        if self.coordinator.data is None:
            return []
        opts = self.entity_description.options_fn(self.coordinator.data)
        if self.entity_description.key in ("filter_1x", "filter_nx"):
            allowed = self.coordinator.config_entry.options.get(
                CONF_ALLOWED_FILTERS, []
            )
            if allowed:
                current = self.entity_description.current_fn(self.coordinator.data)
                return [o for o in opts if o in allowed or o == current]
        elif self.entity_description.key == "shaper":
            allowed = self.coordinator.config_entry.options.get(
                CONF_ALLOWED_SHAPERS, []
            )
            if allowed:
                current = self.entity_description.current_fn(self.coordinator.data)
                return [o for o in opts if o in allowed or o == current]
        return opts

    @property
    def current_option(self) -> str | None:
        """Return staged option if pending, otherwise current HQPlayer option."""
        pending = self.coordinator.pending_changes.get(self.entity_description.key)
        if pending is not None and pending in self.options:
            return pending
        if self.coordinator.data is None:
            return None
        current = self.entity_description.current_fn(self.coordinator.data)
        if current is not None and current in self.options:
            return current
        return None

    async def async_select_option(self, option: str) -> None:
        """Apply output_mode / config_profile immediately; stage others for Apply."""
        if self.entity_description.key == "config_profile":
            await self.coordinator.async_load_config_profile(option)
            return
        if self.entity_description.key == "output_mode":
            ok = await self.coordinator.async_execute_command(
                lambda: self.coordinator.client.set_output_mode(option),
                verify=lambda s: s.output_mode == option,
            )
            if ok:
                for key in ("filter_1x", "filter_nx", "shaper"):
                    self.coordinator.pending_changes.pop(key, None)
                self.coordinator.async_update_listeners()
            return
        self.coordinator.stage_change(self.entity_description.key, option)

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        """Expose whether this select entity has an unapplied pending change."""
        key = self.entity_description.key
        applied = (
            self.entity_description.current_fn(self.coordinator.data)
            if self.coordinator.data is not None
            else None
        )
        return {
            "pending": key in self.coordinator.pending_changes,
            "applied_value": applied,
        }
