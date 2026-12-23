"""Constants of the Binder integration."""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Final

DOMAIN: Final = "binder"
LOGGER = logging.getLogger(__package__)

# The oldest API that has everything used here, such as when the token ends.
MIN_API_VERSION: Final = "1.7.0"

CONF_SPACES: Final = "spaces"

STATUS_INTERVAL: Final = timedelta(minutes=5)
CALENDAR_INTERVAL: Final = timedelta(minutes=15)
FIGURES_INTERVAL: Final = timedelta(hours=1)

# How far ahead reminders and calendar items are read.
REMINDER_DAYS: Final = 400
CALENDAR_DAYS: Final = 60
# The most days the API gives in one call to /calendar.
CALENDAR_MAX_DAYS: Final = 400

# Binder counts all money in euro. The API has no field for the currency.
CURRENCY: Final = "EUR"

EVENT_REMINDER_DUE: Final = "binder_reminder_due"

# Long enough to make a new token before the old one ends.
TOKEN_WARNING: Final = timedelta(days=14)
