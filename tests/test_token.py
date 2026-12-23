"""The warning before the token ends."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from .conftest import FakeBinder, setup


def _in(days: int) -> str:
    return (dt_util.utcnow() + timedelta(days=days)).isoformat()


@pytest.mark.parametrize("days", [None, 15])
async def test_no_warning(
    hass: HomeAssistant, binder: FakeBinder, entry: MockConfigEntry, days: int | None
) -> None:
    binder.token_ends = _in(days) if days else None
    await setup(hass, entry)
    assert not ir.async_get(hass).issues


async def test_warning_until_there_is_a_new_token(
    hass: HomeAssistant, binder: FakeBinder, entry: MockConfigEntry
) -> None:
    binder.token_ends = _in(13)
    await setup(hass, entry)
    (issue,) = ir.async_get(hass).issues.values()
    assert issue.translation_key == "token_ends"
    assert issue.translation_placeholders is not None
    assert issue.translation_placeholders["name"] == "Binder"

    binder.token_ends = _in(365)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=61))
    await hass.async_block_till_done()
    assert not ir.async_get(hass).issues


async def test_warning_goes_with_the_entry(
    hass: HomeAssistant, binder: FakeBinder, entry: MockConfigEntry
) -> None:
    binder.token_ends = _in(1)
    await setup(hass, entry)
    await hass.config_entries.async_remove(entry.entry_id)
    assert not ir.async_get(hass).issues
