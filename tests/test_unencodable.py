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
WRITER = Principal("abc123", "agent:abc123", True)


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
    assert store.project(project)["page_count"] == 3  # index, log, and the valid page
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
