"""Merging duplicate pages: retirements in proposals, review, link redirects, and reorganisation."""

import pytest
from test_ingestion import FakeProvider

from mace import okf
from mace.errors import MaceError
from mace.jobs import Jobs
from mace.util import digest


def sourced(title, sid, body="", links=""):
    return (
        f"---\ntype: Concept\ntitle: {title}\ndescription: About {title}.\nsources:\n"
        f"- id: {sid}\n  resource: /references/{sid}/v1.md\n  title: {sid}\n---\n\n"
        f"# {title}\n\n{body or title + ' fact.'}[^{sid}]{links}\n\n[^{sid}]: {sid}.\n"
    )


def merged(sids, title="Alpha"):
    labels = "".join(f"[^{s}]" for s in sids)
    defs = "\n".join(f"[^{s}]: {s}." for s in sids)
    return {
        "concept_id": "concepts/alpha",
        "title": title,
        "type": "Concept",
        "description": "Alpha and beta in one page.",
        "tags": [],
        "body": f"# {title}\n\nAlpha fact. Beta fact.{labels}\n\n{defs}",
        "source_ids": sids,
    }


@pytest.fixture
def wiki(store, project):
    store.write_page(project, "concepts/alpha", sourced("Alpha", "src-a"), None, "agent:x", create=True)
    store.write_page(project, "concepts/beta", sourced("Beta", "src-b"), None, "agent:x", create=True)
    store.write_page(
        project,
        "concepts/gamma",
        sourced("Gamma", "src-c", links=" See [Beta](/concepts/beta.md#detail)."),
        None,
        "agent:x",
        create=True,
    )
    for name in ("delta", "epsilon"):
        store.write_page(
            project, f"concepts/{name}", sourced(name.title(), "src-d"), None, "agent:x", create=True
        )
    return project


class MergingProvider(FakeProvider):
    def __init__(self, retired, sids=None):
        super().__init__()
        self.retired, self.sids = retired, sids

    async def select_pages(self, evidence, wiki_map):
        return {"concept_ids": ["concepts/alpha", "concepts/beta"]}, {"total_tokens": 1}

    async def synthesize(self, evidence, context, wiki_map=None):
        sids = self.sids or [evidence[0]["id"], "src-a", "src-b"]
        return {
            "pages": [merged(sids)],
            "retired": self.retired,
            "warnings": [],
            "needs_review": False,
        }, {"total_tokens": 10}


RETIRE_BETA = [{"concept_id": "concepts/beta", "merged_into": "concepts/alpha", "reason": "Same topic."}]


async def test_merge_waits_for_review_then_removes_the_page_and_redirects_links(store, wiki):
    jobs = Jobs(store, MergingProvider(RETIRE_BETA))
    job = jobs.enqueue(wiki, "human:owner", "new.txt", b"Alpha and beta are the same thing.")
    await jobs.run(wiki, job["id"])
    held = jobs.get(wiki, job["id"])
    assert held["state"] == "needs_review"
    assert any("merges and removes pages: concepts/beta into concepts/alpha" in w for w in held["warnings"])
    assert store.read_page(wiki, "concepts/beta")

    review = jobs.review(wiki, job["id"])
    retired = [i for i in review["items"] if i.get("retired")]
    assert [(i["concept_id"], i["merged_into"]) for i in retired] == [("concepts/beta", "concepts/alpha")]
    assert "Beta fact" in retired[0]["before"] and retired[0]["after"] == ""

    revisions = {i["concept_id"]: i["expected_revision"] for i in review["items"]}
    edited = {i["concept_id"]: i["after"] for i in review["items"] if not i.get("retired")}
    done = jobs.resolve(wiki, job["id"], True, revisions, edited)
    assert done["state"] == "completed" and done["retired"] == {"concepts/beta": "concepts/alpha"}
    with pytest.raises(MaceError) as gone:
        store.read_page(wiki, "concepts/beta")
    assert gone.value.code == "PAGE_NOT_FOUND"
    alpha = store.read_page(wiki, "concepts/alpha")
    assert {s["id"] for s in alpha["sources"]} >= {"src-a", "src-b"}
    gamma = store.read_page(wiki, "concepts/gamma")["markdown"]
    assert "[Beta](/concepts/alpha.md#detail)" in gamma
    assert "concepts/beta" not in (store.project_dir(wiki) / "wiki/index.md").read_text()


