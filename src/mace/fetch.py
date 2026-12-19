import asyncio
import errno
import ipaddress
import re
import socket
from urllib.parse import urljoin, urlsplit

import aiohttp
from aiohttp.abc import AbstractResolver
from yarl import URL

from .errors import MaceError
from .limits import FETCH_SECONDS, MAX_INPUT, REDIRECTS

# IPv6 forms that carry an IPv4 address the host or a translator may deliver to. The
# well-known NAT64 prefix is what DNS64 answers on IPv6-only networks, so its embedded
# address is checked like any other; the others never name a public host in DNS.
NAT64 = ipaddress.ip_network("64:ff9b::/96")
EMBEDDED_IPV4 = [
    ipaddress.ip_network(n) for n in ("64:ff9b:1::/48", "::/96", "::ffff:0:0/96", "::ffff:0:0:0/96")
]

# Blocks that are no public destination: the IANA special-purpose registries for IPv4 and IPv6,
# multicast, and the deprecated site-local range. ipaddress.is_global knows most of them, but
# which ones depends on the release of Python (3.12.3 counts fec0::/10, 3fff::/20, 5f00::/16,
# 100:0:0:1::/64 and 192.88.99.0/24 as global), so they are spelled out.
SPECIAL = tuple(
    ipaddress.ip_network(block)
    for block in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.88.99.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/3",
        "100::/64",
        "100:0:0:1::/64",
        "2001::/23",
        "2001:db8::/32",
        "2002::/16",
        "3fff::/20",
        "5f00::/16",
        "fc00::/7",
        "fe80::/10",
        "fec0::/10",
        "ff00::/8",
    )
)


def _blocked(ip):
    return not ip.is_global or ip.is_multicast or any(ip in block for block in SPECIAL)


def public_ip(address):
    ip = ipaddress.ip_address(address.split("%")[0])
    if ip.version == 4:
        blocked = _blocked(ip)
    elif ip in NAT64:
        blocked = _blocked(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    elif any(ip in net for net in EMBEDDED_IPV4):
        blocked = True
    else:
        embedded = [ip.sixtofour] if ip.sixtofour else list(ip.teredo or ())
        blocked = _blocked(ip) or any(_blocked(e) for e in embedded)
    if blocked:
        raise MaceError("FORBIDDEN", "URLs must resolve only to public internet addresses.", 403)


def validate_url(url):
    try:
        p = urlsplit(url)
        if (
            p.scheme not in ("http", "https")
            or not p.hostname
            or p.username
            or p.password
            or "%" in p.hostname
            or len(url) > 4096
            or p.port not in (None, 80, 443)
        ):
            raise ValueError()
        # The HTTP client parses the URL again and maps the host to ASCII (IDNA, UTS 46): a
        # full-width digit becomes a digit. It connects to an IP literal without the resolver.
        # Judge the host that the client will use, not the spelling in the request.
        host = (URL(url).raw_host or "").rstrip(".").lower()
        try:
            ipaddress.ip_address(host)
        except ValueError:
            # A name whose last label is a number is a legacy IPv4 spelling (2130706433, 127.1,
            # 0x7f.0.0.1). The C library maps it to an address without a DNS lookup.
            if (
                not host
                or re.fullmatch(r"[0-9]+|0x[0-9a-f]*", host.rsplit(".", 1)[-1])
                or host == "localhost"
                or host.endswith((".localhost", ".local"))
            ):
                raise MaceError("FORBIDDEN", "Local destinations are blocked.", 403) from None
        else:
            public_ip(host)
    except ValueError:
        raise MaceError(
            "VALIDATION_ERROR", "Use a public HTTP(S) URL on port 80 or 443, without credentials."
        ) from None
    return p


class PublicResolver(AbstractResolver):
    async def resolve(self, host, port=0, family=socket.AF_INET):
        answers = await asyncio.get_running_loop().getaddrinfo(
            host, port, type=socket.SOCK_STREAM, family=socket.AF_UNSPEC
        )
        result = []
        for af, _, proto, _, addr in answers:
            public_ip(addr[0])
            result.append(
                {
                    "hostname": host,
                    "host": addr[0],
                    "port": port,
                    "family": af,
                    "proto": proto,
                    "flags": socket.AI_NUMERICHOST,
                }
            )
        return result

    async def close(self):
        pass


def public_socket(addr_info):
    """The last check, at the point of use: connect only to a numeric public address."""
    family, kind, proto, _, address = addr_info
    try:
        public_ip(address[0])
    except (MaceError, ValueError):
        raise PermissionError(errno.EACCES, "Destination is not a public internet address.") from None
    return socket.socket(family=family, type=kind, proto=proto)


async def fetch_url(url):
    # The connector uses these exact validated addresses. No second DNS lookup or proxy.
    connector = aiohttp.TCPConnector(
        resolver=PublicResolver(), use_dns_cache=False, socket_factory=public_socket
    )
    try:
        async with (
            asyncio.timeout(FETCH_SECONDS),
            aiohttp.ClientSession(
                connector=connector,
                trust_env=False,
                auto_decompress=False,
                headers={"User-Agent": "MACE/0.1 (local knowledge capture)", "Accept-Encoding": "identity"},
            ) as session,
        ):
            for redirects in range(REDIRECTS + 1):
                validate_url(url)
                async with session.get(url, allow_redirects=False) as response:
                    if response.status in (301, 302, 303, 307, 308):
                        if redirects == REDIRECTS or not response.headers.get("Location"):
                            raise MaceError(
                                "LIMIT_EXCEEDED", "Redirect limit exceeded or redirect has no destination."
                            )
                        url = urljoin(url, response.headers["Location"])
                        continue
                    if response.status != 200:
                        raise MaceError(
                            "FETCH_FAILED",
                            f"Public URL returned HTTP {response.status}. Login-only pages are unsupported.",
                        )
                    if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                        raise MaceError(
                            "UNSUPPORTED_FORMAT",
                            "Server ignored the uncompressed transfer request. Download the document and upload it locally.",
                        )
                    data = bytearray()
                    async for chunk in response.content.iter_chunked(65536):
                        data.extend(chunk)
                        if len(data) > MAX_INPUT:
                            raise MaceError(
                                "LIMIT_EXCEEDED", f"Downloaded content exceeds {MAX_INPUT // 1024**2} MiB."
                            )
                    return (
                        bytes(data),
                        str(response.url),
                        response.headers.get("Content-Type", "").split(";")[0],
                    )
    except (aiohttp.ClientError, TimeoutError, OSError):
        raise MaceError(
            "FETCH_FAILED",
            f"URL could not be fetched within {FETCH_SECONDS} seconds. Check public access and retry.",
        ) from None
