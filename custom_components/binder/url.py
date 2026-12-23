"""The address of the server: HTTPS, except inside the home."""

from __future__ import annotations

from ipaddress import ip_address

from yarl import URL

LOCAL_SUFFIXES = (".local", ".lan", ".home.arpa", ".internal", ".localhost")


def normalize_url(text: str) -> str | None:
    """Return the address without a trailing slash, or None when it is not one."""
    text = text.strip()
    if "://" not in text:
        text = f"https://{text}"
    try:
        url = URL(text)
        _ = url.port
    except ValueError:
        return None
    if url.scheme not in ("http", "https") or not url.host or url.user or url.password:
        return None
    path = url.path.rstrip("/").removesuffix("/api/v1")
    return str(url.origin()) + path


def is_local(url: str) -> bool:
    """Tell whether the host can only be reached from the home network."""
    host = URL(url).host or ""
    try:
        address = ip_address(host)
    except ValueError:
        return "." not in host or host.endswith(LOCAL_SUFFIXES)
    return address.is_private or address.is_loopback or address.is_link_local


def is_insecure(url: str) -> bool:
    """Tell whether the token would be sent without encryption."""
    return URL(url).scheme == "http"
