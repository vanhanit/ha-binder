"""The blueprints load and do what they say."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
import shutil
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    async_mock_service,
)

SOURCE = Path(__file__).parent.parent / "blueprints" / "automation" / "binder"


@pytest.fixture(autouse=True)
async def _blueprints(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await hass.config.async_set_time_zone("Europe/Helsinki")
    freezer.move_to("2026-03-31 12:00:00+00:00")
    target = Path(hass.config.path("blueprints", "automation", "binder"))
    await hass.async_add_executor_job(
        lambda: shutil.copytree(SOURCE, target, dirs_exist_ok=True)
    )
    yield
    # Stops the time triggers.
    if hass.services.has_service("automation", "turn_off"):
        await hass.services.async_call(
            "automation", "turn_off", {"entity_id": "all"}, blocking=True
        )


async def _automate(hass: HomeAssistant, name: str, **inputs: Any) -> None:
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "use_blueprint": {"path": f"binder/{name}.yaml", "input": inputs}
            }
        },
    )
    await hass.async_block_till_done()
    state = hass.states.async_all("automation")
    assert [s.state for s in state] == ["on"]


async def _later(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, delta: timedelta
) -> None:
    freezer.tick(delta)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def _actions(hass: HomeAssistant, action: str) -> list[ServiceCall]:
    return async_mock_service(
        hass,
        "binder",
        action,
        response={"result": "added"},
        supports_response=SupportsResponse.OPTIONAL,
    )


async def test_office_day(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    calls = _actions(hass, "log_office_day")
    done = async_mock_service(hass, "test", "done")
    hass.states.async_set("zone.office", "0", {"persons": []})
    await _automate(
        hass,
        "office_day",
        person="person.alex",
        zone="zone.office",
        hours=3,
        config_entry="abc",
        way="bicycle",
        then=[{"action": "test.done", "data": {"r": "{{ office_day.result }}"}}],
    )
    hass.states.async_set("zone.office", "1", {"persons": ["person.alex"]})
    await hass.async_block_till_done()
    await _later(hass, freezer, timedelta(hours=2))
    assert not calls
    await _later(hass, freezer, timedelta(hours=1, minutes=1))
    assert [c.data for c in calls] == [{"config_entry_id": "abc", "way": "bicycle"}]
    assert done[0].data == {"r": "added"}


async def test_office_day_with_defaults(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    calls = _actions(hass, "log_office_day")
    hass.states.async_set("zone.office", "0", {"persons": []})
    await _automate(
        hass,
        "office_day",
        person="person.alex",
        zone="zone.office",
        config_entry="abc",
        space="Home",
    )
    hass.states.async_set("zone.office", "1", {"persons": ["person.alex"]})
    await hass.async_block_till_done()
    await _later(hass, freezer, timedelta(hours=4, minutes=1))
    assert [c.data for c in calls] == [{"config_entry_id": "abc", "space": "Home"}]


async def test_cost_at_month_change(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    calls = _actions(hass, "add_expense")
    hass.states.async_set("sensor.cost", "80.123")
    await _automate(
        hass,
        "electricity_cost",
        sensor="sensor.cost",
        config_entry="abc",
        space="Home",
    )
    hass.states.async_set("sensor.cost", "81.456")
    await hass.async_block_till_done()
    assert not calls
    freezer.move_to("2026-03-31 21:15:00+00:00")  # The first of April at home
    hass.states.async_set("sensor.cost", "0.05")
    await hass.async_block_till_done()
    assert [c.data for c in calls] == [
        {
            "config_entry_id": "abc",
            "space": "Home",
            "amount": 81.46,
            "currency": "EUR",
            "date": "2026-03-31",
            "category": "energy",
            "note": "Electricity",
            "skip_existing": True,
        }
    ]
    hass.states.async_set("sensor.cost", "0.10")
    await hass.async_block_till_done()
    assert len(calls) == 1


async def test_cost_from_last_period(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    calls = _actions(hass, "add_expense")
    freezer.move_to("2026-04-01 02:00:00+00:00")
    hass.states.async_set("sensor.cost", "1", {"last_period": "75.5"})
    await _automate(hass, "electricity_cost", sensor="sensor.cost", config_entry="abc")
    freezer.move_to("2026-04-01 03:00:01+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert [c.data["amount"] for c in calls] == [75.5]
    assert calls[0].data["date"] == "2026-03-31"
