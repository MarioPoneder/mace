"""Support flags: which content of a page cites evidence, computed at index time without a model."""

import pytest

from mace import okf
from mace.errors import MaceError
from mace.store import snapshot_source_id


def page(body, title="Page", sources=""):
    return f"---\ntype: Concept\ntitle: {title}\n{sources}---\n\n{body}"


def test_structure_that_is_not_content_is_left_out():
    body = (
        "# Heading\n\n"
        "Setext heading\n--------------\n\n"
        "```\nuncited code\n```\n\n"
        "    indented code\n    more code\n\n"
        "---\n\n"
        "<!-- a comment\nover lines -->\n\n"
        "[Only a link](/concepts/x.md)\n\n"
        "![An image](/assets/x.png)\n\n"
        "See also [X](/concepts/x.md), [Y](/concepts/y.md).\n\n"
        "A cited fact.[^a]\n\n"
        "[^a]: Its source.\n    continued definition.\n"
    )
    assert okf.support(body) == ("supported", [])
    assert okf.support("") == ("supported", [])
    assert okf.support("# Only a heading\n") == ("supported", [])


def test_paragraphs_list_items_table_rows_and_quotes_are_blocks():
    body = (
        "Intro, uncited.\nStill the intro.\n\n"
        "- cited item[^a]\n- uncited item\n  continued\n\n"
        "| Name | Value |\n| --- | --- |\n| one | 1[^a] |\n| two | 2 |\n\n"
        "> quoted claim\n>\n> second quoted paragraph[^a]\n\n"
        "[^a]: Source.\n"
    )
    status, uncited = okf.support(body)
    assert status == "partial"
    assert [(start, end) for start, end, _ in uncited] == [(1, 2), (5, 6), (11, 11), (13, 13)]
    assert uncited[0][2] == "Intro, uncited. Still the intro."
    assert okf.support("No citation here.\n\nNor here.\n")[0] == "unsupported"


def test_a_citation_needs_a_definition_and_must_not_point_to_a_snapshot():
    assert okf.support("Fact.[^missing]\n")[0] == "unsupported"
    # Owner pages may use any label with a definition.
    assert okf.support("Fact.[^1]\n\n[^1]: Annual report 2025, p. 4.\n")[0] == "supported"
    snap = snapshot_source_id("concepts/x")
    assert okf.support(f"Fact.[^{snap}]\n\n[^{snap}]: Snapshot.\n", {snap})[0] == "unsupported"
    labelled = f"Fact.[^1]\n\n[^1]: [Snapshot](/references/{snap}/abc.md)\n"
    assert okf.support(labelled, {snap})[0] == "unsupported"
    assert okf.support(labelled)[0] == "supported"
    both = f"Fact.[^{snap}][^b]\n\n[^{snap}]: Snapshot.\n[^b]: Real source.\n"
    assert okf.support(both, {snap})[0] == "supported"


def test_uncited_ranges_count_lines_in_the_markdown_and_shorten_excerpts():
    long = "word " * 60
    markdown = page(f"# Title\n\nCited.[^a]\n\n{long.strip()}\n\n[^a]: Source.\n")
    body = okf.parse(markdown, "concepts/x.md")[1]
    [item] = okf.uncited_ranges(markdown, body)
    assert markdown.split("\n")[item["start_line"] - 1].startswith("word word")
    assert item["start_line"] == item["end_line"]
    assert len(item["excerpt"]) == 120 and item["excerpt"].endswith("\u2026")


