"""Bounds on what a request may make the service read or compute."""

import pytest

from mace.errors import MaceError
from mace.store import MAX_QUERY

MCP = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-11-25"}


def test_pairing_request_is_bounded_before_authentication(client):
    """Every local process can post to /api/pair. The general limit of 257 MiB applied to it."""
    client.cookies.clear()
    body = b'{"code":"' + b"A" * (100 * 1024) + b'"}'
    answer = client.post("/api/pair", content=body, headers={"Content-Type": "application/json"})
    assert answer.status_code == 413, answer.text
    assert client.post("/api/pair", json={"code": "wrong"}).status_code == 401


def test_context_refuses_a_query_above_its_budget_before_any_work(store, project, markdown, monkeypatch):
    """A read-only client sent a query of 24 MiB and held the project lock for 100 seconds."""
    store.write_page(project, "concepts/launch", markdown, None, create=True)
    monkeypatch.setattr(store, "search", lambda *a, **k: pytest.fail("searched for an oversized query"))
    monkeypatch.setattr(store, "read_page", lambda *a, **k: pytest.fail("read a page for an oversized query"))
    for query, budget in (("staging " * 100, 512), ("x" * (8 * 1024 * 1024), 32000)):
        with pytest.raises(MaceError) as error:
            store.context(project, query, budget)
        assert error.value.code == "LIMIT_EXCEEDED"


def test_search_query_is_bounded(store, project, markdown):
    store.write_page(project, "concepts/launch", markdown, None, create=True)
    with pytest.raises(MaceError) as error:
        store.search(project, "staging " + "x" * MAX_QUERY)
    assert error.value.code == "LIMIT_EXCEEDED"
    longest = "staging " + "x" * (MAX_QUERY - 8)
    assert store.search(project, longest)["items"][0]["concept_id"] == "concepts/launch"
    # A query that fits the largest budget still gets an answer.
    context = store.context(project, "staging " + "x" * 30000, 32000)
    assert context["passages"][0]["concept_id"] == "concepts/launch"


def test_read_only_connection_cannot_send_a_large_mcp_request(client):
    project = client.post("/api/projects", json={"name": "Limits"}).json()["id"]
    reader = client.post("/api/clients", json={"label": "Reader"}).json()["token"]
    writer = client.post("/api/clients", json={"label": "Writer", "writable": True}).json()["token"]

    def call(token, name, arguments):
        return client.post(
            "/mcp",
            headers={**MCP, "Authorization": "Bearer " + token, "Mcp-Method": "tools/call"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
        )

    large = "x" * (2 * 1024 * 1024)
    refused = call(reader, "search", {"project_id": project, "query": large})
    assert refused.status_code == 413, refused.text
    small = call(reader, "search", {"project_id": project, "query": "staging"})
    assert small.status_code == 200 and not small.json()["result"].get("isError"), small.text
    queued = call(
        writer,
        "ingest_text",
        {"project_id": project, "title": "Large note", "text": large, "idempotency_key": "large"},
    )
    assert queued.status_code == 200 and not queued.json()["result"].get("isError"), queued.text
