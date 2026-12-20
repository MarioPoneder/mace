"""Links between projects (mace://) and retrieval across connected projects."""

import json
import uuid

import pytest
from test_scopes import agent, refused

from mace import okf
from mace.auth import OWNER


def page(title, body=""):
    return f"---\ntype: Concept\ntitle: {title}\n---\n\n# {title}\n\n{body}\n"


def test_cross_link_targets():
    p = str(uuid.uuid4())
    assert okf.cross_target(f"mace://{p}/concepts/a") == (p, "concepts/a")
    assert okf.cross_target(f"mace://{p}/concepts/a.md#part") == (p, "concepts/a")
    for bad in (f"mace://{p}/", f"mace://{p}/../x", "mace://not-a-project/concepts/a", "/concepts/a.md"):
        assert okf.cross_target(bad) is None
    body = f"[A](mace://{p}/concepts/a#x) and [B](mace://{p}/concepts/b) and [A again](mace://{p}/concepts/a)"
    assert okf.cross_links(body) == [(p, "concepts/a"), (p, "concepts/b")]
    assert okf.redirect_cross(body, p, {"concepts/a": "concepts/z"}).startswith(
        f"[A](mace://{p}/concepts/z#x) and [B](mace://{p}/concepts/b)"
    )


@pytest.fixture
def two(client):
    service = client.app.state.service
    ids = [client.post("/api/projects", json={"name": n}).json()["id"] for n in ("Alpha Co", "Beta Co")]
    a, b = ids
    service.call(
        "create_page", OWNER, project_id=b, concept_id="concepts/vat", markdown=page("VAT rules", "Rates.")
    )
    service.call(
        "create_page",
        OWNER,
        project_id=a,
        concept_id="concepts/invoices",
        markdown=page("Invoices", f"See [VAT](mace://{b}/concepts/vat) for rates."),
    )
    return a, b


def connect(client, *ids):
    for i in ids:
        assert client.patch(f"/api/projects/{i}", json={"connected": True}).json()["connected"] is True


def links_of(client, a):
    return client.get(f"/api/projects/{a}/page", params={"concept_id": "concepts/invoices"}).json()[
        "cross_links"
    ]


def test_links_resolve_only_between_connected_projects(client, two):
    a, b = two
    assert links_of(client, a) == [{"href": f"mace://{b}/concepts/vat", "state": "outside"}]
    connect(client, a, b)
    [link] = links_of(client, a)
    assert link["state"] == "linked" and link["project_name"] == "Beta Co" and link["title"] == "VAT rules"
    # Turning participation off is stored apart from the project's files.
    project_json = json.loads((client.app.state.store.project_dir(a) / "project.json").read_text())
    assert "connected" not in project_json
    client.patch(f"/api/projects/{b}", json={"archived": True})
    assert links_of(client, a)[0]["state"] == "outside"
    client.patch(f"/api/projects/{b}", json={"archived": False})
    client.patch(f"/api/projects/{b}", json={"connected": False})
    assert links_of(client, a)[0]["state"] == "outside"


def test_unknown_projects_are_outside_the_bundle_for_the_owner_only(client, two):
    a, _ = two
    gone = str(uuid.uuid4())
    service = client.app.state.service
    service.call(
        "create_page",
        OWNER,
        project_id=a,
        concept_id="concepts/old",
        markdown=page("Old", f"[X](mace://{gone}/concepts/x)"),
    )
    read = client.get(f"/api/projects/{a}/page", params={"concept_id": "concepts/old"}).json()
    assert read["cross_links"] == [{"href": f"mace://{gone}/concepts/x", "state": "unknown"}]
    _, principal = agent(client, projects=[a])
    seen = service.call("read_page", principal, project_id=a, concept_id="concepts/old")["cross_links"]
    assert seen == [{"href": f"mace://{gone}/concepts/x", "state": "outside"}]


def test_a_scoped_agent_never_learns_about_the_other_project(client, two):
    a, b = two
    connect(client, a, b)
    service = client.app.state.service
    _, principal = agent(client, projects=[a])
    [link] = service.call("read_page", principal, project_id=a, concept_id="concepts/invoices")["cross_links"]
    assert link == {"href": f"mace://{b}/concepts/vat", "state": "outside"}
    found = service.call("search", principal, project_id=a, query="rates", projects="all")
    assert found["projects"] == [a] and {i["project_id"] for i in found["items"]} == {a}
    missing = str(uuid.uuid4())
    hidden = refused(service, principal, "search", project_id=a, query="rates", projects=[b])
    assert hidden == refused(service, principal, "search", project_id=a, query="rates", projects=[missing])
    assert hidden["error"]["code"] == "PROJECT_NOT_FOUND"
    context = service.call("get_context", principal, project_id=a, query="rates", projects="all")
    assert {p["project_id"] for p in context["passages"]} == {a}
    assert "Beta" not in json.dumps(context)


def test_search_and_context_across_connected_projects(client, two):
    a, b = two
    service = client.app.state.service
    # Not connected: only the project itself.
    assert service.call("search", OWNER, project_id=a, query="rates", projects="all")["projects"] == [a]
    connect(client, a, b)
    found = service.call("search", OWNER, project_id=a, query="rates", projects="all")
    assert found["projects"] == [a, b]
    assert {(i["project_name"], i["concept_id"]) for i in found["items"]} == {
        ("Alpha Co", "concepts/invoices"),
        ("Beta Co", "concepts/vat"),
    }
    api = client.get(f"/api/projects/{a}/search", params={"query": "rates", "projects": "all"}).json()
    assert api["projects"] == [a, b]
    context = service.call("get_context", OWNER, project_id=a, query="rates", max_tokens=2000, projects=[b])
    assert {p["project_name"] for p in context["passages"]} == {"Alpha Co", "Beta Co"}
    assert context["token_count"] <= 2000 and context["conflicts"] == []
    # Archived projects never take part.
    client.patch(f"/api/projects/{b}", json={"archived": True})
    assert service.call("search", OWNER, project_id=a, query="rates", projects="all")["projects"] == [a]


def test_links_follow_moved_pages_of_the_other_project(client, two):
    a, b = two
    store = client.app.state.store
    vat = store.read_page(b, "concepts/vat")
    store.move(b, "concepts/vat", "concepts/tax/vat", vat["revision"])
    body = store.read_page(a, "concepts/invoices")["body"]
    assert f"(mace://{b}/concepts/tax/vat)" in body
    # The rewrite is MACE's own: the owner's page stays as protected as it was.
    log = store.history(a, "concepts/invoices")["items"][0]
    assert log["actor"] == "mace:system"
    # Retired pages redirect the same way.
    store.redirect_cross_links(b, {"concepts/tax/vat": "concepts/tax/rates"})
    assert f"(mace://{b}/concepts/tax/rates)" in store.read_page(a, "concepts/invoices")["body"]
