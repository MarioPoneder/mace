"""One pending change per page: proposals wait for the review of a page, then run again together."""

import json

from engine_fakes import Recorder, ingest, job_state, project, queue_text
from test_merging import RETIRE_BETA, MergingProvider, sourced

from mace.jobs import Jobs


async def seed(client, app, pid):
    """A published page, then a proposal for it that waits for review."""
    provider = app.state.jobs.provider = Recorder()
    await ingest(client, app, pid, "seed", "Run staging before production.")
    provider.review = True
    held = await ingest(client, app, pid, "held", "Run staging twice.")
    assert held["state"] == "needs_review"
    return provider, held


async def test_a_job_for_a_page_in_review_waits_and_runs_again_afterwards(paired):
    client, app = paired
    pid = project(client)
    provider, held = await seed(client, app, pid)
    provider.review = False
    calls = len(provider.calls)
    late = await ingest(client, app, pid, "late", "Run integration tests.")
    assert late["state"] == "waiting" and "proposal" not in late
    assert late["waiting"]["reason"] == "review"
    assert late["waiting"]["jobs"] == [
        {"job_id": held["id"], "title": "held.txt", "concept_ids": ["concepts/deployment"], "in_review": True}
    ]
    assert late["waiting_reason"] == "Waiting for your review of concepts/deployment (in “held.txt”)."
    listed = {j["id"]: j for j in client.get(f"/api/projects/{pid}/jobs").json()["items"]}
    assert listed[late["id"]]["state"] == "waiting"
    assert len(provider.calls) == calls + 1

    response = client.post(
        f"/api/projects/{pid}/jobs/{held['id']}/review/pages",
        json={"decisions": [{"concept_id": "concepts/deployment", "decision": "accept"}]},
    )
    assert response.status_code == 200, response.text
    queued = job_state(client, pid, late["id"])
    assert queued["state"] == "queued" and "waiting" not in queued
    assert queued["prefer_pages"] == ["concepts/deployment"]
    await app.state.jobs.run(pid, late["id"])
    # Synthesized again against the page as the accepted review left it.
    assert provider.calls[-1]["context"][0] == "concepts/deployment"
    accepted = app.state.store.read_page(pid, "concepts/deployment")
    assert job_state(client, pid, late["id"])["state"] == "needs_review"
    review = client.get(f"/api/projects/{pid}/jobs/{late['id']}/review").json()
    assert review["outdated"] == [] and review["items"][0]["before"] == accepted["markdown"]


async def test_waiting_jobs_for_the_same_page_run_together(paired):
    client, app = paired
    pid = project(client)
    provider, held = await seed(client, app, pid)
    b = await ingest(client, app, pid, "b", "Run integration tests.")
    c = await ingest(client, app, pid, "c", "Run smoke tests.")
    assert b["state"] == c["state"] == "waiting"

    client.post(f"/api/projects/{pid}/jobs/{held['id']}/review", json={"accept": True})
    lead, other = job_state(client, pid, b["id"]), job_state(client, pid, c["id"])
    assert lead["state"] == "queued" and lead["combined_jobs"] == [c["id"]]
    assert other["state"] == "waiting" and other["waiting"] == {
        "reason": "combined",
        "combined_into": b["id"],
        "since": other["waiting"]["since"],
    }
    assert other["waiting_reason"] == "Runs together with “b.txt”."

    calls = len(provider.calls)
    await app.state.jobs.run(pid, b["id"])
    assert len(provider.calls) == calls + 1
    assert provider.calls[-1]["evidence"] == [b["source_id"], c["source_id"]]
    review = client.get(f"/api/projects/{pid}/jobs/{b['id']}/review").json()
    assert [s["job_id"] for s in review["sources"]] == [b["id"], c["id"]]
    after = review["items"][0]["after"]
    assert b["source_id"] in after and c["source_id"] in after
    done = client.post(f"/api/projects/{pid}/jobs/{b['id']}/review", json={"accept": True}).json()
    assert done["state"] == "completed"
    combined = job_state(client, pid, c["id"])
    assert combined["state"] == "completed" and combined["combined_into"] == b["id"]
    assert combined["pages"] == done["pages"]
    sources = {s["source_id"] for s in client.get(f"/api/projects/{pid}/sources").json()["items"]}
    assert {b["source_id"], c["source_id"]} <= sources


