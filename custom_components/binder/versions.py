"""Whether the server's API fits."""

from __future__ import annotations

from awesomeversion import AwesomeVersion, AwesomeVersionException

from .const import MIN_API_VERSION


def is_supported(api_version: str) -> bool:
    """Tell whether the server has the API that is needed, in the same major."""
    try:
        version = AwesomeVersion(api_version)
        needed = AwesomeVersion(MIN_API_VERSION)
        return version.major == needed.major and version >= needed
    except AwesomeVersionException:
        return False