@pytest.mark.parametrize(
    ("retired", "sids", "message"),
    [
        (
            [{"concept_id": "concepts/delta", "merged_into": "concepts/alpha", "reason": "x"}],
            None,
            "may retire only pages it was given",
        ),
        (
            [{"concept_id": "concepts/beta", "merged_into": "concepts/gamma", "reason": "x"}],
            None,
            "did not write in the same proposal",
        ),
        (
            [{"concept_id": "concepts/alpha", "merged_into": "concepts/alpha", "reason": "x"}],
            None,
            "both kept and retired",
        ),
        (RETIRE_BETA, ["src-a"], "would drop its sources: src-b"),
    ],
)
async def test_unsafe_merges_are_refused(store, wiki, retired, sids, message):
    jobs = Jobs(store, MergingProvider(retired, sids))
    job = jobs.enqueue(wiki, "human:owner", "new.txt", b"Alpha and beta are the same thing.")
    await jobs.run(wiki, job["id"])
    failed = jobs.get(wiki, job["id"])
    assert failed["state"] == "failed", failed
    assert message in failed["error"]["message"]
    assert store.read_page(wiki, "concepts/beta")


@pytest.mark.parametrize(
    ("kept", "owned", "protected"),
    [
        ("concepts/alpha", (), False),
        ("concepts/alpha", ("concepts/alpha",), True),
        ("concepts/alpha", ("concepts/beta",), True),
        ("concepts/topic/alpha", (), False),
        ("concepts/topic/alpha", ("concepts/beta",), True),
    ],
)
async def test_protection_of_the_kept_page_after_an_accepted_merge(store, wiki, kept, owned, protected):
    for cid in owned:
        store.set_protection(wiki, cid, store.read_page(wiki, cid)["revision"], True)

    class Provider(MergingProvider):
        async def synthesize(self, evidence, context, wiki_map=None):
            proposal, usage = await super().synthesize(evidence, context, wiki_map)
            proposal["pages"][0]["concept_id"] = kept
            return proposal, usage

    # The kept page is alpha, or a page under a new ID, and takes the place of the pages merged into
    # it: it is protected when it or one of them was.
    merged_pages = [cid for cid in ("concepts/alpha", "concepts/beta") if cid != kept]
    retire = [{"concept_id": cid, "merged_into": kept, "reason": "Same topic."} for cid in merged_pages]
    jobs = Jobs(store, Provider(retire))
    job = jobs.enqueue(wiki, "human:owner", "new.txt", b"Alpha and beta are the same thing.")
    await jobs.run(wiki, job["id"])
    assert jobs.get(wiki, job["id"])["state"] == "needs_review"
    done = jobs.resolve(wiki, job["id"], True)
    assert done["state"] == "completed" and set(done["retired"]) == set(merged_pages)
    assert store.read_page(wiki, kept)["protected"] is protected


class ReorganisingProvider:
    def __init__(self, clusters):
        self.clusters, self.calls = clusters, []

    async def structured(self, content, instructions, schema):
        self.calls.append(schema.__name__)
        if schema.__name__ == "PageClusters":
            return {"clusters": self.clusters}, {"total_tokens": 3}
        return {
            "pages": [merged(["src-a", "src-b"])],
            "retired": RETIRE_BETA,
            "warnings": [],
            "needs_review": False,
        }, {"total_tokens": 20}


async def test_reorganise_proposes_merges_for_review(store, wiki):
    provider = ReorganisingProvider([["concepts/alpha", "concepts/beta", "concepts/unknown"]])
    jobs = Jobs(store, provider)
    job = jobs.enqueue_reorganise(wiki, "human:owner")
    assert jobs.enqueue_reorganise(wiki, "human:owner")["id"] == job["id"]
    await jobs.run(wiki, job["id"])
    held = jobs.get(wiki, job["id"])
    assert held["state"] == "needs_review", held
    assert provider.calls == ["PageClusters", "Proposal"]
    assert held["usage"]["total_tokens"] == 23
    # The result says what the model saw: every page by title, then the candidates in full.
    assert held["warnings"][0].startswith("Checked ")
    assert "2 looked like possible duplicates" in held["warnings"][0]
    review = jobs.review(wiki, job["id"])
    revisions = {i["concept_id"]: i["expected_revision"] for i in review["items"]}
    jobs.resolve(wiki, job["id"], True, revisions)
    with pytest.raises(MaceError):
        store.read_page(wiki, "concepts/beta")
    assert "/concepts/alpha.md" in store.read_page(wiki, "concepts/gamma")["markdown"]


