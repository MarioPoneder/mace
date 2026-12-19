import asyncio
import http.server
import threading

import pytest

import mace.fetch as fetch
from mace.errors import MaceError
from mace.fetch import public_ip, validate_url

# Spellings of 127.0.0.1 that are not ASCII. The HTTP client maps them to ASCII (IDNA, UTS 46)
# before it connects. Built from code points, so this file holds no look-alike characters.
FULLWIDTH = ".".join("".join(chr(0xFF10 + int(d)) for d in part) for part in "127.0.0.1".split("."))
ONE_FULLWIDTH_DIGIT = "127.0.0." + chr(0xFF11)
IDEOGRAPHIC_STOPS = "127.0.0.1".replace(".", chr(0x3002))
CIRCLED_DIGITS = chr(0x2460) + chr(0x2461) + chr(0x2466) + ".0.0.1"
FULLWIDTH_LOCALHOST = "".join(chr(0xFF00 + ord(c) - 0x20) for c in "localhost")


@pytest.mark.parametrize(
    "host",
    [
        FULLWIDTH,
        ONE_FULLWIDTH_DIGIT,
        IDEOGRAPHIC_STOPS,
        CIRCLED_DIGITS,
        FULLWIDTH_LOCALHOST,
        "169.254.169." + chr(0xFF12) + "54",
        # Legacy IPv4 spellings that the C library resolves without DNS.
        "2130706433",
        "127.1",
        "0177.0.0.1",
        "0x7f.0.0.1",
        "0x7f000001",
        "127.0.0.1.",
        "localhost.",
        "LOCALHOST",
    ],
)
def test_host_spellings_of_local_addresses_are_refused(host):
    with pytest.raises(MaceError) as error:
        validate_url(f"http://{host}/latest/meta-data")
    assert error.value.code == "FORBIDDEN"


@pytest.mark.parametrize(
    "url", ["https://example.com/a", "http://8.8.8.8/", "https://[2001:4860:4860::8888]/"]
)
def test_public_urls_stay_valid(url):
    validate_url(url)


@pytest.mark.parametrize(
    "address",
    [
        "::127.0.0.1",  # IPv4-compatible
        "::8.8.8.8",
        "64:ff9b::7f00:1",  # NAT64 of 127.0.0.1
        "64:ff9b::a9fe:a9fe",  # NAT64 of 169.254.169.254
        "64:ff9b::c0a8:101",  # NAT64 of 192.168.1.1
        "2002:7f00:1::",  # 6to4 of 127.0.0.1
        "2002:c0a8:101::1",  # 6to4 of 192.168.1.1
    ],
)
def test_ipv4_destinations_inside_ipv6_addresses(address):
    with pytest.raises(MaceError):
        public_ip(address)


@pytest.mark.parametrize(
    "address", ["8.8.8.8", "1.1.1.1", "2001:4860:4860::8888", "2606:4700::1111", "64:ff9b::808:808"]
)
def test_public_addresses_are_allowed(address):
    public_ip(address)


@pytest.mark.parametrize(
    "address",
    [
        "fec0::1",  # Site-local, deprecated. ipaddress counts it as global.
        "3fff::1",  # Documentation.
        "5f00::1",  # Segment routing identifiers.
        "100:0:0:1::1",  # Dummy prefix.
        "64:ff9b:1::1",  # Local-use NAT64.
        "2001::1",  # Teredo.
        "2001:20::1",  # ORCHIDv2. The registry calls it globally reachable; it is no web host.
        "2002:808:808::1",  # 6to4, deprecated, also around a public IPv4 address.
        "192.0.0.9",  # IETF protocol assignments.
        "192.0.0.100",
        "192.88.99.1",  # Deprecated 6to4 relay.
        "198.18.0.1",
        "100.64.0.1",
        "240.0.0.1",
        "255.255.255.255",
        "ff02::1",
        "64:ff9b::c000:9",  # NAT64 of 192.0.0.9.
    ],
)
def test_special_purpose_addresses_are_refused_on_every_python_release(address):
    """Which of these ipaddress.is_global refuses depends on the release of Python."""
    with pytest.raises(MaceError):
        public_ip(address)


def test_site_local_literal_is_refused():
    with pytest.raises(MaceError) as error:
        validate_url("http://[fec0::1]/")
    assert error.value.code == "FORBIDDEN"


async def test_fetch_never_connects_to_a_normalised_loopback_host(monkeypatch):
    attempts = []

    async def connect(sock, address):
        attempts.append(address)
        raise ConnectionRefusedError()

    monkeypatch.setattr(asyncio.get_running_loop(), "sock_connect", connect)
    with pytest.raises(MaceError) as error:
        await fetch.fetch_url(f"http://{ONE_FULLWIDTH_DIGIT}/")
    assert error.value.code == "FORBIDDEN"
    assert attempts == []


async def test_connection_to_a_private_address_is_refused_at_connect_time(monkeypatch):
    """The connector refuses a private destination even when URL validation let it pass."""
    requests = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", "7")
            self.end_headers()
            self.wfile.write(b"private")

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setattr(fetch, "validate_url", lambda url: None)
        with pytest.raises(MaceError) as error:
            await fetch.fetch_url(f"http://127.0.0.1:{server.server_port}/secret")
        assert error.value.code == "FETCH_FAILED"
        assert requests == []
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
