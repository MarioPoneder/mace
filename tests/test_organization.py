"""Owner-only protection, generated folder indexes, and the wiki map given to synthesis."""

from test_ingestion import FakeProvider

from mace import indexes
from mace.jobs import Jobs


def page(title, body="Body."):
    return f"---\ntype: Concept\ntitle: {title}\ndescription: About {title}.\n---\n\n# {title}\n\n{body}\n"


# Protection


def test_agent_writes_neither_protect_nor_unprotect(store, project):
    created = store.write_page(project, "concepts/agent-note", page("Note"), None, "agent:x", create=True)
    assert not created["protected"]
    # Frontmatter cannot claim protection for an agent.
    claimed = page("Note").replace("---\n\n", "mace:\n  protected: true\n---\n\n", 1)
    updated = store.write_page(project, "concepts/agent-note", claimed, created["revision"], "agent:x")
    assert not updated["protected"]
    owner = store.write_page(project, "concepts/owner-note", page("Owner"), None, create=True)
    assert owner["protected"]
    # Nor can an agent write lift the owner's protection.
    unclaimed = page("Owner", "Agent text.")
    after = store.write_page(project, "concepts/owner-note", unclaimed, owner["revision"], "agent:x")
    assert after["protected"]


async def test_accepting_a_review_protects_only_owner_edits(store, project):
    provider = FakeProvider()
    jobs = Jobs(store, provider)
    first = jobs.enqueue(project, "human:owner", "guide.txt", b"Run staging before production.")
    await jobs.run(project, first["id"])
    provider.review = True
    second = jobs.enqueue(project, "human:owner", "more.txt", b"Run staging carefully.")
    await jobs.run(project, second["id"])
    review = jobs.review(project, second["id"])
    revisions = {i["concept_id"]: i["expected_revision"] for i in review["items"]}
    unchanged = {i["concept_id"]: i["after"] for i in review["items"]}
    jobs.resolve(project, second["id"], True, revisions, unchanged)
    assert not store.read_page(project, "concepts/deployment")["protected"]

    third = jobs.enqueue(project, "human:owner", "again.txt", b"Run staging always.")
    await jobs.run(project, third["id"])
    review = jobs.review(project, third["id"])
    revisions = {i["concept_id"]: i["expected_revision"] for i in review["items"]}
    edited = {i["concept_id"]: i["after"] + "\nOwner note.\n" for i in review["items"]}
    jobs.resolve(project, third["id"], True, revisions, edited)
    assert store.read_page(project, "concepts/deployment")["protected"]


# Generated indexes


def test_index_tree_follows_topic_folders():
    meta = lambda t: {"title": t, "description": f"About {t}."}  # noqa: E731
    built = indexes.build(
        {
            "concepts/overview": meta("Overview"),
            "concepts/ips/allocation": meta("Allocation"),
            "concepts/ips/risk/drawdown": meta("Drawdown"),
            "company-formation": meta("Company"),
            "references/src-1/abc": meta("Source"),
        }
    )
    assert set(built) == {"index.md", "concepts/ips/index.md", "concepts/ips/risk/index.md"}
    root = built["index.md"]
    assert "[Ips](/concepts/ips/index.md) — 2 pages" in root
    assert "[Overview](/concepts/overview.md) — About Overview." in root
    assert "## Other pages" in root and "## Sources" in root
    assert "Allocation" not in root
    ips = built["concepts/ips/index.md"]
    assert "[Risk](/concepts/ips/risk/index.md) — 1 page\n" in ips
    assert "[Allocation](/concepts/ips/allocation.md)" in ips
    nested = built["concepts/ips/risk/index.md"]
    assert "[Knowledge index](/index.md) › [Ips](/concepts/ips/index.md)" in nested
    assert indexes.build({})["index.md"].endswith("No pages yet.\n")


def test_publish_writes_and_removes_sub_indexes(store, project):
    wiki = store.project_dir(project) / "wiki"
    created = store.write_page(project, "concepts/tax/pex", page("PEX"), None, create=True)
    assert "[PEX](/concepts/tax/pex.md)" in (wiki / "concepts/tax/index.md").read_text()
    assert "[Tax](/concepts/tax/index.md) — 1 page" in (wiki / "index.md").read_text()
    sub = store.read_page(project, "concepts/tax/index")
    assert sub["read_only"]
    store.publish(
        project,
        {"concepts/tax/pex": None},
        {"concepts/tax/pex": created["revision"]},
        "human:owner",
        "Remove",
    )
    assert not (wiki / "concepts/tax/index.md").exists()
    assert "Tax" not in (wiki / "index.md").read_text()


# Wiki map and page selection


class SelectingProvider(FakeProvider):
    def __init__(self, choose):
        super().__init__()
        self.choose, self.seen_map, self.seen_context = choose, None, None

    async def select_pages(self, evidence, wiki_map):
        self.selection_map = wiki_map
        return {"concept_ids": self.choose}, {"total_tokens": 7}

    async def synthesize(self, evidence, context, wiki_map=None):
        self.seen_map, self.seen_context = wiki_map, [p["concept_id"] for p in context]
        return await super().synthesize(evidence, context, wiki_map)


async def test_synthesis_gets_the_wiki_map_and_the_pages_the_model_chose(store, project):
    for i in range(6):
        store.write_page(project, f"concepts/topic/page-{i}", page(f"Page {i}"), None, "agent:x", create=True)
    provider = SelectingProvider(["concepts/topic/page-3", "concepts/not-a-page"])
    jobs = Jobs(store, provider)
    job = jobs.enqueue(project, "human:owner", "guide.txt", b"Unrelated words about kites.")
    await jobs.run(project, job["id"])
    ids = [i["concept_id"] for i in provider.seen_map]
    assert ids == [f"concepts/topic/page-{i}" for i in range(6)]
    assert provider.selection_map == provider.seen_map
    assert provider.seen_context[0] == "concepts/topic/page-3"
    assert "concepts/not-a-page" not in provider.seen_context
    done = jobs.get(project, job["id"])
    assert done["usage"]["total_tokens"] == 130 and done["usage"]["selection"] == {"total_tokens": 7}


async def test_small_wiki_skips_selection(store, project):
    store.write_page(project, "concepts/only", page("Only"), None, "agent:x", create=True)
    provider = SelectingProvider(["concepts/only"])
    jobs = Jobs(store, provider)
    job = jobs.enqueue(project, "human:owner", "guide.txt", b"Kites fly best in steady wind.")
    await jobs.run(project, job["id"])
    assert not hasattr(provider, "selection_map")
    assert [i["concept_id"] for i in provider.seen_map] == ["concepts/only"]


def test_the_index_lists_each_source_once_and_no_page_snapshots():
    def ref(title, sid, kind, at):
        return {"title": title, "mace": {"source": {"id": sid, "kind": kind, "captured_at": at}}}

    root = indexes.build(
        {
            "concepts/plan": {"title": "Plan"},
            "references/src-a/v1": ref("Guide, first capture", "src-a", "url", "2026-01-01T00:00:00Z"),
            "references/src-a/v2": ref("Guide, second capture", "src-a", "url", "2026-02-01T00:00:00Z"),
            "references/src-p/v1": ref("Page snapshot: Plan", "src-p", "page", "2026-02-01T00:00:00Z"),
            "references/src-p/v2": ref("Page snapshot: Plan", "src-p", "page", "2026-03-01T00:00:00Z"),
        }
    )["index.md"]
    assert "Guide, second capture" in root
    assert "Guide, first capture" not in root
    assert "Page snapshot" not in root
