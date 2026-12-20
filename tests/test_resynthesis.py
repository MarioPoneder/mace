"""Synthesizing again: one source, the sources of a page, and whole-project reruns in a batch."""

import pytest
from engine_fakes import Recorder, ingest, job_state, project

from mace.auth import OWNER
from mace.jobs import MERGE_TITLE, Jobs


@pytest.fixture(autouse=True)
def no_provider_keys(monkeypatch):
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)


async def test_synthesize_a_completed_source_again(paired):
    client, app = paired
    provider = app.state.jobs.provider = Recorder()
    pid = project(client)
    first = await ingest(client, app, pid, "guide", "Run staging before production.")
    assert first["state"] == "completed" and len(provider.calls) == 1
    sid = first["source_id"]

    # Submitting identical content again reuses the completed capture without a model call.
    again = await ingest(client, app, pid, "guide", "Run staging before production.")
    assert again["duplicate_of"] == first["id"] and len(provider.calls) == 1

    # Synthesize again forces a new synthesis of the stored capture, under the same source.
    response = client.post(f"/api/projects/{pid}/sources/{sid}/resynthesize", json={})
    assert response.status_code == 200, response.text
    job = response.json()
    assert job["state"] == "queued" and job["force"] is True and job["trigger"] == "resynthesize"
    await app.state.jobs.run(pid, job["id"])
    done = job_state(client, pid, job["id"])
    assert done["state"] == "completed", done
    assert done["source_id"] == sid and done["source_version"] == first["source_version"]
    assert len(provider.calls) == 2 and provider.calls[1]["evidence"] == [sid]
    assert len(client.get(f"/api/projects/{pid}/sources").json()["items"][0]["versions"]) == 1
    page = client.get(f"/api/projects/{pid}/page", params={"concept_id": "concepts/deployment"}).json()
    assert "Fact 2" in page["markdown"]

    # The same from a finished job.
    response = client.post(f"/api/projects/{pid}/jobs/{first['id']}/resynthesize")
    assert response.status_code == 200, response.text
    assert response.json().get("source_id") is None and response.json()["replacement_source_id"] == sid

    unknown = client.post(f"/api/projects/{pid}/sources/src-{'0' * 24}/resynthesize", json={})
    assert unknown.status_code == 404


async def test_synthesize_again_with_another_model(paired):
    client, app = paired
    credentials = app.state.credentials
    credentials.save_settings(provider="anthropic", model="claude-opus-5-5")
    app.state.jobs.provider = Recorder(credentials=credentials)
    pid = project(client)
    first = await ingest(client, app, pid, "guide", "Run staging before production.")
    page = client.get(f"/api/projects/{pid}/page", params={"concept_id": "concepts/deployment"}).json()
    assert page["metadata"]["mace"]["model"] == "claude-opus-5-5"
    job = client.post(
        f"/api/projects/{pid}/sources/{first['source_id']}/resynthesize", json={"model": "claude-haiku-5-5"}
    ).json()
    assert job["requested_model"] == "claude-haiku-5-5"
    await app.state.jobs.run(pid, job["id"])
    assert job_state(client, pid, job["id"])["model"] == "claude-haiku-5-5"
    page = client.get(f"/api/projects/{pid}/page", params={"concept_id": "concepts/deployment"}).json()
    assert page["metadata"]["mace"]["model"] == "claude-haiku-5-5"
    # The saved model is unchanged.
    assert credentials.settings()["model"] == "claude-opus-5-5"


