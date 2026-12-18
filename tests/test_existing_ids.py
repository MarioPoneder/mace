"""A page that exists keeps its ID.

The rules for concept IDs apply to an ID that is not yet a page. An earlier version, a bundle,
or an editor may have created a page whose ID those rules refuse. Such a page must stay
readable and editable, and the pages around it must keep working.
"""

import pytest

from mace.archives import export_project, import_project
from mace.auth import Principal
from mace.errors import MaceError
from mace.jobs import Jobs
from mace.service import Service
from mace.store import Store

WRITER = Principal("abc123", "agent:abc123", True)
READER = Principal("def456", "agent:def456", False)
PAGE = "---\ntype: Concept\ntitle: {title}\nsources:\n  - resource: https://example.com/x\n---\n\n{body}\n"
BODY = "The staging checklist. See [ok](/concepts/ok.md)."


EXISTING = {
    "trailing space": "concepts/trailing ",
    "space after a folder": "team notes /plan",
    "right-to-left mark": "concepts/" + chr(0x5E9) + chr(0x5DC) + chr(0x200F),
    "tab": "concepts/a\tb",
    "suffix in upper case": "concepts/README.MD",
    "name of 252 bytes": "concepts/" + chr(0x65E5) * 84,
    "inside a folder named like a page": "concepts/folder.md/inside",
}


def build(tmp_path, ids=EXISTING.values()):
    """A data directory as an earlier version left it: the files are on disk and indexed."""
    store = Store(tmp_path / "data")
    project = store.create_project("Earlier version")["id"]
    store.write_page(
        project, "concepts/ok", PAGE.format(title="Ok", body="The staging target."), None, create=True
    )
    wiki = store.project_dir(project) / "wiki"
    for concept_id in ids:
        path = wiki / (concept_id + ".md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(PAGE.format(title="Existing", body=BODY))
    assert store.rescan(project)["items"] == []
    return store, project


@pytest.fixture
def existing(tmp_path):
    store, project = build(tmp_path)
    yield store, project
    store.close()


@pytest.mark.parametrize("case", EXISTING)
def test_existing_page_is_read_updated_protected_and_moved(existing, case):
    store, project = existing
    service = Service(store, Jobs(store, None))
    concept_id = EXISTING[case]
    page = service.call("read_page", READER, project_id=project, concept_id=concept_id)
    assert page["title"] == "Existing" and page["links"] == ["concepts/ok"]
    history = store.history(project, concept_id)["items"]
    assert store.read_revision(project, concept_id, history[0]["seq"])["markdown"] == page["markdown"]
    updated = service.call(
        "update_page",
        WRITER,
        project_id=project,
        concept_id=concept_id,
        markdown=PAGE.format(title="Edited", body=BODY),
        expected_revision=page["revision"],
    )
    assert updated["title"] == "Edited"
    unprotected = store.set_protection(project, concept_id, updated["revision"], False)
    restored = store.restore_revision(project, concept_id, history[0]["seq"], unprotected["revision"])
    assert restored["title"] == "Existing"
    assert len(store.clear_history(project, concept_id)["items"]) == 1
    store.move(project, concept_id, "concepts/renamed", restored["revision"])
    assert store.read_page(project, "concepts/renamed")["title"] == "Existing"
    with pytest.raises(MaceError) as error:
        store.read_page(project, concept_id)
    assert error.value.code == "PAGE_NOT_FOUND"


def test_context_and_ingestion_context_read_existing_pages(existing):
    store, project = existing
    service = Service(store, Jobs(store, None))
    context = service.call("get_context", READER, project_id=project, query="staging", max_tokens=32000)
    assert {p["concept_id"] for p in context["passages"]} == {"concepts/ok", *EXISTING.values()}
    job = {"project_id": project, "title": "Release notes.txt"}
    staged = [
        {
            "title": job["title"],
            "source": {"id": "src-0123"},
            "extracted": {"text": "The staging checklist changed."},
        }
    ]
    pages = Jobs(store, None)._context(job, staged)
    assert {p["concept_id"] for p in pages} == {"concepts/ok", *EXISTING.values()}


def test_moving_a_page_rewrites_the_links_of_existing_pages(existing):
    store, project = existing
    target = store.read_page(project, "concepts/ok")
    store.move(project, "concepts/ok", "concepts/ok2", target["revision"])
    for concept_id in EXISTING.values():
        assert store.read_page(project, concept_id)["links"] == ["concepts/ok2"]


def test_export_and_import_keep_existing_ids(existing):
    store, project = existing
    for full in (False, True):
        archive, _ = export_project(store, project, full)
        imported = import_project(store, archive)["project"]["id"]
        for concept_id in EXISTING.values():
            assert store.read_page(imported, concept_id)["title"] == "Existing"
        assert store.context(imported, "staging", 32000)["passages"]


def test_rules_for_new_ids_hold_next_to_existing_pages(existing):
    store, project = existing
    service = Service(store, Jobs(store, None))
    for concept_id in ("concepts/new ", "concepts/new\tpage", "REFERENCES/Jones2021", "concepts/new.md/page"):
        with pytest.raises(MaceError) as error:
            service.call(
                "create_page",
                WRITER,
                project_id=project,
                concept_id=concept_id,
                markdown=PAGE.format(title="New", body="x"),
                idempotency_key=concept_id,
            )
        assert error.value.code == "VALIDATION_ERROR"
    target = store.read_page(project, "concepts/ok")
    with pytest.raises(MaceError) as error:
        store.move(project, "concepts/ok", "concepts/moved ", target["revision"])
    assert error.value.code == "VALIDATION_ERROR"
    # An update cannot create a page under an ID that is refused for new pages.
    with pytest.raises(MaceError) as error:
        store.write_page(project, "concepts/absent ", PAGE.format(title="New", body="x"), None)
    assert error.value.code == "VALIDATION_ERROR"
