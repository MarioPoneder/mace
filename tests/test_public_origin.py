"""A trusted HTTPS reverse proxy (for example `tailscale serve`) in front of the loopback service."""

import base64
import hashlib
import sys
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from mace import cli
from mace.api import create_app
from mace.errors import MaceError
from mace.oauth import READ
from mace.origins import public_origin

PUBLIC = "https://studio.tail8b13d1.ts.net"
PUBLIC_HOST = "studio.tail8b13d1.ts.net"
LOCAL = "http://127.0.0.1:7820"
CALLBACK = "http://127.0.0.1:9876/callback"
VERIFIER = "test-verifier-with-enough-entropy-for-the-PKCE-format-check-123"
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")


@pytest.mark.parametrize(
    "value,expected",
    [
        (PUBLIC, (PUBLIC, PUBLIC_HOST)),
        (PUBLIC + "/", (PUBLIC, PUBLIC_HOST)),
        ("HTTPS://Studio.Tail8b13d1.TS.net:443", (PUBLIC, PUBLIC_HOST)),
        (PUBLIC + ":8443", (PUBLIC + ":8443", PUBLIC_HOST + ":8443")),
        ("https://studio", ("https://studio", "studio")),
    ],
)
def test_public_origin_is_normalized(value, expected):
    assert public_origin(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "http://studio.tail8b13d1.ts.net",
        "studio.tail8b13d1.ts.net",
        PUBLIC + "/mcp",
        PUBLIC + "/?x=1",
        PUBLIC + "?",
        PUBLIC + "#top",
        "https://user:pass@studio.tail8b13d1.ts.net",
        "https://user@studio.tail8b13d1.ts.net",
        "https://100.101.102.103",
        "https://[fd7a:115c:a1e0::1]",
        "https://*.tail8b13d1.ts.net",
        "https://studio.tail8b13d1.ts.net:0",
        "https://studio.tail8b13d1.ts.net:99999",
        "https://localhost",
        "https://app.localhost",
        "https://-bad.ts.net",
        "https://studio..ts.net",
        "https://studio.ts.net.",
        "https://stüdio.ts.net",
        "https://studio.ts.net\\@evil.test",
        "https:///",
        "",
    ],
)
def test_public_origin_rejects_anything_but_one_exact_https_host(value):
    with pytest.raises(ValueError):
        public_origin(value)


@pytest.mark.parametrize("value", ["http://studio.example", PUBLIC + "/path", "https://10.0.0.1"])
def test_cli_rejects_invalid_public_origin(monkeypatch, tmp_path, capsys, value):
    monkeypatch.setattr(
        sys, "argv", ["mace", "serve", "--data-dir", str(tmp_path / "data"), "--public-origin", value]
    )
    with pytest.raises(SystemExit) as exit:
        cli.main()
    assert exit.value.code == 2
    assert "public origin" in capsys.readouterr().err


