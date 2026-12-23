"""The actions."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import voluptuous as vol

from .conftest import CABIN, HOME, FakeBinder, setup

CAR = "0195daf0-0000-7000-8000-0000000000ca"


@pytest.fixture(autouse=True)
async def _loaded(
    hass: HomeAssistant,
    binder: FakeBinder,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await hass.config.async_set_time_zone("Europe/Helsinki")
    freezer.move_to("2026-03-10 12:00:00+00:00")
    await setup(hass, entry)


async def call(hass: HomeAssistant, action: str, **data: Any) -> Any:
    return await hass.services.async_call(
        "binder", action, data, blocking=True, return_response=True
    )


async def test_add_entry(hass: HomeAssistant, binder: FakeBinder) -> None:
    result = await call(
        hass, "add_entry", space="home", type="expense", fields={"amount": 2}
    )
    assert result["result"] == "added"
    assert len(result["ids"]) == 1
    assert binder.posted(f"/spaces/{HOME}/entries") == [
        {
            "type": "expense",
            "entries": [{"date": "2026-03-10", "fields": {"amount": 2}}],
        }
    ]
    # Without a response, as from a plain automation.
    await hass.services.async_call(
        "binder",
        "add_entry",
        {"space": HOME, "type": "expense", "fields": {"amount": 1}},
        blocking=True,
    )


async def test_office_day_once(hass: HomeAssistant, binder: FakeBinder) -> None:
    first = await call(hass, "log_office_day", space=HOME, way="bicycle")
    again = await call(hass, "log_office_day", space=HOME, note="other")
    assert (first["result"], again["result"]) == ("added", "skipped")
    assert again["ids"] == first["ids"]
    forced = await call(hass, "log_office_day", space=HOME, skip_existing=False)
    assert forced["result"] == "added"


async def test_odometer_once_a_day(hass: HomeAssistant, binder: FakeBinder) -> None:
    data = {"space": HOME, "asset": CAR}
    first = await call(hass, "log_odometer", **data, km="213400.6")
    again = await call(hass, "log_odometer", **data, km=213_402)
    assert (first["result"], again["result"]) == ("added", "skipped")
    assert binder.posted(f"/spaces/{HOME}/entries") == [
        {
            "type": "odometer",
            "entries": [
                {"date": "2026-03-10", "fields": {"asset": CAR, "km": 213_401}}
            ],
        }
    ]
    other = await call(hass, "log_odometer", space=HOME, asset=HOME, km=1)
    assert other["result"] == "added"


@pytest.mark.parametrize("km", ["unavailable", "unknown", -1, "nan", "inf"])
async def test_a_reading_is_a_number(hass: HomeAssistant, km: object) -> None:
    with pytest.raises(vol.Invalid):
        await call(hass, "log_odometer", space=HOME, asset=CAR, km=km)


async def test_expense_once(hass: HomeAssistant, binder: FakeBinder) -> None:
    data = {"space": HOME, "amount": 5, "category": "food", "skip_existing": True}
    assert (await call(hass, "add_expense", **data))["result"] == "added"
    assert (await call(hass, "add_expense", **data))["result"] == "skipped"
    assert (await call(hass, "add_expense", **data, shop="A"))["result"] == "added"


async def test_currency(hass: HomeAssistant, binder: FakeBinder) -> None:
    await call(hass, "add_expense", space=HOME, amount=5, currency="SEK")
    await call(hass, "log_office_day", space=HOME, cost=3, currency="SEK")
    assert [
        posted["entries"][0]["fields"]
        for posted in binder.posted(f"/spaces/{HOME}/entries")
    ] == [{"amount": 5.0, "currency": "SEK"}, {"cost": 3.0, "currency": "SEK"}]
    with pytest.raises(vol.Invalid):
        await call(hass, "add_expense", space=HOME, amount=5, currency="kr")


async def test_propose(hass: HomeAssistant, binder: FakeBinder) -> None:
    binder.propose_only = True
    data = {"space": HOME, "date": "2026-02-28", "amount": 5, "skip_existing": True}
    result = await call(hass, "add_expense", **data)
    assert result["result"] == "proposed"
    assert binder.posted(f"/spaces/{HOME}/entries/propose") == [
        {
            "type": "expense",
            "entries": [{"date": "2026-02-28", "fields": {"amount": 5.0}}],
        }
    ]
    # Waiting or approved, it is not proposed again.
    assert (await call(hass, "add_expense", **data))["result"] == "skipped"
    # Turned down or gone, it is.
    for status in ("rejected", "approved"):
        binder.proposals[result["proposal_id"]] = status
        result = await call(hass, "add_expense", **data)
        assert result["result"] == "proposed"
    binder.proposals.clear()
    assert (await call(hass, "add_expense", **data))["result"] == "proposed"


async def test_refused_proposal(hass: HomeAssistant, binder: FakeBinder) -> None:
    binder.propose_only = True
    binder.fail[f"/spaces/{HOME}/entries/propose"] = (400, "invalid_request")
    with pytest.raises(ServiceValidationError) as error:
        await call(hass, "add_entry", space=HOME, type="meter", fields={})
    assert error.value.translation_key == "refused"


@pytest.mark.parametrize(
    ("status", "code", "key"),
    [
        (403, "forbidden", "forbidden"),
        (400, "invalid_request", "refused"),
        (401, "unauthorized", "invalid_auth"),
    ],
)
async def test_refused(
    hass: HomeAssistant, binder: FakeBinder, status: int, code: str, key: str
) -> None:
    binder.fail = {f"/spaces/{HOME}/entries": (status, code)}
    with pytest.raises(HomeAssistantError) as error:
        await call(hass, "add_entry", space=HOME, type="expense", fields={})
    assert error.value.translation_key == key


async def test_unreachable(hass: HomeAssistant, binder: FakeBinder) -> None:
    binder.down = True
    with pytest.raises(HomeAssistantError) as error:
        await call(hass, "log_office_day", space=HOME)
    assert error.value.translation_key == "cannot_connect"


@pytest.mark.parametrize(
    ("data", "key"),
    [
        ({}, "choose_space"),
        ({"space": "Garage"}, "unknown_space"),
        ({"config_entry_id": "no", "space": HOME}, "not_loaded"),
    ],
)
async def test_which(hass: HomeAssistant, data: dict[str, Any], key: str) -> None:
    with pytest.raises(ServiceValidationError) as error:
        await call(hass, "log_office_day", **data)
    assert error.value.translation_key == key


async def test_two_binders(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    other = MockConfigEntry(domain="binder", unique_id="two", data=dict(entry.data))
    other.add_to_hass(hass)
    await setup(hass, other)
    with pytest.raises(ServiceValidationError) as error:
        await call(hass, "log_office_day", space=HOME)
    assert error.value.translation_key == "choose_entry"
    result = await call(
        hass, "log_office_day", space=HOME, config_entry_id=other.entry_id
    )
    assert result["result"] == "added"


async def test_nothing_loaded(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(ServiceValidationError) as error:
        await call(hass, "log_office_day")
    assert error.value.translation_key == "not_loaded"


async def test_bad_input(hass: HomeAssistant) -> None:
    with pytest.raises(vol.Invalid):
        await call(hass, "add_expense", space=HOME)


async def test_query(hass: HomeAssistant, binder: FakeBinder) -> None:
    result = await call(
        hass,
        "query_records",
        types="expense",
        **{"from": "2026-01-01", "to": "2026-12-31"},
        filters=[{"field": "category", "operator": "is", "values": "food"}],
        group_by=["month"],
        sum="amount",
        sort_by="date",
        limit=5,
    )
    assert result["count"] == 0
    (query,) = binder.posted("/records/query")[-1:]
    assert query == {
        "types": ["expense"],
        "spaceIds": [HOME, CABIN],
        "from": "2026-01-01",
        "to": "2026-12-31",
        "filters": [{"field": "category", "operator": "is", "values": ["food"]}],
        "groupBy": ["month"],
        "sum": ["amount"],
        "limit": 5,
        "sort": {"field": "date", "descending": False},
    }
    await call(hass, "query_records", types="expense", spaces="Cabin", cursor="c")
    assert binder.posted("/records/query")[-1]["spaceIds"] == [CABIN]


async def test_upload(hass: HomeAssistant, binder: FakeBinder, tmp_path: Path) -> None:
    hass.config.allowlist_external_dirs = {str(tmp_path)}
    scan = tmp_path / "räkning 1.txt"
    scan.write_text("hello")
    result = await call(hass, "upload_file", space=HOME, path=str(scan), folder="in")
    assert result["name"] == "r%C3%A4kning%201.txt"
    assert result["size"] == 5
    assert binder.posted(f"/spaces/{HOME}/files")
    binder.propose_only = True
    with pytest.raises(ServiceValidationError) as error:
        await call(hass, "upload_file", space=HOME, path=str(scan))
    assert error.value.translation_key == "propose_only"


@pytest.mark.parametrize(
    ("name", "key"), [("missing", "no_such_file"), ("../x", "path_not_allowed")]
)
async def test_upload_refused(
    hass: HomeAssistant, tmp_path: Path, name: str, key: str
) -> None:
    hass.config.allowlist_external_dirs = {str(tmp_path / "in")}
    (tmp_path / "in").mkdir()
    with pytest.raises(ServiceValidationError) as error:
        await call(hass, "upload_file", space=HOME, path=f"{tmp_path}/in/{name}")
    assert error.value.translation_key == key
