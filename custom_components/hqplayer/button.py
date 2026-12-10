"""Button entity for manual HQPlayer refresh."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HQPlayerConfigEntry
from .coordinator import HQPlayerDataUpdateCoordinator
from .entity import HQPlayerEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HQPlayerConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up HQPlayer button entities."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            HQPlayerRefreshButton(coordinator, entry.entry_id),
            HQPlayerApplyButton(coordinator, entry.entry_id),
        ]
    )


class HQPlayerRefreshButton(HQPlayerEntity, ButtonEntity):
    """Button to manually refresh HQPlayer state and dynamic lists."""

    _attr_name = "Refresh"
    _attr_icon = "mdi:refresh"

    def __init__(
        self,
        coordinator: HQPlayerDataUpdateCoordinator,
        entry_id: str,
    ) -> None:
        """Initialize the refresh button."""
        super().__init__(coordinator, entry_id, "refresh")

    @property
    def available(self) -> bool:
        """Return False while a command and status refresh are in progress."""
        return super().available and not self.coordinator.busy

    async def async_press(self) -> None:
        """Trigger a manual coordinator refresh including dynamic option lists."""
        self.coordinator.client.invalidate_options_cache()
        await self.coordinator.async_refresh()


class HQPlayerApplyButton(HQPlayerEntity, ButtonEntity):
    """Button to apply all staged select changes in one batch."""

    _attr_name = "Apply"
    _attr_icon = "mdi:check-circle-outline"

    def __init__(
        self,
        coordinator: HQPlayerDataUpdateCoordinator,
        entry_id: str,
    ) -> None:
        """Initialize the apply button."""
        super().__init__(coordinator, entry_id, "apply")

    @property
    def available(self) -> bool:
        """Return True only when online, not busy, and pending changes exist."""
        return (
            super().available
            and not self.coordinator.busy
            and bool(self.coordinator.pending_changes)
        )

    @property
    def extra_state_attributes(self) -> dict[str, bool]:
        """Expose whether Apply is enabled (pending changes exist and not busy)."""
        return {
            "enabled": (
                not self.coordinator.busy
                and bool(self.coordinator.pending_changes)
            )
        }

    async def async_press(self) -> None:
        """Send all staged changes to HQPlayer."""
        if not self.coordinator.busy and self.coordinator.pending_changes:
            await self.coordinator.async_apply_pending()