def test_cli_passes_the_normalized_origin(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(
        sys,
        "argv",
        ["mace", "serve", "--data-dir", str(tmp_path / "data"), "--public-origin", PUBLIC + ":443/"],
    )
    monkeypatch.setattr("mace.api.create_app", lambda *a, **k: seen.update(k))
    monkeypatch.setattr("uvicorn.run", lambda app, **k: seen.update(uvicorn=k))
    cli.main()
    assert seen["public_origin"] == PUBLIC
    assert seen["uvicorn"]["host"] == "127.0.0.1" and seen["uvicorn"]["proxy_headers"] is False


def test_create_app_rejects_an_invalid_public_origin(tmp_path):
    with pytest.raises(MaceError, match="https"):
        create_app(tmp_path / "app", start_workers=False, public_origin="http://studio.example")


def test_without_the_flag_the_public_host_is_refused(client):
    refused = client.get("/", headers={"Host": PUBLIC_HOST, "Origin": PUBLIC})
    assert refused.status_code == 403
    assert refused.json()["error"]["message"] == "Unrecognized local Host."
    metadata = client.get("/.well-known/oauth-authorization-server").json()
    assert metadata["issuer"] == LOCAL + "/"


def pair(client, app):
    response = client.post("/api/pair", json={"code": app.state.credentials.pairing_code})
    assert response.status_code == 200, response.text
    client.headers["X-Mace-CSRF"] = response.json()["csrf"]
    return response


@pytest.fixture
def app(tmp_path):
    return create_app(tmp_path / "app", start_workers=False, public_origin=PUBLIC)


@pytest.fixture
def public(app):
    with TestClient(app, base_url=PUBLIC) as c:
        c.headers["Origin"] = PUBLIC
        yield c


@pytest.fixture
def local(app, public):
    # Shares the running app with `public`; separate cookie jars, like separate browsers.
    c = TestClient(app, base_url=LOCAL)
    c.headers["Origin"] = LOCAL
    return c


def test_public_origin_serves_the_workspace_with_the_same_protections(public, app):
    assert public.get("/api/health", headers={"Origin": ""}).status_code == 200
    assert public.get("/api/projects").status_code == 401
    pair(public, app)
    assert public.post("/api/projects", json={"name": "Remote"}).status_code == 200
    assert public.post("/api/projects", json={"name": "X"}, headers={"X-Mace-CSRF": "bad"}).status_code == 403
    # Origin must be the one that belongs to the Host: no cross-pairing in either direction.
    for headers in (
        {"Origin": "http://" + PUBLIC_HOST},
        {"Origin": LOCAL},
        {"Origin": PUBLIC + ":8443"},
        {"Origin": "https://evil.test"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
    ):
        assert public.post("/api/projects", json={"name": "X"}, headers=headers).status_code == 403, headers
    assert public.get("/api/projects", headers={"Host": "other.tail8b13d1.ts.net"}).status_code == 403
    assert public.get("/api/projects", headers={"Host": PUBLIC_HOST + ":443"}).status_code == 403
    mutation = public.post("/api/projects", json={"name": "X"}, headers={"Origin": ""})
    assert mutation.status_code == 403


def test_loopback_keeps_working_and_refuses_the_public_origin(local, app):
    assert local.get("/api/health").status_code == 200
    pair(local, app)
    assert local.post("/api/projects", json={"name": "Local"}).status_code == 200
    assert local.post("/api/projects", json={"name": "X"}, headers={"Origin": PUBLIC}).status_code == 403
    assert local.get("/api/projects", headers={"Host": "evil.test:7820"}).status_code == 403


def test_session_cookie_is_secure_only_on_the_public_origin(public, local, app):
    for client, secure in ((public, True), (local, False)):
        cookie = pair(client, app).headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=strict" in cookie
        assert ("; secure" in cookie) == secure, cookie
        renewed = client.get("/api/session").headers["set-cookie"].lower()
        assert ("; secure" in renewed) == secure
        app.state.credentials.new_pairing_code()
    cleared = public.post("/api/logout").headers["set-cookie"].lower()
    assert "mace_session=" in cleared and "; secure" in cleared


def mcp(client, token, host=None, origin=None):
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2025-11-25",
    }
    if host:
        headers["Host"] = host
    if origin is not None:
        headers["Origin"] = origin
    return client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_projects"}},
    )


def test_mcp_through_the_public_host(public, local, app):
    pair(public, app)
    token = public.post("/api/clients", json={"label": "Phone agent"}).json()["token"]
    result = mcp(public, token, origin="")
    assert result.status_code == 200, result.text
    assert not result.json()["result"].get("isError")
    # The same manual token keeps working on loopback.
    assert mcp(local, token, origin="").status_code == 200
    for host, origin in (
        ("evil.test", ""),
        ("other.tail8b13d1.ts.net", ""),
        (PUBLIC_HOST, LOCAL),
        (PUBLIC_HOST, "http://" + PUBLIC_HOST),
    ):
        assert mcp(public, token, host, origin).status_code == 403, (host, origin)
    challenge = public.post("/mcp", json={}, headers={"Origin": ""})
    assert challenge.status_code == 401
    assert (
        f'resource_metadata="{PUBLIC}/.well-known/oauth-protected-resource/mcp"'
        in (challenge.headers["www-authenticate"])
    )


