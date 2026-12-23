"""Everything with a date, one calendar for each space."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import BinderConfigEntry
from .api.models import CalendarItem
from .client import BinderError
from .const import CALENDAR_MAX_DAYS, DOMAIN
from .coordinator import CalendarCoordinator
from .entity import BinderSpaceEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BinderConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a calendar for each space."""
    async_add_entities(
        BinderCalendar(entry.runtime_data.calendar, entry, space, "calendar")
        for space in entry.runtime_data.status.data.spaces
    )


def _event(item: CalendarItem) -> CalendarEvent:
    """Turn an item into an event. Home Assistant's end is the first moment after."""
    start: date | datetime
    end: date | datetime
    if item["allDay"]:
        start = date.fromisoformat(item["start"][:10])
        last = date.fromisoformat(item.get("end", item["start"])[:10])
        end = max(last, start) + timedelta(days=1)
    else:
        start = dt_util.as_local(datetime.fromisoformat(item["start"]))
        end = (
            dt_util.as_local(datetime.fromisoformat(item["end"]))
            if "end" in item
            else start
        )
        if end <= start:
            end = start + timedelta(hours=1)
    who = [text for text in (item.get("person"), item.get("calendar")) if text]
    return CalendarEvent(
        start=start,
        end=end,
        summary=item["title"],
        description="\n".join(who) or None,
        uid=item.get("recordId") or item.get("documentId"),
    )


class BinderCalendar(BinderSpaceEntity[CalendarCoordinator], CalendarEntity):
    """The calendar of a space. It cannot be changed from here."""

    @property
    def event(self) -> CalendarEvent | None:
        """Return what is going on or comes next."""
        now = dt_util.now()
        items = (self.coordinator.data or {}).get(self.space_id, [])
        coming = sorted(
            (e for e in map(_event, items) if e.end_datetime_local > now),
            key=lambda e: e.start_datetime_local,
        )
        return coming[0] if coming else None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        """Read a range from Binder."""
        first = dt_util.as_local(start_date).date()
        last = dt_util.as_local(end_date).date()
        items: list[CalendarItem] = []
        try:
            while first <= last:
                until = min(last, first + timedelta(days=CALENDAR_MAX_DAYS - 1))
                items += await self.coordinator.client.calendar(
                    self.space_id, first, until
                )
                first = until + timedelta(days=1)
        except BinderError as error:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="cannot_connect"
            ) from error
        events: dict[tuple[str | None, str, str], CalendarEvent] = {}
        for event in map(_event, items):
            if (
                event.end_datetime_local > start_date
                and event.start_datetime_local < end_date
            ):
                # Something longer than a day is in both of two ranges.
                events[(event.uid, event.summary, event.start.isoformat())] = event
        return list(events.values())
