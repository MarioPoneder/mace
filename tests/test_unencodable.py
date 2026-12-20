"""Frontmatter that parses as YAML but cannot be stored as UTF-8 JSON.

A YAML double-quoted scalar can hold an escape for a lone surrogate. The Markdown is plain
ASCII, the parsed value is not Unicode text. Indexing runs after the journal commit point,
so such a page must be refused before it, and the indexer must survive one on disk.
"""

import io
import zipfile

import pytest

from mace.archives import import_project
from mace.auth import Principal
from mace.errors import MaceError
from mace.jobs import Jobs
from mace.service import Service
from mace.store import Store

# The six ASCII characters of the escape, built here so that this file holds no escape itself.
SURROGATE = "\\" + "uD800"
FRONTMATTER = {
    "title": f'title: "{SURROGATE}"',
    "tags": f'tags: ["{SURROGATE}"]',
    "custom key": f'note: "{SURROGATE}"',
    "custom mapping key": f'notes: {{"{SURROGATE}": 1}}',
    "source resource": f'sources:\n  - resource: "/concepts/{SURROGATE}.md"',
    "type": f'type: "{SURROGATE}"',
    "surrogate pair": 'note: "' + "\\" + "uD83D" + "\\" + 'uDE00"',
}
WRITER = Principal("abc123", "agent:abc123", True, direct_publish=True)


def page(extra):
    lines = ["---", "title: Poison", "sources:", "  - resource: https://example.com/x", extra, "---"]
    if not extra.startswith("type:"):
        lines.insert(1, "type: Concept")
    return "\n".join(lines) + "\n\nBody\n"


@pytest.mark.parametrize("field", FRONTMATTER)
def test_agent_page_with_unencodable_frontmatter_is_refused(tmp_path, field, markdown):
    root = tmp_path / "data"
    store = Store(root)
    service = Service(store, Jobs(store, None))
    project = store.create_project("Research")["id"]
    other = store.create_project("Other")["id"]
    store.write_page(project, "concepts/launch", markdown, None, create=True)
    poison = page(FRONTMATTER[field])
    assert poison.isascii()
    with pytest.raises(MaceError) as error:
        service.call(
            "create_page",
            WRITER,
            project_id=project,
            concept_id="concepts/poison",
            markdown=poison,
            idempotency_key="k",
        )
    assert error.value.code == "VALIDATION_ERROR"
    # Nothing was published, and the project and the project list still answer.
    assert not (root / "projects" / project / "wiki/concepts/poison.md").exists()
    assert not list((root / "projects" / project / "journal").iterdir())
    assert store.read_page(project, "concepts/launch")["title"] == "Launch checklist"
    assert {p["id"] for p in store.projects()["items"]} == {project, other}
    store.close()
    reopened = Store(root)
    assert reopened.read_page(project, "concepts/launch")["title"] == "Launch checklist"
    reopened.close()


@pytest.mark.parametrize("field", FRONTMATTER)
def test_bundle_with_unencodable_frontmatter_is_refused(tmp_path, field):
    root = tmp_path / "data"
    store = Store(root)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("concepts/shared.md", page(FRONTMATTER[field]))
    with pytest.raises(MaceError) as error:
        import_project(store, archive.getvalue())
    assert error.value.code == "VALIDATION_ERROR"
    assert store.projects()["items"] == []
    store.close()
    Store(root).close()


@pytest.mark.parametrize("field", FRONTMATTER)
def test_unencodable_file_on_disk_gets_a_diagnostic_and_cannot_stop_startup(tmp_path, field, markdown):
    """External edits and source captures reach the index without validation."""
    root = tmp_path / "data"
    store = Store(root)
    project = store.create_project("Research")["id"]
    store.write_page(project, "concepts/launch", markdown, None, create=True)
    poison = page(FRONTMATTER[field]).encode()
    store._transaction(project, {"wiki/references/s/h.md": poison}, "human:owner", "Capture")
    (root / "projects" / project / "wiki/concepts/external.md").write_bytes(poison)
    diagnostics = store.rescan(project)["items"]
    assert {d["id"] for d in diagnostics} == {"references/s/h", "concepts/external"}
    assert store.project(project)["page_count"] == 1  # the valid page; the index and log are not counted
    assert not list((root / "projects" / project / "journal").glob("*.json"))
    store.close()
    reopened = Store(root)
    assert reopened.read_page(project, "concepts/launch")["title"] == "Launch checklist"
    assert len(reopened.diagnostics(project)["items"]) == 2
    reopened.close()