def test_oauth_uses_the_public_origin_canonically(public, local, app):
    for client in (public, local):
        metadata = client.get("/.well-known/oauth-authorization-server").json()
        assert metadata["issuer"] == PUBLIC + "/"
        assert metadata["authorization_endpoint"] == PUBLIC + "/authorize"
        assert metadata["token_endpoint"] == PUBLIC + "/token"
        resource = client.get("/.well-known/oauth-protected-resource/mcp").json()
        assert resource["resource"] == PUBLIC + "/mcp"
        assert resource["authorization_servers"] == [PUBLIC + "/"]
    pair(public, app)
    registered = public.post(
        "/register",
        json={
            "client_name": "Remote agent",
            "redirect_uris": [CALLBACK],
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
        },
    ).json()
    params = {
        "client_id": registered["client_id"],
        "redirect_uri": CALLBACK,
        "response_type": "code",
        "code_challenge": CHALLENGE,
        "code_challenge_method": "S256",
        "state": "s",
        "resource": PUBLIC + "/mcp",
        "scope": READ,
    }
    wrong = public.get("/authorize", params={**params, "resource": LOCAL + "/mcp"}, follow_redirects=False)
    assert parse_qs(urlsplit(wrong.headers["location"]).query)["error"] == ["invalid_target"]
    started = public.get("/authorize", params=params, follow_redirects=False)
    assert started.headers["location"].startswith(PUBLIC + "/?oauth_request=")
    request_id = parse_qs(urlsplit(started.headers["location"]).query)["oauth_request"][0]
    approved = public.post("/api/oauth/requests/" + request_id, json={"allow": True}).json()
    query = parse_qs(urlsplit(approved["redirect_uri"]).query)
    assert query["iss"] == [PUBLIC + "/"]
    tokens = public.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "client_id": registered["client_id"],
            "code": query["code"][0],
            "redirect_uri": CALLBACK,
            "code_verifier": VERIFIER,
            "resource": PUBLIC + "/mcp",
        },
    ).json()
    assert mcp(public, tokens["access_token"], origin="").status_code == 200


def test_grants_for_the_loopback_resource_need_new_approval(tmp_path):
    """A token is accepted only for the resource it was issued for; adding the flag is a move."""
    data = tmp_path / "moved"
    before = create_app(data, start_workers=False)
    with TestClient(before, base_url=LOCAL) as client:
        client.headers["Origin"] = LOCAL
        pair(client, before)
        registered = client.post(
            "/register",
            json={
                "client_name": "Local agent",
                "redirect_uris": [CALLBACK],
                "token_endpoint_auth_method": "none",
                "grant_types": ["authorization_code"],
                "response_types": ["code"],
            },
        ).json()
        started = client.get(
            "/authorize",
            params={
                "client_id": registered["client_id"],
                "redirect_uri": CALLBACK,
                "response_type": "code",
                "code_challenge": CHALLENGE,
                "code_challenge_method": "S256",
                "resource": LOCAL + "/mcp",
                "scope": READ,
            },
            follow_redirects=False,
        )
        request_id = parse_qs(urlsplit(started.headers["location"]).query)["oauth_request"][0]
        approved = client.post("/api/oauth/requests/" + request_id, json={"allow": True}).json()
        code = parse_qs(urlsplit(approved["redirect_uri"]).query)["code"][0]
        access = client.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "client_id": registered["client_id"],
                "code": code,
                "redirect_uri": CALLBACK,
                "code_verifier": VERIFIER,
                "resource": LOCAL + "/mcp",
            },
        ).json()["access_token"]
        manual = client.post("/api/clients", json={"label": "Manual"}).json()["token"]
        assert mcp(client, access, origin="").status_code == 200
    after = create_app(data, start_workers=False, public_origin=PUBLIC)
    with TestClient(after, base_url=PUBLIC) as client:
        assert mcp(client, access).status_code == 401
        assert mcp(client, manual).status_code == 200