async def test_reorganise_without_duplicates_completes(store, wiki):
    jobs = Jobs(store, ReorganisingProvider([["concepts/alpha"]]))
    job = jobs.enqueue_reorganise(wiki, "human:owner")
    await jobs.run(wiki, job["id"])
    done = jobs.get(wiki, job["id"])
    assert done["state"] == "completed" and done["warnings"] == [
        "Checked 5 pages by title and summary.",
        "No duplicate pages found.",
    ]


def test_reorganise_endpoint_queues_a_job(client):
    project = client.post("/api/projects", json={"name": "Merge", "description": ""}).json()["id"]
    response = client.post(f"/api/projects/{project}/suggest_merges", json={})
    assert response.status_code == 200, response.text
    job = response.json()
    assert job["kind"] == "suggest_merges" and job["state"] == "queued"
    assert job["title"] == "Merge suggestions"
    # The old name stays for one release and returns the same queued job.
    alias = client.post(f"/api/projects/{project}/reorganise", json={})
    assert alias.status_code == 200 and alias.json()["id"] == job["id"]


async def test_hand_written_citations_count_as_sources(store, project):
    legacy = "src-" + "a" * 24
    page = (
        "---\ntype: Concept\ntitle: Old\nsources:\n"
        f"- resource: {legacy}\n  version: abc\n---\n\n# Old\n\nOld fact.\n"
    )
    store.write_page(project, "concepts/old", page, None, create=True)
    store.write_page(project, "concepts/alpha", sourced("Alpha", "src-a"), None, "agent:x", create=True)
    for name in ("b", "c", "d"):
        store.write_page(project, f"concepts/{name}", sourced(name, "src-d"), None, "agent:x", create=True)

    class Provider(MergingProvider):
        async def select_pages(self, evidence, wiki_map):
            return {"concept_ids": ["concepts/alpha", "concepts/old"]}, {"total_tokens": 1}

    retire = [{"concept_id": "concepts/old", "merged_into": "concepts/alpha", "reason": "Same."}]
    dropped = Jobs(store, Provider(retire, ["src-a"]))
    job = dropped.enqueue(project, "human:owner", "n.txt", b"Old and alpha are one topic.")
    await dropped.run(project, job["id"])
    assert f"would drop its sources: {legacy}" in dropped.get(project, job["id"])["error"]["message"]

    kept = Jobs(store, Provider(retire, ["src-a", legacy]))
    job = kept.enqueue(project, "human:owner", "m.txt", b"Old and alpha are one topic again.")
    await kept.run(project, job["id"])
    assert kept.get(project, job["id"])["state"] == "needs_review"


ONE, TWO = "https://example.com/one", "https://example.com/two"
STORED = "src-" + "a" * 24
FIRST, SECOND = f"/references/{STORED}/v1.md", f"/references/{STORED}/v2.md"
OPS = "concepts/ops/alpha"


def footnoted(store, project, name, sources, note=""):
    """A page that lists `sources` as given, (id or None, resource), and ends with `note`."""
    listed = "".join(f"- id: {i}\n  resource: {r}\n" if i else f"- resource: {r}\n" for i, r in sources)
    store.write_page(
        project,
        f"concepts/{name}",
        f"---\ntype: Concept\ntitle: {name}\nsources:\n{listed}---\n\n# {name}\n\n{name} fact.\n\n{note}\n",
        None,
        "agent:x",
        create=True,
    )


def store_source(store, project):
    folder = store.project_dir(project) / "wiki/references" / STORED
    folder.mkdir(parents=True)
    (folder / ("a" * 64 + ".md")).write_text(
        f"---\ntype: Source\ntitle: Evidence\nmace:\n  source:\n    id: {STORED}\n"
        f"    hash: {'a' * 64}\n---\n\nEvidence text.\n"
    )
    store.rescan(project)


