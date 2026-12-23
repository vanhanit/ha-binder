"""What helps to find a fault, without anything from the documents."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.core import HomeAssistant

from . import BinderConfigEntry
from .api.operations import API_VERSION
from .const import CONF_SPACES, MIN_API_VERSION

REDACT = {CONF_TOKEN, CONF_URL, CONF_SPACES}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: BinderConfigEntry
) -> dict[str, Any]:
    """Return versions, access levels and counts. No names, titles or sums."""
    runtime = entry.runtime_data
    status = runtime.status.data
    return {
        "entry": async_redact_data(dict(entry.data), REDACT),
        "api": {
            "client": API_VERSION,
            "needed": MIN_API_VERSION,
            "server": runtime.versions,
        },
        "spaces": [space["role"] for space in status.spaces.values()],
        "reminders": len(status.reminders),
        "waiting_jobs": status.waiting_jobs,
        "calendar_items": [
            len(items) for items in (runtime.calendar.data or {}).values()
        ],
        "updates_ok": {
            name: coordinator.last_update_success
            for name, coordinator in (
                ("status", runtime.status),
                ("calendar", runtime.calendar),
                ("figures", runtime.figures),
            )
        },
    }
