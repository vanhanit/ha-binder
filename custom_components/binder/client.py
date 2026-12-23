"""A thin layer between Home Assistant's HTTP session and the Binder API.

Paths and methods come from the generated operations, shapes from the
generated models. Nothing here logs what is sent or received.
"""

from __future__ import annotations

from datetime import date
from typing import IO, Any, cast
from urllib.parse import quote

import aiohttp

from .api.models import (
    CalendarItem,
    CalendarItemList,
    CostReport,
    CreateDocument,
    Document,
    FileInfo,
    Job,
    JobPage,
    Me,
    NewEntry,
    Preferences,
    Proposal,
    Record,
    RecordList,
    RecordPage,
    RecordQuery,
    Reminder,
    ReminderList,
    Space,
    SpaceList,
    SystemStatus,
    TaxSummary,
)
from .api.operations import BASE_PATH, OPERATIONS

TIMEOUT = aiohttp.ClientTimeout(total=30)
UPLOAD_TIMEOUT = aiohttp.ClientTimeout(total=600)
# More pages than this means that something is wrong.
MAX_PAGES = 100


class BinderError(Exception):
    """Something went wrong when talking to Binder."""


class BinderConnectionError(BinderError):
    """Binder could not be reached, or what answered is not Binder."""


class BinderApiError(BinderError):
    """Binder answered with a problem."""

    def __init__(self, status: int, code: str, detail: str) -> None:
        """Keep the stable code and the fixed explanation of the server."""
        super().__init__(f"{status} {code}")
        self.status = status
        self.code = code
        self.detail = detail


class BinderAuthError(BinderApiError):
    """The token is not valid: it has ended or was revoked."""


