"""What waits for the owner, and what MACE is working on, across projects, for the browser's polling."""

from datetime import datetime, timedelta, timezone

from .util import digest, dumps

# Countdowns change every second; the version changes only when something changes state.
_COUNTDOWNS = ("expires_in", "expires_at")


def _version(value):
    """A short token that changes when the response changes, ignoring countdowns."""

    def strip(v):
        if isinstance(v, dict):
            return {k: strip(x) for k, x in v.items() if k not in _COUNTDOWNS}
        if isinstance(v, list):
            return [strip(x) for x in v]
        return v

    return digest(dumps(strip(value)).encode())[:16]


def _vault_requests(vault):
    items = []
    for request in vault.pending()["items"]:
        expires_in = request["expires_in"]
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
        item = {
            key: request.get(key)
            for key in (
                "id",
                "client_id",
                "client_label",
                "purpose",
                "mode",
                "fields",
                "vault_id",
                "vault_name",
            )
        }
        item.update(expires_in=expires_in, expires_at=expires_at.isoformat().replace("+00:00", "Z"))
        items.append(item)
    return sorted(items, key=lambda i: i["expires_in"])


def waiting(jobs, vault, oauth, workspace=None):
    """Everything waiting for the owner's decision: reviews, vault requests, failures, agent
    approvals, and the connections that Find connections proposed."""
    summary = workspace.owner_summary() if workspace is not None else {"reviews": [], "failed": None}
    failed = summary["failed"]
    result = {
        "reviews": jobs.reviews(),
        "vault_requests": _vault_requests(vault),
        "failed_jobs": jobs.failures(),
        "agent_approvals": oauth.pending(),
        "connection_reviews": summary["reviews"],
        "failed_runs": [
            {
                "run_id": failed["id"],
                "title": "Find connections",
                "updated_at": failed.get("finished_at") or failed.get("updated_at"),
                "error": failed.get("error") or "The run failed.",
            }
        ]
        if failed
        else [],
    }
    counts = {key: len(items) for key, items in result.items()}
    result["counts"] = counts
    result["total"] = sum(counts.values())
    result["version"] = _version(result)
    return result


def _run_item(run):
    stats = run.get("stats") or {}
    pairs = stats.get("pairs")
    checked = stats.get("proposed", 0) + stats.get("unrelated", 0)
    queued = run["state"] == "queued"
    return {
        "project_id": None,
        "project_name": "Connected projects",
        "job_id": run["id"],
        "title": "Find connections",
        "kind": "connections",
        "created_at": run["created_at"],
        "updated_at": run.get("updated_at", run["created_at"]),
        "state": run["state"],
        "stage": "queued" if queued else "connections",
        "started_at": None if queued else run.get("started_at"),
        "stage_started_at": None if queued else run.get("started_at"),
        "model": None,
        "pages": None,
        "retired": [],
        "cancel_requested": False,
        "progress": f"{checked} of {pairs} pairs checked" if pairs else None,
    }


def active(jobs, workspace=None):
    result = jobs.active()
    run = workspace.owner_summary()["active"] if workspace is not None else None
    if run is not None:
        result["items"].append(_run_item(run))
        counts = result["counts"]
        if run["state"] == "queued":
            counts["queued"] += 1
        else:
            counts["running"] += 1
            counts["stages"]["connections"] = 1
    result["version"] = _version(result)
    return result
