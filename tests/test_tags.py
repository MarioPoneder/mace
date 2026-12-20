"""Tags: one spelling on every write, counts, multi-tag filters, near-duplicates, and merging."""

import io
import zipfile

import pytest
from test_ingestion import FakeProvider

from mace import okf
from mace.errors import MaceError
from mace.jobs import Jobs
from mace.store import SYSTEM, Store

CITED = "sources:\n- resource: https://example.com/evidence\n"


def page(title, tags, type="Concept", extra=""):
    listed = "".join(f"\n- {t!r}" for t in tags)
    return f"---\ntype: {type}\ntitle: {title}\ntags:{listed or ' []'}\n{extra}---\n\n# {title}\n\nText.\n"


def tags_of(store, project, cid):
    return store.read_page(project, cid)["tags"]


def log(store, project):
    return store.read_page(project, "log")["markdown"]


def test_normalize_tags():
    assert okf.normalize_tags(
        ["  Release Notes ", "release_notes", "#Follow--Up", "", "#", "a  _ b", "-x-", "Release-Notes"]
    ) == ["release-notes", "follow-up", "a-b", "x"]
    assert okf.normalize_tags(["Ünïcode Tag"]) == ["ünïcode-tag"]
    already = page("A", ["release"])
    assert okf.normalize_page(already, "concepts/a.md") is already


def test_browser_writes_are_normalized(client):
    p = client.post("/api/projects", json={"name": "Tags"}).json()["id"]
    url = f"/api/projects/{p}"
    saved = client.post(
        url + "/pages",
        json={"concept_id": "concepts/a", "markdown": page("A", ["Release Notes", "#ops", "OPS"])},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["tags"] == ["release-notes", "ops"]
    assert "tags:\n- release-notes\n- ops\n" in saved.json()["markdown"]
    edited = client.put(
        url + "/pages",
        json={
            "concept_id": "concepts/a",
            "markdown": page("A", ["Follow_Up"]),
            "expected_revision": saved.json()["revision"],
        },
    )
    assert edited.json()["tags"] == ["follow-up"]
    assert edited.json()["protected"] is True


def test_agent_writes_are_normalized(client):
    store, service = client.app.state.store, client.app.state.service
    p = store.create_project("Agent tags")["id"]
    token = client.post(
        "/api/clients", json={"label": "Codex", "writable": True, "direct_publish": True}
    ).json()
    agent = client.app.state.credentials.client(token["token"])
    created = service.call(
        "create_page",
        agent,
        project_id=p,
        concept_id="concepts/a",
        markdown=page("A", ["Machine Learning", "machine_learning"], extra=CITED),
        idempotency_key="k1",
    )
    assert created["tags"] == ["machine-learning"]
    assert created["protected"] is False
    # A retry with the same key and the same request is still recognised.
    again = service.call(
        "create_page",
        agent,
        project_id=p,
        concept_id="concepts/a",
        markdown=page("A", ["Machine Learning", "machine_learning"], extra=CITED),
        idempotency_key="k1",
    )
    assert again["revision"] == created["revision"]
    updated = service.call(
        "update_page",
        agent,
        project_id=p,
        concept_id="concepts/a",
        markdown=page("A", ["#AI"], extra=CITED),
        expected_revision=created["revision"],
    )
    assert updated["tags"] == ["ai"]


class TaggingProvider(FakeProvider):
    async def synthesize(self, evidence, context, wiki_map=None):
        result, usage = await super().synthesize(evidence, context, wiki_map)
        result["pages"][0]["tags"] = ["Release Engineering", "release_engineering", "#Ops"]
        return result, usage


async def test_synthesis_publication_is_normalized(store, project):
    jobs = Jobs(store, TaggingProvider())
    job = jobs.enqueue(project, "human:owner", "guide.txt", b"Run staging before production.")
    await jobs.run(project, job["id"])
    assert jobs.get(project, job["id"])["state"] == "completed"
    assert tags_of(store, project, "concepts/deployment") == ["release-engineering", "ops"]


def test_import_is_normalized(client):
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as z:
        z.writestr("index.md", '---\nokf_version: "0.2"\n---\n\n# Index\n')
        z.writestr("concepts/a.md", page("A", ["Big Data", "big_data"]))
        z.writestr("concepts/b.md", page("B", ["clean"]))
    result = client.post("/api/import", files={"file": ("bundle.zip", payload.getvalue(), "application/zip")})
    assert result.status_code == 200, result.text
    p = result.json()["project"]["id"]
    assert client.get(f"/api/projects/{p}/page", params={"concept_id": "concepts/a"}).json()["tags"] == [
        "big-data"
    ]


def test_tag_and_type_counts(client):
    p = client.post("/api/projects", json={"name": "Counts"}).json()["id"]
    url = f"/api/projects/{p}"
    for cid, tags, type in (
        ("concepts/a", ["release", "ops"], "Concept"),
        ("concepts/b", ["release"], "Playbook"),
        ("concepts/c", ["ops", "zeta"], "Concept"),
        ("concepts/d", ["alpha"], "Concept"),
    ):
        assert (
            client.post(
                url + "/pages", json={"concept_id": cid, "markdown": page(cid, tags, type)}
            ).status_code
            == 200
        )
    counts = client.get(url + "/tags").json()
    assert counts == {
        "project_id": p,
        "tags": [
            {"name": "ops", "count": 2},
            {"name": "release", "count": 2},
            {"name": "alpha", "count": 1},
            {"name": "zeta", "count": 1},
        ],
        "types": [{"name": "Concept", "count": 3}, {"name": "Playbook", "count": 1}],
    }


def test_list_tags_for_agents(client):
    store = client.app.state.store
    p = store.create_project("MCP tags")["id"]
    store.write_page(p, "concepts/a", page("A", ["Release"]), None, create=True)
    token = client.post("/api/clients", json={"label": "Reader"}).json()["token"]
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/json, text/event-stream",
        "Mcp-Method": "tools/call",
        "Mcp-Name": "list_tags",
        "MCP-Protocol-Version": "2026-07-28",
    }
    result = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
                "name": "list_tags",
                "arguments": {"project_id": p},
            },
        },
    )
    assert result.status_code == 200, result.text
    body = result.json()["result"]
    assert not body.get("isError"), body
    assert body["structuredContent"]["tags"] == [{"name": "release", "count": 1}]
    # Tag merging is the owner's decision in the browser; agents have no tool for it.
    reader = client.app.state.credentials.client(token)
    with pytest.raises(MaceError) as error:
        client.app.state.service.call("merge_tags", reader, project_id=p, source="a", target="b")
    assert error.value.code == "VALIDATION_ERROR"


