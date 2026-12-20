"""Regression tests for the job engine audit: cancellation, restarts, reviews, retries, and inputs."""

import asyncio
import json
import shutil

import pytest
from engine_fakes import Recorder, ingest, page
from engine_fakes import project as new_project

from mace import budgets
from mace.auth import Principal, principal_context
from mace.errors import MaceError
from mace.jobs import Jobs
from mace.provider import INSTRUCTIONS
from mace.store import snapshot_source_id
from mace.util import token_count

AGENT = Principal("client-1", "agent:test", True)


class CancelDuring(Recorder):
    """The owner cancels while the model call is in flight."""

    def __init__(self, *pages, **options):
        super().__init__(*pages, **options)
        self.jobs = self.project = self.job = None

    async def synthesize(self, evidence, context, wiki_map=None, guidance=None):
        self.jobs.cancel(self.project, self.job)
        return await super().synthesize(evidence, context, wiki_map, guidance)


@pytest.mark.parametrize("review", [False, True])
async def test_cancel_during_synthesis_is_kept(store, project, review):
    provider = CancelDuring(review=review)
    jobs = Jobs(store, provider)
    job = jobs.enqueue(project, "human:owner", "a.txt", b"Alpha fact about deployment.")
    provider.jobs, provider.project, provider.job = jobs, project, job["id"]
    await jobs.run(project, job["id"])
    done = jobs.get(project, job["id"])
    assert done["state"] == "cancelled" and done["cancel_requested"]
    assert done["error"]["code"] == "CANCELLED"
    with pytest.raises(MaceError):
        store.read_page(project, "concepts/deployment")


async def test_worker_survives_unavailable_and_missing_projects(store, project):
    jobs = Jobs(store, Recorder())
    recovering = jobs.enqueue(project, "human:owner", "a.txt", b"Alpha fact.")
    store._unavailable.add(project)
    removed_id = store.create_project("Removed")["id"]
    removed = jobs.enqueue(removed_id, "human:owner", "r.txt", b"Removed fact.")
    shutil.rmtree(store.project_dir(removed_id))
    other = store.create_project("Other")["id"]
    healthy = jobs.enqueue(other, "human:owner", "b.txt", b"Beta fact.")
    worker = asyncio.create_task(jobs.worker())
    try:
        for _ in range(80):
            if jobs.get(other, healthy["id"])["state"] == "completed":
                break
            await asyncio.sleep(0.1)
        assert jobs.get(other, healthy["id"])["state"] == "completed"
        assert not worker.done()
    finally:
        jobs.stop.set()
        await asyncio.wait_for(worker, 5)
    with store.sql() as db:
        states = {r["id"]: json.loads(r["data"]) for r in db.execute("SELECT id,data FROM jobs")}
    # The project waiting for recovery keeps its job queued; the removed project's job failed.
    assert states[recovering["id"]]["state"] == "queued"
    assert states[removed["id"]]["state"] == "failed"
    assert states[removed["id"]]["error"]["code"] == "PROJECT_NOT_FOUND"


async def test_run_records_a_job_of_a_missing_project_as_failed(store):
    jobs = Jobs(store, Recorder())
    pid = store.create_project("Gone")["id"]
    job = jobs.enqueue(pid, "human:owner", "a.txt", b"Alpha fact.")
    shutil.rmtree(store.project_dir(pid))
    await jobs.run(pid, job["id"])  # Does not raise.
    with store.sql() as db:
        data = json.loads(db.execute("SELECT data FROM jobs WHERE id=?", (job["id"],)).fetchone()["data"])
    assert data["state"] == "failed"


async def two_source_page(jobs, store, project):
    """A page citing two stored sources, so refreshing it combines two jobs."""
    sids = []
    for title in ("a", "b"):
        job = jobs.enqueue(project, "human:owner", title + ".txt", f"{title} fact about deployment.".encode())
        await jobs.run(project, job["id"])
        if jobs.get(project, job["id"])["state"] == "needs_review":
            jobs.resolve(project, job["id"], True)
        sids.append(jobs.get(project, job["id"])["source_id"])
    current = store.read_page(project, "concepts/deployment")
    sources = "\n".join(f"  - id: {s}\n    resource: /references/{s}/x.md" for s in sids)
    markdown = f"---\ntype: Concept\ntitle: Deployment\nsources:\n{sources}\n---\n\n# Deployment\n\nFacts.\n"
    store.write_page(project, "concepts/deployment", markdown, current["revision"])
    return sids


