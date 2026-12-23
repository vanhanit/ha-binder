"""A Binder server that answers from memory."""

from __future__ import annotations

import re
from typing import Any
from uuid import uuid4

from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from custom_components.binder.api.operations import API_VERSION

URL_BASE = "https://binder.example.com"
TOKEN = "binder_secret-token"
ME = "00000000-0000-7000-8000-00000000000a"
HOME = "00000000-0000-7000-8000-000000000001"
CABIN = "00000000-0000-7000-8000-000000000002"


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations: None) -> None:
    """Load the integration from custom_components."""


class FakeBinder:
    """The parts of the API that the integration uses."""

    def __init__(self) -> None:
        self.api_version = API_VERSION
        self.token = TOKEN
        self.spaces = [
            {"id": HOME, "name": "Home", "role": "editor", "access": "write"},
            {"id": CABIN, "name": "Cabin", "role": "reader", "access": "read"},
        ]
        self.reminders: list[dict[str, Any]] = []
        self.calendar: dict[str, list[dict[str, Any]]] = {}
        self.records: list[dict[str, Any]] = []
        self.jobs: list[dict[str, Any]] = []
        self.costs: dict[str, dict[str, Any]] = {}
        self.currency = "EUR"
        self.tax: dict[str, Any] = {"hasRules": False, "sources": []}
        self.proposals: dict[str, str] = {}
        self.sent: list[tuple[str, str, Any]] = []
        self.down = False
        # Operation path to (status, code) that it answers with.
        self.fail: dict[str, tuple[int, str]] = {}
        self.propose_only = False
        self.token_ends: str | None = None
        self.mock: AiohttpClientMocker

    def reminder(self, ident: str, date: str, space: str = HOME, **extra: Any) -> None:
        self.reminders.append(
            {
                "id": ident,
                "spaceId": space,
                "documentId": str(uuid4()),
                "title": f"Thing {ident}",
                "kind": "reminder",
                "date": date,
                "days": 0,
                **extra,
            }
        )

    def posted(self, path: str) -> list[Any]:
        return [body for method, p, body in self.sent if method == "POST" and p == path]

    async def handle(
        self, method: str, url: URL, data: Any
    ) -> AiohttpClientMockResponse:
        import aiohttp

        if self.down:
            raise aiohttp.ClientConnectionError("down")
        path = url.path.removeprefix("/api/v1")
        headers = self.mock.mock_calls[-1][3] or {}
        status, body = self._answer(method.upper(), path, url.query, data, headers)
        if method.upper() != "GET":
            if hasattr(data, "read"):
                data = data.read()
            self.sent.append((method.upper(), path, data))
        return AiohttpClientMockResponse(method, url, status=status, json=body)

    def _answer(  # noqa: PLR0912
        self, method: str, path: str, query: Any, data: Any, headers: Any
    ) -> tuple[int, Any]:
        if path == "/system/status":
            return 200, {"serverVersion": "9.9.9", "apiVersion": self.api_version}
        if headers.get("Authorization") != f"Bearer {self.token}":
            return 401, {"title": "Unauthorized", "status": 401, "code": "unauthorized"}
        if path in self.fail:
            status, code = self.fail[path]
            return status, {"status": status, "code": code, "detail": f"No: {code}"}
        if path == "/me":
            return 200, {
                "id": ME,
                "name": "Alex Example",
                "email": "alex@example.com",
                "administrator": False,
                "client": {
                    "id": str(uuid4()),
                    "name": "Home Assistant",
                    "kind": "token",
                    "grants": [],
                    "createdAt": "2026-01-01T00:00:00Z",
                    **({"expiresAt": self.token_ends} if self.token_ends else {}),
                },
            }
        if path == "/me/preferences":
            return 200, {"currency": self.currency}
        if path == "/spaces":
            return 200, {"items": self.spaces}
        if path == "/reminders":
            due = [r for r in self.reminders if r["spaceId"] == query["spaceId"]]
            return 200, {"items": sorted(due, key=lambda r: r["date"])}
        if match := re.fullmatch(r"/reminders/([^/]+)/done", path):
            self.reminders = [r for r in self.reminders if r["id"] != match[1]]
            return 204, None
        if path == "/calendar":
            items = self.calendar.get(query["spaceId"], [])
            return 200, {
                "items": [
                    i for i in items if query["from"] <= i["start"][:10] <= query["to"]
                ]
            }
        if path == "/costs":
            empty = {"amount": 0, "before": 0, "months": [], "running": []}
            report = self.costs.get(query["spaceId"], empty)
            if query["currency"] != self.currency:
                report = empty
            return 200, {
                "year": int(query["year"]),
                "categories": [],
                "currency": query["currency"],
                **report,
            }
        if path.startswith("/tax/"):
            return 200, {
                "year": int(path[5:]),
                "personId": ME,
                "person": "Alex Example",
                **self.tax,
            }
        if path == "/jobs":
            items = [j for j in self.jobs if j["spaceId"] == query["spaceId"]]
            return 200, {"items": items}
        if path == "/records/query":
            items = [
                r
                for r in self.records
                if r["type"] in data["types"]
                and r["spaceId"] in data["spaceIds"]
                and data.get("from", "") <= r["date"] <= data.get("to", "9999")
            ]
            return 200, {"items": items, "count": len(items), "sums": [], "groups": []}
        if match := re.fullmatch(r"/spaces/([^/]+)/(\w+)", path):
            return self._in_space(match[1], match[2], query, data, headers)
        if re.fullmatch(r"/spaces/[^/]+/entries/propose", path):
            ident = str(uuid4())
            self.proposals[ident] = "open"
            return 201, {"id": ident, "status": "open"}
        if match := re.fullmatch(r"/proposals/([^/]+)", path):
            if match[1] not in self.proposals:
                return 404, {"status": 404, "code": "not_found"}
            return 200, {"proposal": {"status": self.proposals[match[1]]}}
        return 404, {"status": 404, "code": "not_found"}

    def _in_space(
        self, space: str, what: str, query: Any, data: Any, headers: Any
    ) -> tuple[int, Any]:
        if self.propose_only:
            return 403, {"status": 403, "code": "propose_only", "detail": "Propose."}
        if what == "entries":
            ids = []
            for entry in data["entries"]:
                ident = str(uuid4())
                ids.append(ident)
                self.records.append(
                    {
                        "id": ident,
                        "spaceId": space,
                        "type": data["type"],
                        "date": entry["date"],
                        "personId": ME,
                        "fields": entry["fields"],
                    }
                )
            return 201, {"items": [{"id": ident} for ident in ids]}
        if what == "documents":
            self.reminder(str(uuid4()), data["fields"]["date"], space)
            self.reminders[-1]["title"] = data["title"]
            return 201, {"id": str(uuid4())}
        if what == "files":
            return 201, {
                "documentId": str(uuid4()),
                "spaceId": space,
                "name": headers["File-Name"],
                "mediaType": "text/plain",
                "size": 5,
                "sha256": "0",
                "textStatus": "waiting",
            }
        return 404, {"status": 404, "code": "not_found"}


@pytest.fixture
def binder(aioclient_mock: AiohttpClientMocker) -> FakeBinder:
    fake = FakeBinder()
    fake.mock = aioclient_mock
    pattern = re.compile(r"https?://.*/api/v1/.*")
    for method in ("get", "post", "put", "delete"):

        async def side_effect(
            used: str, url: URL, data: Any
        ) -> AiohttpClientMockResponse:
            return await fake.handle(used, url, data)

        getattr(aioclient_mock, method)(pattern, side_effect=side_effect)
    return fake


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    config = MockConfigEntry(
        domain="binder",
        title="Binder",
        unique_id=ME,
        data={"url": URL_BASE, "token": TOKEN, "spaces": [HOME, CABIN]},
    )
    config.add_to_hass(hass)
    return config


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
