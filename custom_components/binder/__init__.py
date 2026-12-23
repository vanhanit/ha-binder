"""Binder: family records in Home Assistant."""

from __future__ import annotations

import asyncio

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_TOKEN, CONF_URL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryError,
    ConfigEntryNotReady,
)
from homeassistant.helpers import config_validation as cv, issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .client import BinderAuthError, BinderClient, BinderError
from .const import DOMAIN, MIN_API_VERSION
from .coordinator import (
    BinderRuntime,
    CalendarCoordinator,
    FiguresCoordinator,
    StatusCoordinator,
)
from .events import async_setup_events
from .memory import Memory
from .services import async_setup_services
from .token import token_issue
from .versions import is_supported

PLATFORMS = [Platform.BINARY_SENSOR, Platform.CALENDAR, Platform.SENSOR, Platform.TODO]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type BinderConfigEntry = ConfigEntry[BinderRuntime]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: BinderConfigEntry) -> bool:
    """Check that the server fits, then read from it."""
    client = BinderClient(
        async_get_clientsession(hass), entry.data[CONF_URL], entry.data[CONF_TOKEN]
    )
    try:
        versions = await client.status()
        if not is_supported(versions["apiVersion"]):
            raise ConfigEntryError(
                translation_domain=DOMAIN,
                translation_key="api_too_old",
                translation_placeholders={
                    "found": versions["apiVersion"],
                    "required": MIN_API_VERSION,
                },
            )
        me = await client.me()
    except BinderAuthError as error:
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="invalid_auth"
        ) from error
    except BinderError as error:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key="cannot_connect"
        ) from error

    memory = Memory(hass, entry.entry_id)
    await memory.load()
    status = StatusCoordinator(hass, entry, client)
    await status.async_config_entry_first_refresh()
    calendar = CalendarCoordinator(hass, entry, client, status)
    figures = FiguresCoordinator(hass, entry, client, status, me)
    # These two may fail without keeping the rest away.
    await calendar.async_refresh()
    await figures.async_refresh()

    entry.runtime_data = BinderRuntime(
        client,
        me,
        {key: str(value) for key, value in versions.items()},
        memory,
        status,
        calendar,
        figures,
        asyncio.Lock(),
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    async_setup_events(hass, entry)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: BinderConfigEntry) -> bool:
    """Unload the platforms. The actions stay and say that nothing is loaded."""
    ir.async_delete_issue(hass, DOMAIN, token_issue(entry))
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: BinderConfigEntry) -> None:
    """Forget what was remembered."""
    await Memory(hass, entry.entry_id).remove()