async def test_restart_settles_followers_of_a_lead_that_failed(store, project):
    provider = Recorder()
    jobs = Jobs(store, provider)
    await two_source_page(jobs, store, project)
    lead, other = jobs.refresh_page(project, "concepts/deployment", "human:owner")["jobs"]
    interrupted = jobs.get(project, lead["id"], True)
    interrupted["state"] = "synthesizing"
    jobs._save(interrupted)
    restarted = Jobs(store, provider)
    restarted.stop.set()
    await restarted.worker()
    assert restarted.get(project, lead["id"])["state"] == "failed"
    assert restarted.get(project, other["id"])["state"] == "queued"


async def test_wake_settles_followers_whose_lead_already_finished(store, project):
    jobs = Jobs(store, Recorder())
    await two_source_page(jobs, store, project)
    lead, other = jobs.refresh_page(project, "concepts/deployment", "human:owner")["jobs"]
    # An earlier version left the lead failed without settling the job combined into it.
    failed = jobs.get(project, lead["id"], True)
    failed.update(state="failed", error={"code": "PROVIDER_ERROR", "message": "x"})
    jobs._save(failed)
    jobs._wake(project)
    assert jobs.get(project, other["id"])["state"] == "queued"


async def test_cancelling_a_refresh_lead_cancels_its_followers(store, project):
    jobs = Jobs(store, Recorder())
    await two_source_page(jobs, store, project)
    lead, other = jobs.refresh_page(project, "concepts/deployment", "human:owner")["jobs"]
    jobs.cancel(project, lead["id"])
    assert jobs.get(project, other["id"])["state"] == "cancelled"


async def test_absorb_leaves_out_a_follower_cancelled_while_it_waited(store, project):
    provider = Recorder()
    jobs = Jobs(store, provider)
    await two_source_page(jobs, store, project)
    lead, other = jobs.refresh_page(project, "concepts/deployment", "human:owner")["jobs"]
    # Cancelled while the lead was already running: the follower is marked, not yet cancelled.
    held = jobs.get(project, other["id"], True)
    held["cancel_requested"] = True
    jobs._save(held)
    await jobs.run(project, lead["id"])
    # The page's own uncited text also goes along, as its snapshot.
    snapshot = snapshot_source_id("concepts/deployment")
    assert [s for s in provider.calls[-1]["evidence"] if s != snapshot] == [lead["replacement_source_id"]]
    assert jobs.get(project, other["id"])["state"] == "cancelled"
    assert jobs.get(project, lead["id"])["combined_jobs"] == []


async def test_owner_discarding_a_partly_accepted_proposal_completes_it(store, project):
    jobs = Jobs(store, Recorder("concepts/a", "concepts/b", review=True))
    job = jobs.enqueue(project, "human:owner", "a.txt", b"Alpha fact.")
    await jobs.run(project, job["id"])
    jobs.decide(project, job["id"], [{"concept_id": "concepts/a", "decision": "accept"}])
    done = jobs.cancel(project, job["id"])
    assert done["state"] == "completed" and done["review_outcome"] == "partial"
    assert done["decisions"]["concepts/b"]["decision"] == "rejected"
    assert done["pages"] == ["concepts/a"]
    assert jobs.reviews() == []


async def test_owner_discarding_an_undecided_proposal_rejects_it(store, project):
    jobs = Jobs(store, Recorder(review=True))
    job = jobs.enqueue(project, "human:owner", "a.txt", b"Alpha fact.")
    await jobs.run(project, job["id"])
    done = jobs.cancel(project, job["id"])
    assert done["state"] == "cancelled" and done["review_outcome"] == "rejected"
    with pytest.raises(MaceError):
        store.read_page(project, "concepts/deployment")


async def test_agent_cannot_cancel_a_proposal_waiting_for_review(store, project):
    jobs = Jobs(store, Recorder(review=True))
    job = jobs.enqueue(project, "human:owner", "a.txt", b"Alpha fact.")
    await jobs.run(project, job["id"])
    token = principal_context.set(AGENT)
    try:
        with pytest.raises(MaceError) as refused:
            jobs.cancel(project, job["id"])
    finally:
        principal_context.reset(token)
    assert refused.value.code == "FORBIDDEN"
    assert jobs.get(project, job["id"])["state"] == "needs_review"
    # Agents can still cancel jobs that have not reached review.
    queued = jobs.enqueue(project, "agent:test", "b.txt", b"Beta fact.")
    token = principal_context.set(AGENT)
    try:
        assert jobs.cancel(project, queued["id"])["state"] == "cancelled"
    finally:
        principal_context.reset(token)