async def test_refresh_a_page_from_its_sources_in_one_synthesis(paired):
    client, app = paired
    provider = app.state.jobs.provider = Recorder("concepts/a")
    pid = project(client)
    a = await ingest(client, app, pid, "first", "Alpha evidence.")
    provider.pages = ["concepts/b"]
    b = await ingest(client, app, pid, "second", "Beta evidence.")
    store = app.state.store
    sids = [a["source_id"], b["source_id"]]
    sources = "".join(f"- id: {s}\n  resource: /references/{s}/v.md\n  title: {s}\n" for s in sids)
    labels = "".join(f"[^{s}]" for s in sids)
    definitions = "\n".join(f"[^{s}]: {s}." for s in sids)
    store.write_page(
        pid,
        "concepts/summary",
        f"---\ntype: Concept\ntitle: Summary\nsources:\n{sources}---\n\n# Summary\n\nOld.{labels}\n\n{definitions}\n",
        None,
        "agent:x",
        create=True,
    )

    # The model also proposes another page; a refresh keeps only the page it was asked for.
    provider.pages = ["concepts/summary", "concepts/unrelated"]
    response = client.post(f"/api/projects/{pid}/pages/refresh", json={"concept_id": "concepts/summary"})
    assert response.status_code == 200, response.text
    lead, other = response.json()["jobs"]
    assert lead["focus"] == ["concepts/summary"] and lead["trigger"] == "refresh"
    assert lead["state"] == "queued" and lead["combined_jobs"] == [other["id"]]
    assert other["state"] == "waiting" and other["waiting"]["combined_into"] == lead["id"]
    assert {lead["replacement_source_id"], other["replacement_source_id"]} == set(sids)

    await app.state.jobs.run(pid, lead["id"])
    call = provider.calls[-1]
    assert sorted(call["evidence"]) == sorted(sids)
    assert call["context"][0] == "concepts/summary"
    assert "Refresh only these existing pages" in call["guidance"][0]
    done = job_state(client, pid, lead["id"])
    assert done["state"] == "completed", done
    assert done["pages"] == ["concepts/summary"]
    assert any("left out: concepts/unrelated" in w for w in done["warnings"])
    combined = job_state(client, pid, other["id"])
    assert combined["state"] == "completed" and combined["combined_into"] == lead["id"]
    summary = store.read_page(pid, "concepts/summary")
    assert "Fact" in summary["markdown"] and {s["id"] for s in summary["sources"]} == set(sids)
    assert "concepts/unrelated" not in [p["concept_id"] for p in store.pages(pid)["items"]]

    uncited = client.post(f"/api/projects/{pid}/pages/refresh", json={"concept_id": "index"})
    assert uncited.status_code == 403


