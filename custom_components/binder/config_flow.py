"""Set up Binder with an address and a token."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

from .client import BinderAuthError, BinderClient, BinderError
from .const import CONF_SPACES, DOMAIN, LOGGER, MIN_API_VERSION
from .url import is_insecure, is_local, normalize_url
from .versions import is_supported

TOKEN_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
URL_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.URL))


@dataclass
class Checked:
    """What the server told about an address and a token."""

    person_id: str
    spaces: dict[str, str]


class BinderConfigFlow(ConfigFlow, domain=DOMAIN):
    """Ask for the address, the token and the spaces."""

    VERSION = 1

    def __init__(self) -> None:
        """Start empty."""
        self._url = ""
        self._token = ""
        self._checked: Checked | None = None
        self._placeholders: dict[str, str] = {
            "required": MIN_API_VERSION,
            "example": "https://binder.example.com",
        }

    async def _check(self, url: str, token: str) -> str | None:
        """Ask the server. Return the key of what is wrong, if anything is."""
        client = BinderClient(async_get_clientsession(self.hass), url, token)
        try:
            status = await client.status()
            if not is_supported(status["apiVersion"]):
                self._placeholders["found"] = status["apiVersion"]
                return "api_too_old"
            me = await client.me()
            spaces = await client.spaces()
        except BinderAuthError:
            return "invalid_auth"
        except BinderError:
            return "cannot_connect"
        except Exception:
            LOGGER.exception("Unexpected error while checking the server")
            return "unknown"
        if not spaces:
            return "no_spaces"
        self._checked = Checked(me["id"], {s["id"]: s["name"] for s in spaces})
        return None

    def _url_error(self, text: str) -> str | None:
        if (url := normalize_url(text)) is None:
            return "invalid_url"
        if is_insecure(url) and not is_local(url):
            return "https_required"
        self._url = url
        return None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the address and the token."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if error := self._url_error(user_input[CONF_URL]):
                errors[CONF_URL] = error
            else:
                self._token = user_input[CONF_TOKEN].strip()
                if is_insecure(self._url):
                    return await self.async_step_insecure()
                if error := await self._check(self._url, self._token):
                    errors["base"] = error
                else:
                    return await self._after_check()
        return self._address_form("user", errors, user_input)

    def _address_form(
        self,
        step_id: str,
        errors: dict[str, str],
        user_input: Mapping[str, Any] | None,
        *,
        token_needed: bool = True,
    ) -> ConfigFlowResult:
        token = vol.Required if token_needed else vol.Optional
        schema = vol.Schema(
            {
                vol.Required(CONF_URL): URL_SELECTOR,
                token(CONF_TOKEN): TOKEN_SELECTOR,
            }
        )
        suggested = {CONF_URL: (user_input or {}).get(CONF_URL)}
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
            description_placeholders=self._placeholders,
        )

    async def async_step_insecure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Warn before the token is sent without encryption."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if error := await self._check(self._url, self._token):
                errors["base"] = error
            else:
                return await self._after_check()
        return self.async_show_form(
            step_id="insecure",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders=self._placeholders,
        )

    async def _after_check(self) -> ConfigFlowResult:
        assert self._checked is not None
        await self.async_set_unique_id(self._checked.person_id)
        if self.source == "reconfigure":
            self._abort_if_unique_id_mismatch(reason="wrong_account")
        else:
            self._abort_if_unique_id_configured()
        return await self.async_step_spaces()

    async def async_step_spaces(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose among the spaces that the token gives."""
        assert self._checked is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            if not user_input[CONF_SPACES]:
                errors[CONF_SPACES] = "choose_space"
            else:
                data = {
                    CONF_URL: self._url,
                    CONF_TOKEN: self._token,
                    CONF_SPACES: user_input[CONF_SPACES],
                }
                if self.source == "reconfigure":
                    return self.async_update_reload_and_abort(
                        self._get_reconfigure_entry(), data=data
                    )
                return self.async_create_entry(title="Binder", data=data)

        selected = list(self._checked.spaces)
        if self.source == "reconfigure":
            before = self._get_reconfigure_entry().data[CONF_SPACES]
            selected = [space for space in before if space in self._checked.spaces]
        schema = vol.Schema(
            {
                vol.Required(CONF_SPACES, default=selected): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(value=key, label=name)
                            for key, name in self._checked.spaces.items()
                        ],
                        multiple=True,
                    )
                )
            }
        )
        return self.async_show_form(step_id="spaces", data_schema=schema, errors=errors)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start again when the token ends or is revoked."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new token."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            token = user_input[CONF_TOKEN].strip()
            if error := await self._check(entry.data[CONF_URL], token):
                errors["base"] = error
            else:
                assert self._checked is not None
                await self.async_set_unique_id(self._checked.person_id)
                self._abort_if_unique_id_mismatch(reason="wrong_account")
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_TOKEN: token}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_TOKEN): TOKEN_SELECTOR}),
            errors=errors,
            description_placeholders=self._placeholders,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the address, the token or the spaces."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            if error := self._url_error(user_input[CONF_URL]):
                errors[CONF_URL] = error
            else:
                token = user_input.get(CONF_TOKEN, "").strip()
                if not token and self._url != entry.data[CONF_URL]:
                    # A stored token is only sent to the address it was given for.
                    errors[CONF_TOKEN] = "token_required"
                else:
                    self._token = token or entry.data[CONF_TOKEN]
                    if is_insecure(self._url) and self._url != entry.data[CONF_URL]:
                        return await self.async_step_insecure()
                    if error := await self._check(self._url, self._token):
                        errors["base"] = error
                    else:
                        return await self._after_check()
        return self._address_form(
            "reconfigure", errors, user_input or entry.data, token_needed=False
        )
