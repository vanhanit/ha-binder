"""Whether Binder answers."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import BinderConfigEntry
from .coordinator import StatusCoordinator
from .entity import BinderEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BinderConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensor."""
    async_add_entities([ConnectedSensor(entry.runtime_data.status, entry, "connected")])


class ConnectedSensor(BinderEntity[StatusCoordinator], BinarySensorEntity):
    """On while the latest poll succeeded."""

    _attr_translation_key = "connected"

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        """Always there, to be able to say off."""
        return True

    @property
    def is_on(self) -> bool:
        """Read how the latest poll went."""
        return self.coordinator.last_update_success