def test_several_tags_filter_pages_and_search(client):
    p = client.post("/api/projects", json={"name": "Filters"}).json()["id"]
    url = f"/api/projects/{p}"
    for cid, tags in (
        ("concepts/a", ["release", "ops"]),
        ("concepts/b", ["release"]),
        ("concepts/c", ["ops", "security"]),
    ):
        client.post(url + "/pages", json={"concept_id": cid, "markdown": page(cid, tags)})

    def ids(endpoint, **params):
        response = client.get(url + endpoint, params=params)
        assert response.status_code == 200, response.text
        return [i["concept_id"] for i in response.json()["items"]]

    assert ids("/pages", tag="release") == ["concepts/a", "concepts/b"]
    assert ids("/pages", tags=["release", "ops"]) == ["concepts/a"]
    assert ids("/pages", tag="ops", tags=["security"]) == ["concepts/c"]
    # Filters are compared in normalized form too.
    assert ids("/pages", tags=["Release", "#OPS"]) == ["concepts/a"]
    assert ids("/pages", tags=["release", "security"]) == []
    assert sorted(ids("/search", query="text", tag="release")) == ["concepts/a", "concepts/b"]
    assert ids("/search", query="text", tags=["release", "ops"]) == ["concepts/a"]
    assert ids("/search", query="text", tags=["ops", "security", "release"]) == []
    too_many = client.get(url + "/pages", params={"tags": [f"t{i}" for i in range(21)]})
    assert too_many.status_code == 400


def write_raw(store, project, cid, markdown):
    path = store.project_dir(project) / "wiki" / (cid + ".md")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(markdown)


def test_existing_pages_are_normalized_once_on_start(tmp_path):
    store = Store(tmp_path / "data")
    p = store.create_project("Old")["id"]
    store.write_page(p, "concepts/mine", page("Mine", ["ok"]), None, create=True)
    store.write_page(p, "concepts/auto", page("Auto", ["ok"], extra=CITED), None, "agent:x", create=True)
    assert tags_of(store, p, "concepts/mine") == ["ok"]
    # Pages from before normalization, or edited outside MACE before this version.
    mine = store.read_page(p, "concepts/mine")["markdown"].replace("- ok", "- Owner Tag\n- owner_tag")
    write_raw(store, p, "concepts/mine", mine)
    auto = store.read_page(p, "concepts/auto")["markdown"].replace("- ok", "- '#Agent'")
    write_raw(store, p, "concepts/auto", auto)
    write_raw(store, p, "concepts/clean", page("Clean", ["fine"]))
    with store.sql() as db:
        db.execute("DELETE FROM maintenance")
    store.close()

    store = Store(tmp_path / "data")
    try:
        assert tags_of(store, p, "concepts/mine") == ["owner-tag"]
        assert tags_of(store, p, "concepts/auto") == ["agent"]
        # Protection follows the owner's own writing only; normalization neither adds nor removes it.
        assert store.read_page(p, "concepts/mine")["protected"] is True
        assert store.read_page(p, "concepts/auto")["protected"] is False
        assert store.read_page(p, "concepts/clean")["protected"] is False
        assert log(store, p).count("Normalize tags") == 1
        assert (
            f"{SYSTEM}: Normalize tags [concepts/auto](/concepts/auto.md), [concepts/mine](/concepts/mine.md)"
            in log(store, p)
        )
        history = store.history(p, "concepts/mine")["items"]
        assert (history[0]["actor"], history[0]["message"]) == (SYSTEM, "Normalize tags")
        assert history[1]["actor"] == "external:filesystem"
        assert len(store.history(p, "concepts/clean")["items"]) == 1
        revisions = {cid: store.read_page(p, cid)["revision"] for cid in ("concepts/mine", "concepts/auto")}
    finally:
        store.close()

    # Once per project: a later start changes nothing, even for a later outside edit.
    store = Store(tmp_path / "data")
    try:
        assert {cid: store.read_page(p, cid)["revision"] for cid in revisions} == revisions
        assert log(store, p).count("Normalize tags") == 1
        write_raw(store, p, "concepts/later", page("Later", ["Outside Edit"]))
    finally:
        store.close()
    store = Store(tmp_path / "data")
    try:
        assert tags_of(store, p, "concepts/later") == ["Outside Edit"]
        assert log(store, p).count("Normalize tags") == 1
    finally:
        store.close()