def test_pages_list_search_and_read_carry_support_and_filter_on_it(store, project):
    store.write_page(project, "concepts/cited", page("Cited fact.[^a]\n\n[^a]: Source.\n"), None, create=True)
    store.write_page(
        project, "concepts/mixed", page("Cited fact.[^a]\n\nLoose fact.\n\n[^a]: S.\n"), None, create=True
    )
    store.write_page(project, "concepts/loose", page("Loose fact.\n"), None, create=True)
    items = {i["concept_id"]: i for i in store.pages(project)["items"]}
    assert (items["concepts/cited"]["support"], items["concepts/cited"]["uncited_blocks"]) == ("supported", 0)
    assert (items["concepts/mixed"]["support"], items["concepts/mixed"]["uncited_blocks"]) == ("partial", 1)
    assert (items["concepts/loose"]["support"], items["concepts/loose"]["uncited_blocks"]) == (
        "unsupported",
        1,
    )
    assert items["index"]["support"] is None
    assert [i["concept_id"] for i in store.pages(project, support="partial")["items"]] == ["concepts/mixed"]
    found = store.search(project, "fact", support="unsupported")["items"]
    assert [i["concept_id"] for i in found] == ["concepts/loose"]
    assert {i["support"] for i in store.search(project, "fact")["items"]} == {
        "supported",
        "partial",
        "unsupported",
    }
    with pytest.raises(MaceError):
        store.pages(project, support="weak")
    with pytest.raises(MaceError):
        store.search(project, "fact", support="weak")

    mixed = store.read_page(project, "concepts/mixed")
    assert mixed["support"] == "partial" and mixed["uncited_blocks"] == 1
    [block] = mixed["uncited"]
    assert mixed["markdown"].split("\n")[block["start_line"] - 1] == "Loose fact."
    assert block["excerpt"] == "Loose fact."
    assert store.read_page(project, "concepts/cited")["uncited"] == []


def test_api_and_mcp_filter_by_support(paired):
    client, app = paired
    pid = client.post("/api/projects", json={"name": "Support", "description": ""}).json()["id"]
    for cid, body in (("concepts/a", "Fact.[^s]\n\n[^s]: S.\n"), ("concepts/b", "Bare claim.\n")):
        response = client.post(f"/api/projects/{pid}/pages", json={"concept_id": cid, "markdown": page(body)})
        assert response.status_code == 200, response.text
    listed = client.get(f"/api/projects/{pid}/pages", params={"support": "unsupported"}).json()["items"]
    assert [i["concept_id"] for i in listed] == ["concepts/b"]
    searched = client.get(
        f"/api/projects/{pid}/search", params={"query": "claim fact", "support": "supported"}
    )
    assert [i["concept_id"] for i in searched.json()["items"]] == ["concepts/a"]
    assert client.get(f"/api/projects/{pid}/pages", params={"support": "weak"}).status_code == 400

    from mace.auth import OWNER

    service = app.state.service
    weak = service.call("list_pages", OWNER, project_id=pid, support="unsupported")["items"]
    assert [i["concept_id"] for i in weak] == ["concepts/b"]
    read = service.call("read_page", OWNER, project_id=pid, concept_id="concepts/b")
    assert read["support"] == "unsupported" and read["uncited"][0]["excerpt"] == "Bare claim."


def test_a_new_snapshot_source_stops_counting_as_evidence(store, project):
    snap = snapshot_source_id("concepts/early")
    store.write_page(
        project, "concepts/cites", page(f"Fact.[^{snap}]\n\n[^{snap}]: Snapshot.\n"), None, create=True
    )
    assert store.read_page(project, "concepts/cites")["support"] == "supported"
    store.write_page(project, "concepts/early", page("Early claim.\n"), None, create=True)
    store.snapshot_page(project, "concepts/early")
    assert store.read_page(project, "concepts/cites")["support"] == "unsupported"


def test_existing_indexes_gain_support_columns(tmp_path):
    from mace.store import Store

    store = Store(tmp_path / "data")
    pid = store.create_project("Old")["id"]
    store.write_page(pid, "concepts/a", page("Bare claim.\n"), None, create=True)
    with store.sql() as db:
        db.execute("ALTER TABLE pages DROP COLUMN support")
        db.execute("ALTER TABLE pages DROP COLUMN uncited")
    store.close()
    store = Store(tmp_path / "data")
    try:
        assert store.read_page(pid, "concepts/a")["support"] == "unsupported"
    finally:
        store.close()
