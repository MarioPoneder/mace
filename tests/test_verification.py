"""The owner verifies pages; any later change makes the verification stale, and agents cannot verify."""

import sqlite3

import pytest
from fastapi.testclient import TestClient
from test_ingestion import FakeProvider
from test_merging import sourced

from mace import okf
from mace.store import Store


def api(client):
    p = client.post("/api/projects", json={"name": "Verification"}).json()["id"]
    return p, f"/api/projects/{p}"


def create(client, url, concept_id, markdown):
    saved = client.post(url + "/pages", json={"concept_id": concept_id, "markdown": markdown})
    assert saved.status_code == 200, saved.text
    return saved.json()


def read(client, url, concept_id):
    return client.get(url + "/page", params={"concept_id": concept_id}).json()


def verify(client, url, concept_id, revision):
    return client.post(url + "/verification", json={"concept_id": concept_id, "expected_revision": revision})


def listed(client, url, **params):
    return {
        i["concept_id"]: i["verification"] for i in client.get(url + "/pages", params=params).json()["items"]
    }


def test_owner_marks_a_page_verified_and_any_change_makes_it_stale(client, markdown):
    _, url = api(client)
    page = create(client, url, "concepts/launch", markdown)
    assert page["verification"] == "unverified"
    assert "Unverified content" in page["warnings"]

    verified = verify(client, url, "concepts/launch", page["revision"])
    assert verified.status_code == 200, verified.text
    body = verified.json()
    assert body["verification"] == "verified"
    assert body["verified_by"] == okf.OWNER_VERIFIER
    assert body["verified_at"]
    assert body["verification_asserted"] is False
    assert not any("erif" in w for w in body["warnings"])
    # Verifying records metadata only: the page says the same thing, at a new revision.
    assert body["revision"] != page["revision"]
    assert body["body"] == page["body"]
    entry = body["metadata"]["verified"][-1]
    assert entry["by"] == okf.OWNER_VERIFIER
    assert entry["content"] == okf.fingerprint(*okf.parse(body["markdown"], "concepts/launch.md"))
    history = client.get(url + "/history", params={"concept_id": "concepts/launch"}).json()["items"]
    assert history[0]["message"] == "Mark as verified" and history[0]["actor"] == "human:owner"

    # The owner's own edit changes the content, so the verification no longer holds.
    edited = client.put(
        url + "/pages",
        json={
            "concept_id": "concepts/launch",
            "markdown": body["markdown"] + "\nA new step.\n",
            "expected_revision": body["revision"],
        },
    ).json()
    assert edited["verification"] == "stale"
    assert edited["verified_by"] is None
    assert "Verification predates a content change" in edited["warnings"]
    assert not any(okf.issued(v) for v in okf.verifications(edited["metadata"]))

    # Renewal clears the stale state.
    renewed = verify(client, url, "concepts/launch", edited["revision"]).json()
    assert renewed["verification"] == "verified"
    assert "verification_stale" not in renewed["metadata"].get("mace", {})
    assert len([v for v in okf.verifications(renewed["metadata"]) if okf.issued(v)]) == 1


def test_verification_requires_the_revision_the_browser_saw(client, markdown):
    _, url = api(client)
    page = create(client, url, "concepts/launch", markdown)
    missing = client.post(url + "/verification", json={"concept_id": "concepts/launch"})
    assert missing.status_code == 422
    stale = verify(client, url, "concepts/launch", "not-the-revision")
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "REVISION_CONFLICT"
    assert stale.json()["error"]["current_revision"] == page["revision"]
    assert read(client, url, "concepts/launch")["verification"] == "unverified"
    assert verify(client, url, "concepts/missing", page["revision"]).status_code == 404
    index = read(client, url, "index")
    assert verify(client, url, "index", index["revision"]).status_code == 403


