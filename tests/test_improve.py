"""Improve: one reviewed restructuring per topic folder, from its pages and the sources they cite."""

import json

import pytest
from engine_fakes import Recorder, ingest, job_state, project

from mace.provider import IMPROVE_INSTRUCTIONS
from mace.store import snapshot_source_id


@pytest.fixture(autouse=True)
def no_provider_keys(monkeypatch):
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)


def write(client, pid, cid, body, title=None):
    title = title or cid.rsplit("/", 1)[-1].title()
    markdown = f"---\ntype: Concept\ntitle: {title}\n---\n\n# {title}\n\n{body}\n"
    response = client.post(f"/api/projects/{pid}/pages", json={"concept_id": cid, "markdown": markdown})
    assert response.status_code == 200, response.text


class Improver(Recorder):
    """Renames concepts/b/zed's page to a new ID, keeping its fact cited to the page's snapshot."""

    def __init__(self, credentials=None):
        super().__init__(credentials=credentials)
        self.inputs = []

    async def structured(self, content, instructions, schema):
        payload = json.loads(content)
        self.inputs.append((payload, instructions))
        snap = next(e for e in payload["evidence"] if e.get("kind") == "page_snapshot")
        sid = snap["id"]
        return {
            "pages": [
                {
                    "concept_id": "concepts/b/renamed",
                    "title": "Renamed",
                    "type": "Concept",
                    "description": "The renamed page.",
                    "tags": [],
                    "body": f"# Renamed\n\n## Facts\n\nZed is a letter.[^{sid}]\n\n[^{sid}]: Earlier text of the page.",
                    "source_ids": [sid],
                }
            ],
            "retired": [
                {
                    "concept_id": "concepts/b/zed",
                    "merged_into": "concepts/b/renamed",
                    "reason": "Clearer name.",
                }
            ],
            "warnings": ["Unsupported claim needing evidence: concepts/b/renamed: Zed is a letter."],
            "needs_review": False,
        }, {"total_tokens": 42}


