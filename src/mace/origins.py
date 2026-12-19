"""The origins a browser or agent may use to reach the loopback service."""

import ipaddress
import re
from urllib.parse import urlsplit

LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def public_origin(value):
    """Validate a trusted HTTPS reverse-proxy origin. Returns (origin, expected Host header).

    Only an exact DNS name is accepted: no IP literal, wildcard, path, query, fragment or
    credentials, so the one added Host cannot widen DNS rebinding protection."""
    if not isinstance(value, str) or not value.isascii() or not value.isprintable() or " " in value:
        raise ValueError("Use an ASCII https:// origin, such as https://studio.example.ts.net.")
    if "\\" in value or "?" in value or "#" in value:
        raise ValueError("The public origin cannot have a query or fragment.")
    url = urlsplit(value)
    if url.scheme.lower() != "https":
        raise ValueError("The public origin must use https://.")
    if "@" in url.netloc:
        raise ValueError("The public origin cannot contain credentials.")
    if url.path not in ("", "/"):
        raise ValueError("The public origin cannot have a path.")
    host = (url.hostname or "").lower()
    if not host or "[" in url.netloc:
        raise ValueError("The public origin needs a DNS host name.")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError("The public origin must use a DNS name, not an IP address.")
    labels = host.split(".")
    if (
        len(host) > 253
        or not all(LABEL.fullmatch(label) for label in labels)
        or labels[-1].isdigit()
        or host == "localhost"
        or host.endswith(".localhost")
    ):
        raise ValueError("The public origin needs one exact DNS host name, without wildcards.")
    try:
        port = url.port
    except ValueError:
        raise ValueError("The public origin has an invalid port.") from None
    if port == 0:
        raise ValueError("The public origin has an invalid port.")
    authority = host if port in (None, 443) else f"{host}:{port}"
    return "https://" + authority, authority


def allowed_origins(port, public_origin=None, public_host=None):
    """Map each accepted Host header to the only Origin a browser may send with it.

    public_origin and public_host are the normalized pair that public_origin() returns."""
    hosts = [f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"]
    if port == 80:
        hosts += ["127.0.0.1", "localhost", "[::1]"]
    origins = {host: "http://" + host for host in hosts}
    if public_host:
        origins[public_host] = public_origin
    return origins
