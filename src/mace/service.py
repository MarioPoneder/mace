from urllib.parse import unquote, urlsplit

from . import okf
from .auth import authorize
from .errors import MaceError
from .vault import Vault
from .workspace import Workspace


def url_title(url):
    """A readable title for a URL source: its last path segment and host, without slashes."""
    parts = urlsplit(url)
    name = unquote(parts.path.rstrip("/").rsplit("/", 1)[-1]).replace("/", " ").strip()
    host = parts.hostname or "web page"
    return (f"{name} — {host}" if name else host)[:200]


class Service:
    """Shared application policy for HTTP and MCP; adapters never write files."""

    def __init__(self, store, jobs, origin="http://127.0.0.1:7820"):
        self.store, self.jobs = store, jobs
        self.vault = Vault(store, origin)
        self.workspace = Workspace(store, jobs)

    def call(self, name, principal, **args):
        writes = {
            "ingest_url",
            "ingest_text",
            "create_page",
            "update_page",
            "cancel_job",
            "suggest_merges",
            "reorganise_project",
        }
        authorize(principal, args.get("project_id"), "write" if name in writes else "read")
        if name == "request_vault_access":
            return self.vault.request(principal, **args)
        if name == "collect_vault_response":
            return self.vault.collect(principal, **args)
        if name == "request_vault_import":
            return self.vault.request_import(principal, **args)
        if name == "list_projects":
            return self.store.projects(**args, only=principal.projects)
        if name in ("search", "get_context"):
            projects = args.pop("projects", None)
            if projects is not None:
                # Across projects: no project lock is held while other projects are read.
                if name == "search":
                    return self.workspace.search(principal, **{**args, "projects": projects})
                return self.workspace.context(principal, **{**args, "projects": projects})
        if name == "list_connections":
            return self.workspace.list_connections(principal, args["project_id"], args["concept_id"])
        if name == "get_topic":
            return self.workspace.get_topic(principal, args["topic"])
        if name == "list_conflicts":
            return self.workspace.list_conflicts(principal, args.get("topic"), args.get("status"))
        if name == "read_page":
            with self.store.lock(args["project_id"]):
                self.store.project(args["project_id"])
                page = self.store.read_page(**args)
            page["cross_links"] = self.workspace.resolve_links(principal, args["project_id"], page["body"])
            return page
        methods = {
            "get_project": self.store.project,
            "list_pages": self.store.pages,
            "list_tags": self.store.tags,
            "read_page": self.store.read_page,
            "search": self.store.search,
            "get_context": self.store.context,
            "list_sources": self.store.sources,
            "get_graph": self.store.graph,
            "read_source": self.store.read_source,
            "get_job": self.jobs.get,
            "cancel_job": self.jobs.cancel,
        }
        if name in methods:
            if args.get("project_id"):
                with self.store.lock(args["project_id"]):
                    self.store.project(args["project_id"])
                    return methods[name](**args)
            return methods[name](**args)
        if name in ("suggest_merges", "reorganise_project"):
            # reorganise_project is the deprecated name, kept for one release.
            return self.jobs.enqueue_suggest_merges(args["project_id"], principal.label)
        if name in ("ingest_url", "ingest_text"):
            if name == "ingest_text":
                args["data"] = args.pop("text").encode()
                if not args["title"].endswith((".txt", ".md")):
                    args["title"] += ".txt"
            else:
                args["title"] = url_title(args["url"])
            return self.jobs.enqueue(actor=principal.label, **args)
        if name in ("create_page", "update_page"):
            if not principal.owner:
                meta, body = okf.parse(args["markdown"], args["concept_id"] + ".md")
                if not meta.get("sources"):
                    raise MaceError(
                        "VALIDATION_ERROR", "Agent-authored knowledge must include source provenance."
                    )
            key = args.pop("idempotency_key", None)
            return self.store.write_page(
                actor=principal.label,
                create=name == "create_page",
                key=f"client:{principal.id}:{key}" if key else None,
                expected_revision=args.pop("expected_revision", None),
                **args,
            )
        raise MaceError("VALIDATION_ERROR", "Unknown application operation.")
