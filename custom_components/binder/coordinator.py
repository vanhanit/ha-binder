"""What is read from Binder, and how often."""

from __future__ import annotations

from abc import abstractmethod
import asyncio
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.util import dt as dt_util

from .api.models import CalendarItem, Me, Reminder, Space
from .client import BinderAuthError, BinderClient, BinderError
from .const import (
    CALENDAR_DAYS,
    CALENDAR_INTERVAL,
    CONF_SPACES,
    DOMAIN,
    FIGURES_INTERVAL,
    LOGGER,
    REMINDER_DAYS,
    STATUS_INTERVAL,
)
from .memory import Memory
from .token import warn_before_token_ends

if TYPE_CHECKING:
    from . import BinderConfigEntry


@dataclass
class StatusData:
    """What changes often."""

    spaces: dict[str, Space]
    reminders: list[Reminder]
    waiting_jobs: int


@dataclass
class FiguresData:
    """Sums. None means that Binder cannot tell."""

    day: date
    cost_month: float
    cost_year: float
    running_monthly: float
    running_count: int
    office_days: int
    household_credit: float | None
    commuting_deduction: float | None


class BinderCoordinator[DataT](DataUpdateCoordinator[DataT]):
    """Turns errors of the client into what Home Assistant understands."""

    config_entry: BinderConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: BinderConfigEntry,
        client: BinderClient,
        name: str,
        interval: timedelta,
    ) -> None:
        """Poll at the given interval."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {name}",
            update_interval=interval,
        )
        self.client = client

    async def _async_update_data(self) -> DataT:
        try:
            return await self._fetch()
        except BinderAuthError as error:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from error
        except BinderError as error:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
            ) from error

    @abstractmethod
    async def _fetch(self) -> DataT:
        """Read from Binder."""


class StatusCoordinator(BinderCoordinator[StatusData]):
    """Spaces, reminders and waiting jobs."""

    def __init__(
        self, hass: HomeAssistant, entry: BinderConfigEntry, client: BinderClient
    ) -> None:
        """Poll often."""
        super().__init__(hass, entry, client, "status", STATUS_INTERVAL)

    async def _fetch(self) -> StatusData:
        chosen = self.config_entry.data[CONF_SPACES]
        spaces = {s["id"]: s for s in await self.client.spaces() if s["id"] in chosen}
        if not spaces:
            raise UpdateFailed(translation_domain=DOMAIN, translation_key="no_spaces")
        due = await asyncio.gather(
            *(self.client.reminders(space, REMINDER_DAYS) for space in spaces)
        )
        reminders = sorted((r for some in due for r in some), key=lambda r: r["date"])
        jobs = await asyncio.gather(
            *(self.client.jobs(space, "waiting") for space in spaces)
        )
        return StatusData(spaces, reminders, sum(len(j) for j in jobs))


class CalendarCoordinator(BinderCoordinator[dict[str, list[CalendarItem]]]):
    """What is coming in the calendar of each space."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: BinderConfigEntry,
        client: BinderClient,
        status: StatusCoordinator,
    ) -> None:
        """Poll the spaces that are there."""
        super().__init__(hass, entry, client, "calendar", CALENDAR_INTERVAL)
        self._status = status

    async def _fetch(self) -> dict[str, list[CalendarItem]]:
        today = dt_util.now().date()
        spaces = list(self._status.data.spaces)
        items = await asyncio.gather(
            *(
                self.client.calendar(
                    space,
                    today - timedelta(days=1),
                    today + timedelta(days=CALENDAR_DAYS),
                )
                for space in spaces
            )
        )
        return dict(zip(spaces, items, strict=True))


class FiguresCoordinator(BinderCoordinator[FiguresData]):
    """Costs, office days and tax. Also sees when the token soon ends."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: BinderConfigEntry,
        client: BinderClient,
        status: StatusCoordinator,
        me: Me,
    ) -> None:
        """Poll seldom."""
        super().__init__(hass, entry, client, "figures", FIGURES_INTERVAL)
        self._status = status
        self._me = me

    async def _fetch(self) -> FiguresData:
        warn_before_token_ends(self.hass, self.config_entry, await self.client.me())
        today = dt_util.now().date()
        spaces = list(self._status.data.spaces)
        reports = await asyncio.gather(
            *(self.client.costs(space, today.year) for space in spaces)
        )
        running = [cost for report in reports for cost in report["running"]]
        office = await self.client.all_records(
            {
                "types": ["office_day"],
                "spaceIds": spaces,
                "from": date(today.year, 1, 1).isoformat(),
                "to": date(today.year, 12, 31).isoformat(),
            }
        )
        tax = await self.client.tax(today.year)
        household = tax.get("household")
        commuting = tax.get("commuting")
        return FiguresData(
            day=today,
            cost_month=round(
                sum(
                    month["amount"]
                    for report in reports
                    for month in report["months"]
                    if month["month"] == today.month
                ),
                2,
            ),
            cost_year=round(sum(report["amount"] for report in reports), 2),
            running_monthly=round(sum(cost["monthly"] for cost in running), 2),
            running_count=len(running),
            office_days=len(
                {
                    record.get("date")
                    for record in office
                    if record.get("personId") == self._me["id"]
                }
            ),
            household_credit=household["credit"] if household else None,
            commuting_deduction=commuting["deduction"] if commuting else None,
        )


@dataclass
class BinderRuntime:
    """Everything that belongs to a loaded config entry."""

    client: BinderClient
    me: Me
    versions: dict[str, str]
    memory: Memory
    status: StatusCoordinator
    calendar: CalendarCoordinator
    figures: FiguresCoordinator
    lock: asyncio.Lock
