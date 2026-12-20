"""Knowledge across projects: mace:// links, cross-project retrieval, connections, topics and conflicts.

Projects stay the unit of ownership and access. Nothing here copies content from one project into
another: connections and conflicts live in SQLite, and pages only ever link to each other. Only
projects whose owner turned on "Connect with other projects" take part, archived ones never, and an
agent sees nothing that involves a project outside its scope, not even that such a project exists.
"""

import json
import re

from . import okf
from .auth import authorize
from .errors import MaceError
from .store import knowledge_page
from .util import token_count

MAX_CROSS_PROJECTS = 20


def _label(store, project_id):
    summary = store.project_summary(project_id)
    return summary["name"] if summary else project_id


class Workspace:
    def __init__(self, store, jobs=None, provider=None):
        self.store, self.jobs = store, jobs
        self.provider = provider if provider is not None else getattr(jobs, "provider", None)

    # Who takes part

    def visible(self, principal):
        """Connected projects this principal may read, archived ones left out."""
        ids = self.store.connected_projects()
        if principal is not None and principal.projects is not None:
            ids = [i for i in ids if i in principal.projects]
        return ids

    def connected(self, project_id):
        return project_id in self.store.connected_projects()

    def peers(self, principal, project_id, projects):
        """The projects a cross-project call reads: the project itself first, then connected ones.

        `projects` is "all" or a list of IDs. A project outside the principal's scope gives the same
        PROJECT_NOT_FOUND as an unknown one. When the project itself does not connect with others,
        only it is read.
        """
        if projects is None:
            return [project_id]
        if projects == "all":
            wanted = None
        elif isinstance(projects, list) and all(isinstance(p, str) for p in projects):
            if len(projects) > MAX_CROSS_PROJECTS:
                raise MaceError("LIMIT_EXCEEDED", f"Name at most {MAX_CROSS_PROJECTS} projects.")
            for other in projects:
                authorize(principal, other, "read")
                self.store.project(other)
            wanted = set(projects)
        else:
            raise MaceError("VALIDATION_ERROR", 'projects is "all" or a list of project IDs.')
        if not self.connected(project_id):
            return [project_id]
        others = [p for p in self.visible(principal) if p != project_id and (wanted is None or p in wanted)]
        return [project_id, *others[: MAX_CROSS_PROJECTS - 1]]

    # mace:// links

    def resolve_links(self, principal, project_id, body):
        """What each mace:// link of a page leads to, as this principal may know it.

        A link leads somewhere only when both projects connect with others, the target is in the
        principal's scope and not archived, and the page exists. Any other link is "outside": the
        reader shows its text alone. The owner also learns when the target project is not in this
        workspace at all ("unknown"), as after importing a bundle without it.
        """
        visible = set(self.visible(principal)) if self.connected(project_id) else set()
        items = []
        for _, _, href in okf.inline_links(body):
            target = okf.cross_target(href)
            if target is None:
                continue
            other, cid = target
            item = {"href": href, "state": "outside"}
            if other in visible and knowledge_page(cid):
                with self.store.sql() as db:
                    row = db.execute(
                        "SELECT json_extract(metadata,'$.title') AS title FROM pages "
                        "WHERE project=? AND id=? AND diagnostic IS NULL",
                        (other, cid),
                    ).fetchone()
                if row:
                    item = {
                        "href": href,
                        "state": "linked",
                        "project_id": other,
                        "project_name": _label(self.store, other),
                        "concept_id": cid,
                        "title": row["title"] or cid.split("/")[-1],
                    }
            elif principal is not None and principal.owner and self.store.project_summary(other) is None:
                item["state"] = "unknown"
            items.append(item)
        return items

    # Retrieval across projects

    def search(self, principal, project_id, query, projects=None, limit=20, cursor=None, **filters):
        ids = self.peers(principal, project_id, projects)
        if cursor:
            raise MaceError("VALIDATION_ERROR", "Searches across projects return one page of results.")
        if not 1 <= limit <= 100:
            raise MaceError("VALIDATION_ERROR", "limit must be 1–100.")
        items = []
        for other in ids:
            found = self.store.search(other, query, limit, **filters)
            name = _label(self.store, other)
            items += [{**item, "project_id": other, "project_name": name} for item in found["items"]]
        # An exact title first, then the full-text rank; ranks of different projects are comparable
        # enough for one list, since every project uses the same weights.
        lowered = query.strip().lower()
        items.sort(key=lambda i: (i["title"].lower() != lowered, i.get("rank", 0)))
        return {"project_id": project_id, "projects": ids, "items": items[:limit], "next_cursor": None}

    def context(
        self,
        principal,
        project_id,
        query,
        max_tokens=8000,
        projects=None,
        seed_pages=None,
        include_inactive=False,
    ):
        ids = self.peers(principal, project_id, projects)
        if not 512 <= max_tokens <= 32000:
            raise MaceError("VALIDATION_ERROR", "Context budget must be 512–32000 byte-v1 tokens.")
        # Each project gets an equal share of the budget, at least 512 tokens; the project itself first.
        ids = ids[: max(1, (max_tokens - 256) // 768)]
        share = max(512, (max_tokens - 256) // len(ids))
        result = {
            "project_id": project_id,
            "query": query,
            "projects": [],
            "passages": [],
            "tokenizer": "byte-v1",
            "token_count": 0,
            "truncated": False,
        }
        for other in ids:
            try:
                part = self.store.context(
                    other,
                    query,
                    share,
                    seed_pages=seed_pages if other == project_id else None,
                    include_inactive=include_inactive,
                )
            except MaceError as exc:
                if exc.code != "LIMIT_EXCEEDED" or other == project_id:
                    raise
                continue
            name = _label(self.store, other)
            result["projects"].append({"project_id": other, "project_name": name})
            result["truncated"] = result["truncated"] or part["truncated"]
            for passage in part["passages"]:
                result["passages"].append({**passage, "project_id": other, "project_name": name})
        result["conflicts"] = self.conflicts_for(
            principal, [(p["project_id"], p["concept_id"]) for p in result["passages"]]
        )
        while result["passages"] and token_count(result) + 16 > max_tokens:
            result["passages"].pop()
            result["truncated"] = True
        for _ in range(5):
            result["token_count"] = token_count(result)
        return result

    def conflicts_for(self, principal, pages):
        """Known conflicts that involve any of these (project, page) pairs; defined with conflicts."""
        return []


def topic_key(name):
    """The one spelling of a topic: lowercase words joined by hyphens."""
    return re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")[:80]


def dumps_compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
