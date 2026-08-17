import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit, urlunsplit


def is_forbidden_address(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    return any(
        (
            ip.is_private,
            ip.is_loopback,
            ip.is_link_local,
            ip.is_multicast,
            ip.is_reserved,
            ip.is_unspecified,
        )
    )


def canonicalize_url(url: str) -> str:
    parsed = urlsplit(url.strip())
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError("Only HTTP and HTTPS URLs are allowed")
    if parsed.username or parsed.password:
        raise ValueError("Credentials in URLs are not allowed")
    hostname = parsed.hostname
    if not hostname:
        raise ValueError("URL hostname is missing")
    try:
        hostname = hostname.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise ValueError("URL hostname is invalid") from exc
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("URL contains an invalid port") from exc
    scheme = parsed.scheme.lower()
    display_hostname = f"[{hostname}]" if ":" in hostname else hostname
    if (
        port is None
        or scheme == "http" and port == 80
        or scheme == "https" and port == 443
    ):
        netloc = display_hostname
    else:
        netloc = f"{display_hostname}:{port}"
    return urlunsplit(
        (scheme, netloc, parsed.path or "/", parsed.query, "")
    )


async def validate_public_url(url: str) -> str:
    canonical_url = canonicalize_url(url)
    parsed = urlsplit(canonical_url)
    effective_port = parsed.port or (443 if parsed.scheme == "https" else 80)
    loop = asyncio.get_running_loop()
    try:
        records = await loop.getaddrinfo(
            parsed.hostname, effective_port, type=socket.SOCK_STREAM
        )
    except socket.gaierror as exc:
        raise ValueError("URL hostname could not be resolved") from exc
    addresses = {record[4][0] for record in records}
    if not addresses:
        raise ValueError("URL hostname returned no addresses")
    if any(is_forbidden_address(address) for address in addresses):
        raise ValueError("URL resolves to a forbidden address")
    return canonical_url
