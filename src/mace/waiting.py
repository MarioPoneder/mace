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


def waiting(jobs, vault, oauth):
    """Everything waiting for the owner's decision: reviews, vault requests, failures, agent approvals."""
    result = {
        "reviews": jobs.reviews(),
        "vault_requests": _vault_requests(vault),
        "failed_jobs": jobs.failures(),
        "agent_approvals": oauth.pending(),
    }
    counts = {key: len(items) for key, items in result.items()}
    result["counts"] = counts
    result["total"] = sum(counts.values())
    result["version"] = _version(result)
    return result


def active(jobs):
    result = jobs.active()
    result["version"] = _version(result)
    return result
