"""Page snapshots: a page's own text as a source, so synthesis keeps its uncited facts with a citation."""

import pytest
from engine_fakes import Recorder, ingest, job_state, project
from test_merging import ReorganisingProvider, sourced

from mace import okf
from mace.errors import MaceError
from mace.jobs import Jobs
from mace.store import snapshot_source_id


def owner_page(title, body):
    return f"---\ntype: Concept\ntitle: {title}\n---\n\n# {title}\n\n{body}\n"


def test_snapshots_are_idempotent_versioned_and_attributed(store, project):
    store.write_page(
        project, "concepts/notes", owner_page("Notes", "The owner knows this."), None, "agent:a", True
    )
    first = store.snapshot_page(project, "concepts/notes", "human:owner")
    assert first["created"] and first["source_id"] == snapshot_source_id("concepts/notes")
    assert first["kind"] == "page" and first["title"] == "Page snapshot: Notes"
    again = store.snapshot_page(project, "concepts/notes", "human:owner")
    assert not again["created"] and again["version"] == first["version"]

    source = store.read_source(project, first["source_id"])
    capture = source["metadata"]["mace"]["source"]
    assert capture["kind"] == "page" and capture["origin"] == "page:concepts/notes"
    assert capture["written_by"] == "agent:a" and capture["actor"] == "human:owner"
    assert capture["revision"] == first["revision"] and capture["captured_at"]
    assert "The owner knows this." in source["content"]
    asset = store.project_dir(project) / f"wiki/assets/{first['source_id']}/{first['version']}.bin"
    assert asset.read_bytes() == store.read_page(project, "concepts/notes")["body"].encode()

    current = store.read_page(project, "concepts/notes")["revision"]
    store.write_page(project, "concepts/notes", owner_page("Notes", "The owner knows more."), current)
    changed = store.snapshot_page(project, "concepts/notes", "agent:b")
    assert changed["created"] and changed["source_id"] == first["source_id"]
    assert changed["version"] != first["version"]
    [listed] = store.sources(project)["items"]
    assert listed["kind"] == "page" and len(listed["versions"]) == 2
    latest = store.read_source(project, first["source_id"])["metadata"]["mace"]["source"]
    assert latest["written_by"] == "human:owner"

    with pytest.raises(MaceError) as refused:
        store.snapshot_page(project, "index")
    assert refused.value.code == "FORBIDDEN"


class KeepingProvider(Recorder):
    """Revises the owner's page with the new fact, keeping its uncited fact cited to the snapshot."""

    def __init__(self):
        super().__init__()
        self.evidence = []

    async def synthesize(self, evidence, context, wiki_map=None, guidance=None):
        self.evidence.append(evidence)
        source = next(e for e in evidence if e.get("kind") != "page_snapshot")
        snap = next(e for e in evidence if e.get("kind") == "page_snapshot")
        sid, nid = source["id"], snap["id"]
        body = (
            f"# Deployment\n\nThe owner deploys on Fridays.[^{nid}]\n\nStaging runs first.[^{sid}]\n\n"
            f"[^{nid}]: Earlier text of this page.\n[^{sid}]: New source."
        )
        return {
            "pages": [
                {
                    "concept_id": "concepts/deployment",
                    "title": "Deployment",
                    "type": "Concept",
                    "description": "How we deploy.",
                    "tags": [],
                    "body": body,
                    "source_ids": [nid, sid],
                }
            ],
            "retired": [],
            "warnings": [],
            "needs_review": False,
        }, {"total_tokens": 5}


async def test_synthesis_keeps_an_owner_pages_uncited_fact_through_its_snapshot(paired):
    client, app = paired
    provider = app.state.jobs.provider = KeepingProvider()
    pid = project(client)
    written = client.post(
        f"/api/projects/{pid}/pages",
        json={
            "concept_id": "concepts/deployment",
            "markdown": owner_page("Deployment", "The owner deploys on Fridays."),
        },
    )
    assert written.status_code == 200 and written.json()["support"] == "unsupported"

    job = await ingest(client, app, pid, "deployment", "Deployment: staging runs first.")
    # The owner's page has no evidence of its own: the change waits for review.
    assert job["state"] == "needs_review", job
    [evidence] = provider.evidence
    snap = next(e for e in evidence if e.get("kind") == "page_snapshot")
    assert snap["concept_id"] == "concepts/deployment" and "deploys on Fridays" in snap["text"]
    assert snap["id"] == snapshot_source_id("concepts/deployment")

    review = client.get(f"/api/projects/{pid}/jobs/{job['id']}/review").json()
    [item] = review["items"]
    assert "The owner deploys on Fridays." in item["after"]
    resolved = client.post(
        f"/api/projects/{pid}/jobs/{job['id']}/review",
        json={"accept": True, "expected_revisions": {item["concept_id"]: item["expected_revision"]}},
    )
    assert resolved.status_code == 200, resolved.text
    assert job_state(client, pid, job["id"])["state"] == "completed"
    page = client.get(f"/api/projects/{pid}/page", params={"concept_id": "concepts/deployment"}).json()
    assert "The owner deploys on Fridays." in page["markdown"]
    kinds = {s["id"]: s.get("kind") for s in page["sources"]}
    assert kinds[snap["id"]] == "page"
    # The snapshot keeps the fact, but is not evidence for it: the page is flagged.
    assert page["support"] == "partial" and page["uncited"][0]["excerpt"].startswith("The owner deploys")
    assert not any("newer captured version" in w for w in page["warnings"])
    library = {s["source_id"]: s["kind"] for s in client.get(f"/api/projects/{pid}/sources").json()["items"]}
    assert library[snap["id"]] == "page" and library[job["source_id"]] == "document"