def test_archived_project_is_normalized_when_unarchived(tmp_path):
    store = Store(tmp_path / "data")
    p = store.create_project("Archive")["id"]
    write_raw(store, p, "concepts/a", page("A", ["Old Tag"]))
    store.update_project(p, archived=True)
    with store.sql() as db:
        db.execute("DELETE FROM maintenance")
    store.close()
    store = Store(tmp_path / "data")
    try:
        assert tags_of(store, p, "concepts/a") == ["Old Tag"]
        store.update_project(p, archived=False)
        assert tags_of(store, p, "concepts/a") == ["old-tag"]
        assert log(store, p).count("Normalize tags") == 1
    finally:
        store.close()


def test_similar_tags(client):
    p = client.post("/api/projects", json={"name": "Similar"}).json()["id"]
    url = f"/api/projects/{p}"
    for cid, tags in (
        ("concepts/a", ["release", "follow-up", "kubernetes", "2024-q1", "policy"]),
        ("concepts/b", ["releases", "followup", "kubernetis", "2024-q2", "policies"]),
        ("concepts/c", ["release", "followup", "api", "app"]),
    ):
        client.post(url + "/pages", json={"concept_id": cid, "markdown": page(cid, tags)})
    groups = client.get(url + "/tags/similar").json()["groups"]
    assert groups == [
        {
            "suggested": "followup",
            "tags": [{"name": "followup", "count": 2}, {"name": "follow-up", "count": 1}],
            "reasons": ["hyphen"],
        },
        {
            "suggested": "release",
            "tags": [{"name": "release", "count": 2}, {"name": "releases", "count": 1}],
            "reasons": ["plural"],
        },
        {
            "suggested": "kubernetes",
            "tags": [{"name": "kubernetes", "count": 1}, {"name": "kubernetis", "count": 1}],
            "reasons": ["spelling"],
        },
        {
            "suggested": "policy",
            "tags": [{"name": "policy", "count": 1}, {"name": "policies", "count": 1}],
            "reasons": ["plural"],
        },
    ]


def test_merge_tags(client):
    store = client.app.state.store
    p = client.post("/api/projects", json={"name": "Merge"}).json()["id"]
    url = f"/api/projects/{p}"
    client.post(url + "/pages", json={"concept_id": "concepts/a", "markdown": page("A", ["releases", "ops"])})
    store.write_page(
        p, "concepts/b", page("B", ["release", "releases"], extra=CITED), None, "agent:x", create=True
    )
    client.post(url + "/pages", json={"concept_id": "concepts/c", "markdown": page("C", ["other"])})
    before = store.read_page(p, "concepts/c")["revision"]

    merged = client.post(url + "/tags/merge", json={"source": "Releases", "target": "release"})
    assert merged.status_code == 200, merged.text
    body = merged.json()
    assert (body["source"], body["target"], sorted(body["pages"])) == (
        "releases",
        "release",
        ["concepts/a", "concepts/b"],
    )
    assert tags_of(store, p, "concepts/a") == ["release", "ops"]
    assert tags_of(store, p, "concepts/b") == ["release"]
    assert store.read_page(p, "concepts/c")["revision"] == before
    assert store.read_page(p, "concepts/a")["protected"] is True
    assert store.read_page(p, "concepts/b")["protected"] is False
    assert log(store, p).count("Merge tag releases into release") == 1
    assert store.history(p, "concepts/b")["items"][0]["message"] == "Merge tag releases into release"
    assert {t["name"] for t in client.get(url + "/tags").json()["tags"]} == {"release", "ops", "other"}

    # The target is normalized like every write, and may be a new tag.
    renamed = client.post(url + "/tags/merge", json={"source": "ops", "target": "Operations Team"})
    assert renamed.json()["target"] == "operations-team"
    assert tags_of(store, p, "concepts/a") == ["release", "operations-team"]

    missing = client.post(url + "/tags/merge", json={"source": "nothing", "target": "release"})
    assert (missing.status_code, missing.json()["error"]["code"]) == (404, "TAG_NOT_FOUND")
    same = client.post(url + "/tags/merge", json={"source": "Release", "target": "release"})
    assert same.status_code == 400
    client.patch(url, json={"archived": True})
    assert client.post(url + "/tags/merge", json={"source": "release", "target": "x"}).status_code == 403
