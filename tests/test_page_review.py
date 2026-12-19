"""Reviewing a proposal page by page, merges as one unit, and requesting changes with a note."""

import json

import pytest
from engine_fakes import Recorder, ingest, job_state, project
from test_merging import RETIRE_BETA, merged, sourced

from mace.provider import INSTRUCTIONS, with_guidance


def decide(client, pid, job_id, *decisions):
    return client.post(f"/api/projects/{pid}/jobs/{job_id}/review/pages", json={"decisions": list(decisions)})


def page_ids(client, pid):
    return {p["concept_id"] for p in client.get(f"/api/projects/{pid}/pages").json()["items"]}


async def test_accept_reject_and_edit_individual_pages(paired):
    client, app = paired
    app.state.jobs.provider = Recorder("concepts/a", "concepts/b", "concepts/c", review=True)
    pid = project(client)
    job = await ingest(client, app, pid, "note", "Evidence for three pages.")
    assert job["state"] == "needs_review"
    review = client.get(f"/api/projects/{pid}/jobs/{job['id']}/review").json()
    assert review["pending"] == ["concepts/a", "concepts/b", "concepts/c"]
    assert [u["kind"] for u in review["units"]] == ["page", "page", "page"]
    assert (
        review["sources"][0]["source_id"] == job["source_id"] or review["sources"][0]["title"] == "note.txt"
    )

    response = decide(client, pid, job["id"], {"concept_id": "concepts/a", "decision": "accept"})
    assert response.status_code == 200, response.text
    partial = response.json()
    assert partial["state"] == "needs_review"
    assert partial["decisions"]["concepts/a"]["decision"] == "accepted"
    assert "concepts/a" in page_ids(client, pid) and "concepts/c" not in page_ids(client, pid)
    review = client.get(f"/api/projects/{pid}/jobs/{job['id']}/review").json()
    assert review["pending"] == ["concepts/b", "concepts/c"]
    assert review["items"][0]["decision"] == "accepted"

    again = decide(client, pid, job["id"], {"concept_id": "concepts/a", "decision": "reject"})
    assert again.status_code == 409
    unknown = decide(client, pid, job["id"], {"concept_id": "concepts/zzz", "decision": "accept"})
    assert unknown.status_code == 400

    proposed = next(i["after"] for i in review["items"] if i["concept_id"] == "concepts/c")
    edited = proposed.replace("Fact 1.", "Fact 1, as the owner wrote it.")
    response = decide(
        client,
        pid,
        job["id"],
        {"concept_id": "concepts/b", "decision": "reject"},
        {"concept_id": "concepts/c", "decision": "accept", "markdown": edited},
    )
    assert response.status_code == 200, response.text
    done = response.json()
    assert done["state"] == "completed" and done["review_outcome"] == "partial"
    assert done["pages"] == ["concepts/a", "concepts/c"]
    assert done["decisions"]["concepts/c"]["edited"] is True
    assert "concepts/b" not in page_ids(client, pid)
    c = client.get(f"/api/projects/{pid}/page", params={"concept_id": "concepts/c"}).json()
    a = client.get(f"/api/projects/{pid}/page", params={"concept_id": "concepts/a"}).json()
    assert "as the owner wrote it" in c["markdown"] and c["protected"] and not a["protected"]
    # The source is stored with the first accepted page.
    assert [s["source_id"] for s in client.get(f"/api/projects/{pid}/sources").json()["items"]] == [
        job["source_id"]
    ]


