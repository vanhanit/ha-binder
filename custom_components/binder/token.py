"""Tell in time that the token ends."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from .api.models import Me
from .const import DOMAIN, TOKEN_WARNING

if TYPE_CHECKING:
    from . import BinderConfigEntry


def token_issue(entry: BinderConfigEntry) -> str:
    """Name the repair issue of an entry."""
    return f"token_ends_{entry.entry_id}"


@callback
def warn_before_token_ends(
    hass: HomeAssistant, entry: BinderConfigEntry, me: Me
) -> None:
    """Make a repair issue when the token ends soon, and remove it when it does not."""
    ends = dt_util.parse_datetime(me.get("client", {}).get("expiresAt", ""))
    if ends is None or ends - dt_util.utcnow() > TOKEN_WARNING:
        ir.async_delete_issue(hass, DOMAIN, token_issue(entry))
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        token_issue(entry),
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="token_ends",
        translation_placeholders={
            "name": entry.title,
            "date": dt_util.as_local(ends).date().isoformat(),
        },
    )
