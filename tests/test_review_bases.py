"""Reviews are checked against the page revisions the model worked from, so none overwrites another."""

import pytest
from test_ingestion import FakeProvider
from test_merging import RETIRE_BETA, MergingProvider, sourced

from mace.errors import MaceError
from mace.jobs import Jobs


async def held(jobs, project, name, text):
    job = jobs.enqueue(project, "human:owner", name, text)
    await jobs.run(project, job["id"])
    assert jobs.get(project, job["id"])["state"] == "needs_review"
    return job["id"]


def accept(jobs, project, job_id, edits=None):
    review = jobs.review(project, job_id)
    after = {i["concept_id"]: i["after"] for i in review["items"] if not i.get("retired")}
    after.update(edits or {})
    revisions = {i["concept_id"]: i["expected_revision"] for i in review["items"]}
    return jobs.resolve(project, job_id, True, revisions, after)


@pytest.mark.parametrize("first", [0, 1])
async def test_two_proposals_for_one_page_never_overwrite_each_other(store, project, first):
    provider = FakeProvider()
    jobs = Jobs(store, provider)
    seed = jobs.enqueue(project, "human:owner", "guide.txt", b"Run staging before production.")
    await jobs.run(project, seed["id"])
    provider.review = True
    waiting = [
        await held(jobs, project, "a.txt", b"Run staging twice."),
        await held(jobs, project, "b.txt", b"Run integration tests."),
    ]
    winner, other = waiting[first], waiting[1 - first]
    page = store.read_page(project, "concepts/deployment")["markdown"]
    accept(jobs, project, winner, {"concepts/deployment": page + "\nThe owner's accepted change.\n"})

    review = jobs.review(project, other)
    assert review["outdated"] == ["concepts/deployment"]
    assert "The owner's accepted change." in review["items"][0]["before"]
    with pytest.raises(MaceError) as refused:
        accept(jobs, project, other)
    assert refused.value.code == "REVISION_CONFLICT"
    assert "older version of concepts/deployment" in refused.value.message
    assert "The owner's accepted change." in store.read_page(project, "concepts/deployment")["markdown"]

    # Synthesizing it again uses the current page, and then it can be accepted.
    calls = provider.calls
    assert jobs.retry(project, other)["state"] == "queued"
    await jobs.run(project, other)
    assert provider.calls == calls + 1
    assert jobs.review(project, other)["outdated"] == []
    assert accept(jobs, project, other)["state"] == "completed"


async def test_browser_revisions_cannot_skip_the_check(store, project):
    provider = FakeProvider()
    jobs = Jobs(store, provider)
    seed = jobs.enqueue(project, "human:owner", "guide.txt", b"Run staging before production.")
    await jobs.run(project, seed["id"])
    provider.review = True
    job = await held(jobs, project, "a.txt", b"Run staging twice.")
    current = store.read_page(project, "concepts/deployment")
    store.write_page(project, "concepts/deployment", current["markdown"] + "\nEdit.\n", current["revision"])
    latest = store.read_page(project, "concepts/deployment")["revision"]
    review = jobs.review(project, job)
    with pytest.raises(MaceError) as refused:
        jobs.resolve(project, job, True, {"concepts/deployment": latest})
    assert refused.value.code == "REVISION_CONFLICT"
    assert review["items"][0]["expected_revision"] != latest


async def test_a_merge_is_refused_when_a_retired_page_changed(store, project):
    store.write_page(project, "concepts/alpha", sourced("Alpha", "src-a"), None, "agent:x", create=True)
    store.write_page(project, "concepts/beta", sourced("Beta", "src-b"), None, "agent:x", create=True)
    jobs = Jobs(store, MergingProvider(RETIRE_BETA))
    job = await held(jobs, project, "new.txt", b"Alpha and beta are the same thing.")
    beta = store.read_page(project, "concepts/beta")
    store.write_page(project, "concepts/beta", beta["markdown"] + "\nNew beta fact.\n", beta["revision"])
    assert jobs.review(project, job)["outdated"] == ["concepts/beta"]
    with pytest.raises(MaceError) as refused:
        accept(jobs, project, job)
    assert "older version of concepts/beta" in refused.value.message
    assert "New beta fact." in store.read_page(project, "concepts/beta")["markdown"]


async def test_a_new_page_cannot_replace_one_created_meanwhile(store, project):
    provider = FakeProvider()
    provider.review = True
    jobs = Jobs(store, provider)
    job = await held(jobs, project, "guide.txt", b"Run staging before production.")
    store.write_page(
        project,
        "concepts/deployment",
        "---\ntype: Concept\ntitle: Deployment\n---\n\n# Deployment\n\nWritten by hand.\n",
        None,
        create=True,
    )
    assert jobs.review(project, job)["outdated"] == ["concepts/deployment"]
    with pytest.raises(MaceError) as refused:
        accept(jobs, project, job)
    assert "which the model did not see" in refused.value.message
    assert "Written by hand." in store.read_page(project, "concepts/deployment")["markdown"]