async def test_folders_and_an_estimate_per_folder_without_a_model_call(paired):
    client, app = paired
    provider = app.state.jobs.provider = Improver()
    provider.by_title = True
    pid = project(client)
    assert (await ingest(client, app, pid, "one", "Evidence one."))["state"] == "completed"
    write(client, pid, "concepts/a/first", "First.")
    write(client, pid, "concepts/a/sub/second", "Second.")
    write(client, pid, "concepts/b/zed", "Zed is a letter.")
    assert client.get(f"/api/projects/{pid}/folders").json()["items"] == [
        {"folder": "concepts", "pages": 1},
        {"folder": "concepts/a", "pages": 2},
        {"folder": "concepts/b", "pages": 1},
    ]
    jobs_before = client.get(f"/api/projects/{pid}/jobs").json()["items"]
    calls_before = len(provider.calls)

    estimate = client.post(f"/api/projects/{pid}/improve", json={"scope": "all"}).json()
    folders = {f["folder"]: f for f in estimate["folders"]}
    assert set(folders) == {"concepts", "concepts/a", "concepts/b"}
    assert folders["concepts"]["sources"] == 1 and folders["concepts"]["pages"] == 1
    assert folders["concepts"]["include_subfolders"] is False
    assert folders["concepts/a"]["pages"] == 2 and folders["concepts/a"]["include_subfolders"] is True
    assert all(f["model_calls"] == 1 and f["input_bytes"] > 0 for f in estimate["folders"])
    assert estimate["model_calls"] == 3 and estimate["too_large"] == []
    assert estimate["input_bytes"] == sum(f["input_bytes"] for f in estimate["folders"])
    assert estimate["approx_input_tokens"] == -(-estimate["input_bytes"] // 4)
    assert {"max_output_tokens", "model", "note"} <= set(estimate)
    assert provider.inputs == [] and len(provider.calls) == calls_before
    assert len(client.get(f"/api/projects/{pid}/jobs").json()["items"]) == len(jobs_before)

    chosen = client.post(f"/api/projects/{pid}/improve", json={"scope": "folders", "folders": ["concepts/b"]})
    assert [f["folder"] for f in chosen.json()["folders"]] == ["concepts/b"]
    unknown = client.post(
        f"/api/projects/{pid}/improve", json={"scope": "folders", "folders": ["concepts/x"]}
    )
    assert unknown.status_code == 400
    empty = client.post(f"/api/projects/{pid}/improve", json={"scope": "folders"})
    assert empty.status_code == 400
    assert client.post(f"/api/projects/{pid}/improve", json={"scope": "some"}).status_code == 422


async def test_a_folder_too_large_is_split_by_subfolder_and_a_page_group_too_large_left_out(paired):
    client, app = paired
    credentials = app.state.credentials
    credentials.save_settings(provider="local", model="small", input_budget=200_000)
    app.state.jobs.provider = Improver(credentials=credentials)
    pid = project(client)
    write(client, pid, "concepts/a/small", "Small.")
    write(client, pid, "concepts/a/sub/one", "One. " + "x" * 4000)
    write(client, pid, "concepts/a/sub/two", "Two. " + "y" * 4000)
    whole = client.post(f"/api/projects/{pid}/improve", json={"scope": "folders", "folders": ["concepts/a"]})
    [item] = whole.json()["folders"]
    write(client, pid, "concepts/huge/page", "Huge. " + "z" * (item["input_bytes"] * 2))

    credentials.save_settings(input_budget=item["input_bytes"] - 1)
    estimate = client.post(f"/api/projects/{pid}/improve", json={"scope": "all"}).json()
    groups = [(f["folder"], f["include_subfolders"], f["pages"]) for f in estimate["folders"]]
    assert groups == [("concepts/a", False, 1), ("concepts/a/sub", True, 2)]
    assert estimate["too_large"] == ["concepts/huge"]
    assert all(f["input_bytes"] <= estimate["input_budget"] for f in estimate["folders"])

    batch = client.post(f"/api/projects/{pid}/improve", json={"scope": "all", "confirm": True}).json()
    assert batch["skipped"] == ["concepts/huge"] and len(batch["job_ids"]) == 2
    titles = [job_state(client, pid, j)["title"] for j in batch["job_ids"]]
    assert titles == ["Improve concepts/a", "Improve concepts/a/sub"]


async def test_confirm_queues_a_batch_and_a_rename_is_reviewed_and_redirects_links(paired):
    client, app = paired
    provider = app.state.jobs.provider = Improver()
    pid = project(client)
    write(client, pid, "concepts/b/zed", "Zed is a letter.")
    write(client, pid, "concepts/c/links", "See [Zed](/concepts/b/zed.md) for the letter.")

    batch = client.post(
        f"/api/projects/{pid}/improve", json={"scope": "folders", "folders": ["concepts/b"], "confirm": True}
    ).json()
    assert batch["scope"] == "improve" and batch["state"] == "running" and len(batch["job_ids"]) == 1
    assert batch["progress"]["queued"] == 1
    [job_id] = batch["job_ids"]
    queued = job_state(client, pid, job_id)
    assert (
        queued["kind"] == "improve" and queued["folder"] == "concepts/b" and queued["batch_id"] == batch["id"]
    )
    listed = client.get(f"/api/projects/{pid}/batches").json()["items"]
    assert [b["id"] for b in listed] == [batch["id"]]

    await app.state.jobs.run(pid, job_id)
    held = job_state(client, pid, job_id)
    assert held["state"] == "needs_review", held
    assert any(
        "merges and removes pages: concepts/b/zed into concepts/b/renamed" in w for w in held["warnings"]
    )
    assert any("without supporting evidence" in w and "concepts/b/renamed" in w for w in held["warnings"])
    [(payload, instructions)] = provider.inputs
    assert instructions == IMPROVE_INSTRUCTIONS
    assert [p["concept_id"] for p in payload["existing_pages"]] == ["concepts/b/zed"]
    snapshot = snapshot_source_id("concepts/b/zed")
    assert [e["id"] for e in payload["evidence"]] == [snapshot]
    assert {i["concept_id"] for i in payload["wiki_map"]} >= {"concepts/b/zed", "concepts/c/links"}
    progress = client.get(f"/api/projects/{pid}/batches/{batch['id']}").json()
    assert progress["progress"]["in_review"] == 1 and progress["state"] == "finished"

    review = client.get(f"/api/projects/{pid}/jobs/{job_id}/review").json()
    revisions = {i["concept_id"]: i["expected_revision"] for i in review["items"]}
    accepted = client.post(
        f"/api/projects/{pid}/jobs/{job_id}/review", json={"accept": True, "expected_revisions": revisions}
    )
    assert accepted.status_code == 200, accepted.text
    assert job_state(client, pid, job_id)["state"] == "completed"
    assert client.get(f"/api/projects/{pid}/page", params={"concept_id": "concepts/b/zed"}).status_code == 404
    renamed = client.get(f"/api/projects/{pid}/page", params={"concept_id": "concepts/b/renamed"}).json()
    assert "Zed is a letter." in renamed["markdown"] and renamed["support"] == "unsupported"
    links = client.get(f"/api/projects/{pid}/page", params={"concept_id": "concepts/c/links"}).json()
    assert "/concepts/b/renamed.md" in links["markdown"]


async def test_improve_jobs_cancel_with_their_batch_and_are_owner_only(paired):
    client, app = paired
    app.state.jobs.provider = Improver()
    pid = project(client)
    write(client, pid, "concepts/b/zed", "Zed.")
    batch = client.post(f"/api/projects/{pid}/improve", json={"confirm": True}).json()
    # The same folder is not queued twice while its job waits.
    again = client.post(f"/api/projects/{pid}/improve", json={"confirm": True}).json()
    assert again["job_ids"] == batch["job_ids"]
    cancelled = client.post(f"/api/projects/{pid}/batches/{batch['id']}/cancel").json()
    assert cancelled["state"] == "cancelled" and cancelled["progress"]["cancelled"] == 1
    tools = {t.name for t in await app.state.mcp.list_tools()}
    assert "suggest_merges" in tools and not any("improve" in name for name in tools)


async def test_the_model_gets_the_text_of_the_sources_the_pages_cite(paired):
    client, app = paired
    recorder = Recorder(by_title=True)
    app.state.jobs.provider = recorder
    pid = project(client)
    first = await ingest(client, app, pid, "one", "Evidence one says the sky is blue.")
    seen = []

    async def structured(content, instructions, schema):
        seen.append(json.loads(content))
        return {"pages": [], "retired": [], "warnings": ["Nothing to change."], "needs_review": False}, {}

    recorder.structured = structured
    batch = client.post(f"/api/projects/{pid}/improve", json={"confirm": True}).json()
    [job_id] = batch["job_ids"]
    await app.state.jobs.run(pid, job_id)
    done = job_state(client, pid, job_id)
    assert done["state"] == "completed" and "The model proposed no improvements." in done["warnings"]
    [payload] = seen
    [source] = payload["evidence"]
    assert source["id"] == first["source_id"] and "sky is blue" in source["text"]
    assert [p["concept_id"] for p in payload["existing_pages"]] == ["concepts/one"]


def test_long_source_texts_are_shortened_to_fit():
    from mace.jobs import _fit_texts
    from mace.util import token_count

    items = [
        {"id": "small", "text": "short"},
        {"id": "big", "text": "b" * 10_000},
        {"id": "bigger", "text": "c" * 20_000},
    ]
    assert _fit_texts([dict(i) for i in items], 100_000) == []
    shortened = _fit_texts(items, 8_000)
    assert shortened == ["big", "bigger"] and items[0]["text"] == "short"
    assert sum(token_count(i) for i in items) <= 8_000 and items[1]["truncated"]
