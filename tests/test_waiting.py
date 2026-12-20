"""What waits for the owner across projects, and what MACE is working on, for the browser's header."""

import asyncio

import pytest
from fastapi.testclient import TestClient
from test_ingestion import FakeProvider
from test_merging import RETIRE_BETA, MergingProvider, sourced
from test_oauth import begin, register

from mace.api import create_app
from mace.errors import MaceError
from mace.jobs import Jobs

ORIGIN = "http://127.0.0.1:7820"


@pytest.fixture
def app(tmp_path):
    app = create_app(tmp_path / "app", start_workers=False, provider=FakeProvider())
    with TestClient(app, base_url=ORIGIN) as c:
        c.headers["Origin"] = ORIGIN
        paired = c.post("/api/pair", json={"code": app.state.credentials.pairing_code})
        c.headers["X-Mace-CSRF"] = paired.json()["csrf"]
        app.state.client = c
        yield app


def ingest(app, project, title, text):
    client = app.state.client
    job = client.post(f"/api/projects/{project}/ingest/text", json={"title": title, "text": text}).json()
    asyncio.run(app.state.jobs.run(project, job["id"]))
    return client.get(f"/api/projects/{project}/jobs/{job['id']}").json()


def test_reviews_and_failures_wait_until_resolved_or_dismissed(app):
    client, provider, store = app.state.client, app.state.jobs.provider, app.state.store
    empty = client.get("/api/waiting").json()
    assert empty["total"] == 0
    assert empty["counts"] == {
        "reviews": 0,
        "vault_requests": 0,
        "failed_jobs": 0,
        "agent_approvals": 0,
        "connection_reviews": 0,
        "failed_runs": 0,
    }

    project = client.post("/api/projects", json={"name": "Ops"}).json()["id"]
    assert ingest(app, project, "guide.txt", "Run staging before production.")["state"] == "completed"
    provider.review = True
    held = ingest(app, project, "second.txt", "Run staging twice.")
    assert held["state"] == "needs_review"
    provider.review, provider.invalid = False, True
    failed = ingest(app, project, "bad.txt", "Cites nothing it was given.")
    assert failed["state"] == "failed"

    waiting = client.get("/api/waiting").json()
    assert waiting["counts"] == {
        "reviews": 1,
        "vault_requests": 0,
        "failed_jobs": 1,
        "agent_approvals": 0,
        "connection_reviews": 0,
        "failed_runs": 0,
    }
    assert waiting["total"] == 2
    [review] = waiting["reviews"]
    assert review["project_id"] == project and review["project_name"] == "Ops"
    assert review["job_id"] == held["id"] and review["title"] == "second.txt"
    assert review["kind"] == "source"
    assert review["pages"] == ["concepts/deployment"] and review["retired"] == []
    assert review["outdated"] is False and review["outdated_pages"] == []
    assert review["created_at"] and review["updated_at"]
    assert "Model flagged contradictions or uncertainty for review." in review["warnings"]
    [failure] = waiting["failed_jobs"]
    assert failure["job_id"] == failed["id"] and failure["error"]["code"] == "VALIDATION_ERROR"
    assert client.get("/api/waiting").json()["version"] == waiting["version"]

    # A change to the page since the model saw it makes the proposal outdated, as on the review screen.
    page = store.read_page(project, "concepts/deployment")
    store.write_page(project, "concepts/deployment", page["markdown"] + "\nEdited.\n", page["revision"])
    changed = client.get("/api/waiting").json()
    assert changed["reviews"][0]["outdated"] is True
    assert changed["reviews"][0]["outdated_pages"] == ["concepts/deployment"]
    assert client.get(f"/api/projects/{project}/jobs/{held['id']}/review").json()["outdated"] == [
        "concepts/deployment"
    ]
    assert changed["version"] != waiting["version"]

    # Dismissing a failure takes it off the list; only failed jobs can be dismissed.
    dismissed = client.post(f"/api/projects/{project}/jobs/{failed['id']}/dismiss")
    assert dismissed.status_code == 200 and dismissed.json()["dismissed_at"]
    assert client.post(f"/api/projects/{project}/jobs/{failed['id']}/dismiss").status_code == 200
    assert client.post(f"/api/projects/{project}/jobs/{held['id']}/dismiss").status_code == 409
    assert client.get("/api/waiting").json()["counts"]["failed_jobs"] == 0

    # Running it again clears the dismissal: a new failure waits again.
    assert client.post(f"/api/projects/{project}/jobs/{failed['id']}/retry").json()["state"] == "queued"
    asyncio.run(app.state.jobs.run(project, failed["id"]))
    assert [f["job_id"] for f in client.get("/api/waiting").json()["failed_jobs"]] == [failed["id"]]

    # Rejecting the review resolves it.
    client.post(f"/api/projects/{project}/jobs/{held['id']}/review", json={"accept": False})
    assert client.get("/api/waiting").json()["counts"]["reviews"] == 0

    # Archived projects are read-only: nothing in them can be accepted or run, so nothing waits.
    archived = client.post("/api/projects", json={"name": "Old"}).json()
    provider.invalid = False
    ingest(app, archived["id"], "old.txt", "Run staging before production.")
    provider.review = True
    ingest(app, archived["id"], "older.txt", "Run staging twice.")
    assert client.get("/api/waiting").json()["counts"]["reviews"] == 1
    assert client.patch(f"/api/projects/{archived['id']}", json={"archived": True}).status_code == 200
    assert client.get("/api/waiting").json()["counts"]["reviews"] == 0