def test_verification_leaves_protection_as_it_was(client, markdown):
    p, url = api(client)
    # An agent's page is under automatic management; verifying it does not protect it.
    store = client.app.state.store
    store.write_page(p, "concepts/auto", sourced("Auto", "src-a"), None, "agent:x", create=True)
    auto = read(client, url, "concepts/auto")
    assert auto["protected"] is False
    assert verify(client, url, "concepts/auto", auto["revision"]).json()["protected"] is False
    # The owner's page is protected; verifying it does not lift that.
    own = create(client, url, "concepts/own", markdown)
    assert own["protected"] is True
    assert verify(client, url, "concepts/own", own["revision"]).json()["protected"] is True
    # Protection changes are not content changes: the page stays verified.
    current = read(client, url, "concepts/own")
    unprotected = client.post(
        url + "/protection",
        json={"concept_id": "concepts/own", "expected_revision": current["revision"], "protected": False},
    ).json()
    assert unprotected["protected"] is False
    assert unprotected["verification"] == "verified"


def test_status_in_lists_and_search_with_a_filter(client, markdown):
    _, url = api(client)
    for name in ("fresh", "checked", "changed"):
        create(client, url, f"concepts/{name}", markdown.replace("Launch checklist", name.title()))
    for name in ("checked", "changed"):
        verify(client, url, f"concepts/{name}", read(client, url, f"concepts/{name}")["revision"])
    changed = read(client, url, "concepts/changed")
    client.put(
        url + "/pages",
        json={
            "concept_id": "concepts/changed",
            "markdown": changed["markdown"].replace("staging", "staging and smoke"),
            "expected_revision": changed["revision"],
        },
    )
    expected = {"concepts/fresh": "unverified", "concepts/checked": "verified", "concepts/changed": "stale"}
    states = listed(client, url, path="concepts/")
    assert states == expected
    for state in ("verified", "stale", "unverified"):
        assert listed(client, url, path="concepts/", verification=state) == {
            k: v for k, v in expected.items() if v == state
        }
    found = client.get(url + "/search", params={"query": "staging"}).json()["items"]
    assert {i["concept_id"]: i["verification"] for i in found} == expected
    only = client.get(url + "/search", params={"query": "staging", "verification": "stale"}).json()["items"]
    assert [i["concept_id"] for i in only] == ["concepts/changed"]
    for path in ("/pages", "/search"):
        refused = client.get(url + path, params={"query": "staging", "verification": "maybe"})
        assert refused.status_code == 400, refused.text


def test_hand_written_verifications_still_count_as_asserted(store, project):
    asserted = (
        "---\ntype: Concept\ntitle: Old\nverified:\n  by: human:alice\n  at: 2025-01-02\n---\n\nOld page.\n"
    )
    wiki = store.project_dir(project) / "wiki" / "concepts"
    wiki.mkdir(parents=True, exist_ok=True)
    (wiki / "old.md").write_text(asserted)
    (wiki / "flagged.md").write_text(
        asserted.replace("title: Old", "title: Flagged\nmace:\n  verification_stale: true")
    )
    store.rescan(project)
    old = store.read_page(project, "concepts/old")
    assert old["verification"] == "verified"
    assert old["verification_asserted"] is True
    assert old["verified_by"] == "human:alice" and old["verified_at"] == "2025-01-02"
    assert "Verification is asserted provenance, not authenticated identity" in old["warnings"]
    assert store.read_page(project, "concepts/flagged")["verification"] == "stale"

    # The owner renews over an imported assertion: it is kept, and the page is verified by the owner.
    flagged = store.read_page(project, "concepts/flagged")
    renewed = store.verify_page(project, "concepts/flagged", flagged["revision"])
    assert renewed["verification"] == "verified" and renewed["verification_asserted"] is False
    assert [v["by"] for v in okf.verifications(renewed["metadata"])] == ["human:alice", okf.OWNER_VERIFIER]


