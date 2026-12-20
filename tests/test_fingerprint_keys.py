"""The fingerprint of a verification must exist for every page that the frontmatter check accepts.

The indexer computes it for each page, after the journal commit point and at every start. YAML
lets a mapping below the top level mix key types, such as a number and a word. The frontmatter
check accepts that, and JSON can store it, but Python cannot sort such keys.
"""

import hashlib
import io
import json
import zipfile

import pytest

from mace import okf
from mace.archives import import_project
from mace.auth import Principal
from mace.jobs import Jobs
from mace.service import Service
from mace.store import Store

WRITER = Principal("abc123", "agent:abc123", True, direct_publish=True)
MIXED = {
    "number and text": "note: {1: a, b: c}",
    "boolean and text": "note: {true: a, b: c}",
    "null and text": "note: {null: a, b: c}",
    "fraction and text": "note: {1.5: a, b: c}",
    "inside a list": "note:\n  - deep: [{1: a, b: c}]",
}


def page(extra):
    return (
        "---\ntype: Concept\ntitle: Mixed\nsources:\n  - resource: https://example.com/x\n"
        f"{extra}\n---\n\nBody\n"
    )


@pytest.mark.parametrize("mapping", MIXED)
def test_agent_page_with_mixed_key_types_cannot_stop_the_service(tmp_path, mapping, markdown):
    root = tmp_path / "data"
    store = Store(root)
    project = store.create_project("Research")["id"]
    other = store.create_project("Other")["id"]
    store.write_page(project, "concepts/launch", markdown, None, create=True)
    made = Service(store, Jobs(store, None)).call(
        "create_page",
        WRITER,
        project_id=project,
        concept_id="concepts/mixed",
        markdown=page(MIXED[mapping]),
        idempotency_key="k",
    )
    assert made["title"] == "Mixed" and made["verified_by"] is None
    # The publication is complete, and the project and the project list still answer.
    assert not list((root / "projects" / project / "journal").iterdir())
    assert store.read_page(project, "concepts/launch")["title"] == "Launch checklist"
    assert {p["id"] for p in store.projects()["items"]} == {project, other}
    store.close()
    reopened = Store(root)
    assert reopened.read_page(project, "concepts/mixed")["title"] == "Mixed"
    reopened.close()


@pytest.mark.parametrize("mapping", MIXED)
def test_bundle_with_mixed_key_types_cannot_stop_the_service(tmp_path, mapping):
    """The owner imports a bundle that someone else made."""
    root = tmp_path / "data"
    store = Store(root)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("concepts/mixed.md", page(MIXED[mapping]))
    project = import_project(store, archive.getvalue())["project"]["id"]
    assert store.read_page(project, "concepts/mixed")["title"] == "Mixed"
    assert [p["id"] for p in store.projects()["items"]] == [project]
    store.close()
    reopened = Store(root)
    assert reopened.read_page(project, "concepts/mixed")["title"] == "Mixed"
    reopened.close()


@pytest.mark.parametrize("mapping", MIXED)
def test_file_on_disk_with_mixed_key_types_cannot_stop_startup(tmp_path, mapping):
    """An earlier version accepted such a page, and an editor can write one."""
    root = tmp_path / "data"
    store = Store(root)
    project = store.create_project("Research")["id"]
    store.close()
    folder = root / "projects" / project / "wiki/concepts"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "mixed.md").write_text(page(MIXED[mapping]))
    reopened = Store(root)
    assert reopened.read_page(project, "concepts/mixed")["title"] == "Mixed"
    assert reopened.diagnostics(project)["items"] == []
    reopened.close()


@pytest.mark.parametrize(
    "extra",
    ["weights: {9: a, 10: b}", "weights: {1: a, b: c}", "when: 2026-12-19", "ratio: 1.50", "tags: [B Tag]"],
)
def test_verified_page_shows_the_same_state_in_the_list_and_on_the_page(store, project, extra):
    """The list reads the state that the indexer stored. The page view computes it again."""
    text = f"---\ntype: Concept\ntitle: T\n{extra}\n---\n\nBody\n"
    made = store.write_page(project, "concepts/t", text, None, create=True)
    verified = store.verify_page(project, "concepts/t", made["revision"])
    assert verified["verified_by"] == okf.OWNER_VERIFIER
    assert "Verification predates a content change" not in verified["warnings"]
    assert [i["concept_id"] for i in store.pages(project, verification="verified")["items"]] == ["concepts/t"]


def test_fingerprint_is_the_same_for_parsed_and_for_stored_metadata():
    meta, body = okf.parse(page("weights: {10: a, 9: b, 1.5: c, true: d, null: e}\nwhen: 2026-12-19"), "t.md")
    stored = json.loads(json.dumps(meta, default=str))
    assert okf.fingerprint(meta, body) == okf.fingerprint(stored, body)
    assert okf.fingerprint(meta, body) != okf.fingerprint({**stored, "weights": {"10": "a"}}, body)


def test_fingerprint_of_metadata_with_text_keys_is_unchanged():
    """A verification that was recorded before this change still holds."""
    meta = {
        "type": "Concept",
        "title": "Caf" + chr(0xE9),
        "tags": ["B Tag", "a"],
        "nested": {"b": [1, {"z": None, "a": 1.5}], "a": True},
        "verified": [{"by": "mace/owner"}],
        "mace": {"protected": True},
    }
    content = {k: v for k, v in meta.items() if k not in ("verified", "mace")} | {"tags": ["b-tag", "a"]}
    before = json.dumps(content, sort_keys=True, default=str, ensure_ascii=False) + "\nBody\n"
    assert okf.fingerprint(meta, "Body\n") == hashlib.sha256(before.encode()).hexdigest()