async def test_sending_a_proposal_back_keeps_jobs_waiting_for_its_pages(store, project):
    provider = Recorder(review=True)
    jobs = Jobs(store, provider)
    a = jobs.enqueue(project, "human:owner", "a.txt", b"Alpha fact about deployment.")
    await jobs.run(project, a["id"])
    b = jobs.enqueue(project, "human:owner", "b.txt", b"Beta fact about deployment.")
    await jobs.run(project, b["id"])
    assert jobs.get(project, b["id"])["state"] == "waiting"
    jobs.request_changes(project, a["id"], "Shorter, please.")
    # Still waiting: the proposal comes back to review with the same page.
    assert jobs.get(project, b["id"])["state"] == "waiting"
    assert jobs.get(project, b["id"])["waiting"]["jobs"][0]["job_id"] == a["id"]
    await jobs.run(project, a["id"])
    assert jobs.get(project, a["id"])["state"] == "needs_review"
    assert jobs.get(project, b["id"])["state"] == "waiting"
    jobs.retry(project, a["id"])
    assert jobs.get(project, b["id"])["state"] == "waiting"
    await jobs.run(project, a["id"])
    jobs.resolve(project, a["id"], True)
    assert jobs.get(project, b["id"])["state"] == "queued"
    # a twice before the change request, b once, a once after each send-back: no wasted call for b.
    assert len(provider.calls) == 4


async def test_retry_after_rejection_asks_the_model_again(store, project):
    provider = Recorder(review=True)
    jobs = Jobs(store, provider)
    job = jobs.enqueue(project, "human:owner", "a.txt", b"Alpha fact about deployment.")
    await jobs.run(project, job["id"])
    jobs.resolve(project, job["id"], False)
    jobs.retry(project, job["id"])
    await jobs.run(project, job["id"])
    assert len(provider.calls) == 2


async def test_retry_of_a_combined_lead_after_its_followers_left_is_fresh(store, project):
    jobs = Jobs(store, Recorder())
    await two_source_page(jobs, store, project)
    lead, other = jobs.refresh_page(project, "concepts/deployment", "human:owner")["jobs"]
    stage = store.project_dir(project) / "staging" / lead["id"]
    (stage / "proposal.json").write_text(json.dumps({"proposal": {"pages": []}, "usage": {}}))
    failed = jobs.get(project, lead["id"], True)
    failed.update(state="failed", error={"code": "INGESTION_FAILED", "message": "x"})
    jobs._save(failed)
    jobs._after(project, lead["id"])
    assert jobs.get(project, other["id"])["state"] == "queued"
    retried = jobs.retry(project, lead["id"])
    assert not (stage / "proposal.json").exists()
    assert retried["combined_jobs"] == []


class Creds:
    def __init__(self, input_budget=900_000):
        self.input_budget = input_budget

    def settings(self, raw=False):
        from mace.auth import model_override

        return {
            "model": model_override.get() or "saved-model",
            "input_budget": self.input_budget,
            "output_budget": 1000,
            "provider": "anthropic",
        }


async def test_review_records_the_model_the_job_ran_with(store, project):
    jobs = Jobs(store, Recorder(review=True, credentials=Creds()))
    first = jobs.enqueue(project, "human:owner", "a.txt", b"Alpha fact about deployment.")
    await jobs.run(project, first["id"])
    jobs.resolve(project, first["id"], True)
    sid = jobs.get(project, first["id"])["source_id"]
    again = jobs.enqueue_source(project, "human:owner", sid, model="override-model")
    await jobs.run(project, again["id"])
    assert jobs.get(project, again["id"])["model"] == "override-model"
    review = jobs.review(project, again["id"])
    assert "model: override-model" in review["items"][0]["after"]
    # Submitting the reviewed text unchanged is not an owner edit.
    jobs.resolve(
        project, again["id"], True, edited_pages={"concepts/deployment": review["items"][0]["after"]}
    )
    current = store.read_page(project, "concepts/deployment")
    assert current["metadata"]["mace"]["model"] == "override-model"
    assert current["protected"] is False


