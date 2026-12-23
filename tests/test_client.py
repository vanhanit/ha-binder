"""The layer over the HTTP session, the addresses and the versions."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.binder.api.operations import API_VERSION
from custom_components.binder.client import (
    BinderApiError,
    BinderClient,
    BinderConnectionError,
)
from custom_components.binder.url import is_local, normalize_url
from custom_components.binder.versions import is_supported

from .conftest import URL_BASE

ROOT = Path(__file__).parent.parent


@pytest.mark.parametrize(
    ("text", "url"),
    [
        ("binder.example.com", URL_BASE),
        (f" {URL_BASE}/api/v1/ ", URL_BASE),
        ("https://example.com/binder/", "https://example.com/binder"),
        ("http://[::1]:8080", "http://[::1]:8080"),
        ("https://", None),
        ("https://example.com:99999", None),
    ],
)
def test_normalize(text: str, url: str | None) -> None:
    assert normalize_url(text) == url


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("http://10.0.0.2", True),
        ("http://[fe80::1]", True),
        ("http://localhost", True),
        ("http://x.home.arpa", True),
        ("http://8.8.8.8", False),
        ("http://example.com", False),
    ],
)
def test_local(url: str, local: bool) -> None:
    assert is_local(url) is local


def test_versions() -> None:
    assert is_supported(API_VERSION)
    assert is_supported("1.99.0")
    assert not is_supported("1.0.0")
    assert not is_supported("nonsense")


def test_generated_client_is_up_to_date() -> None:
    subprocess.run(
        [sys.executable, ROOT / "scripts" / "generate_client.py", "--check"],
        check=True,
    )


@pytest.mark.parametrize(
    ("status", "text", "error"),
    [
        (302, "", BinderConnectionError),
        (200, "<html>", BinderConnectionError),
        (200, "{}", BinderConnectionError),
        (502, "<html>", BinderApiError),
    ],
)
async def test_not_binder(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    status: int,
    text: str,
    error: type[Exception],
) -> None:
    aioclient_mock.get(f"{URL_BASE}/api/v1/system/status", status=status, text=text)
    client = BinderClient(async_get_clientsession(hass), URL_BASE, "secret")
    with pytest.raises(error):
        await client.status()
    # The status is open, so the token is not sent with it.
    assert "Authorization" not in (aioclient_mock.mock_calls[0][3] or {})


async def test_timeout(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{URL_BASE}/api/v1/me", exc=TimeoutError)
    client = BinderClient(async_get_clientsession(hass), URL_BASE, "secret")
    with pytest.raises(BinderConnectionError):
        await client.me()


async def test_pages(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    jobs = f"{URL_BASE}/api/v1/jobs?spaceId=s&status=waiting&limit=100"
    aioclient_mock.get(f"{jobs}&cursor=next", json={"items": [2]})
    aioclient_mock.get(jobs, json={"items": [1], "nextCursor": "next"})
    client = BinderClient(async_get_clientsession(hass), URL_BASE, "secret")
    assert await client.jobs("s", "waiting") == [1, 2]