async def test_rejecting_a_combined_proposal_cancels_its_sources_and_failure_releases_them(paired):
    client, app = paired
    pid = project(client)
    provider, held = await seed(client, app, pid)
    b = await ingest(client, app, pid, "b", "Run integration tests.")
    c = await ingest(client, app, pid, "c", "Run smoke tests.")
    client.post(f"/api/projects/{pid}/jobs/{held['id']}/review", json={"accept": False})
    await app.state.jobs.run(pid, b["id"])
    assert job_state(client, pid, b["id"])["state"] == "needs_review"
    client.post(f"/api/projects/{pid}/jobs/{b['id']}/review", json={"accept": False})
    assert job_state(client, pid, c["id"])["state"] == "cancelled"

    # A lead that fails lets each source run on its own.
    d = await ingest(client, app, pid, "d", "Run load tests.")
    e = await ingest(client, app, pid, "e", "Run chaos tests.")
    held2 = await ingest(client, app, pid, "held2", "Run nothing.")
    assert d["state"] == "needs_review" and e["state"] == held2["state"] == "waiting"
    client.post(f"/api/projects/{pid}/jobs/{d['id']}/review", json={"accept": False})
    assert job_state(client, pid, e["id"])["combined_jobs"] == [held2["id"]]

    async def broken(*args, **kwargs):
        return {"pages": [{"concept_id": "index"}]}, {}

    provider.synthesize, working = broken, provider.synthesize
    await app.state.jobs.run(pid, e["id"])
    provider.synthesize = working
    assert job_state(client, pid, e["id"])["state"] == "failed"
    released = job_state(client, pid, held2["id"])
    assert released["state"] == "queued" and "waiting" not in released


async def test_a_page_retired_by_a_pending_merge_holds_other_jobs(store, project):
    store.write_page(project, "concepts/alpha", sourced("Alpha", "src-a"), None, "agent:x", create=True)
    store.write_page(project, "concepts/beta", sourced("Beta", "src-b"), None, "agent:x", create=True)
    for name in ("gamma", "delta", "epsilon"):
        store.write_page(project, f"concepts/{name}", sourced(name, "src-d"), None, "agent:x", create=True)
    jobs = Jobs(store, MergingProvider(RETIRE_BETA))
    merge = jobs.enqueue(project, "human:owner", "merge.txt", b"Alpha and beta are one.")
    await jobs.run(project, merge["id"])
    assert jobs.get(project, merge["id"])["state"] == "needs_review"

    class BetaOnly(Recorder):
        async def select_pages(self, evidence, wiki_map):
            return {"concept_ids": ["concepts/beta"]}, {"total_tokens": 1}

    jobs.provider = BetaOnly("concepts/beta")
    other = jobs.enqueue(project, "human:owner", "beta.txt", b"More about beta.")
    await jobs.run(project, other["id"])
    waiting = jobs.get(project, other["id"])
    assert waiting["state"] == "waiting"
    assert waiting["waiting"]["jobs"][0]["concept_ids"] == ["concepts/beta"]

    # A waiting job can be cancelled, and survives a restart as it is.
    third = jobs.enqueue(project, "human:owner", "beta2.txt", b"Even more about beta.")
    await jobs.run(project, third["id"])
    assert jobs.get(project, third["id"])["state"] == "waiting"
    assert jobs.cancel(project, third["id"])["state"] == "cancelled"
    jobs.stop.set()
    await jobs.worker()
    assert jobs.get(project, other["id"])["state"] == "waiting"


async def test_waiting_state_over_the_api_and_cancel(paired):
    client, app = paired
    pid = project(client)
    await seed(client, app, pid)
    job = queue_text(client, pid, "late", "Run integration tests.")
    await app.state.jobs.run(pid, job["id"])
    response = client.post(f"/api/projects/{pid}/jobs/{job['id']}/cancel")
    assert response.status_code == 200 and response.json()["state"] == "cancelled"
    assert json.loads(json.dumps(response.json()))["waiting"]["reason"] == "review"


async def test_waiting_jobs_show_in_active_jobs_with_their_reason(paired):
    client, app = paired
    pid = project(client)
    _, held = await seed(client, app, pid)
    late = await ingest(client, app, pid, "late", "Run integration tests.")
    active = client.get("/api/jobs/active").json()
    assert active["counts"]["waiting"] == 1
    assert active["counts"]["running"] == 0 and active["counts"]["queued"] == 0
    assert active["counts"]["needs_review"] == 1
    [item] = active["items"]
    assert item["job_id"] == late["id"] and item["state"] == item["stage"] == "waiting"
    assert item["waiting"]["jobs"][0]["job_id"] == held["id"]
    assert item["waiting_reason"].startswith("Waiting for your review of concepts/deployment")
    assert item["started_at"] is None and item["model"] is None