class BinderClient:
    """The operations of the API that the integration uses."""

    def __init__(
        self, session: aiohttp.ClientSession, url: str, token: str | None
    ) -> None:
        """Talk to the server at url, which has no trailing slash."""
        self._session = session
        self._url = url
        self._token = token

    async def _request(
        self,
        operation: str,
        *,
        path: dict[str, str] | None = None,
        query: dict[str, str | int] | None = None,
        body: Any = None,
        data: IO[bytes] | None = None,
        headers: dict[str, str] | None = None,
        anonymous: bool = False,
    ) -> Any:
        method, template = OPERATIONS[operation]
        url = (
            self._url
            + BASE_PATH
            + template.format(
                **{name: quote(value, safe="") for name, value in (path or {}).items()}
            )
        )
        sent = dict(headers or {})
        if self._token and not anonymous:
            sent["Authorization"] = f"Bearer {self._token}"
        try:
            async with self._session.request(
                method,
                url,
                params=query,
                json=body,
                data=data,
                headers=sent,
                timeout=UPLOAD_TIMEOUT if data is not None else TIMEOUT,
                # The token must never follow a redirect to somewhere else.
                allow_redirects=False,
            ) as response:
                status = response.status
                if status == 204:
                    return None
                try:
                    answer = await response.json(content_type=None)
                except ValueError:
                    answer = None
        except (aiohttp.ClientError, TimeoutError) as error:
            # The text of the error can have the address in it, so it is left out.
            raise BinderConnectionError(type(error).__name__) from None
        if 200 <= status < 300 and isinstance(answer, dict):
            return answer
        problem = answer if isinstance(answer, dict) else {}
        code = str(problem.get("code", ""))
        detail = str(problem.get("detail") or problem.get("title") or "")
        if status == 401:
            raise BinderAuthError(status, code or "unauthorized", detail)
        if status < 400:
            raise BinderConnectionError(f"Unexpected answer {status}")
        raise BinderApiError(status, code, detail)

    async def status(self) -> SystemStatus:
        """Read the versions. The token is not sent."""
        answer = await self._request("getSystemStatus", anonymous=True)
        if "apiVersion" not in answer:
            raise BinderConnectionError("Not Binder")
        return cast(SystemStatus, answer)

    async def me(self) -> Me:
        """Read who the token acts for."""
        return cast(Me, await self._request("getMe"))

    async def spaces(self) -> list[Space]:
        """List the spaces that the token reaches."""
        return cast(SpaceList, await self._request("listSpaces"))["items"]

    async def reminders(self, space_id: str, days: int) -> list[Reminder]:
        """List what is due in a space, soonest first."""
        answer = await self._request(
            "listReminders", query={"spaceId": space_id, "days": days}
        )
        return cast(ReminderList, answer)["items"]

    async def finish_reminder(self, reminder_id: str) -> None:
        """Mark a reminder done."""
        await self._request("finishReminder", path={"reminderId": reminder_id})

    async def calendar(
        self, space_id: str, first: date, last: date
    ) -> list[CalendarItem]:
        """Read everything with a date in a space."""
        answer = await self._request(
            "getCalendar",
            query={
                "spaceId": space_id,
                "from": first.isoformat(),
                "to": last.isoformat(),
            },
        )
        return cast(CalendarItemList, answer)["items"]

    async def currency(self) -> str:
        """Read which currency the token's person uses most."""
        answer = await self._request("getPreferences")
        return cast(Preferences, answer)["currency"]

    async def costs(self, space_id: str, year: int, currency: str) -> CostReport:
        """Read the costs of a year in a space."""
        answer = await self._request(
            "getCosts",
            query={"spaceId": space_id, "year": year, "currency": currency},
        )
        return cast(CostReport, answer)

    async def tax(self, year: int) -> TaxSummary:
        """Read what the token's person can deduct in a year."""
        answer = await self._request("getTaxSummary", path={"year": str(year)})
        return cast(TaxSummary, answer)

    async def jobs(self, space_id: str, status: str) -> list[Job]:
        """List the jobs of a space with a status."""
        items: list[Job] = []
        query: dict[str, str | int] = {
            "spaceId": space_id,
            "status": status,
            "limit": 100,
        }
        for _ in range(MAX_PAGES):
            page = cast(JobPage, await self._request("listJobs", query=query))
            items += page["items"]
            if not (cursor := page.get("nextCursor")):
                break
            query["cursor"] = cursor
        return items

    async def query_records(self, query: RecordQuery) -> RecordPage:
        """Find, group and sum records."""
        return cast(RecordPage, await self._request("queryRecords", body=query))

    async def all_records(self, query: RecordQuery) -> list[Record]:
        """Read every page of a query."""
        items: list[Record] = []
        query = {**query, "limit": 200}
        for _ in range(MAX_PAGES):
            page = await self.query_records(query)
            items += page["items"]
            if not (cursor := page.get("nextCursor")):
                break
            query["cursor"] = cursor
        return items

    async def add_entries(
        self, space_id: str, type_name: str, entries: list[NewEntry]
    ) -> list[Record]:
        """Add entries. Needs write access."""
        answer = await self._request(
            "addEntries",
            path={"spaceId": space_id},
            body={"type": type_name, "entries": entries},
        )
        return cast(RecordList, answer)["items"]

    async def propose_entries(
        self, space_id: str, type_name: str, entries: list[NewEntry]
    ) -> str:
        """Suggest entries that a person decides about. Return the proposal's id."""
        answer = await self._request(
            "proposeEntries",
            path={"spaceId": space_id},
            body={"type": type_name, "entries": entries},
        )
        return cast(Proposal, answer)["id"]

    async def create_document(
        self, space_id: str, document: CreateDocument
    ) -> Document:
        """Create a document. Needs write access."""
        answer = await self._request(
            "createDocument", path={"spaceId": space_id}, body=document
        )
        return cast(Document, answer)

    async def proposal_status(self, proposal_id: str) -> str:
        """Read what became of a proposal."""
        answer = await self._request("getProposal", path={"proposalId": proposal_id})
        return str(answer["proposal"]["status"])

    async def upload_file(
        self, space_id: str, name: str, content: IO[bytes], folder: str | None
    ) -> FileInfo:
        """Store a file. Needs write access."""
        answer = await self._request(
            "uploadFile",
            path={"spaceId": space_id},
            query={"folder": folder} if folder else None,
            data=content,
            headers={
                "File-Name": quote(name),
                "Content-Type": "application/octet-stream",
            },
        )
        return cast(FileInfo, answer)
