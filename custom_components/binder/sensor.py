"""Sums and counts from Binder."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import BinderConfigEntry
from .api.models import Reminder
from .const import TAX_CURRENCY
from .coordinator import FiguresCoordinator, FiguresData, StatusCoordinator, StatusData
from .entity import BinderEntity

PARALLEL_UPDATES = 0


def _month_start(data: FiguresData) -> datetime:
    return dt_util.start_of_local_day(data.day.replace(day=1))


def _year_start(data: FiguresData) -> datetime:
    return dt_util.start_of_local_day(data.day.replace(month=1, day=1))


def _next_due(data: StatusData) -> Reminder | None:
    today = dt_util.now().date().isoformat()
    return next((r for r in data.reminders if r["date"] >= today), None)


def _next_due_date(data: StatusData) -> date | None:
    reminder = _next_due(data)
    return date.fromisoformat(reminder["date"]) if reminder else None


def _next_due_attributes(data: StatusData) -> dict[str, Any]:
    if (reminder := _next_due(data)) is None:
        return {}
    return {
        "title": reminder["title"],
        "kind": reminder["kind"],
        "space": data.spaces[reminder["spaceId"]]["name"],
        "person": reminder.get("person"),
    }


def _overdue(data: StatusData) -> int:
    today = dt_util.now().date().isoformat()
    return sum(1 for r in data.reminders if r["date"] < today)


@dataclass(frozen=True, kw_only=True)
class FiguresDescription(SensorEntityDescription):
    """A sensor of the sums."""

    value: Callable[[FiguresData], Decimal | float | None]
    reset: Callable[[FiguresData], datetime] | None = None
    attributes: Callable[[FiguresData], dict[str, Any]] | None = None
    # Known only when the sums have been read. None for a count.
    currency: Callable[[FiguresData], str] | None = None


@dataclass(frozen=True, kw_only=True)
class StatusDescription(SensorEntityDescription):
    """A sensor of what is due and waiting."""

    value: Callable[[StatusData], int | date | None]
    attributes: Callable[[StatusData], dict[str, Any]] | None = None


def _others(amounts: dict[str, float]) -> dict[str, Any]:
    """Name the sums in other currencies. Nothing is converted."""
    return {"other_currencies": amounts} if amounts else {}


def _money(
    key: str,
    value: Callable[[FiguresData], Decimal | float | None],
    reset: Callable[[FiguresData], datetime] | None,
    currency: Callable[[FiguresData], str] = lambda d: d.currency,
    **kwargs: Any,
) -> FiguresDescription:
    return FiguresDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL if reset else None,
        suggested_display_precision=2,
        value=value,
        reset=reset,
        currency=currency,
        **kwargs,
    )


FIGURES: tuple[FiguresDescription, ...] = (
    _money("cost_month", lambda d: d.cost_month, _month_start),
    _money(
        "cost_year",
        lambda d: d.cost_year,
        _year_start,
        attributes=lambda d: _others(d.other_costs),
    ),
    _money(
        "running_contracts",
        lambda d: d.running_monthly,
        None,
        attributes=lambda d: {
            "contracts": d.running_count,
            **_others(d.other_running),
        },
    ),
    FiguresDescription(
        key="office_days",
        translation_key="office_days",
        state_class=SensorStateClass.TOTAL,
        value=lambda d: d.office_days,
        reset=_year_start,
    ),
    _money(
        "household_credit",
        lambda d: d.household_credit,
        _year_start,
        lambda _: TAX_CURRENCY,
        entity_registry_enabled_default=False,
    ),
    _money(
        "commuting_deduction",
        lambda d: d.commuting_deduction,
        _year_start,
        lambda _: TAX_CURRENCY,
        entity_registry_enabled_default=False,
    ),
)

STATUS: tuple[StatusDescription, ...] = (
    StatusDescription(
        key="next_due",
        translation_key="next_due",
        device_class=SensorDeviceClass.DATE,
        value=_next_due_date,
        attributes=_next_due_attributes,
    ),
    StatusDescription(
        key="overdue",
        translation_key="overdue",
        state_class=SensorStateClass.MEASUREMENT,
        value=_overdue,
    ),
    StatusDescription(
        key="waiting_jobs",
        translation_key="waiting_jobs",
        state_class=SensorStateClass.MEASUREMENT,
        value=lambda d: d.waiting_jobs,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BinderConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors."""
    runtime = entry.runtime_data
    async_add_entities(
        [
            *(FiguresSensor(runtime.figures, entry, d) for d in FIGURES),
            *(StatusSensor(runtime.status, entry, d) for d in STATUS),
        ]
    )


class FiguresSensor(BinderEntity[FiguresCoordinator], SensorEntity):
    """A sum."""

    entity_description: FiguresDescription

    def __init__(
        self,
        coordinator: FiguresCoordinator,
        entry: BinderConfigEntry,
        description: FiguresDescription,
    ) -> None:
        """Create from a description."""
        super().__init__(coordinator, entry, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        """Sums are read seldom, so they can be missing at first."""
        return super().available and self.coordinator.data is not None

    @property
    def native_value(self) -> Decimal | float | None:
        """Read the sum."""
        return self.entity_description.value(self.coordinator.data)

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Tell the currency of a sum."""
        if (currency := self.entity_description.currency) is None:
            return None
        return currency(self.coordinator.data) if self.coordinator.data else None

    @property
    def last_reset(self) -> datetime | None:
        """Tell when the period began."""
        if (reset := self.entity_description.reset) is None:
            return None
        return reset(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Add details, if the description has them."""
        if (attributes := self.entity_description.attributes) is None:
            return None
        return attributes(self.coordinator.data)


class StatusSensor(BinderEntity[StatusCoordinator], SensorEntity):
    """What is due and waiting."""

    entity_description: StatusDescription

    def __init__(
        self,
        coordinator: StatusCoordinator,
        entry: BinderConfigEntry,
        description: StatusDescription,
    ) -> None:
        """Create from a description."""
        super().__init__(coordinator, entry, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> int | date | None:
        """Read the value."""
        return self.entity_description.value(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Add details, if the description has them."""
        if (attributes := self.entity_description.attributes) is None:
            return None
        return attributes(self.coordinator.data)