@pytest.mark.parametrize("value", [".nan", ".inf", "-.inf", "[1, {deep: .nan}]"])
def test_numbers_that_json_cannot_hold_are_refused(store, project, value):
    """The owner's page view answers with strict JSON. NaN in the metadata made it fail."""
    with pytest.raises(MaceError) as error:
        store.write_page(project, "concepts/number", page(f"score: {value}"), None, create=True)
    assert error.value.code == "VALIDATION_ERROR"


def test_ordinary_unicode_and_escapes_remain_valid(store, project):
    snowman, nul = "\\" + "u2603", "\\" + "0"
    markdown = page(
        f'note: "{snowman} {nul} caf{chr(0xE9)}"\ntags: ["{chr(0x65E5)}{chr(0x672C)}"]\nscore: 1.5'
    )
    saved = store.write_page(project, "concepts/unicode", markdown, None, create=True)
    assert saved["metadata"]["note"] == chr(0x2603) + " \x00 caf" + chr(0xE9)
    assert saved["metadata"]["score"] == 1.5
    assert store.search(project, chr(0x65E5) + chr(0x672C))["items"][0]["concept_id"] == "concepts/unicode"


def test_owner_api_answers_400_for_text_that_is_not_unicode(client):
    project = client.post("/api/projects", json={"name": "Unicode"}).json()["id"]
    escape = ("\\" + "ud800").encode()
    headers = {"Content-Type": "application/json"}
    body = b'{"concept_id":"concepts/a","markdown":"---\\ntype: Concept\\n---\\n\\nbody ' + escape + b'"}'
    saved = client.post(f"/api/projects/{project}/pages", content=body, headers=headers)
    assert saved.status_code == 400, saved.text
    assert saved.json()["error"]["code"] == "VALIDATION_ERROR"
    named = client.post("/api/projects", content=b'{"name":"x' + escape + b'"}', headers=headers)
    assert named.status_code == 400, named.text
    # A refused name leaves no project behind, listed or on disk.
    assert [p["id"] for p in client.get("/api/projects").json()["items"]] == [project]
    assert len(list((client.app.state.store.root / "projects").iterdir())) == 1


SCORE = (
    "---\ntype: Concept\ntitle: Score\nscore: .nan\nlimit: .inf\n---\n\nSee [target](/concepts/target.md).\n"
)


def page_from_an_earlier_version(store, project, concept_id, markdown):
    """Put a page on disk and in the index the way a version without the number check did."""
    import yaml

    from mace import okf
    from mace.util import digest, dumps

    path = store.project_dir(project) / "wiki" / (concept_id + ".md")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(markdown.encode())
    front, body = markdown.split("---\n", 2)[1:]
    meta = yaml.safe_load(front)
    links = dumps(okf.links(concept_id + ".md", body, meta))
    row = (project, concept_id, digest(markdown.encode()), markdown, dumps(meta), body, links, None)
    with store.sql() as db:
        db.execute(
            "INSERT INTO pages(project,id,revision,markdown,metadata,body,links,diagnostic)"
            " VALUES (?,?,?,?,?,?,?,?)",
            row,
        )
    assert store.rescan(project)["items"] == []  # The file matches its row; nothing is indexed again.


def test_page_with_nan_from_an_earlier_version_can_be_opened_and_repaired(client):
    store = client.app.state.store
    project = client.post("/api/projects", json={"name": "Earlier version"}).json()["id"]
    page_from_an_earlier_version(store, project, "concepts/score", SCORE)
    url = f"/api/projects/{project}"
    opened = client.get(url + "/page", params={"concept_id": "concepts/score"})
    assert opened.status_code == 200, opened.text
    assert opened.json()["metadata"]["score"] == "NaN" and opened.json()["metadata"]["limit"] == "Infinity"
    assert opened.json()["markdown"] == SCORE
    assert client.get(url + "/pages").status_code == 200
    change = {"concept_id": "concepts/score", "expected_revision": opened.json()["revision"]}
    refused = client.put(url + "/pages", json={**change, "markdown": SCORE})
    assert refused.status_code == 400 and "finite numbers" in refused.json()["error"]["message"]
    repaired = client.put(
        url + "/pages", json={**change, "markdown": SCORE.replace(".nan", "1").replace(".inf", "2")}
    )
    assert repaired.status_code == 200, repaired.text
    assert repaired.json()["metadata"]["score"] == 1