async def test_rejecting_every_page_cancels_and_whole_review_still_works(paired):
    client, app = paired
    app.state.jobs.provider = Recorder("concepts/a", "concepts/b", review=True)
    pid = project(client)
    first = await ingest(client, app, pid, "first", "Evidence one.")
    response = decide(
        client,
        pid,
        first["id"],
        {"concept_id": "concepts/a", "decision": "reject"},
        {"concept_id": "concepts/b", "decision": "reject"},
    )
    assert response.json()["state"] == "cancelled" and response.json()["review_outcome"] == "rejected"
    assert not {"concepts/a", "concepts/b"} & page_ids(client, pid)

    # The all-or-nothing endpoint accepts what is left after a page decision.
    second = await ingest(client, app, pid, "second", "Evidence two.")
    decide(client, pid, second["id"], {"concept_id": "concepts/a", "decision": "reject"})
    review = client.get(f"/api/projects/{pid}/jobs/{second['id']}/review").json()
    after = {i["concept_id"]: i["after"] for i in review["items"] if i["decision"] is None}
    wrong = client.post(
        f"/api/projects/{pid}/jobs/{second['id']}/review",
        json={"accept": True, "edited_pages": {**after, "concepts/a": "x"}},
    )
    assert wrong.status_code == 400
    response = client.post(
        f"/api/projects/{pid}/jobs/{second['id']}/review", json={"accept": True, "edited_pages": after}
    )
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "completed" and response.json()["review_outcome"] == "partial"
    assert "concepts/b" in page_ids(client, pid) and "concepts/a" not in page_ids(client, pid)


async def test_each_accepted_page_is_checked_against_the_model_base(paired):
    client, app = paired
    provider = app.state.jobs.provider = Recorder("concepts/a", "concepts/b")
    pid = project(client)
    first = await ingest(client, app, pid, "first", "Evidence one.")
    provider.review = True
    job = client.post(f"/api/projects/{pid}/sources/{first['source_id']}/resynthesize", json={}).json()
    await app.state.jobs.run(pid, job["id"])
    assert job_state(client, pid, job["id"])["state"] == "needs_review"
    store = app.state.store
    current = store.read_page(pid, "concepts/b")
    store.write_page(pid, "concepts/b", current["markdown"] + "\nOwner line.\n", current["revision"])
    refused = decide(client, pid, job["id"], {"concept_id": "concepts/b", "decision": "accept"})
    assert refused.status_code == 409
    assert "older version of concepts/b" in refused.json()["error"]["message"]
    assert job_state(client, pid, job["id"]).get("decisions") in (None, {})
    accepted = decide(client, pid, job["id"], {"concept_id": "concepts/a", "decision": "accept"})
    assert accepted.status_code == 200, accepted.text
    assert "Fact 2" in store.read_page(pid, "concepts/a")["markdown"]
    assert "Owner line." in store.read_page(pid, "concepts/b")["markdown"]


class MergeAndEdit(Recorder):
    """Merges beta into alpha and rewrites gamma, which links to beta, in one proposal."""

    async def select_pages(self, evidence, wiki_map):
        return {"concept_ids": ["concepts/alpha", "concepts/beta", "concepts/gamma"]}, {"total_tokens": 1}

    async def synthesize(self, evidence, context, wiki_map=None, guidance=None):
        sid = evidence[0]["id"]
        gamma = {
            **merged([sid, "src-c"], "Gamma"),
            "concept_id": "concepts/gamma",
            "body": f"# Gamma\n\nGamma fact. See [Beta](/concepts/beta.md).[^{sid}][^src-c]\n\n[^{sid}]: New.\n[^src-c]: C.",
        }
        return {
            "pages": [merged([sid, "src-a", "src-b"]), gamma],
            "retired": RETIRE_BETA,
            "warnings": [],
            "needs_review": False,
        }, {"total_tokens": 10}


