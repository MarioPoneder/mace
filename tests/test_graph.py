"""The page graph: built from the link index, for the browser's Graph view and MCP get_graph."""

import pytest
from test_ingestion import FakeProvider
from test_scopes import agent, projects, refused

from mace.auth import OWNER
from mace.errors import MaceError
from mace.jobs import Jobs
from mace.util import dumps


def page(title, body="", tags=()):
    listed = "[" + ", ".join(tags) + "]"
    return f"---\ntype: Concept\ntitle: {title}\ntags: {listed}\n---\n\n# {title}\n\n{body}\n"


def links(graph):
    return sorted((e["source"], e["target"], e["kind"]) for e in graph["edges"])


@pytest.fixture
def wiki(store, project):
    write = lambda cid, md: store.write_page(project, cid, md, None, create=True)  # noqa: E731
    write(
        "concepts/ops/alpha",
        page(
            "Alpha",
            "See [beta](/concepts/ops/beta.md), [beta again](beta.md#part), [me](alpha.md), "
            "[nothing](/concepts/missing.md) and [the index](/index.md).",
            ["ops"],
        ),
    )
    write("concepts/ops/beta", page("Beta", "Then [gamma](/concepts/gamma.md)."))
    write("concepts/gamma", page("Gamma", "Alone."))
    return project


def test_graph_has_pages_and_their_links_only(store, wiki):
    graph = store.graph(wiki)
    nodes = {n["id"]: n for n in graph["nodes"]}
    # The generated index and log are not knowledge pages.
    assert set(nodes) == {"concepts/ops/alpha", "concepts/ops/beta", "concepts/gamma"}
    assert links(graph) == [
        ("concepts/ops/alpha", "concepts/ops/beta", "link"),
        ("concepts/ops/beta", "concepts/gamma", "link"),
    ]
    alpha = nodes["concepts/ops/alpha"]
    assert alpha["title"] == "Alpha" and alpha["folder"] == "concepts/ops" and alpha["tags"] == ["ops"]
    assert alpha["kind"] == "page" and alpha["evidence"] == "unsupported"
    assert [nodes[i]["degree"] for i in sorted(nodes)] == [1, 1, 2]
    assert nodes["concepts/gamma"]["folder"] == "concepts"
    assert graph["truncated"] is False


def test_graph_follows_writes_and_moves(store, wiki):
    beta = store.read_page(wiki, "concepts/ops/beta")
    store.move(wiki, "concepts/ops/beta", "concepts/ops/b2", beta["revision"])
    assert links(store.graph(wiki)) == [
        ("concepts/ops/alpha", "concepts/ops/b2", "link"),
        ("concepts/ops/b2", "concepts/gamma", "link"),
    ]
    gamma = store.read_page(wiki, "concepts/gamma")
    store.write_page(wiki, "concepts/gamma", page("Gamma", "Back to [a](ops/alpha.md)."), gamma["revision"])
    assert ("concepts/gamma", "concepts/ops/alpha", "link") in links(store.graph(wiki))


def test_links_to_retired_pages_lead_to_the_page_they_merged_into(store, wiki):
    store.write_page(wiki, "concepts/late", page("Late", "Old [link](/concepts/old.md)."), None, create=True)
    with store.sql() as db:
        for jid, retired in (
            ("j1", {"concepts/old": "concepts/older"}),
            ("j2", {"concepts/older": "concepts/gamma"}),
        ):
            db.execute(
                "INSERT INTO jobs VALUES (?,?,?,?)",
                (jid, wiki, "completed", dumps({"id": jid, "retired": retired})),
            )
    assert ("concepts/late", "concepts/gamma", "link") in links(store.graph(wiki))


async def test_sources_are_nodes_only_when_asked(store, project):
    jobs = Jobs(store, FakeProvider())
    job = jobs.enqueue(project, "human:owner", "guide.txt", b"Run staging before production.")
    await jobs.run(project, job["id"])
    plain = store.graph(project)
    assert [n["kind"] for n in plain["nodes"]] == ["page"] and plain["edges"] == []
    graph = store.graph(project, sources=True)
    source = next(n for n in graph["nodes"] if n["kind"] == "source")
    assert source["id"] == "references/" + source["source_id"] and source["title"]
    assert links(graph) == [("concepts/deployment", source["id"], "cites")]
    assert {n["id"]: n["evidence"] for n in graph["nodes"]}["concepts/deployment"] == "supported"


def test_around_limits_the_graph_to_a_neighbourhood(store, wiki):
    one = store.graph(wiki, around="concepts/gamma")
    assert {n["id"] for n in one["nodes"]} == {"concepts/gamma", "concepts/ops/beta"}
    two = store.graph(wiki, around="concepts/gamma", depth=2)
    assert len(two["nodes"]) == 3
    with pytest.raises(MaceError) as missing:
        store.graph(wiki, around="concepts/missing")
    assert missing.value.code == "PAGE_NOT_FOUND"
    for depth in (0, 4):
        with pytest.raises(MaceError) as bad:
            store.graph(wiki, depth=depth)
        assert bad.value.code == "VALIDATION_ERROR"


def test_graph_size_is_bounded(store, wiki):
    graph = store.graph(wiki, max_nodes=2)
    assert graph["truncated"] is True
    assert [n["id"] for n in graph["nodes"]] == ["concepts/gamma", "concepts/ops/beta"]
    assert links(graph) == [("concepts/ops/beta", "concepts/gamma", "link")]


def test_graph_endpoint(client):
    p = client.post("/api/projects", json={"name": "Graph"}).json()["id"]
    for cid, body in (("concepts/a", "[b](b.md)"), ("concepts/b", "")):
        assert (
            client.post(
                f"/api/projects/{p}/pages", json={"concept_id": cid, "markdown": page(cid, body)}
            ).status_code
            == 200
        )
    graph = client.get(f"/api/projects/{p}/graph?sources=1").json()
    assert links(graph) == [("concepts/a", "concepts/b", "link")]
    assert client.get(f"/api/projects/{p}/graph?around=concepts/b").json()["nodes"][0]["degree"] == 1
    assert client.get(f"/api/projects/{p}/graph?depth=9").status_code == 400


def test_get_graph_respects_the_client_scope(client):
    service = client.app.state.service
    allowed, other = projects(client)
    for p in (allowed, other):
        service.call(
            "create_page", OWNER, project_id=p, concept_id="concepts/a", markdown=page("A", "[b](b.md)")
        )
        service.call("create_page", OWNER, project_id=p, concept_id="concepts/b", markdown=page("B"))
    _, principal = agent(client, projects=[allowed])
    graph = service.call("get_graph", principal, project_id=allowed, around="concepts/b", depth=1)
    assert links(graph) == [("concepts/a", "concepts/b", "link")]
    hidden = refused(service, principal, "get_graph", project_id=other)
    assert hidden["error"]["code"] == "PROJECT_NOT_FOUND"
