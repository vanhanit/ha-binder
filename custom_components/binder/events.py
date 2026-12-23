"""Tell automations when something becomes due: once for each thing and day."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from .const import EVENT_REMINDER_DUE

if TYPE_CHECKING:
    from . import BinderConfigEntry


@callback
def async_setup_events(hass: HomeAssistant, entry: BinderConfigEntry) -> None:
    """Watch the reminders once Home Assistant runs, so automations hear them."""
    runtime = entry.runtime_data

    @callback
    def check() -> None:
        if not runtime.status.last_update_success:
            return
        today = dt_util.now().date()
        stamp = today.isoformat()
        notified = runtime.memory.data["notified"]
        new = False
        for reminder in runtime.status.data.reminders:
            if (
                date.fromisoformat(reminder["date"]) > today
                or notified.get(reminder["id"]) == stamp
            ):
                continue
            notified[reminder["id"]] = stamp
            new = True
            hass.bus.async_fire(
                EVENT_REMINDER_DUE,
                {
                    "config_entry_id": entry.entry_id,
                    "reminder_id": reminder["id"],
                    "space_id": reminder["spaceId"],
                    "space": runtime.status.data.spaces[reminder["spaceId"]]["name"],
                    "document_id": reminder["documentId"],
                    "title": reminder["title"],
                    "kind": reminder["kind"],
                    "date": reminder["date"],
                    "days": (date.fromisoformat(reminder["date"]) - today).days,
                    "person": reminder.get("person"),
                },
            )
        if new:
            runtime.memory.data["notified"] = {
                key: value for key, value in notified.items() if value == stamp
            }
            entry.async_create_task(hass, runtime.memory.save())

    @callback
    def start(_: HomeAssistant) -> None:
        entry.async_on_unload(runtime.status.async_add_listener(check))
        check()

    entry.async_on_unload(async_at_started(hass, start))