def test_agent_write_keeps_the_protection_of_a_page_from_an_earlier_version(store, project):
    """A write reads the state of the page that it replaces. That page may hold NaN."""
    protected = SCORE.replace("title: Score\n", "title: Score\nmace:\n  protected: true\n")
    page_from_an_earlier_version(store, project, "concepts/score", protected)
    current = store.read_page(project, "concepts/score")
    assert current["protected"] is True
    repaired = Service(store, Jobs(store, None)).call(
        "update_page",
        WRITER,
        project_id=project,
        concept_id="concepts/score",
        markdown=SCORE.replace(".nan", "1").replace(
            ".inf", "2\nsources:\n  - resource: https://example.com/x"
        ),
        expected_revision=current["revision"],
    )
    # A protected page: even a connection that publishes directly proposes the change for review.
    assert repaired["state"] == "needs_review"
    proposed = Jobs(store, None).review(project, repaired["id"])["items"][0]["after"]
    assert "score: 1" in proposed and "protected: true" in proposed


def test_move_leaves_a_page_that_no_longer_passes_validation(store, project, markdown):
    target = store.write_page(project, "concepts/target", markdown, None, create=True)
    page_from_an_earlier_version(store, project, "concepts/score", SCORE)
    store.move(project, "concepts/target", "concepts/target2", target["revision"])
    assert store.read_page(project, "concepts/target2")["title"] == "Launch checklist"
    kept = store.read_page(project, "concepts/score")
    assert kept["markdown"] == SCORE and "Broken link: concepts/target" in kept["warnings"]
    # The page itself cannot move before it is repaired, and the attempt must not delete it.
    with pytest.raises(MaceError) as error:
        store.move(project, "concepts/score", "concepts/score2", kept["revision"])
    assert error.value.code == "VALIDATION_ERROR"
    assert store.read_page(project, "concepts/score")["markdown"] == SCORE


TAGGED = (
    "---\ntype: Concept\ntitle: Tagged\ntags: [Old Tag, kept]\n---\n\nSee [target](/concepts/target.md).\n"
)
SCORE_TAGGED = SCORE.replace("title: Score\n", "title: Score\ntags: [Old Tag]\n")


def test_tag_normalization_skips_a_page_that_no_longer_passes_validation(store, project):
    """It runs once for each project at startup and when the owner updates the project."""
    page_from_an_earlier_version(store, project, "concepts/tagged", TAGGED)
    page_from_an_earlier_version(store, project, "concepts/score", SCORE_TAGGED)
    assert store.normalize_existing_tags(project) == ["concepts/tagged"]
    assert store.read_page(project, "concepts/tagged")["tags"] == ["old-tag", "kept"]
    assert store.read_page(project, "concepts/score")["markdown"] == SCORE_TAGGED
    assert store.normalize_existing_tags(project) == []  # Done for this project; not tried again.
    assert store.update_project(project, name="Renamed")["name"] == "Renamed"


def test_link_redirects_of_a_merge_leave_a_page_that_no_longer_passes_validation(store, project):
    page_from_an_earlier_version(store, project, "concepts/tagged", TAGGED)
    page_from_an_earlier_version(store, project, "concepts/score", SCORE)
    pages, bases = store.redirect_links(project, {"concepts/target": "concepts/kept"})
    assert list(pages) == ["concepts/tagged"] and list(bases) == ["concepts/tagged"]
    assert "[target](/concepts/kept.md)" in pages["concepts/tagged"]


def test_tag_merge_names_the_page_that_it_refuses(store, project):
    page_from_an_earlier_version(store, project, "concepts/tagged", TAGGED)
    page_from_an_earlier_version(store, project, "concepts/score", SCORE_TAGGED)
    with pytest.raises(MaceError) as error:
        store.merge_tags(project, "Old Tag", "new-tag")
    assert error.value.code == "VALIDATION_ERROR"
    assert error.value.message.startswith("concepts/score: ")
    assert store.read_page(project, "concepts/tagged")["tags"] == ["Old Tag", "kept"]  # Nothing was merged.


def test_import_names_the_page_that_it_refuses(store, markdown):
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("concepts/launch.md", markdown)
        z.writestr("concepts/score.md", SCORE)
    with pytest.raises(MaceError) as error:
        import_project(store, archive.getvalue())
    assert error.value.code == "VALIDATION_ERROR"
    assert error.value.message.startswith("concepts/score.md: ")
    assert store.projects()["items"] == []
