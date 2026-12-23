"""Setting up, signing in again and changing."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.binder.const import DOMAIN

from .conftest import CABIN, HOME, ME, TOKEN, URL_BASE, FakeBinder, setup

INPUT = {"url": "binder.example.com/", "token": f" {TOKEN} "}


async def _start(hass: HomeAssistant, user_input: dict[str, str]) -> Any:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(result["flow_id"], user_input)


async def _go(hass: HomeAssistant, result: Any, user_input: dict[str, Any]) -> Any:
    return await hass.config_entries.flow.async_configure(result["flow_id"], user_input)


async def test_create(hass: HomeAssistant, binder: FakeBinder) -> None:
    result = await _start(hass, INPUT)
    assert result["step_id"] == "spaces"
    result = await _go(hass, result, {"spaces": [HOME]})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"url": URL_BASE, "token": TOKEN, "spaces": [HOME]}
    assert result["result"].unique_id == ME


@pytest.mark.parametrize(
    ("url", "error"),
    [
        ("http://binder.example.com", "https_required"),
        ("ftp://binder.example.com", "invalid_url"),
        ("https://user:pw@binder.example.com", "invalid_url"),
    ],
)
async def test_bad_address(
    hass: HomeAssistant, binder: FakeBinder, url: str, error: str
) -> None:
    result = await _start(hass, {"url": url, "token": TOKEN})
    assert result["errors"] == {"url": error}
    assert not binder.mock.mock_calls


@pytest.mark.parametrize(
    "url", ["http://192.168.1.5:8080", "http://binder.local", "http://binder:8080"]
)
async def test_local_http_warns_before_sending(
    hass: HomeAssistant, binder: FakeBinder, url: str
) -> None:
    result = await _start(hass, {"url": url, "token": TOKEN})
    assert result["step_id"] == "insecure"
    assert not binder.mock.mock_calls
    result = await _go(hass, result, {})
    assert result["step_id"] == "spaces"


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"down": True}, "cannot_connect"),
        ({"token": "other"}, "invalid_auth"),
        ({"api_version": "1.5.9"}, "api_too_old"),
        ({"api_version": "2.0.0"}, "api_too_old"),
        ({"spaces": []}, "no_spaces"),
        ({"fail": {"/me": (500, "internal_error")}}, "cannot_connect"),
    ],
)
async def test_errors_then_recovery(
    hass: HomeAssistant, binder: FakeBinder, change: dict[str, Any], error: str
) -> None:
    before = {key: getattr(binder, key) for key in change}
    for key, value in change.items():
        setattr(binder, key, value)
    result = await _start(hass, INPUT)
    assert result["errors"] == {"base": error}
    for key, value in before.items():
        setattr(binder, key, value)
    result = await _go(hass, result, INPUT)
    assert result["step_id"] == "spaces"
    result = await _go(hass, result, {"spaces": []})
    assert result["errors"] == {"spaces": "choose_space"}


async def test_unknown_error(
    hass: HomeAssistant, binder: FakeBinder, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def boom(_: object) -> None:
        raise RuntimeError

    monkeypatch.setattr("custom_components.binder.client.BinderClient.status", boom)
    result = await _start(hass, INPUT)
    assert result["errors"] == {"base": "unknown"}


async def test_already_set_up(
    hass: HomeAssistant, binder: FakeBinder, entry: MockConfigEntry
) -> None:
    result = await _start(hass, INPUT)
    assert result["reason"] == "already_configured"


async def test_reauth(
    hass: HomeAssistant, binder: FakeBinder, entry: MockConfigEntry
) -> None:
    binder.token = "binder_new"
    await setup(hass, entry)
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["step_id"] == "reauth_confirm"
    result = await _go(hass, flow, {"token": TOKEN})
    assert result["errors"] == {"base": "invalid_auth"}
    result = await _go(hass, result, {"token": "binder_new"})
    assert result["reason"] == "reauth_successful"
    assert entry.data["token"] == "binder_new"


async def test_reauth_as_another_person(
    hass: HomeAssistant, binder: FakeBinder, entry: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(entry, unique_id="someone-else")
    result = await entry.start_reauth_flow(hass)
    result = await _go(hass, result, {"token": TOKEN})
    assert result["reason"] == "wrong_account"


async def test_reconfigure(
    hass: HomeAssistant, binder: FakeBinder, entry: MockConfigEntry
) -> None:
    result = await entry.start_reconfigure_flow(hass)
    result = await _go(hass, result, {"url": "https://other.example.com"})
    assert result["errors"] == {"token": "token_required"}
    result = await _go(hass, result, {"url": "http://example.com"})
    assert result["errors"] == {"url": "https_required"}
    binder.down = True
    result = await _go(hass, result, {"url": URL_BASE})
    assert result["errors"] == {"base": "cannot_connect"}
    binder.down = False
    result = await _go(hass, result, {"url": URL_BASE})
    assert result["step_id"] == "spaces"
    result = await _go(hass, result, {"spaces": [CABIN]})
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {"url": URL_BASE, "token": TOKEN, "spaces": [CABIN]}


async def test_reconfigure_to_local_http(
    hass: HomeAssistant, binder: FakeBinder, entry: MockConfigEntry
) -> None:
    result = await entry.start_reconfigure_flow(hass)
    result = await _go(hass, result, {"url": "http://binder.lan", "token": TOKEN})
    assert result["step_id"] == "insecure"
    binder.down = True
    result = await _go(hass, result, {})
    assert result["errors"] == {"base": "cannot_connect"}