def test_old_failures_stop_waiting(store, project):
    jobs = Jobs(store, FakeProvider())
    jobs.provider.invalid = True
    job = jobs.enqueue(project, "human:owner", "bad.txt", b"Cites nothing.")
    asyncio.run(jobs.run(project, job["id"]))
    assert [f["job_id"] for f in jobs.failures()] == [job["id"]]
    assert jobs.failures(days=0) == []


def test_vault_requests_and_agent_approvals_wait_with_their_expiry(app):
    client = app.state.client
    token = client.post("/api/clients", json={"label": "Agent", "capabilities": ["vault"]}).json()["token"]
    principal = app.state.credentials.client(token)
    request = app.state.service.call(
        "request_vault_access", principal, purpose="Fill visa form", fields=["number"]
    )
    begin(client, register(client))

    waiting = client.get("/api/waiting").json()
    assert waiting["counts"] == {
        "reviews": 0,
        "vault_requests": 1,
        "failed_jobs": 0,
        "agent_approvals": 1,
        "connection_reviews": 0,
        "failed_runs": 0,
    }
    assert waiting["total"] == 2
    [vault] = waiting["vault_requests"]
    assert vault["id"] == request["request_id"]
    assert vault["client_label"] == "Agent" and vault["purpose"] == "Fill visa form"
    assert vault["mode"] == "fields" and vault["fields"] == ["number"]
    assert 0 < vault["expires_in"] <= 300 and vault["expires_at"].endswith("Z")
    [approval] = waiting["agent_approvals"]
    assert approval["client_name"] == "Test agent"
    assert approval["requested_scopes"] == ["mace:read", "mace:write"]
    assert 0 < approval["expires_in"] <= 600 and approval["expires_at"].endswith("Z")
    assert "id" not in approval

    epoch = client.get("/api/vault/requests").json()["epoch"]
    client.post(f"/api/vault/requests/{request['request_id']}", json={"allow": False, "epoch": epoch})
    assert client.get("/api/waiting").json()["counts"]["vault_requests"] == 0