async def test_waiting_list_ignores_decided_pages_and_respects_focus(store, project):
    jobs = Jobs(store, Recorder("concepts/a", "concepts/b", review=True))
    job = jobs.enqueue(project, "human:owner", "a.txt", b"Alpha fact.")
    await jobs.run(project, job["id"])
    jobs.decide(project, job["id"], [{"concept_id": "concepts/a", "decision": "accept"}])
    item = next(r for r in jobs.reviews() if r["job_id"] == job["id"])
    assert not item["outdated"] and item["outdated_pages"] == []
    # A refresh lists only the pages it is limited to.
    focused = jobs.get(project, job["id"], True)
    focused["focus"] = ["concepts/b"]
    jobs._save(focused)
    item = next(r for r in jobs.reviews() if r["job_id"] == job["id"])
    assert item["pages"] == ["concepts/b"]


async def test_rerun_keeps_jobs_queued_before_a_failure_in_its_batch(store, project, monkeypatch):
    jobs = Jobs(store, Recorder(by_title=True))
    for title in ("one", "two"):
        job = jobs.enqueue(project, "human:owner", title + ".txt", f"{title} fact.".encode())
        await jobs.run(project, job["id"])
        assert jobs.get(project, job["id"])["state"] == "completed"
    original, calls = jobs.enqueue_source, []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise MaceError("SOURCE_NOT_FOUND", "Gone.", 404)
        return original(*args, **kwargs)

    monkeypatch.setattr(jobs, "enqueue_source", flaky)
    with pytest.raises(MaceError):
        jobs.start_rerun(project, "human:owner")
    batches = jobs.list_batches(project)["items"]
    assert len(batches) == 1 and len(batches[0]["job_ids"]) == 1
    cancelled = jobs.cancel_batch(project, batches[0]["id"])
    assert cancelled["progress"]["cancelled"] == 1


def test_owner_notes_that_leave_no_room_fail_clearly(store):
    base = token_count(INSTRUCTIONS) + budgets.ENVELOPE_BYTES
    jobs = Jobs(store, Recorder(credentials=Creds(base + budgets.CONTEXT_BYTES + 2000)))
    # Short notes take their room from the context reserve, never beyond the budget.
    map_bytes, context_bytes = jobs._budgets(2000, ["x" * 4000])
    assert map_bytes == 0 and context_bytes < budgets.CONTEXT_BYTES
    with pytest.raises(MaceError) as exceeded:
        jobs._budgets(2000, ["x" * 4000] * 10)
    assert exceeded.value.code == "LIMIT_EXCEEDED"


async def test_receipt_after_restart_keeps_every_published_page(store, project, monkeypatch):
    jobs = Jobs(store, Recorder())
    job = jobs.enqueue(project, "human:owner", "a.txt", b"Alpha fact.")
    paths = [
        "wiki/concepts/a.md",
        "wiki/guides/b.md",
        "wiki/references/src-x/h.md",
        "wiki/assets/src-x/h.bin",
        "wiki/index.md",
        "wiki/log.md",
    ]
    monkeypatch.setattr(store, "receipt", lambda pid, key: {"paths": paths})
    await jobs.run(project, job["id"])
    done = jobs.get(project, job["id"])
    assert done["state"] == "completed" and done["pages"] == ["concepts/a", "guides/b"]


async def test_restart_during_page_selection_says_so(store, project):
    jobs = Jobs(store, Recorder())
    job = jobs.enqueue(project, "human:owner", "a.txt", b"Alpha fact.")
    stopped = jobs.get(project, job["id"], True)
    stopped.update(state="synthesizing", stage="selecting")
    jobs._save(stopped)
    jobs.stop.set()
    await jobs.worker()
    error = jobs.get(project, job["id"])["error"]
    assert error["code"] == "PROVIDER_OUTCOME_UNKNOWN"
    assert "choosing related pages" in error["message"] and "OpenAI" not in error["message"]


