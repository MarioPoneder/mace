import logging

import pytest

from mace.jobs import Jobs
from mace.service import url_title

PAGE = "---\ntype: Concept\ntitle: Group structure\n---\n\n# Group structure\n\nAltairith holds Codezen.\n"


class Provider:
    """Answers with the concept IDs it is given; counts paid calls."""

    def __init__(self, *ids):
        self.ids = list(ids)
        self.calls = 0
        self.seen = []

    async def synthesize(self, evidence, context):
        self.calls += 1
        self.seen.append([p["concept_id"] for p in context])
        sid = evidence[0]["id"]
        pages = [
            {
                "concept_id": cid,
                "title": "Group structure",
                "type": "Concept",
                "description": "Who holds what",
                "tags": [],
                "body": f"# Group structure\n\nAltairith holds Codezen.[^{sid}]\n\n[^{sid}]: Status note.",
                "source_ids": [sid],
            }
            for cid in self.ids
        ]
        return {"pages": pages, "warnings": ["Already covered."], "needs_review": False}, {"total_tokens": 9}


async def ingest(store, project, provider, text=b"Altairith holds Codezen."):
    jobs = Jobs(store, provider)
    job = jobs.enqueue(project, "agent:x", "note.txt", text)
    await jobs.run(project, job["id"])
    return jobs, jobs.get(project, job["id"])


async def test_no_page_changes_still_stores_the_source(store, project):
    jobs, job = await ingest(store, project, Provider())
    assert job["state"] == "completed", job
    assert "Already covered." in job["warnings"]
    assert any("source is stored" in w for w in job["warnings"])
    assert [s["source_id"] for s in store.sources(project)["items"]] == [job["source_id"]]


async def test_revision_keeps_an_existing_page_id_outside_concepts(store, project):
    # Pages that agents create directly may use any ID; synthesis must be able to revise them.
    store.write_page(project, "group-structure", PAGE, None, actor="agent:x", create=True)
    provider = Provider("group-structure")
    jobs, job = await ingest(store, project, provider)
    assert "group-structure" in provider.seen[0]
    assert job["state"] == "needs_review", job
    assert any("group-structure" in w for w in job["warnings"])


@pytest.mark.parametrize("given", ["/concepts/group.md", "concepts/group.md", " concepts/group "])
async def test_harmless_id_variants_are_normalized(store, project, given):
    jobs, job = await ingest(store, project, Provider(given))
    assert job["state"] == "completed", job
    assert store.read_page(project, "concepts/group")


@pytest.mark.parametrize(
    "ids, message",
    [
        (["entities/group"], "'entities/group', which is neither an existing page"),
        (["concepts/a", "concepts/a.md"], "'concepts/a' twice"),
        (["concepts/index"], "may not write 'concepts/index'"),
        (["references/src-x/abc"], "may not write 'references/src-x/abc'"),
    ],
)
async def test_rejected_ids_are_named(store, project, ids, message):
    jobs, job = await ingest(store, project, Provider(*ids))
    assert job["error"]["code"] == "VALIDATION_ERROR"
    assert message in job["error"]["message"]


async def test_retry_asks_the_model_again_after_a_rejected_reply(store, project, caplog):
    provider = Provider("entities/group")
    with caplog.at_level(logging.WARNING, logger="mace.jobs"):
        jobs, job = await ingest(store, project, provider)
    assert job["state"] == "failed" and provider.calls == 1
    assert f"Job {job['id']} in project {project} failed: VALIDATION_ERROR" in caplog.text
    provider.ids = ["concepts/group"]
    jobs.retry(project, job["id"])
    await jobs.run(project, job["id"])
    assert jobs.get(project, job["id"])["state"] == "completed"
    assert provider.calls == 2


async def test_unexpected_failure_keeps_the_saved_reply(store, project, monkeypatch, caplog):
    provider = Provider("concepts/group")
    jobs = Jobs(store, provider)
    real = jobs._publish

    def broken(*args):
        raise RuntimeError("disk vanished")

    monkeypatch.setattr(jobs, "_publish", broken)
    job = jobs.enqueue(project, "agent:x", "note.txt", b"Altairith holds Codezen.")
    with caplog.at_level(logging.WARNING, logger="mace.jobs"):
        await jobs.run(project, job["id"])
    assert jobs.get(project, job["id"])["error"]["code"] == "INGESTION_FAILED"
    assert "failed unexpectedly" in caplog.text and "disk vanished" in caplog.text
    monkeypatch.setattr(jobs, "_publish", real)
    jobs.retry(project, job["id"])
    await jobs.run(project, job["id"])
    assert jobs.get(project, job["id"])["state"] == "completed"
    assert provider.calls == 1


def test_url_titles_name_the_document():
    assert (
        url_title("https://raw.githubusercontent.com/mhl42/mace/cd64524/README.md")
        == "README.md — raw.githubusercontent.com"
    )
    assert url_title("https://example.com/") == "example.com"
    assert url_title("https://example.com/a%2Fb%20c/") == "a b c — example.com"
