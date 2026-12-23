"""Errors of the client as errors that Home Assistant can show."""

from __future__ import annotations

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .client import BinderApiError, BinderAuthError, BinderError
from .const import DOMAIN


def translate(error: BinderError) -> HomeAssistantError:
    """Return what to raise instead."""
    if isinstance(error, BinderAuthError):
        return HomeAssistantError(
            translation_domain=DOMAIN, translation_key="invalid_auth"
        )
    if not isinstance(error, BinderApiError):
        return HomeAssistantError(
            translation_domain=DOMAIN, translation_key="cannot_connect"
        )
    if error.code in ("propose_only", "forbidden"):
        return ServiceValidationError(
            translation_domain=DOMAIN, translation_key=error.code
        )
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="refused",
        translation_placeholders={"detail": error.detail or str(error.status)},
    )