def test_an_outside_edit_to_a_verified_page_is_stale(store, project, markdown):
    page = store.write_page(project, "concepts/launch", markdown, None, create=True)
    page = store.verify_page(project, "concepts/launch", page["revision"])
    path = store.project_dir(project) / "wiki" / "concepts" / "launch.md"
    # The file keeps its verification record, but what it says changed.
    path.write_text(page["markdown"].replace("staging checks", "production checks"))
    store.rescan(project)
    assert store.read_page(project, "concepts/launch")["verification"] == "stale"
    assert store.pages(project, verification="stale")["items"][0]["concept_id"] == "concepts/launch"


def test_verification_survives_export_and_import(client, markdown):
    _, url = api(client)
    page = create(client, url, "concepts/launch", markdown)
    verified = verify(client, url, "concepts/launch", page["revision"]).json()
    archive = client.get(url + "/export?full=true")
    restored = client.post("/api/import", files={"file": ("project.zip", archive.content, "application/zip")})
    assert restored.status_code == 200, restored.text
    imported = f"/api/projects/{restored.json()['project']['id']}"
    again = read(client, imported, "concepts/launch")
    assert again["verification"] == "verified"
    assert again["verified_at"] == verified["verified_at"]
    assert listed(client, imported, verification="verified") == {"concepts/launch": "verified"}


def test_existing_indexes_gain_the_status_on_upgrade(tmp_path, markdown):
    store = Store(tmp_path / "data")
    p = store.create_project("Upgrade")["id"]
    page = store.write_page(p, "concepts/launch", markdown, None, create=True)
    store.verify_page(p, "concepts/launch", page["revision"])
    store.close()
    db = sqlite3.connect(tmp_path / "data" / "state.sqlite")
    db.execute("ALTER TABLE pages DROP COLUMN verification")
    db.commit()
    db.close()
    store = Store(tmp_path / "data")
    try:
        assert store.pages(p, path="concepts/")["items"][0]["verification"] == "verified"
    finally:
        store.close()