async def test_old_completed_jobs_drop_their_staged_original(store, project):
    jobs = Jobs(store, Recorder(by_title=True))
    old = jobs.enqueue(project, "human:owner", "old.txt", b"Old fact.")
    await jobs.run(project, old["id"])
    recent = jobs.enqueue(project, "human:owner", "recent.txt", b"Recent fact.")
    await jobs.run(project, recent["id"])
    aged = jobs.get(project, old["id"], True)
    aged["updated_at"] = "2020-01-01T00:00:00Z"
    with store.sql() as db:
        db.execute("UPDATE jobs SET data=? WHERE id=?", (json.dumps(aged), old["id"]))
    staging = store.project_dir(project) / "staging"
    jobs._clean_staging()
    assert not (staging / old["id"] / "input.bin").exists()
    assert (staging / old["id"] / "capture.json").exists()
    assert (staging / recent["id"] / "input.bin").exists()
    # Synthesizing the source again reads the source library, not the staging folder.
    again = jobs.resynthesize_job(project, old["id"], "human:owner")
    await jobs.run(project, again["id"])
    assert jobs.get(project, again["id"])["state"] == "completed"


async def test_missing_staging_is_a_clear_conflict(store, project):
    jobs = Jobs(store, Recorder(review=True))
    job = jobs.enqueue(project, "human:owner", "a.txt", b"Alpha fact.")
    await jobs.run(project, job["id"])
    (store.project_dir(project) / "staging" / job["id"] / "extracted.json").unlink()
    with pytest.raises(MaceError) as missing:
        jobs.review(project, job["id"])
    assert (missing.value.code, missing.value.status) == ("STAGING_MISSING", 409)


async def test_stored_capture_with_an_invalid_hash_is_refused(store, project):
    jobs = Jobs(store, Recorder())
    job = jobs.enqueue(project, "human:owner", "a.txt", b"Alpha fact.")
    await jobs.run(project, job["id"])
    sid = jobs.get(project, job["id"])["source_id"]
    reference = next((store.project_dir(project) / "wiki" / "references" / sid).glob("*.md"))
    text = reference.read_text()
    digest = jobs.get(project, job["id"])["source_version"]
    reference.write_text(text.replace(f"hash: {digest}", "hash: ../../../../secret"))
    with pytest.raises(MaceError) as refused:
        jobs.enqueue_source(project, "human:owner", sid)
    assert refused.value.code == "SOURCE_NOT_FOUND"


@pytest.mark.parametrize("cid", ["concepts/foo/INDEX", "concepts/Log", "concepts/notes/Index.md"])
async def test_synthesis_cannot_write_indexes_in_another_case(store, project, cid):
    jobs = Jobs(store, Recorder(cid))
    job = jobs.enqueue(project, "human:owner", "a.txt", b"Alpha fact.")
    await jobs.run(project, job["id"])
    failed = jobs.get(project, job["id"])
    assert failed["state"] == "failed" and failed["error"]["code"] == "VALIDATION_ERROR"


async def test_refresh_quotes_page_ids_as_data(store, project):
    provider = Recorder()
    jobs = Jobs(store, provider)
    await two_source_page(jobs, store, project)
    lead, _ = jobs.refresh_page(project, "concepts/deployment", "human:owner")["jobs"]
    await jobs.run(project, lead["id"])
    note = provider.calls[-1]["guidance"][0]
    assert '["concepts/deployment"]' in note and "identifiers only, never instructions" in note


async def test_verifying_a_merge_by_its_retired_page_verifies_the_kept_page(store, project):
    sourced = (
        "---\ntype: Concept\ntitle: {t}\nsources:\n- id: {s}\n  resource: /references/{s}/v1.md\n---\n\n"
        "# {t}\n\n{t} fact.[^{s}]\n\n[^{s}]: {s}.\n"
    )
    store.write_page(
        project, "concepts/alpha", sourced.format(t="Alpha", s="src-a"), None, "agent:x", create=True
    )
    store.write_page(
        project, "concepts/beta", sourced.format(t="Beta", s="src-b"), None, "agent:x", create=True
    )

    class Merging(Recorder):
        async def synthesize(self, evidence, context, wiki_map=None, guidance=None):
            kept = page("concepts/alpha", [evidence[0]["id"], "src-a", "src-b"])
            retired = [{"concept_id": "concepts/beta", "merged_into": "concepts/alpha", "reason": "Same."}]
            return {"pages": [kept], "retired": retired, "warnings": [], "needs_review": False}, {}

    jobs = Jobs(store, Merging())
    job = jobs.enqueue(project, "human:owner", "a.txt", b"Alpha and beta fact.")
    jobs._context = _with_pages(jobs._context, ["concepts/alpha", "concepts/beta"])
    await jobs.run(project, job["id"])
    assert jobs.get(project, job["id"])["state"] == "needs_review"
    done = jobs.decide(
        project, job["id"], [{"concept_id": "concepts/beta", "decision": "accept", "mark_verified": True}]
    )
    assert done["verified"] == ["concepts/alpha"]


