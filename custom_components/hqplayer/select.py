"""Select entities for HQPlayer (immediate apply via HQPTuner)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HQPlayerConfigEntry
from .api import HQPlayerState, HQPTunerClient
from .const import CONF_ALLOWED_FILTERS, CONF_ALLOWED_SHAPERS
from .coordinator import HQPlayerDataUpdateCoordinator
from .entity import HQPlayerEntity


@dataclass(frozen=True, kw_only=True)
class HQPlayerSelectDescription(SelectEntityDescription):
    """Describes an HQPlayer select entity."""

    options_fn: Callable[[HQPlayerState], list[str]]
    current_fn: Callable[[HQPlayerState], str | None]
    select_fn: Callable[[HQPTunerClient, str], Awaitable[None]]


SELECT_DESCRIPTIONS: tuple[HQPlayerSelectDescription, ...] = (
    HQPlayerSelectDescription(
        key="config_profile",
        name="Configuration Profile",
        icon="mdi:cog-outline",
        options_fn=lambda s: s.config_profiles,
        current_fn=lambda s: s.config_profile,
        select_fn=lambda c, v: c.load_config_profile(v),
    ),
    HQPlayerSelectDescription(
        key="live_preset",
        name="Live Preset",
        icon="mdi:lightning-bolt-outline",
        options_fn=lambda s: s.live_presets,
        current_fn=lambda s: s.live_preset,
        select_fn=lambda c, v: c.apply_live_preset(v),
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
        key="matrix_profile",
        name="Matrix Profile",
        icon="mdi:tune-vertical",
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


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HQPlayerConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up HQPlayer select entities."""
    coordinator = entry.runtime_data
    async_add_entities(
        HQPlayerSelect(coordinator, entry.entry_id, description)
        for description in SELECT_DESCRIPTIONS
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
        """Return current HQPlayer option."""
        if self.coordinator.data is None:
            return None
        current = self.entity_description.current_fn(self.coordinator.data)
        if current is not None and current in self.options:
            return current
        return None

    async def async_select_option(self, option: str) -> None:
        """Apply selected option immediately via HQPTuner."""
        await self.coordinator.async_execute_command(
            lambda: self.entity_description.select_fn(self.coordinator.client, option)
        )
