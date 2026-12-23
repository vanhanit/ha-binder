"""Actions: add records, upload files and ask questions."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from datetime import date
from functools import wraps
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, cast

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util
import voluptuous as vol

from .api.models import RecordQuery
from .client import BinderError
from .const import DOMAIN
from .errors import translate
from .writing import async_add_entry

if TYPE_CHECKING:
    from . import BinderConfigEntry

ATTR_ENTRY = "config_entry_id"
ATTR_SPACE = "space"

BASE = {vol.Optional(ATTR_ENTRY): cv.string}
IN_SPACE = {**BASE, vol.Optional(ATTR_SPACE): cv.string}

ADD_ENTRY = vol.Schema(
    {
        **IN_SPACE,
        vol.Required("type"): cv.string,
        vol.Optional("date"): cv.date,
        vol.Required("fields"): dict,
    }
)
LOG_OFFICE_DAY = vol.Schema(
    {
        **IN_SPACE,
        vol.Optional("date"): cv.date,
        vol.Optional("workplace"): cv.string,
        vol.Optional("way"): cv.string,
        vol.Optional("cost"): vol.Coerce(float),
        vol.Optional("currency"): vol.All(cv.string, vol.Match(r"^[A-Z]{3}$")),
        vol.Optional("note"): cv.string,
        vol.Optional("skip_existing", default=True): cv.boolean,
    }
)
LOG_ODOMETER = vol.Schema(
    {
        **IN_SPACE,
        vol.Optional("date"): cv.date,
        vol.Required("asset"): cv.string,
        # A sensor that is away gives a text, and the range stops nan and inf.
        vol.Required("km"): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=10_000_000), round
        ),
        vol.Optional("note"): cv.string,
        vol.Optional("skip_existing", default=True): cv.boolean,
    }
)
ADD_EXPENSE = vol.Schema(
    {
        **IN_SPACE,
        vol.Required("amount"): vol.Coerce(float),
        vol.Optional("currency"): vol.All(cv.string, vol.Match(r"^[A-Z]{3}$")),
        vol.Optional("date"): cv.date,
        vol.Optional("category"): cv.string,
        vol.Optional("shop"): cv.string,
        vol.Optional("note"): cv.string,
        vol.Optional("skip_existing", default=False): cv.boolean,
    }
)
UPLOAD_FILE = vol.Schema(
    {**IN_SPACE, vol.Required("path"): cv.string, vol.Optional("folder"): cv.string}
)
STRINGS = vol.All(cv.ensure_list, [cv.string])
QUERY_RECORDS = vol.Schema(
    {
        **BASE,
        vol.Optional("spaces"): STRINGS,
        vol.Required("types"): vol.All(STRINGS, vol.Length(min=1, max=20)),
        vol.Optional("from"): cv.date,
        vol.Optional("to"): cv.date,
        vol.Optional("filters"): vol.All(
            cv.ensure_list,
            [
                {
                    vol.Required("field"): cv.string,
                    vol.Required("operator"): vol.In(
                        [
                            "is",
                            "is_not",
                            "contains",
                            "at_least",
                            "at_most",
                            "one_of",
                            "empty",
                            "not_empty",
                        ]
                    ),
                    vol.Optional("values"): STRINGS,
                }
            ],
        ),
        vol.Optional("group_by"): vol.All(STRINGS, vol.Length(max=2)),
        vol.Optional("sum"): STRINGS,
        vol.Optional("sort_by"): cv.string,
        vol.Optional("descending", default=False): cv.boolean,
        vol.Optional("limit"): vol.All(vol.Coerce(int), vol.Range(min=0, max=200)),
        vol.Optional("cursor"): cv.string,
    }
)


def _invalid(key: str, **placeholders: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders,
    )


def _entry(call: ServiceCall) -> BinderConfigEntry:
    entries = call.hass.config_entries.async_entries(DOMAIN)
    if wanted := call.data.get(ATTR_ENTRY):
        entries = [e for e in entries if e.entry_id == wanted]
    loaded = [e for e in entries if e.state is ConfigEntryState.LOADED]
    if not loaded:
        raise _invalid("not_loaded")
    if len(loaded) > 1:
        raise _invalid("choose_entry")
    return cast("BinderConfigEntry", loaded[0])


def _space(entry: BinderConfigEntry, wanted: str | None) -> str:
    """Find a chosen space by id or name."""
    spaces = entry.runtime_data.status.data.spaces
    if wanted is None:
        if len(spaces) == 1:
            return next(iter(spaces))
        raise _invalid("choose_space")
    if wanted in spaces:
        return wanted
    found = [
        key
        for key, space in spaces.items()
        if space["name"].casefold() == wanted.casefold()
    ]
    if len(found) != 1:
        raise _invalid("unknown_space", space=wanted)
    return found[0]


def _day(call: ServiceCall) -> date:
    return cast(date, call.data.get("date") or dt_util.now().date())


def _given(call: ServiceCall, *names: str) -> dict[str, Any]:
    return {name: call.data[name] for name in names if name in call.data}


async def _wrote(entry: BinderConfigEntry) -> None:
    await entry.runtime_data.status.async_request_refresh()
    await entry.runtime_data.figures.async_request_refresh()
    await entry.runtime_data.calendar.async_request_refresh()


async def _add_entry(call: ServiceCall) -> ServiceResponse:
    entry = _entry(call)
    result = await async_add_entry(
        entry.runtime_data,
        _space(entry, call.data.get(ATTR_SPACE)),
        call.data["type"],
        _day(call),
        _jsonable(call.data["fields"]),
    )
    await _wrote(entry)
    return result


def _jsonable(fields: dict[str, Any]) -> dict[str, Any]:
    """YAML and templates can give dates where Binder wants text."""
    return {
        name: value.isoformat() if isinstance(value, date) else value
        for name, value in fields.items()
    }


async def _log_office_day(call: ServiceCall) -> ServiceResponse:
    entry = _entry(call)
    result = await async_add_entry(
        entry.runtime_data,
        _space(entry, call.data.get(ATTR_SPACE)),
        "office_day",
        _day(call),
        _given(call, "workplace", "way", "cost", "currency", "note"),
        # One office day for a person and date, whatever else it says.
        same=() if call.data["skip_existing"] else None,
    )
    await _wrote(entry)
    return result


async def _log_odometer(call: ServiceCall) -> ServiceResponse:
    entry = _entry(call)
    result = await async_add_entry(
        entry.runtime_data,
        _space(entry, call.data.get(ATTR_SPACE)),
        "odometer",
        _day(call),
        _given(call, "asset", "km", "note"),
        # One reading for a day and an asset, though it has gone further since.
        same=("asset",) if call.data["skip_existing"] else None,
    )
    await _wrote(entry)
    return result


async def _add_expense(call: ServiceCall) -> ServiceResponse:
    entry = _entry(call)
    result = await async_add_entry(
        entry.runtime_data,
        _space(entry, call.data.get(ATTR_SPACE)),
        "expense",
        _day(call),
        _given(call, "amount", "currency", "category", "shop", "note"),
        # The amount is left out: a corrected sum is still the same expense.
        same=("category", "shop", "note") if call.data["skip_existing"] else None,
    )
    await _wrote(entry)
    return result


def _open(path: Path) -> IO[bytes] | None:
    return path.open("rb") if path.is_file() else None


async def _upload_file(call: ServiceCall) -> ServiceResponse:
    entry = _entry(call)
    space = _space(entry, call.data.get(ATTR_SPACE))
    path = Path(call.data["path"])
    hass = call.hass
    if not await hass.async_add_executor_job(hass.config.is_allowed_path, str(path)):
        raise _invalid("path_not_allowed")
    try:
        content = await hass.async_add_executor_job(_open, path)
    except OSError as error:
        raise _invalid("no_such_file") from error
    if content is None:
        raise _invalid("no_such_file")
    try:
        info = await entry.runtime_data.client.upload_file(
            space, path.name, content, call.data.get("folder")
        )
    finally:
        await hass.async_add_executor_job(content.close)
    await _wrote(entry)
    return {
        "document_id": info["documentId"],
        "space_id": info["spaceId"],
        "name": info["name"],
        "media_type": info["mediaType"],
        "size": info["size"],
    }


async def _query_records(call: ServiceCall) -> ServiceResponse:
    entry = _entry(call)
    spaces = (
        [_space(entry, name) for name in call.data["spaces"]]
        if "spaces" in call.data
        else list(entry.runtime_data.status.data.spaces)
    )
    query: dict[str, Any] = {"types": call.data["types"], "spaceIds": spaces}
    for name in ("from", "to"):
        if name in call.data:
            query[name] = call.data[name].isoformat()
    for name, target in (
        ("filters", "filters"),
        ("group_by", "groupBy"),
        ("sum", "sum"),
        ("limit", "limit"),
        ("cursor", "cursor"),
    ):
        if name in call.data:
            query[target] = call.data[name]
    if "sort_by" in call.data:
        query["sort"] = {
            "field": call.data["sort_by"],
            "descending": call.data["descending"],
        }
    page = await entry.runtime_data.client.query_records(cast(RecordQuery, query))
    return cast(ServiceResponse, page)


def _handled(
    handler: Callable[[ServiceCall], Coroutine[Any, Any, ServiceResponse]],
) -> Callable[[ServiceCall], Coroutine[Any, Any, ServiceResponse]]:
    @wraps(handler)
    async def handle(call: ServiceCall) -> ServiceResponse:
        try:
            response = await handler(call)
        except BinderError as error:
            raise translate(error) from error
        return response if call.return_response else None

    return handle


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions, whether or not an entry is loaded."""
    for name, handler, schema in (
        ("add_entry", _add_entry, ADD_ENTRY),
        ("log_office_day", _log_office_day, LOG_OFFICE_DAY),
        ("log_odometer", _log_odometer, LOG_ODOMETER),
        ("add_expense", _add_expense, ADD_EXPENSE),
        ("upload_file", _upload_file, UPLOAD_FILE),
        ("query_records", _query_records, QUERY_RECORDS),
    ):
        hass.services.async_register(
            DOMAIN,
            name,
            _handled(handler),
            schema=schema,
            supports_response=SupportsResponse.ONLY
            if name == "query_records"
            else SupportsResponse.OPTIONAL,
        )
