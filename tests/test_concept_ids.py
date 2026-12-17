"""Concept IDs become file paths, log lines and index lines.

A client with write access chooses them. Everything that the filesystem or a generated page
cannot hold must be refused before the journal commit point: a failure after it makes the
project unavailable, and a journal that never replays stops every later start.
"""

import pytest

from mace.auth import Principal
from mace.errors import MaceError
from mace.jobs import Jobs
from mace.service import Service

WRITER = Principal("abc123", "agent:abc123", True)
PAGE = "---\ntype: Concept\ntitle: {title}\nsources:\n  - resource: https://example.com/x\n---\n\nBody\n"


FORGED_LOG_LINE = (
    "concepts/a\n\n- 2026-01-01 human" + chr(0xA789) + "owner" + chr(0xA789) + " Approved concepts/policy"
)


REFUSED = {
    "line break": FORGED_LOG_LINE,
    "carriage return": "concepts/a\rb",
    "tab": "concepts/a\tb",
    "terminal escape": "concepts/a\x1b[2Jb",
    "C1 control": "concepts/a" + chr(0x9B) + "b",
    "line separator": "concepts/a" + chr(0x2028) + "b",
    "right-to-left override": "concepts/" + chr(0x202E) + "gnp.exe",
    "isolate": "concepts/" + chr(0x2066) + "a",
    "leading space": " concepts/a",
    "trailing space": "concepts/a ",
    "space after a folder": "references /src/hash",
    "folder named like a page": "concepts/a.md/b",
    "folder named like a page, upper case": "concepts/a.MD/b",
    "page suffix in upper case": "concepts/a.MD",
    # 100 letters of three bytes each. The rule for the characters of a new ID allows them.
    "name longer than the filesystem allows": "concepts/" + chr(0x65E5) * 100,
}


ALLOWED = [
    "concepts/deployment-process",
    "concepts/v1.2",
    "concepts/a.mdx",
    "concepts/sub/topic",
    "concepts/Mixed_Case",
    "concepts/" + chr(0x65E5) + chr(0x672C) + chr(0x8A9E),
    "concepts/caf" + chr(0xE9),
    "concepts/" + chr(0x65E5) * 80,  # A name of 240 bytes.
]


@pytest.fixture
def service(store):
    return Service(store, Jobs(store, None))


def create(service, project, concept_id, key="k"):
    return service.call(
        "create_page",
        WRITER,
        project_id=project,
        concept_id=concept_id,
        markdown=PAGE.format(title="T"),
        idempotency_key=key,
    )


def wiki_files(store, project):
    wiki = store.project_dir(project) / "wiki"
    return sorted(p.relative_to(wiki).as_posix() for p in wiki.rglob("*") if p.is_file())


@pytest.mark.parametrize("case", REFUSED)
def test_concept_ids_that_cannot_be_paths_or_log_lines_are_refused(store, project, service, case):
    with pytest.raises(MaceError) as error:
        create(service, project, REFUSED[case])
    assert error.value.code == "VALIDATION_ERROR"
    assert wiki_files(store, project) == ["index.md", "log.md"]
    assert not list((store.project_dir(project) / "journal").iterdir())
    assert store.read_page(project, "log")["markdown"].count("\n- ") == 0
    assert store.projects()["items"][0]["id"] == project


@pytest.mark.parametrize("concept_id", ALLOWED)
def test_ordinary_concept_ids_stay_valid(store, project, service, concept_id):
    assert create(service, project, concept_id)["concept_id"] == concept_id
    assert store.read_page(project, concept_id)["title"] == "T"
