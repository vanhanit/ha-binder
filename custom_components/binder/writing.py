"""Add entries, or propose them when the token may only propose."""

from __future__ import annotations

from datetime import date
import json
from typing import Any
from uuid import uuid4

from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import slugify

from .api.models import RecordType
from .client import BinderApiError
from .const import DOMAIN
from .coordinator import BinderRuntime

REASON = "Added from Home Assistant"


def _invalid(key: str, **placeholders: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders,
    )


async def async_add_entry(
    runtime: BinderRuntime,
    space_id: str,
    type_name: str,
    day: date,
    fields: dict[str, Any],
    *,
    same: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Add one entry for the token's person.

    With same, nothing is added when that person already has an entry of the
    type on that day with the same values of those fields, or has proposed one.
    """
    async with runtime.lock:
        key = None
        if same is not None:
            values = {name: fields.get(name) for name in same}
            key = json.dumps(
                [space_id, type_name, day.isoformat(), values], sort_keys=True
            )
            if found := await _existing(runtime, space_id, type_name, day, values):
                return {"result": "skipped", "ids": found}
            if await _still_proposed(runtime, key):
                return {"result": "skipped", "ids": []}
        try:
            records = await runtime.client.add_entries(
                space_id, type_name, [{"date": day.isoformat(), "fields": fields}]
            )
        except BinderApiError as error:
            if error.code != "propose_only":
                raise
        else:
            return {"result": "added", "ids": [r["id"] for r in records]}
        proposal = await _propose(runtime, space_id, type_name, day, fields)
        if key:
            runtime.memory.data["proposed"][key] = proposal
            await runtime.memory.save()
        return {"result": "proposed", "ids": [], "proposal_id": proposal}


async def _existing(
    runtime: BinderRuntime,
    space_id: str,
    type_name: str,
    day: date,
    values: dict[str, Any],
) -> list[str]:
    records = await runtime.client.all_records(
        {
            "types": [type_name],
            "spaceIds": [space_id],
            "from": day.isoformat(),
            "to": day.isoformat(),
        }
    )
    return [
        record["id"]
        for record in records
        if record.get("personId") == runtime.me["id"]
        and all(record["fields"].get(name) == value for name, value in values.items())
    ]


async def _still_proposed(runtime: BinderRuntime, key: str) -> bool:
    if (proposal := runtime.memory.data["proposed"].get(key)) is None:
        return False
    try:
        status = await runtime.client.proposal_status(proposal)
    except BinderApiError as error:
        if error.status == 404:
            return False
        raise
    # An approved one that is no longer among the records was removed by hand.
    return status == "open"


async def _type_of(runtime: BinderRuntime, space_id: str, name: str) -> RecordType:
    types = await runtime.client.record_types(space_id)
    if (found := next((t for t in types if t["name"] == name), None)) is None:
        raise _invalid("unknown_type", type=name)
    return found


def _check(record_type: RecordType, fields: dict[str, Any]) -> None:
    """Refuse what Binder would refuse for an entry, as a proposal is not checked."""
    if record_type["shape"] != "entry":
        raise _invalid("not_an_entry", type=record_type["name"])
    known = {field["name"]: field for field in record_type["fields"]}
    for name, value in fields.items():
        if (field := known.get(name)) is None:
            raise _invalid("unknown_field", field=name)
        if (choices := field.get("choices")) and value not in [
            c["value"] for c in choices
        ]:
            raise _invalid("bad_choice", field=name)
    for name, field in known.items():
        if field["required"] and fields.get(name) is None:
            raise _invalid("missing_field", field=name)


async def _propose(
    runtime: BinderRuntime,
    space_id: str,
    type_name: str,
    day: date,
    fields: dict[str, Any],
) -> str:
    """Propose a new file with the entry.

    Binder reads every file of a person and month, so a file of its own can
    always be approved, whatever happens to the others meanwhile.
    """
    record_type = await _type_of(runtime, space_id, type_name)
    _check(record_type, fields)
    month = f"{day:%Y-%m}"
    folder = record_type.get("folder") or f"records/{type_name}"
    person = slugify(runtime.me["name"], separator="-") or "person"
    proposal = await runtime.client.create_proposal(
        {
            "spaceId": space_id,
            "action": "create",
            "reason": REASON,
            "document": {
                "path": f"{folder}/{day.year}/{month}-{person}-{uuid4().hex[:6]}.md",
                "type": type_name,
                "title": f"{record_type['title']['en']} {month} {runtime.me['name']}"[
                    :200
                ],
                "tags": [],
                "protected": record_type["protected"],
                "fields": {
                    "person": runtime.me["id"],
                    "month": month,
                    "entries": [
                        {"id": str(uuid4()), "date": day.isoformat(), **fields}
                    ],
                },
                "body": "",
            },
        }
    )
    return proposal["id"]
