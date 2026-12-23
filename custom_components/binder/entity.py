"""Every entity belongs to one service device for each config entry."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.const import CONF_URL
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import BinderCoordinator

if TYPE_CHECKING:
    from . import BinderConfigEntry


class BinderEntity[CoordinatorT: BinderCoordinator[Any]](
    CoordinatorEntity[CoordinatorT]
):
    """An entity that reads from a coordinator."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: CoordinatorT, entry: BinderConfigEntry, key: str
    ) -> None:
        """Make the id from the person, so that it survives a new token."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.unique_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Binder",
            manufacturer="Binder",
            sw_version=entry.runtime_data.versions["serverVersion"],
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=entry.data[CONF_URL],
        )


class BinderSpaceEntity[CoordinatorT: BinderCoordinator[Any]](
    BinderEntity[CoordinatorT]
):
    """An entity for one space, named after it."""

    def __init__(
        self,
        coordinator: CoordinatorT,
        entry: BinderConfigEntry,
        space_id: str,
        key: str,
    ) -> None:
        """Take the name the space has now."""
        super().__init__(coordinator, entry, f"{key}_{space_id}")
        self.entry = entry
        self.space_id = space_id
        self._attr_name = entry.runtime_data.status.data.spaces[space_id]["name"]

    @property
    def available(self) -> bool:
        """Gone when the token no longer reaches the space."""
        return (
            super().available
            and self.space_id in self.entry.runtime_data.status.data.spaces
        )