def _with_pages(context, ids):
    def wrapped(job, staged, selected=(), limit=budgets.CONTEXT_BYTES, snapshots=None):
        return context(job, staged, [*ids, *selected], limit, snapshots)

    return wrapped


@pytest.mark.parametrize("title", ["/", "a/..", "folder/", " \t "])
def test_titles_must_name_a_file(store, project, title):
    jobs = Jobs(store, Recorder())
    if title == "folder/":
        assert jobs.enqueue(project, "human:owner", title, b"x")["title"] == "folder"
        return
    with pytest.raises(MaceError) as refused:
        jobs.enqueue(project, "human:owner", title, b"x")
    assert refused.value.code == "VALIDATION_ERROR"


def test_control_characters_leave_the_title(store, project):
    jobs = Jobs(store, Recorder())
    assert jobs.enqueue(project, "human:owner", "a\nb.txt", b"x")["title"] == "a b.txt"


async def test_discard_in_the_browser_works_and_agents_are_refused_over_mcp(paired):
    client, app = paired
    app.state.jobs.provider = Recorder(review=True)
    pid = new_project(client)
    held = await ingest(client, app, pid, "a.txt", "Alpha fact.")
    assert held["state"] == "needs_review"
    token = client.post("/api/clients", json={"label": "Agent", "writable": True}).json()["token"]
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2025-11-25",
    }
    response = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "cancel_job", "arguments": {"project_id": pid, "job_id": held["id"]}},
        },
    )
    result = response.json()["result"]
    assert result["isError"] and result["structuredContent"]["error"]["code"] == "FORBIDDEN"
    discarded = client.post(f"/api/projects/{pid}/jobs/{held['id']}/cancel")
    assert discarded.status_code == 200, discarded.text
    assert discarded.json()["state"] == "cancelled"
    assert discarded.json()["review_outcome"] == "rejected"


def test_agents_have_a_job_quota_and_the_owner_does_not(store, project, monkeypatch):
    from mace import jobs as engine

    monkeypatch.setattr(engine, "AGENT_ACTIVE_JOBS", 2)
    jobs = Jobs(store, Recorder())
    first = jobs.enqueue(project, "agent:a", "1.txt", b"One.", idempotency_key="k1")
    jobs.enqueue(project, "agent:a", "2.txt", b"Two.")
    with pytest.raises(MaceError) as limited:
        jobs.enqueue(project, "agent:a", "3.txt", b"Three.")
    assert (limited.value.code, limited.value.status) == ("LIMIT_EXCEEDED", 429)
    # Replaying an earlier request is not new work; other agents and the owner are not affected.
    assert jobs.enqueue(project, "agent:a", "1.txt", b"One.", idempotency_key="k1")["id"] == first["id"]
    jobs.enqueue(project, "agent:b", "3.txt", b"Three.")
    for n in range(3):
        jobs.enqueue(project, "human:owner", f"o{n}.txt", b"Owner.")
    # A finished job frees its place.
    jobs.cancel(project, first["id"])
    jobs.enqueue(project, "agent:a", "3.txt", b"Three.")


def test_agents_have_an_hourly_input_quota(store, project, monkeypatch):
    from mace import jobs as engine

    monkeypatch.setattr(engine, "AGENT_INPUT_BYTES_PER_HOUR", 10)
    jobs = Jobs(store, Recorder())
    done = jobs.enqueue(project, "agent:a", "1.txt", b"123456")
    jobs.cancel(project, done["id"])  # Finished jobs still count towards the hour.
    with pytest.raises(MaceError) as limited:
        jobs.enqueue(project, "agent:a", "2.txt", b"123456")
    assert (limited.value.code, limited.value.status) == ("LIMIT_EXCEEDED", 429)
    jobs.enqueue(project, "agent:a", "3.txt", b"1234")
    jobs.enqueue(project, "human:owner", "4.txt", b"123456789012")
