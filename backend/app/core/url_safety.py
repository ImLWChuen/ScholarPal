"""SSRF-safe URL validation helpers for admin-supplied and crawled HTTP(S) URLs."""

from __future__ import annotations

import ipaddress
import re
import socket
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

MAX_URL_LENGTH = 2048
_ALLOWED_SCHEMES = frozenset({"http", "https"})
_MULTI_SLASH_RE = re.compile(r"/{2,}")
_TRACKING_QUERY_EXACT = frozenset(
    {
        "fbclid",
        "gclid",
        "dclid",
        "msclkid",
        "mc_cid",
        "mc_eid",
        "ref",
        "source",
        "_ga",
        "_gl",
        "igshid",
    }
)
_BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata.google.internal",
        "metadata",
        "host.docker.internal",
        "gateway.docker.internal",
    }
)
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa")
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")


class UnsafeURLError(ValueError):
    """Raised when a URL fails SSRF or scheme safety validation."""


def _is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped

    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    ):
        return False

    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET:
        return False

    return True


def _validate_hostname(
    hostname: str,
    *,
    resolve_dns: bool = True,
    fail_on_dns_error: bool = False,
) -> None:
    normalized = hostname.strip().lower().rstrip(".")
    if not normalized:
        raise UnsafeURLError("URL must include a valid hostname.")

    if normalized in _BLOCKED_HOSTNAMES or any(
        normalized.endswith(suffix) for suffix in _BLOCKED_SUFFIXES
    ):
        raise UnsafeURLError(f"Hostname '{normalized}' is not permitted.")

    # Literal IPv4 / IPv6 check (also rejects single-token shorthand via ip_address)
    try:
        literal_ip = ipaddress.ip_address(normalized)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if not _is_public_ip(literal_ip):
            raise UnsafeURLError(f"IP address '{normalized}' is not a public routable address.")
        return

    # Reject ambiguous numeric-only hostnames (e.g. integer IP notation like http://2130706433)
    if normalized.isdigit() or normalized.startswith("0x"):
        raise UnsafeURLError("Numeric IP shorthand hostnames are not permitted.")

    if "." not in normalized:
        raise UnsafeURLError("Single-label internal hostnames are not permitted.")

    if resolve_dns:
        try:
            addr_infos = socket.getaddrinfo(normalized, None, type=socket.SOCK_STREAM)
        except OSError as exc:
            if fail_on_dns_error:
                raise UnsafeURLError(f"Could not resolve hostname '{normalized}'.") from exc
            return

        for _family, _socktype, _proto, _canonname, sockaddr in addr_infos:
            resolved_raw = sockaddr[0]
            try:
                resolved_ip = ipaddress.ip_address(resolved_raw)
            except ValueError as exc:
                raise UnsafeURLError(f"Invalid resolved address '{resolved_raw}'.") from exc
            if not _is_public_ip(resolved_ip):
                raise UnsafeURLError(
                    f"Hostname '{normalized}' resolves to non-public address '{resolved_raw}'."
                )


def validate_public_http_url(
    raw_url: str,
    *,
    resolve_dns: bool = True,
    fail_on_dns_error: bool = False,
) -> str:
    """
    Validate that `raw_url` is a clean public HTTP(S) URL safe from SSRF.

    Permits only `http`/`https`, rejects credentials-in-URL, localhost, loopback,
    link-local (`169.254.169.254`), RFC1918/private/CGNAT/reserved IPv4 & IPv6 ranges,
    and checks DNS-resolved target IPs when resolvable.
    """
    if not isinstance(raw_url, str):
        raise UnsafeURLError("URL must be a string.")
    cleaned = raw_url.strip()
    if not cleaned:
        raise UnsafeURLError("URL cannot be empty.")
    if len(cleaned) > MAX_URL_LENGTH:
        raise UnsafeURLError(f"URL exceeds maximum length of {MAX_URL_LENGTH} characters.")
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise UnsafeURLError("URL contains disallowed whitespace or control characters.")

    try:
        parsed = urlsplit(cleaned)
    except ValueError as exc:
        raise UnsafeURLError("Malformed URL.") from exc

    if parsed.scheme.lower() not in _ALLOWED_SCHEMES:
        raise UnsafeURLError(f"URL scheme '{parsed.scheme}' is not permitted; use http or https.")

    if parsed.username is not None or parsed.password is not None:
        raise UnsafeURLError("Credentials in URLs are not permitted.")

    if not parsed.hostname:
        raise UnsafeURLError("URL must include a hostname.")

    # Touch port to ensure malformed port strings raise ValueError
    try:
        _ = parsed.port
    except ValueError as exc:
        raise UnsafeURLError("Invalid port in URL.") from exc

    _validate_hostname(
        parsed.hostname,
        resolve_dns=resolve_dns,
        fail_on_dns_error=fail_on_dns_error,
    )
    return cleaned


def is_safe_public_http_url(raw_url: str, *, resolve_dns: bool = True) -> bool:
    """Boolean wrapper around `validate_public_http_url`."""
    try:
        validate_public_http_url(raw_url, resolve_dns=resolve_dns)
        return True
    except UnsafeURLError:
        return False


def canonicalize_url(raw_url: str) -> str:
    """
    Canonicalize an HTTP(S) URL for deduplication and ingestion:
    - Lowercase scheme and hostname
    - Strip default ports (:80 for http, :443 for https)
    - Strip tracking query parameters (utm_*, fbclid, gclid, etc.) and sort remaining params
    - Collapse duplicate slashes, strip non-root trailing slashes, drop fragments
    """
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return ""
    try:
        parsed = urlsplit(cleaned)
    except ValueError:
        return cleaned

    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES or not parsed.hostname:
        return cleaned

    host = parsed.hostname.lower().rstrip(".")
    try:
        port = parsed.port
    except ValueError:
        return cleaned

    if ":" in host and not host.startswith("["):
        netloc = f"[{host}]"
    else:
        netloc = host
    if port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        netloc = f"{netloc}:{port}"

    path = _MULTI_SLASH_RE.sub("/", parsed.path or "/")
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    elif not path:
        path = "/"

    filtered_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_QUERY_EXACT
    ]
    filtered_params.sort(key=lambda item: (item[0].lower(), item[1]))
    query = urlencode(filtered_params, doseq=True)

    return urlunsplit((scheme, netloc, path, query, ""))
