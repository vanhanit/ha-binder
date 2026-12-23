"""Add entries, or propose them when the token may only propose."""

from __future__ import annotations

from datetime import date
import json
from typing import Any

from .api.models import NewEntry
from .client import BinderApiError
from .coordinator import BinderRuntime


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
        entries: list[NewEntry] = [{"date": day.isoformat(), "fields": fields}]
        try:
            records = await runtime.client.add_entries(space_id, type_name, entries)
        except BinderApiError as error:
            if error.code != "propose_only":
                raise
        else:
            return {"result": "added", "ids": [r["id"] for r in records]}
        proposal = await runtime.client.propose_entries(space_id, type_name, entries)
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