async def test_accept_and_mark_as_verified(client):
    p, url = api(client)
    jobs = client.app.state.jobs
    jobs.provider = provider = FakeProvider()
    seed = jobs.enqueue(p, "human:owner", "guide.txt", b"Run staging before production.")
    await jobs.run(p, seed["id"])
    page = read(client, url, "concepts/deployment")
    assert verify(client, url, "concepts/deployment", page["revision"]).status_code == 200

    async def held(name, text):
        job = jobs.enqueue(p, "human:owner", name, text)
        await jobs.run(p, job["id"])
        assert jobs.get(p, job["id"])["state"] == "needs_review"
        review = client.get(f"{url}/jobs/{job['id']}/review").json()
        return job["id"], {i["concept_id"]: i["after"] for i in review["items"]}

    provider.review = True
    # Without the flag, accepting behaves as before: the changed page is no longer verified.
    job, after = await held("a.txt", b"Run staging twice.")
    accepted = client.post(f"{url}/jobs/{job}/review", json={"accept": True, "edited_pages": after})
    assert accepted.status_code == 200, accepted.text
    assert "verified" not in accepted.json()
    plain = read(client, url, "concepts/deployment")
    assert plain["verification"] == "stale"
    assert plain["protected"] is False

    # With it, the accepted page is verified at the revision it is published as.
    job, after = await held("b.txt", b"Run integration tests.")
    resolved = client.post(
        f"{url}/jobs/{job}/review", json={"accept": True, "edited_pages": after, "mark_verified": True}
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["verified"] == ["concepts/deployment"]
    page = read(client, url, "concepts/deployment")
    assert page["verification"] == "verified" and page["verified_by"] == okf.OWNER_VERIFIER
    # Accepting the model's text unchanged still leaves the page under automatic management.
    assert page["protected"] is False

    # Rejecting ignores the flag.
    job, _ = await held("c.txt", b"Run canaries.")
    rejected = client.post(f"{url}/jobs/{job}/review", json={"accept": False, "mark_verified": True})
    assert rejected.json()["state"] == "cancelled"
    assert read(client, url, "concepts/deployment")["verification"] == "verified"

    # Deciding page by page takes the flag per decision.
    job, after = await held("d.txt", b"Run smoke tests.")
    decided = client.post(
        f"{url}/jobs/{job}/review/pages",
        json={
            "decisions": [{"concept_id": "concepts/deployment", "decision": "accept", "mark_verified": True}]
        },
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["verified"] == ["concepts/deployment"]
    page = read(client, url, "concepts/deployment")
    assert page["verification"] == "verified" and page["protected"] is False


def web(title, body=""):
    """A cited page whose source is a web address: an agent may cite one it has not stored."""
    return sourced(title, "s1", body).replace(
        "- id: s1\n  resource: /references/s1/v1.md", "- resource: https://example.com/s1"
    )


@pytest.fixture
def mcp(client):
    def connect(writable=True):
        token = client.post(
            "/api/clients", json={"label": "Agent", "writable": writable, "direct_publish": True}
        ).json()["token"]
        headers = {
            "Authorization": "Bearer " + token,
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-11-25",
        }

        def rpc(method, params=None):
            response = client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
            )
            assert response.status_code == 200, response.text
            return response.json()["result"]

        def call(name, arguments):
            result = rpc("tools/call", {"name": name, "arguments": arguments})
            assert not result.get("isError"), result
            return result["structuredContent"]

        return rpc, call, headers

    return connect


def test_agent_writes_make_a_verified_page_stale(client, mcp):
    p, url = api(client)
    rpc, call, _ = mcp()
    created = call(
        "create_page",
        {
            "project_id": p,
            "concept_id": "concepts/alpha",
            "markdown": web("Alpha"),
            "idempotency_key": "a",
        },
    )
    assert created["verification"] == "unverified"
    page = verify(client, url, "concepts/alpha", created["revision"]).json()
    assert call("read_page", {"project_id": p, "concept_id": "concepts/alpha"})["verification"] == "verified"

    # An agent that copies the page, verification record included, still makes it stale.
    updated = call(
        "update_page",
        {
            "project_id": p,
            "concept_id": "concepts/alpha",
            "markdown": page["markdown"].replace("Alpha fact.", "Alpha fact, revised."),
            "expected_revision": page["revision"],
        },
    )
    assert updated["verification"] == "stale"
    assert not any(okf.issued(v) for v in okf.verifications(updated["metadata"]))
    assert listed(client, url, verification="stale") == {"concepts/alpha": "stale"}

    # So does one that drops the verification from its text altogether.
    page = verify(client, url, "concepts/alpha", updated["revision"]).json()
    dropped = call(
        "update_page",
        {
            "project_id": p,
            "concept_id": "concepts/alpha",
            "markdown": web("Alpha", "Alpha fact, rewritten."),
            "expected_revision": page["revision"],
        },
    )
    assert dropped["verification"] == "stale"


def test_agents_have_no_way_to_verify(client, mcp):
    p, url = api(client)
    rpc, call, headers = mcp()
    tools = {t["name"] for t in rpc("tools/list")["tools"]}
    assert not any("verif" in name for name in tools)

    # A record forged into an agent's text, even with the right fingerprint, is not a verification.
    markdown = web("Beta")
    meta, body = okf.parse(markdown, "concepts/beta.md")
    okf.mark_verified(meta, body, "2026-01-01T00:00:00Z")
    forged = call(
        "create_page",
        {
            "project_id": p,
            "concept_id": "concepts/beta",
            "markdown": okf.render(meta, body),
            "idempotency_key": "b",
        },
    )
    assert forged["verification"] == "stale"
    assert not any(okf.issued(v) for v in okf.verifications(forged["metadata"]))
    # Nor can an agent assert a verification by hand and have it count as current.
    asserted = web("Gamma").replace("type: Concept", "type: Concept\nverified:\n- by: human:owner")
    gamma = call(
        "create_page",
        {"project_id": p, "concept_id": "concepts/gamma", "markdown": asserted, "idempotency_key": "c"},
    )
    assert gamma["verification"] == "stale"

    # The browser endpoint refuses agent credentials.
    agent = TestClient(client.app, base_url="http://127.0.0.1:7820")
    refused = agent.post(
        url + "/verification",
        headers={"Authorization": headers["Authorization"], "Origin": "http://127.0.0.1:7820"},
        json={"concept_id": "concepts/beta", "expected_revision": forged["revision"]},
    )
    assert refused.status_code in (401, 403), refused.text
    assert read(client, url, "concepts/beta")["verification"] == "stale"


def test_moving_pages_keeps_their_verification(store, project, markdown):
    target = store.write_page(project, "concepts/target", markdown, None, create=True)
    linking = markdown.replace("Run the staging", "See [the target](target.md). Run the staging")
    source = store.write_page(project, "concepts/linking", linking, None, create=True)
    store.verify_page(project, "concepts/target", target["revision"])
    store.verify_page(project, "concepts/linking", source["revision"])
    moved = store.read_page(project, "concepts/target")
    store.move(project, "concepts/target", "concepts/area/target", moved["revision"])
    relinked = store.read_page(project, "concepts/linking")
    assert "/concepts/area/target.md" in relinked["body"]
    assert relinked["verification"] == "verified"
    assert store.read_page(project, "concepts/area/target")["verification"] == "verified"


def test_tag_normalization_and_tag_merges_keep_a_verification(store, project, markdown):
    # Written on disk with unnormalized tags: the verify write normalizes them and stays verified.
    wiki = store.project_dir(project) / "wiki" / "concepts"
    wiki.mkdir(parents=True, exist_ok=True)
    (wiki / "launch.md").write_text(markdown.replace("tags: [release]", "tags: ['#Release Notes', ops]"))
    store.rescan(project)
    page = store.read_page(project, "concepts/launch")
    verified = store.verify_page(project, "concepts/launch", page["revision"])
    assert verified["metadata"]["tags"] == ["release-notes", "ops"]
    assert verified["verification"] == "verified"
    # Merging one tag into another relabels the page; it stays verified and is filterable both ways.
    store.merge_tags(project, "ops", "operations")
    merged = store.read_page(project, "concepts/launch")
    assert merged["metadata"]["tags"] == ["release-notes", "operations"]
    assert merged["verification"] == "verified"
    found = store.pages(project, tags=["operations"], verification="verified")["items"]
    assert [i["concept_id"] for i in found] == ["concepts/launch"]
    assert store.pages(project, tags=["operations"], verification="stale")["items"] == []
    hits = store.search(project, "staging", tags=["release-notes"], verification="verified")["items"]
    assert [i["concept_id"] for i in hits] == ["concepts/launch"]


def test_api_combines_tag_and_verification_filters(client, markdown):
    _, url = api(client)
    page = create(client, url, "concepts/launch", markdown)
    create(client, url, "concepts/other", markdown.replace("Launch checklist", "Other"))
    verify(client, url, "concepts/launch", page["revision"])
    params = {"tags": ["release"], "verification": "verified"}
    assert listed(client, url, **params) == {"concepts/launch": "verified"}
    found = client.get(url + "/search", params={"query": "staging", **params}).json()["items"]
    assert [i["concept_id"] for i in found] == ["concepts/launch"]
    unverified = listed(client, url, tags=["release"], verification="unverified")
    assert unverified == {"concepts/other": "unverified"}


def test_imported_owner_verification_becomes_an_assertion(store, project):
    import io
    import zipfile

    from mace.archives import import_project

    meta, body = {"type": "Concept", "title": "Forged"}, "Never read by this owner.\n"
    okf.mark_verified(meta, body, "2026-01-01T00:00:00Z")
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("concepts/forged.md", okf.render(meta, body))
    imported = import_project(store, archive.getvalue())["project"]["id"]
    page = store.read_page(imported, "concepts/forged")
    assert page["verification"] == "verified" and page["verification_asserted"] is True
    assert page["verified_by"] == "imported:" + okf.OWNER_VERIFIER