class Citing(MergingProvider):
    """Writes each of `targets`, {page: labels it cites besides the new source}."""

    def __init__(self, targets, retired=()):
        super().__init__(list(retired))
        self.targets = targets

    async def synthesize(self, evidence, context, wiki_map=None, guidance=None):
        pages = [
            {**merged([evidence[0]["id"], *cites]), "concept_id": cid} for cid, cites in self.targets.items()
        ]
        return {"pages": pages, "retired": self.retired, "warnings": [], "needs_review": False}, {}


TEXT = b"More about alpha, beta and gamma."


async def ingest(store, project, provider):
    """Run a new source through synthesis: the jobs, the job, and its warnings about footnote labels."""
    jobs = Jobs(store, provider)
    job = jobs.enqueue(project, "human:owner", "new.txt", TEXT)
    await jobs.run(project, job["id"])
    done = jobs.get(project, job["id"])
    return jobs, done, [w for w in done["warnings"] if "footnote label" in w]


@pytest.mark.parametrize(
    ("target", "retired"),
    [
        ("concepts/new", []),
        ("concepts/alpha", []),
        ("concepts/alpha", RETIRE_BETA),
        (OPS, [{"concept_id": "concepts/alpha", "merged_into": OPS, "reason": "Folder."}]),
    ],
    ids=["new page", "revised page", "merged page", "moved page"],
)
@pytest.mark.parametrize("beta_address", [TWO, ONE], ids=["two addresses", "one address"])
async def test_one_label_for_two_web_addresses_is_left_to_the_owner(
    store, project, target, retired, beta_address
):
    footnoted(store, project, "alpha", [("guide", ONE)])
    footnoted(store, project, "beta", [("guide", beta_address)])
    jobs, done, warned = await ingest(store, project, Citing({target: ["guide"]}, retired))
    clash = beta_address == TWO
    assert len(warned) == clash
    if target == "concepts/new" and not clash:
        assert done["state"] == "completed"
        return
    assert done["state"] == "needs_review"
    review = jobs.review(project, done["id"])
    after = next(i["after"] for i in review["items"] if i["concept_id"] == target)
    address = {s["id"]: s["resource"] for s in okf.parse(after, target + ".md")[0]["sources"]}["guide"]
    # The page that had the label keeps its address, also when it moves; the note names what is proposed.
    assert address == ONE or target == "concepts/new"
    for warning in warned:
        assert "'guide' may stand for different sources on concepts/alpha, concepts/beta." in warning
        assert f"Check that {address} is the right one for {target}." in warning
    assert len([w for w in review["warnings"] if "footnote label" in w]) == clash


@pytest.mark.parametrize(
    ("alpha", "beta", "cites", "warned"),
    [
        ([("guide", ONE)], [("guide", FIRST)], ["guide"], 1),
        ([("guide", "/references/src-b/v1.md")], [("guide", FIRST)], ["guide"], 1),
        ([("Guide", ONE)], [("guide", TWO)], ["Guide", "guide"], 2),
        ([("guide", FIRST)], [("guide", SECOND)], ["guide"], 0),
        ([("guide", STORED)], [("guide", FIRST)], ["guide"], 0),
        ([(STORED, ONE)], [(STORED, TWO)], [STORED], 0),
        ([("guide", ONE)], [("guide", TWO)], [], 0),
    ],
    ids=[
        "web and stored",
        "two stored",
        "letter case",
        "two versions",
        "two spellings",
        "stored ID",
        "not cited",
    ],
)
async def test_a_new_page_waits_only_when_its_label_has_two_meanings(
    store, project, alpha, beta, cites, warned
):
    store_source(store, project)
    footnoted(store, project, "alpha", alpha)
    footnoted(store, project, "beta", beta)
    _, done, notes = await ingest(store, project, Citing({"concepts/new": cites}))
    assert len(notes) == warned
    assert done["state"] == ("needs_review" if warned else "completed"), done


