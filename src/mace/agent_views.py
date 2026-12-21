"""Read operations that exist for agents (MCP): summaries built from the jobs and the workspace.

Each function takes the service, the principal and the tool's arguments. The service has already
checked the principal's scope for project_id; cross-project reads check every other project.
"""

from .errors import MaceError
from .util import paginate
from .workspace import ACTOR as CONNECTIONS_ACTOR

MAX_BATCH = 20


def job_summary(job):
    """What an agent needs to follow a job, without the job's internals."""
    error = job.get("error")
    return {
        "id": job["id"],
        "kind": job.get("kind", "source"),
        "title": job.get("title", ""),
        "state": job["state"],
        "stage": job.get("stage"),
        "actor": job.get("actor", ""),
        "created_at": job["created_at"],
        "updated_at": job.get("updated_at"),
        "pages": [p for p in job.get("pages", []) if isinstance(p, str)],
        "error_code": error.get("code") if isinstance(error, dict) else None,
    }


def list_jobs(service, principal, project_id, state=None, cursor=None, limit=50):
    listed = service.jobs.list(project_id, cursor, limit, state)
    return {**listed, "items": [job_summary(j) for j in listed["items"]]}


def list_topics(service, principal, cursor=None, limit=100):
    topics = [
        {
            **{k: t[k] for k in ("topic", "key", "connections")},
            "projects": [
                {"project_id": p["project_id"], "project_name": p["project_name"], "pages": len(p["pages"])}
                for p in t["projects"]
            ],
        }
        for t in service.workspace.topics(principal)
    ]
    return paginate(topics, cursor, limit)


def list_reviews(service, principal, project_id):
    """Proposals in this project that wait for the owner: synthesis and merge jobs, and page edits."""
    service.store.project(project_id)
    items = []
    for review in service.jobs.reviews():
        if review["project_id"] != project_id:
            continue
        job = service.jobs.get(project_id, review["job_id"])
        items.append(
            {
                "kind": "job",
                "id": review["job_id"],
                "job_id": review["job_id"],
                "title": review["title"],
                "job_kind": review["kind"],
                "pages": review["pages"],
                "retired": review["retired"],
                "proposed_by": job.get("actor", ""),
                "created_at": review["created_at"],
                "outdated": review["outdated"],
            }
        )
    for proposal in service.workspace.proposals(project_id):
        items.append(
            {
                "kind": "page_edit",
                "id": proposal["id"],
                "title": proposal.get("message", ""),
                "job_kind": proposal.get("kind", ""),
                "pages": [proposal["concept_id"]],
                "retired": [],
                "proposed_by": proposal.get("actor", CONNECTIONS_ACTOR),
                "created_at": proposal["created_at"],
            }
        )
    return {"project_id": project_id, "items": items}


def get_workspace_graph(service, principal, projects=None, max_nodes=500):
    return service.workspace.workspace_graph(principal, projects, max_nodes)


def ingest_texts(service, principal, project_id, items):
    """Queue up to MAX_BATCH texts, each as ingest_text would. One item's error leaves the others queued."""
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_BATCH:
        raise MaceError("VALIDATION_ERROR", f"items holds 1 to {MAX_BATCH} texts.")
    for item in items:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("title"), str)
            or not isinstance(item.get("text"), str)
        ):
            raise MaceError("VALIDATION_ERROR", "Each item has a title and a text.")
    results = []
    for index, item in enumerate(items):
        try:
            job = service.call(
                "ingest_text",
                principal,
                project_id=project_id,
                title=item["title"],
                text=item["text"],
                idempotency_key=item.get("idempotency_key"),
            )
            results.append({"index": index, "job_id": job["id"], "state": job["state"]})
        except MaceError as exc:
            results.append({"index": index, "error": {"code": exc.code, "message": exc.message}})
    return {"project_id": project_id, "items": results}


def recent_changes(service, principal, project_id, since=None, limit=50):
    """Page changes since an earlier call, oldest first, and the proposals waiting for review."""
    result = service.store.recent_changes(project_id, since, limit)
    waiting = list_reviews(service, principal, project_id)["items"]
    result["waiting"] = [
        {k: item.get(k) for k in ("id", "title", "pages", "proposed_by", "created_at")} for item in waiting
    ]
    return result


VIEWS = {
    "recent_changes": recent_changes,
    "list_jobs": list_jobs,
    "list_topics": list_topics,
    "list_reviews": list_reviews,
    "get_workspace_graph": get_workspace_graph,
    "ingest_texts": ingest_texts,
}
