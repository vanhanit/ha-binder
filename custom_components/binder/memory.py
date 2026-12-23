"""What must be remembered over restarts, so that nothing is done twice."""

from __future__ import annotations

from typing import TypedDict

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

# Old proposals are forgotten beyond this many.
MAX_PROPOSED = 500


class MemoryData(TypedDict):
    """The stored shape."""

    notified: dict[str, str]
    proposed: dict[str, str]


class Memory:
    """What has been told and proposed."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Use one file for each config entry."""
        self._store: Store[MemoryData] = Store(hass, 1, f"{DOMAIN}.{entry_id}")
        self.data: MemoryData = {"notified": {}, "proposed": {}}

    async def load(self) -> None:
        """Read what was stored."""
        if stored := await self._store.async_load():
            self.data = stored

    async def save(self) -> None:
        """Write at once, so that a restart does not repeat anything."""
        proposed = self.data["proposed"]
        for key in list(proposed)[:-MAX_PROPOSED]:
            del proposed[key]
        await self._store.async_save(self.data)

    async def remove(self) -> None:
        """Delete the file."""
        await self._store.async_remove()