async def test_rerun_estimates_first_then_runs_one_batch(paired):
    client, app = paired
    app.state.jobs.provider = Recorder(by_title=True)
    pid = project(client)
    for name in ("one", "two", "three"):
        assert (await ingest(client, app, pid, name, f"Evidence {name}."))["state"] == "completed"
    jobs_before = client.get(f"/api/projects/{pid}/jobs").json()["items"]

    estimate = client.post(f"/api/projects/{pid}/rerun", json={"scope": "all"}).json()
    assert estimate["sources"] == 3 and estimate["model_calls"] == 3
    assert estimate["input_bytes"] > 3 * len("Evidence one.")
    assert estimate["approx_input_tokens"] == -(-estimate["input_bytes"] // 4)
    assert len(client.get(f"/api/projects/{pid}/jobs").json()["items"]) == len(jobs_before)

    batch = client.post(f"/api/projects/{pid}/rerun", json={"scope": "all", "confirm": True}).json()
    assert batch["state"] == "running" and len(batch["job_ids"]) == 3
    assert batch["progress"] == {
        "total": 3,
        "queued": 3,
        "running": 0,
        "waiting": 0,
        "in_review": 0,
        "done": 0,
        "failed": 0,
        "cancelled": 0,
        "finished": 0,
        "groups": [],
    }
    await app.state.jobs.run(pid, batch["job_ids"][0])
    progress = client.get(f"/api/projects/{pid}/batches/{batch['id']}").json()["progress"]
    assert progress["done"] == 1 and progress["queued"] == 2

    cancelled = client.post(f"/api/projects/{pid}/batches/{batch['id']}/cancel").json()
    assert cancelled["state"] == "cancelled" and cancelled["cancelled_at"]
    assert cancelled["progress"]["done"] == 1 and cancelled["progress"]["cancelled"] == 2
    listed = client.get(f"/api/projects/{pid}/batches").json()["items"]
    assert [b["id"] for b in listed] == [batch["id"]]
    assert client.get(f"/api/projects/{pid}/batches/nope").status_code == 404


async def test_rerun_failed_only_and_with_another_model(paired):
    client, app = paired
    credentials = app.state.credentials
    credentials.save_settings(provider="anthropic", model="claude-opus-5-5")
    provider = app.state.jobs.provider = Recorder(credentials=credentials, by_title=True)
    pid = project(client)
    assert (await ingest(client, app, pid, "good", "Good evidence."))["state"] == "completed"

    async def broken(*args, **kwargs):
        return {"pages": [{"concept_id": "index"}], "warnings": [], "needs_review": False}, {}

    provider.synthesize, working = broken, provider.synthesize
    failed = await ingest(client, app, pid, "bad", "Bad evidence.")
    assert failed["state"] == "failed"
    provider.synthesize = working

    estimate = client.post(f"/api/projects/{pid}/rerun", json={"scope": "failed"}).json()
    assert estimate["sources"] == 1 and estimate["items"][0]["job_id"] == failed["id"]
    assert estimate["model"] == "claude-opus-5-5" and estimate["provider"] == "anthropic"
    other = client.post(
        f"/api/projects/{pid}/rerun", json={"scope": "all", "model": "claude-haiku-4-5"}
    ).json()
    assert other["model"] == "claude-haiku-4-5"
    assert other["input_budget"] < estimate["input_budget"]

    batch = client.post(
        f"/api/projects/{pid}/rerun", json={"scope": "failed", "model": "claude-haiku-5-5", "confirm": True}
    ).json()
    assert batch["job_ids"] == [failed["id"]] and batch["model"] == "claude-haiku-5-5"
    retried = job_state(client, pid, failed["id"])
    assert retried["state"] == "queued" and retried["batch_id"] == batch["id"]
    await app.state.jobs.run(pid, failed["id"])
    assert client.get(f"/api/projects/{pid}/batches/{batch['id']}").json()["state"] == "finished"
    assert job_state(client, pid, failed["id"])["state"] == "completed"
    bad = client.post(f"/api/projects/{pid}/rerun", json={"scope": "some"})
    assert bad.status_code == 422


async def test_rerun_leaves_out_sources_that_are_too_large(paired):
    client, app = paired
    credentials = app.state.credentials
    credentials.save_settings(provider="local", model="small", input_budget=60_000)
    app.state.jobs.provider = Recorder(credentials=credentials)
    pid = project(client)
    assert (await ingest(client, app, pid, "big", "x" * 30_000))["state"] == "completed"
    credentials.save_settings(input_budget=20_000)
    estimate = client.post(f"/api/projects/{pid}/rerun", json={"scope": "all"}).json()
    assert estimate["sources"] == 0 and estimate["model_calls"] == 0
    assert estimate["too_large"][0]["source_bytes"] > estimate["too_large"][0]["limit"]


async def test_suggest_merges_is_the_name_and_reorganise_project_an_alias(paired):
    client, app = paired
    service = app.state.service
    pid = project(client)
    job = service.call("suggest_merges", OWNER, project_id=pid)
    assert job["kind"] == "suggest_merges" and job["title"] == MERGE_TITLE == "Merge suggestions"
    assert service.call("reorganise_project", OWNER, project_id=pid)["id"] == job["id"]
    assert Jobs.enqueue_reorganise is not None
    from mace.mcp_server import build_mcp

    tools = {t.name: t for t in await build_mcp(service).list_tools()}
    assert "suggest_merges" in tools
    assert tools["reorganise_project"].description.startswith("Deprecated: use suggest_merges")