def test_active_jobs_report_stage_model_and_pages(app):
    client = app.state.client
    project = client.post("/api/projects", json={"name": "Ops"}).json()["id"]
    assert client.get("/api/jobs/active").json()["items"] == []
    job = client.post(f"/api/projects/{project}/ingest/text", json={"title": "a.txt", "text": "Text."}).json()
    active = client.get("/api/jobs/active").json()
    [item] = active["items"]
    assert item["job_id"] == job["id"] and item["project_name"] == "Ops"
    assert item["state"] == item["stage"] == "queued"
    assert item["started_at"] is None and item["model"] is None and item["pages"] is None
    assert active["counts"] == {"running": 0, "queued": 1, "waiting": 0, "needs_review": 0, "stages": {}}
    assert active["version"]


async def test_stages_are_recorded_while_a_job_runs(store, project):
    for name, sid in (
        ("alpha", "src-a"),
        ("beta", "src-b"),
        ("gamma", "src-c"),
        ("delta", "src-c"),
        ("epsilon", "src-c"),
    ):
        store.write_page(
            project, f"concepts/{name}", sourced(name.title(), sid), None, "agent:x", create=True
        )
    seen = {}

    class Recording(MergingProvider):
        async def select_pages(self, evidence, wiki_map):
            seen["selecting"] = jobs.active()
            return await super().select_pages(evidence, wiki_map)

        async def synthesize(self, evidence, context, wiki_map=None):
            seen["synthesizing"] = jobs.active()
            return await super().synthesize(evidence, context, wiki_map)

    jobs = Jobs(store, Recording(RETIRE_BETA))
    job = jobs.enqueue(project, "human:owner", "new.txt", b"Alpha and beta are the same thing.")
    await jobs.run(project, job["id"])

    selecting = seen["selecting"]["items"][0]
    assert selecting["state"] == "synthesizing" and selecting["stage"] == "selecting"
    assert selecting["started_at"] and selecting["stage_started_at"] and selecting["pages"] is None
    assert seen["selecting"]["counts"]["stages"] == {"selecting": 1}
    synthesizing = seen["synthesizing"]["items"][0]
    assert synthesizing["stage"] == "synthesizing"
    assert synthesizing["stage_started_at"] >= selecting["stage_started_at"]
    assert seen["synthesizing"]["counts"] == {
        "running": 1,
        "queued": 0,
        "waiting": 0,
        "needs_review": 0,
        "stages": {"synthesizing": 1},
    }

    # The merge waits for review; the waiting list shows the page it writes and the one it retires.
    assert jobs.active()["items"] == [] and jobs.active()["counts"]["needs_review"] == 1
    [review] = jobs.reviews()
    assert review["pages"] == ["concepts/alpha"] and review["retired"] == ["concepts/beta"]
    assert review["outdated"] is False


async def test_merge_suggestions_wait_as_reorganise_reviews(store, project):
    store.write_page(project, "concepts/alpha", sourced("Alpha", "src-a"), None, "agent:x", create=True)
    store.write_page(project, "concepts/beta", sourced("Beta", "src-b"), None, "agent:x", create=True)

    class Clustering(MergingProvider):
        async def structured(self, content, instructions, schema):
            if schema.__name__ == "PageClusters":
                seen.append(jobs.active()["items"][0]["stage"])
                return {"clusters": [["concepts/alpha", "concepts/beta"]]}, {"total_tokens": 1}
            seen.append(jobs.active()["items"][0]["stage"])
            return await self.synthesize([{"id": "src-a"}], [], None)

    seen = []
    jobs = Jobs(store, Clustering(RETIRE_BETA, ["src-a", "src-b"]))
    job = jobs.enqueue_reorganise(project, "human:owner")
    await jobs.run(project, job["id"])
    assert seen == ["selecting", "synthesizing"]
    [review] = jobs.reviews()
    assert review["kind"] == "suggest_merges" and review["job_id"] == job["id"]
    assert review["pages"] == ["concepts/alpha"] and review["retired"] == ["concepts/beta"]


def test_dismiss_refuses_unknown_jobs(store, project):
    with pytest.raises(MaceError) as missing:
        Jobs(store, FakeProvider()).dismiss(project, "00000000-0000-0000-0000-000000000000")
    assert missing.value.code == "JOB_NOT_FOUND"
