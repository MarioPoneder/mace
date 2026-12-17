import asyncio
import http.server
import threading

import pytest

import mace.fetch as fetch
from mace.errors import MaceError
from mace.fetch import validate_url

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