async def test_fully_cited_pages_are_not_snapshotted(paired):
    client, app = paired
    provider = app.state.jobs.provider = Recorder()
    pid = project(client)
    await ingest(client, app, pid, "one", "Run staging before production.")
    await ingest(client, app, pid, "two", "Run staging before production, always.")
    assert all(e != "page" for call in provider.calls for e in call["evidence"])
    assert all(s["kind"] != "page" for s in client.get(f"/api/projects/{pid}/sources").json()["items"])


async def test_merge_suggestions_can_merge_a_page_without_sources(store, project):
    store.write_page(project, "concepts/alpha", sourced("Alpha", "src-a"), None, "agent:x", create=True)
    store.write_page(
        project, "concepts/beta", owner_page("Beta", "Beta fact from the owner."), None, create=True
    )
    snap = snapshot_source_id("concepts/beta")

    class Provider(ReorganisingProvider):
        async def structured(self, content, instructions, schema):
            self.calls.append(schema.__name__)
            if schema.__name__ == "PageClusters":
                return {"clusters": self.clusters}, {"total_tokens": 3}
            self.content = content
            return {
                "pages": [
                    {
                        "concept_id": "concepts/alpha",
                        "title": "Alpha",
                        "type": "Concept",
                        "description": "Alpha and beta.",
                        "tags": [],
                        "body": f"# Alpha\n\nAlpha fact.[^src-a]\n\nBeta fact from the owner.[^{snap}]\n\n"
                        f"[^src-a]: src-a.\n[^{snap}]: Beta page.",
                        "source_ids": ["src-a", snap],
                    }
                ],
                "retired": [
                    {"concept_id": "concepts/beta", "merged_into": "concepts/alpha", "reason": "Same."}
                ],
                "warnings": [],
                "needs_review": False,
            }, {"total_tokens": 20}

    provider = Provider([["concepts/alpha", "concepts/beta"]])
    jobs = Jobs(store, provider)
    job = jobs.enqueue_suggest_merges(project, "human:owner")
    await jobs.run(project, job["id"])
    held = jobs.get(project, job["id"])
    assert held["state"] == "needs_review", held
    assert snap in provider.content and "Beta fact from the owner." in provider.content
    review = jobs.review(project, job["id"])
    jobs.resolve(project, job["id"], True, {i["concept_id"]: i["expected_revision"] for i in review["items"]})
    alpha = store.read_page(project, "concepts/alpha")
    assert "Beta fact from the owner." in alpha["markdown"] and alpha["support"] == "partial"
    with pytest.raises(MaceError):
        store.read_page(project, "concepts/beta")


async def test_rerun_leaves_page_snapshots_out(paired):
    client, app = paired
    app.state.jobs.provider = Recorder(by_title=True)
    pid = project(client)
    assert (await ingest(client, app, pid, "one", "Evidence one."))["state"] == "completed"
    client.post(
        f"/api/projects/{pid}/pages",
        json={"concept_id": "concepts/notes", "markdown": owner_page("Notes", "Owner note.")},
    )
    app.state.store.snapshot_page(pid, "concepts/notes")
    assert len(client.get(f"/api/projects/{pid}/sources").json()["items"]) == 2
    estimate = client.post(f"/api/projects/{pid}/rerun", json={"scope": "all"}).json()
    assert estimate["sources"] == 1
    batch = client.post(f"/api/projects/{pid}/rerun", json={"scope": "all", "confirm": True}).json()
    assert len(batch["job_ids"]) == 1


def test_a_snapshot_reference_is_a_valid_reference_page(store, project):
    store.write_page(project, "concepts/x", owner_page("X", "Claim."), None, create=True)
    snap = store.snapshot_page(project, "concepts/x")
    path = store.project_dir(project) / ("wiki" + snap["resource"])
    meta, body = okf.parse(path.read_text(), path.name)
    assert meta["type"] == "Reference" and body.startswith("[Download original](/assets/")
    assert store.read_page(project, snap["resource"][1:-3])["read_only"]


def test_page_snapshots_are_not_counted_as_sources(store, project, markdown):
    store.write_page(project, "concepts/launch", markdown, None, create=True)
    store.snapshot_page(project, "concepts/launch")
    assert store.snapshot_ids(project)
    assert store.project(project)["source_count"] == 0