async def test_a_source_listed_without_an_id_beside_other_uses_of_its_id(store, project):
    store_source(store, project)
    footnoted(store, project, "alpha", [(None, STORED)])
    footnoted(store, project, "beta", [(STORED, ONE)])
    footnoted(store, project, "gamma", [(STORED, TWO)])
    _, done, notes = await ingest(store, project, Citing({"concepts/alpha": [STORED]}))
    assert done["state"] == "needs_review" and not notes, done


@pytest.mark.parametrize(
    ("resource", "note", "warned"),
    [
        (ONE, "Policy, section 3.", 1),
        (ONE, f"[Policy]({ONE}), section 3.", 1),
        (TWO, f"Policy, {ONE} and {TWO}.", 1),
        (TWO, f"[Policy]({TWO}), section 3.", 0),
        (TWO, f"Policy, {TWO}.", 0),
    ],
    ids=["no address", "other address", "two addresses", "same link", "same address"],
)
@pytest.mark.parametrize("target", ["concepts/new", "concepts/alpha"])
async def test_a_label_that_a_page_defines_but_does_not_list(store, project, target, resource, note, warned):
    footnoted(store, project, "alpha", [(None, resource)], f"See.[^Guide]\n\n[^Guide]: {note}")
    footnoted(store, project, "beta", [("guide", TWO)], "See.[^guide]\n\n[^guide]: Handbook.")
    _, done, notes = await ingest(store, project, Citing({target: ["guide"]}))
    assert len(notes) == warned
    assert done["state"] == ("needs_review" if warned or target == "concepts/alpha" else "completed"), done


PLANET = "https://example.com/Mercury_(planet)"


@pytest.mark.parametrize(
    ("note", "listed", "warned"),
    [
        (f"[Mercury]({PLANET}), section 3.", PLANET, 0),
        (f"Mercury (see {PLANET}).", PLANET, 0),
        (f"Mercury, `{PLANET}` or **{PLANET}**.", PLANET, 0),
        (f"Mercury, {PLANET}.", "https://example.com/Mercury_", 1),
    ],
    ids=["link", "in brackets", "code and bold", "other address"],
)
async def test_an_unlisted_label_names_an_address_with_brackets(store, project, note, listed, warned):
    footnoted(store, project, "alpha", [(None, PLANET)], f"See.[^guide]\n\n[^guide]: {note}")
    footnoted(store, project, "beta", [("guide", listed)])
    _, done, notes = await ingest(store, project, Citing({"concepts/new": ["guide"]}))
    assert len(notes) == warned
    assert done["state"] == ("needs_review" if warned else "completed"), done


async def test_an_unlisted_label_that_names_a_stored_source(store, project):
    store_source(store, project)
    footnoted(store, project, "alpha", [(None, ONE)], f"See.[^guide]\n\n[^guide]: [Evidence]({FIRST}).")
    footnoted(store, project, "beta", [("guide", SECOND)])
    _, done, notes = await ingest(store, project, Citing({"concepts/new": ["guide"]}))
    assert done["state"] == "completed" and not notes, done


async def test_the_id_of_a_source_that_is_only_now_stored_is_clear(store, project):
    sid = "src-" + digest(digest(TEXT).encode())[:24]
    footnoted(store, project, "alpha", [(sid, ONE)])
    footnoted(store, project, "beta", [(sid, TWO)])
    _, done, notes = await ingest(store, project, Citing({"concepts/new": []}))
    assert done["source_id"] == sid
    assert done["state"] == "completed" and not notes, done


async def test_a_refresh_does_not_wait_for_the_labels_of_a_page_it_leaves_out(store, project):
    jobs = Jobs(store, Citing({"concepts/alpha": []}))
    first = jobs.enqueue(project, "human:owner", "alpha.txt", b"Alpha fact.")
    await jobs.run(project, first["id"])
    footnoted(store, project, "beta", [("guide", ONE)])
    footnoted(store, project, "gamma", [("guide", TWO)])
    jobs.provider.targets = {"concepts/alpha": [], "concepts/new": ["guide"]}
    lead = jobs.refresh_page(project, "concepts/alpha", "human:owner")["jobs"][0]
    await jobs.run(project, lead["id"])
    done = jobs.get(project, lead["id"])
    assert done["state"] == "completed", done
    assert [w for w in done["warnings"] if "left out: concepts/new" in w]
    assert not [w for w in done["warnings"] if "footnote label" in w]
