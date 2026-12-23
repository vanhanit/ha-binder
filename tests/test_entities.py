"""Sensors, calendars, to-do lists, events and the life of the entry."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.todo import TodoItem, TodoItemStatus
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.binder.const import EVENT_REMINDER_DUE
from custom_components.binder.diagnostics import async_get_config_entry_diagnostics

from .conftest import CABIN, HOME, TOKEN, URL_BASE, FakeBinder, setup

NOW = "2026-03-10 12:00:00+00:00"


@pytest.fixture(autouse=True)
async def _clock(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await hass.config.async_set_time_zone("Europe/Helsinki")
    freezer.move_to(NOW)


async def _later(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, delta: timedelta
) -> None:
    freezer.tick(delta)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


def _fill(binder: FakeBinder) -> None:
    binder.reminder("late", "2026-03-01")
    binder.reminder("now", "2026-03-10", person="Alex Example")
    binder.reminder("soon", "2026-04-01", CABIN)
    binder.reminder("elsewhere", "2026-03-01", "another-space")
    binder.jobs = [{"spaceId": HOME}, {"spaceId": HOME}]
    month = [{"month": 3, "amount": 100.25, "before": 0}]
    running = [{"monthly": 9.5}]
    for space in (HOME, CABIN):
        binder.costs[space] = {
            "amount": 300,
            "before": 0,
            "months": month,
            "running": running,
        }
    for day, person in (
        ("2026-02-02", True),
        ("2026-02-02", True),
        ("2026-02-03", False),
    ):
        binder.records.append(
            {
                "id": day,
                "spaceId": HOME,
                "type": "office_day",
                "date": day,
                "personId": "00000000-0000-7000-8000-00000000000a" if person else "x",
                "fields": {},
            }
        )
    binder.tax = {
        "hasRules": True,
        "sources": [],
        "household": {"credit": 120.5},
        "commuting": {"deduction": 40},
    }


async def test_costs_in_the_currency_of_the_person(
    hass: HomeAssistant, binder: FakeBinder, entry: MockConfigEntry
) -> None:
    binder.currency = "SEK"
    for space, amount in ((HOME, 0.1), (CABIN, 0.2)):
        binder.costs[space] = {
            "amount": amount,
            "months": [{"month": 3, "amount": amount, "before": 0}],
            "running": [{"monthly": amount}],
            "others": [
                {"currency": "EUR", "amount": amount, "before": 0, "monthly": 1.1}
            ],
        }
    await setup(hass, entry)
    for name in (
        "cost_this_month",
        "cost_this_year",
        "running_contracts_per_month",
    ):
        state = hass.states.get(f"sensor.binder_{name}")
        assert state.state == "0.3"
        assert state.attributes["unit_of_measurement"] == "SEK"
    year = hass.states.get("sensor.binder_cost_this_year")
    assert year.attributes["other_currencies"] == {"EUR": 0.3}
    contracts = hass.states.get("sensor.binder_running_contracts_per_month")
    assert contracts.attributes["other_currencies"] == {"EUR": 2.2}


async def test_sensors(
    hass: HomeAssistant, binder: FakeBinder, entry: MockConfigEntry
) -> None:
    _fill(binder)
    registry = er.async_get(hass)
    for key in ("household_credit", "commuting_deduction"):
        registry.async_get_or_create(
            "sensor",
            "binder",
            f"{entry.unique_id}_{key}",
            suggested_object_id=f"binder_{key}",
            disabled_by=None,
        )
    await setup(hass, entry)
    states = {s.entity_id: s for s in hass.states.async_all()}
    expected = {
        "sensor.binder_cost_this_month": "200.50",
        "sensor.binder_cost_this_year": "600",
        "sensor.binder_running_contracts_per_month": "19.0",
        "sensor.binder_office_days_this_year": "1",
        "sensor.binder_household_credit": "120.5",
        "sensor.binder_commuting_deduction": "40",
        "sensor.binder_next_due": "2026-03-10",
        "sensor.binder_overdue": "1",
        "sensor.binder_waiting_jobs": "2",
        "binary_sensor.binder_connected": "on",
    }
    assert {key: states[key].state for key in expected} == expected
    month = states["sensor.binder_cost_this_month"].attributes
    assert month["unit_of_measurement"] == "EUR"
    assert month["state_class"] == "total"
    assert month["last_reset"] == "2026-03-01T00:00:00+02:00"
    assert states["sensor.binder_next_due"].attributes["title"] == "Thing now"
    assert (
        states["sensor.binder_running_contracts_per_month"].attributes["contracts"] == 2
    )
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert device.entry_type is dr.DeviceEntryType.SERVICE
    assert all(
        e.device_id == device.id
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.disabled_by is None and registry.async_get(e.entity_id).device_id
    )


async def test_estimates_are_disabled_and_empty_is_unknown(
    hass: HomeAssistant, binder: FakeBinder, entry: MockConfigEntry
) -> None:
    await setup(hass, entry)
    registry = er.async_get(hass)
    for name in ("estimated_household_credit", "estimated_commuting_deduction"):
        found = registry.async_get(f"sensor.binder_{name}")
        assert found is not None
        assert found.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get("sensor.binder_next_due").state == "unknown"


async def test_disconnected_and_back(
    hass: HomeAssistant,
    binder: FakeBinder,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, entry)
    binder.down = True
    await _later(hass, freezer, timedelta(minutes=6))
    assert hass.states.get("binary_sensor.binder_connected").state == "off"
    assert hass.states.get("sensor.binder_overdue").state == "unavailable"
    assert hass.states.get("todo.binder_home").state == "unavailable"
    binder.down = False
    await _later(hass, freezer, timedelta(minutes=6))
    assert hass.states.get("binary_sensor.binder_connected").state == "on"


async def test_space_no_longer_given(
    hass: HomeAssistant,
    binder: FakeBinder,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, entry)
    binder.spaces = binder.spaces[:1]
    await _later(hass, freezer, timedelta(minutes=6))
    assert hass.states.get("todo.binder_cabin").state == "unavailable"
    assert hass.states.get("todo.binder_home").state == "0"
    binder.spaces = []
    await _later(hass, freezer, timedelta(minutes=6))
    assert hass.states.get("binary_sensor.binder_connected").state == "off"


async def test_token_revoked_while_running(
    hass: HomeAssistant,
    binder: FakeBinder,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, entry)
    binder.token = "binder_other"
    await _later(hass, freezer, timedelta(minutes=6))
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["context"]["source"] == "reauth"


@pytest.mark.parametrize(
    ("change", "state"),
    [
        ({"down": True}, ConfigEntryState.SETUP_RETRY),
        ({"api_version": "1.6.0"}, ConfigEntryState.SETUP_ERROR),
        ({"token": "other"}, ConfigEntryState.SETUP_ERROR),
    ],
)
async def test_setup_fails(
    hass: HomeAssistant,
    binder: FakeBinder,
    entry: MockConfigEntry,
    change: dict[str, Any],
    state: ConfigEntryState,
) -> None:
    for key, value in change.items():
        setattr(binder, key, value)
    await setup(hass, entry)
    assert entry.state is state
    if "api_version" in change:
        assert "1.9.0" in str(entry.reason)


async def test_sums_may_fail_alone(
    hass: HomeAssistant, binder: FakeBinder, entry: MockConfigEntry
) -> None:
    binder.fail = {"/costs": (500, "internal_error")}
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.binder_cost_this_month").state == "unavailable"
    assert hass.states.get("sensor.binder_overdue").state == "0"


async def test_unload_and_remove(
    hass: HomeAssistant,
    binder: FakeBinder,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    binder.reminder("now", "2026-03-10")
    await setup(hass, entry)
    assert f"binder.{entry.entry_id}" in hass_storage
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert f"binder.{entry.entry_id}" not in hass_storage


async def test_calendar(
    hass: HomeAssistant, binder: FakeBinder, entry: MockConfigEntry
) -> None:
    binder.calendar[HOME] = [
        {"title": "Past", "kind": "event", "start": "2026-03-09", "allDay": True},
        {
            "title": "Trip",
            "kind": "event",
            "start": "2026-03-12",
            "end": "2026-03-14",
            "allDay": True,
            "person": "Alex Example",
        },
        {
            "title": "Visit",
            "kind": "outside",
            "start": "2026-03-13T10:00:00+02:00",
            "allDay": False,
            "calendar": "Work",
        },
    ]
    await setup(hass, entry)
    state = hass.states.get("calendar.binder_home")
    assert state.attributes["message"] == "Trip"
    assert state.attributes["end_time"] == "2026-03-15 00:00:00"
    response = await hass.services.async_call(
        "calendar",
        "get_events",
        {
            "entity_id": "calendar.binder_home",
            "start_date_time": "2026-03-13 00:00:00",
            "end_date_time": "2027-06-01 00:00:00",
        },
        blocking=True,
        return_response=True,
    )
    events = response["calendar.binder_home"]["events"]
    assert [(e["summary"], e["start"], e["end"]) for e in events] == [
        ("Visit", "2026-03-13T10:00:00+02:00", "2026-03-13T11:00:00+02:00"),
    ]
    component = hass.data["calendar"]
    found = await component.get_entity("calendar.binder_home").async_get_events(
        hass,
        datetime(2026, 3, 1, tzinfo=dt_util.UTC),
        datetime(2026, 3, 31, tzinfo=dt_util.UTC),
    )
    assert [e.summary for e in found] == ["Past", "Trip", "Visit"]
    binder.down = True
    with pytest.raises(HomeAssistantError):
        await component.get_entity("calendar.binder_home").async_get_events(
            hass,
            datetime(2026, 3, 1, tzinfo=dt_util.UTC),
            datetime(2026, 3, 31, tzinfo=dt_util.UTC),
        )


async def _todo(hass: HomeAssistant, action: str, entity: str, **data: Any) -> Any:
    return await hass.services.async_call(
        "todo",
        action,
        {"entity_id": entity, **data},
        blocking=True,
        return_response=action == "get_items",
    )


async def test_todo(
    hass: HomeAssistant, binder: FakeBinder, entry: MockConfigEntry
) -> None:
    _fill(binder)
    await setup(hass, entry)
    items = await _todo(hass, "get_items", "todo.binder_home")
    assert [i["summary"] for i in items["todo.binder_home"]["items"]] == [
        "Thing late",
        "Thing now",
    ]
    await _todo(
        hass, "update_item", "todo.binder_home", item="late", status="completed"
    )
    assert binder.sent[-1][:2] == ("POST", "/reminders/late/done")
    await hass.async_block_till_done()
    assert hass.states.get("todo.binder_home").state == "1"

    await _todo(
        hass, "add_item", "todo.binder_home", item="Sweep", due_date="2026-05-01"
    )
    document = binder.posted(f"/spaces/{HOME}/documents")[0]
    assert document["type"] == "reminder"
    assert document["fields"] == {"date": "2026-05-01"}
    assert document["path"].startswith("reminders/sweep-")
    await _todo(hass, "add_item", "todo.binder_home", item="Today")
    assert binder.posted(f"/spaces/{HOME}/documents")[1]["fields"] == {
        "date": "2026-03-10"
    }

    with pytest.raises(ServiceValidationError):
        await _todo(hass, "update_item", "todo.binder_home", item="now", rename="No")
    # The token may only read the cabin.
    with pytest.raises(ServiceValidationError):
        await _todo(hass, "add_item", "todo.binder_cabin", item="No")
    binder.fail = {"/reminders/soon/done": (403, "forbidden")}
    with pytest.raises(ServiceValidationError):
        await _todo(
            hass, "update_item", "todo.binder_cabin", item="soon", status="completed"
        )


async def test_due_events_once_a_day_also_over_restarts(
    hass: HomeAssistant,
    binder: FakeBinder,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    _fill(binder)
    events = async_capture_events(hass, EVENT_REMINDER_DUE)
    await setup(hass, entry)
    assert [e.data["reminder_id"] for e in events] == ["late", "now"]
    assert events[0].data["days"] == -9
    assert events[1].data["space"] == "Home"

    await _later(hass, freezer, timedelta(minutes=6))
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert len(events) == 2

    await _later(hass, freezer, timedelta(days=1))
    assert len(events) == 4


async def test_diagnostics_have_nothing_personal(
    hass: HomeAssistant, binder: FakeBinder, entry: MockConfigEntry
) -> None:
    _fill(binder)
    await setup(hass, entry)
    text = str(await async_get_config_entry_diagnostics(hass, entry))
    for secret in (TOKEN, URL_BASE, HOME, "Alex", "Home", "Thing", "example.com"):
        assert secret not in text
    assert "editor" in text


async def test_todo_item_gone_or_nameless(
    hass: HomeAssistant, binder: FakeBinder, entry: MockConfigEntry
) -> None:
    binder.reminder("now", "2026-03-10")
    await setup(hass, entry)
    todo = hass.data["todo"].get_entity("todo.binder_home")
    with pytest.raises(ServiceValidationError):
        await todo.async_create_todo_item(TodoItem(summary=" "))
    with pytest.raises(HomeAssistantError):
        await todo.async_update_todo_item(TodoItem(uid="gone"))
    binder.down = True
    for call in (
        todo.async_create_todo_item(TodoItem(summary="x", due=datetime(2026, 5, 1))),
        todo.async_update_todo_item(
            TodoItem(
                uid="now",
                summary="Thing now",
                due=date(2026, 3, 10),
                status=TodoItemStatus.COMPLETED,
            )
        ),
    ):
        with pytest.raises(HomeAssistantError):
            await call