async def test_a_merge_is_decided_as_one_unit(paired):
    client, app = paired
    store = app.state.store
    pid = project(client)
    store.write_page(pid, "concepts/alpha", sourced("Alpha", "src-a"), None, "agent:x", create=True)
    store.write_page(pid, "concepts/beta", sourced("Beta", "src-b"), None, "agent:x", create=True)
    store.write_page(
        pid,
        "concepts/gamma",
        sourced("Gamma", "src-c", links=" See [Beta](/concepts/beta.md)."),
        None,
        "agent:x",
        create=True,
    )
    for name in ("delta", "epsilon"):
        store.write_page(
            pid, f"concepts/{name}", sourced(name.title(), "src-d"), None, "agent:x", create=True
        )
    app.state.jobs.provider = MergeAndEdit()
    job = await ingest(client, app, pid, "new", "Alpha and beta are the same.")
    assert job["state"] == "needs_review", job
    review = client.get(f"/api/projects/{pid}/jobs/{job['id']}/review").json()
    units = {u["unit"]: u for u in review["units"]}
    assert units["concepts/alpha"]["kind"] == "merge"
    assert units["concepts/alpha"]["concept_ids"] == ["concepts/alpha", "concepts/beta"]
    beta = next(i for i in review["items"] if i["concept_id"] == "concepts/beta")
    assert beta["unit"] == "concepts/alpha" and beta["retired"]

    # A retired page has no text to edit; deciding it decides the whole merge.
    no_text = decide(
        client, pid, job["id"], {"concept_id": "concepts/beta", "decision": "accept", "markdown": "x"}
    )
    assert no_text.status_code == 400
    response = decide(client, pid, job["id"], {"concept_id": "concepts/beta", "decision": "accept"})
    assert response.status_code == 200, response.text
    assert response.json()["decisions"]["concepts/alpha"]["decision"] == "accepted"
    assert response.json()["retired"] == {"concepts/beta": "concepts/alpha"}
    assert "concepts/beta" not in page_ids(client, pid)
    # Gamma's link was redirected by the merge, and gamma still waits for its own decision.
    assert "/concepts/alpha.md" in store.read_page(pid, "concepts/gamma")["markdown"]
    response = decide(client, pid, job["id"], {"concept_id": "concepts/gamma", "decision": "accept"})
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "completed"
    gamma = store.read_page(pid, "concepts/gamma")["markdown"]
    assert "Gamma fact." in gamma and "/concepts/alpha.md" in gamma and "/concepts/beta.md" not in gamma


async def test_request_changes_synthesizes_again_with_the_owner_note(paired):
    client, app = paired
    provider = app.state.jobs.provider = Recorder("concepts/a", review=True)
    pid = project(client)
    job = await ingest(client, app, pid, "note", "Evidence.")
    empty = client.post(f"/api/projects/{pid}/jobs/{job['id']}/request-changes", json={"note": ""})
    assert empty.status_code == 422
    response = client.post(
        f"/api/projects/{pid}/jobs/{job['id']}/request-changes", json={"note": "Name the release owner."}
    )
    assert response.status_code == 200, response.text
    queued = response.json()
    assert queued["state"] == "queued" and queued["change_requests"][0]["note"] == "Name the release owner."
    assert "proposal" not in queued
    await app.state.jobs.run(pid, job["id"])
    assert provider.calls[-1]["guidance"] == ["Name the release owner."]
    assert job_state(client, pid, job["id"])["state"] == "needs_review"
    not_waiting = client.post(f"/api/projects/{pid}/jobs/nope/request-changes", json={"note": "x"})
    assert not_waiting.status_code == 404


def test_owner_guidance_goes_into_the_instructions_not_the_evidence():
    assert with_guidance(INSTRUCTIONS, None) == INSTRUCTIONS
    text = with_guidance(INSTRUCTIONS, ["Name the  release\nowner."])
    assert text.startswith(INSTRUCTIONS) and text.endswith("\n- Name the release owner.")
    assert "do not come from the evidence" in text and "never permit uncited facts" in text


@pytest.mark.parametrize("model", [None, "claude-haiku-5-5"])
async def test_claude_request_carries_guidance_in_system_and_the_job_model(store, monkeypatch, model):
    import httpx2
    from test_synthesis_providers import EMPTY, claude_client, sse

    from mace.auth import Credentials
    from mace.jobs import _using
    from mace.synthesis import ConfiguredProvider

    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    credentials = Credentials(store)
    credentials.save_settings(provider="anthropic", model="claude-opus-5-5", api_key="sk-ant-test-only")
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, content=sse(json.dumps(EMPTY))
        )

    claude_client(monkeypatch, handler)
    with _using(model):
        await ConfiguredProvider(credentials).synthesize(
            [{"id": "s", "text": "Evidence"}], [], guidance=["Keep the summary short."]
        )
    assert bodies[0]["system"].endswith("- Keep the summary short.")
    assert "Keep the summary short." not in json.dumps(bodies[0]["messages"])
    assert bodies[0]["model"] == (model or "claude-opus-5-5")
