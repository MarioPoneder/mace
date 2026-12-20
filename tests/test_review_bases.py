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


async def test_two_proposals_for_one_page_never_overwrite_each_other(store, project):
    provider = FakeProvider()
    jobs = Jobs(store, provider)
    seed = jobs.enqueue(project, "human:owner", "guide.txt", b"Run staging before production.")
    await jobs.run(project, seed["id"])
    provider.review = True
    first = await held(jobs, project, "a.txt", b"Run staging twice.")
    # The second proposal for the same page waits instead of opening a second review of it.
    second = jobs.enqueue(project, "human:owner", "b.txt", b"Run integration tests.")
    await jobs.run(project, second["id"])
    waiting = jobs.get(project, second["id"])
    assert waiting["state"] == "waiting" and "proposal" not in waiting
    assert waiting["waiting"]["jobs"] == [
        {"job_id": first, "title": "a.txt", "concept_ids": ["concepts/deployment"], "in_review": True}
    ]
    assert "concepts/deployment" in waiting["waiting_reason"]

    page = store.read_page(project, "concepts/deployment")["markdown"]
    accept(jobs, project, first, {"concepts/deployment": page + "\nThe owner's accepted change.\n"})
    # Resolving the review queues the waiting job, which is synthesized against the new page.
    assert jobs.get(project, second["id"])["state"] == "queued"
    calls = provider.calls
    await jobs.run(project, second["id"])
    assert provider.calls == calls + 1
    review = jobs.review(project, second["id"])
    assert review["outdated"] == []
    assert "The owner's accepted change." in review["items"][0]["before"]
    assert accept(jobs, project, second["id"])["state"] == "completed"


async def test_a_stale_review_is_refused_and_synthesized_again(store, project):
    provider = FakeProvider()
    jobs = Jobs(store, provider)
    seed = jobs.enqueue(project, "human:owner", "guide.txt", b"Run staging before production.")
    await jobs.run(project, seed["id"])
    provider.review = True
    job = await held(jobs, project, "a.txt", b"Run staging twice.")
    current = store.read_page(project, "concepts/deployment")
    store.write_page(
        project, "concepts/deployment", current["markdown"] + "\nThe owner's edit.\n", current["revision"]
    )
    assert jobs.review(project, job)["outdated"] == ["concepts/deployment"]
    with pytest.raises(MaceError) as refused:
        accept(jobs, project, job)
    assert refused.value.code == "REVISION_CONFLICT"
    assert "older version of concepts/deployment" in refused.value.message
    assert "The owner's edit." in store.read_page(project, "concepts/deployment")["markdown"]

    # Synthesizing it again uses the current page, and then it can be accepted.
    calls = provider.calls
    assert jobs.retry(project, job)["state"] == "queued"
    await jobs.run(project, job)
    assert provider.calls == calls + 1
    assert jobs.review(project, job)["outdated"] == []
    assert accept(jobs, project, job)["state"] == "completed"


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
