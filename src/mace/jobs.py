"""Durable ingestion state machine; extraction and proposals survive restarts."""

import asyncio
import json
import logging
import mimetypes
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from . import __version__, okf
from .budgets import CONTEXT_BYTES, CONTEXT_MAX, ENVELOPE_BYTES, MAP_BYTES, source_limit
from .errors import MaceError
from .extract import extract
from .fetch import MAX_INPUT, fetch_url, validate_url
from .limits import SOURCE_TOKENS
from .provider import (
    CLUSTER_INSTRUCTIONS,
    INSTRUCTIONS,
    REORGANISE_INSTRUCTIONS,
    PageClusters,
    Proposal,
    payloads,
)
from .util import atomic_write, digest, dumps, now, paginate, token_count

log = logging.getLogger("mace.jobs")
TERMINAL = {"completed", "cancelled", "failed", "needs_review"}
# How long a failed job stays among the things waiting for the owner, unless dismissed earlier.
FAILURE_DAYS = 7


def _concept_id(value):
    """A page ID as the model wrote it, normalised: no surrounding slashes and no .md suffix."""
    return value.strip().strip("/").removesuffix(".md")


def _touched(job):
    """The pages a job's proposal writes and the pages it retires, or None before there is one."""
    proposal = job.get("proposal")
    if not isinstance(proposal, dict):
        return None, None

    def ids(items):
        # A proposal being validated may not match the schema yet: skip what is not a page ID.
        items = items if isinstance(items, list) else []
        found = (i.get("concept_id") for i in items if isinstance(i, dict))
        return list(dict.fromkeys(_concept_id(c) for c in found if isinstance(c, str)))

    return ids(proposal.get("pages")), ids(proposal.get("retired"))


def _source_key(source):
    """A citation's source ID: `id`, or for older hand-written pages a bare source ID in `resource`."""
    if not isinstance(source, dict):
        return None
    if source.get("id"):
        return source["id"]
    resource = source.get("resource")
    return resource if isinstance(resource, str) and re.fullmatch(r"src-[0-9a-f]{24}", resource) else None


def _merge_warning(retired):
    merges = "; ".join(f"{cid} into {into}" for cid, into in sorted(retired.items()))
    return f"Review required: this change merges and removes pages: {merges}."


def _owner_edited(submitted, proposed, rel):
    """Whether the owner changed a proposal during review, ignoring the generation timestamp."""

    def content(markdown):
        meta, body = okf.parse(markdown, rel)
        meta.pop("generated", None)
        meta.get("mace", {}).pop("protected", None)
        return meta, body.replace("\r\n", "\n").strip()

    return content(submitted) != content(proposed)


class Jobs:
    def __init__(self, store, provider):
        self.store, self.provider = store, provider
        self.stop = asyncio.Event()
        self.tasks = {}

    def _save(self, job):
        job["updated_at"] = now()
        with self.store.sql() as db:
            db.execute(
                "INSERT INTO jobs VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state,data=excluded.data",
                (job["id"], job["project_id"], job["state"], dumps(job)),
            )

    def get(self, project_id, job_id, internal=False):
        self.store.project(project_id)
        with self.store.sql() as db:
            row = db.execute(
                "SELECT data FROM jobs WHERE project=? AND id=?", (project_id, job_id)
            ).fetchone()
        if not row:
            raise MaceError("JOB_NOT_FOUND", "Job not found in this project.", 404)
        job = json.loads(row["data"])
        if not internal:
            job.pop("fingerprint", None)
            job.pop("idempotency_key", None)
        return job

    def list(self, project_id, cursor=None, limit=100):
        self.store.project(project_id)
        paginate([], cursor, limit)  # Validates the cursor and limit.
        offset = int(cursor or 0)
        with self.store.sql() as db:
            rows = [
                json.loads(r["data"])
                for r in db.execute(
                    "SELECT data FROM jobs WHERE project=? ORDER BY rowid DESC LIMIT ? OFFSET ?",
                    (project_id, limit + 1, offset),
                )
            ]
        hidden = ("fingerprint", "idempotency_key", "proposal", "context", "bases", "selection_usage")
        return {
            "project_id": project_id,
            "items": [{k: v for k, v in j.items() if k not in hidden} for j in rows[:limit]],
            "next_cursor": str(offset + limit) if len(rows) > limit else None,
        }

    def enqueue(
        self, project_id, actor, title, data=None, url=None, idempotency_key=None, force=False, source_id=None
    ):
        with self.store.lock(project_id):
            self.store.ensure_writable(project_id)
            if source_id:
                self.store.read_source(project_id, source_id)
            if not title.strip() or len(title) > 240:
                raise MaceError("VALIDATION_ERROR", "Source title must contain 1–240 characters.")
            if data is not None and (not data or len(data) > MAX_INPUT):
                raise MaceError(
                    "LIMIT_EXCEEDED", f"Each input must contain 1 byte to {MAX_INPUT // 1024**2} MiB."
                )
            if url:
                validate_url(url)
            if idempotency_key and len(idempotency_key) > 200:
                raise MaceError("VALIDATION_ERROR", "Idempotency key is too long.")
            fingerprint = digest((data or b"") + (url or "").encode() + title.encode())
            if idempotency_key:
                with self.store.sql() as db:
                    row = db.execute(
                        """SELECT data FROM jobs WHERE project=?
                        AND json_extract(data,'$.idempotency_key')=? AND json_extract(data,'$.actor')=?
                        ORDER BY rowid LIMIT 1""",
                        (project_id, idempotency_key, actor),
                    ).fetchone()
                if row:
                    old = json.loads(row["data"])
                    if old["fingerprint"] != fingerprint:
                        raise MaceError(
                            "REVISION_CONFLICT",
                            "Idempotency key was already used for different input.",
                            409,
                        )
                    return self.get(project_id, old["id"])
            job_id = str(uuid.uuid4())
            stage = self.store.project_dir(project_id) / "staging" / job_id
            stage.mkdir(parents=True, mode=0o700)
            if data is not None:
                atomic_write(stage / "input.bin", data)
            job = {
                "id": job_id,
                "project_id": project_id,
                "actor": actor,
                "title": Path(title).name,
                "origin": url,
                "state": "queued",
                "created_at": now(),
                "warnings": [],
                "pages": [],
                "usage": {},
                "idempotency_key": idempotency_key,
                "fingerprint": fingerprint,
                "force": force,
                "cancel_requested": False,
                "replacement_source_id": source_id,
            }
            self._save(job)
            return self.get(project_id, job_id)

    def enqueue_reorganise(self, project_id, actor):
        """Queue a job that finds duplicate pages and proposes merging them, always for review."""
        with self.store.lock(project_id):
            self.store.ensure_writable(project_id)
            with self.store.sql() as db:
                active = db.execute(
                    """SELECT data FROM jobs WHERE project=? AND json_extract(data,'$.kind')='reorganise'
                    AND state NOT IN ('completed','cancelled','failed','needs_review') LIMIT 1""",
                    (project_id,),
                ).fetchone()
            if active:
                return self.get(project_id, json.loads(active["data"])["id"])
            job_id = str(uuid.uuid4())
            (self.store.project_dir(project_id) / "staging" / job_id).mkdir(parents=True, mode=0o700)
            job = {
                "id": job_id,
                "project_id": project_id,
                "actor": actor,
                "kind": "reorganise",
                "title": "Find and merge duplicate pages",
                "origin": None,
                "state": "queued",
                "created_at": now(),
                "warnings": [],
                "pages": [],
                "usage": {},
                "idempotency_key": None,
                "fingerprint": None,
                "force": False,
                "cancel_requested": False,
                "replacement_source_id": None,
            }
            self._save(job)
            return self.get(project_id, job_id)

    async def _reorganise(self, job, stage):
        """Ask the model for duplicate clusters, then for one merged page per cluster; owner reviews all."""
        blocking = asyncio.to_thread
        proposal_file = stage / "proposal.json"
        if not proposal_file.exists():
            map_bytes, context_bytes = self._budgets({"text": ""})
            wiki_map = await blocking(self._wiki_map, job, map_bytes)
            # Finding duplicate clusters is this job's way of choosing related pages.
            await blocking(self._transition, job, "synthesizing", "selecting")
            if len(wiki_map) < 2 or not hasattr(self.provider, "structured"):
                job.update(state="completed", warnings=["Fewer than two pages: nothing to merge."])
                await blocking(self._save, job)
                return
            found, usage = await self.provider.structured(
                json.dumps({"wiki_map": wiki_map}, ensure_ascii=False), CLUSTER_INSTRUCTIONS, PageClusters
            )
            known = {i["concept_id"] for i in wiki_map}
            clusters = []
            for cluster in found.get("clusters", [])[:10]:
                ids = list(dict.fromkeys(c for c in cluster if c in known))
                if len(ids) > 1:
                    clusters.append(ids)
            if not clusters:
                job.update(state="completed", usage=usage, warnings=["No duplicate pages found."])
                await blocking(self._save, job)
                return
            # Whole clusters only: a cluster that does not fit in the context budget waits for the next run.
            context, size = [], 0
            for ids in clusters:
                pages = []
                for cid in ids:
                    page = await blocking(self.store.read_page, job["project_id"], cid)
                    if not page["read_only"]:
                        pages.append(
                            {
                                "concept_id": cid,
                                "markdown": page["markdown"],
                                "revision": page["revision"],
                                "sources": page["sources"],
                            }
                        )
                if len(pages) > 1 and size + token_count(pages) <= context_bytes:
                    context += pages
                    size += token_count(pages)
            if not context:
                job.update(
                    state="completed",
                    usage=usage,
                    warnings=["Duplicate pages were found, but no cluster fits the input budget."],
                )
                await blocking(self._save, job)
                return
            job["bases"] = {p["concept_id"]: p["revision"] for p in context}
            job["context"] = context
            await blocking(self._transition, job, "synthesizing")
            proposal, merge_usage = await self.provider.structured(
                payloads([], context, wiki_map), REORGANISE_INSTRUCTIONS, Proposal
            )
            usage = {**merge_usage, "selection": usage}
            usage["total_tokens"] = merge_usage.get("total_tokens", 0) + usage["selection"].get(
                "total_tokens", 0
            )
            await blocking(
                atomic_write, proposal_file, dumps({"proposal": proposal, "usage": usage}).encode()
            )
        saved = json.loads(await blocking(proposal_file.read_text))
        job.update(proposal=saved["proposal"], usage=saved["usage"])
        await blocking(self._transition, job, "validating")
        pages, _, _, retired = await blocking(self._validate, job, None, None)
        if not pages and not retired:
            job["warnings"].append("The model proposed no merges.")
            job["state"] = "completed"
        else:
            # Reorganising rewrites knowledge from several sources at once: the owner always decides.
            job["state"] = "needs_review"
            if retired:
                job["warnings"].append(_merge_warning(retired))
        await blocking(self._save, job)

    def cancel(self, project_id, job_id):
        with self.store.lock(project_id):
            self.store.ensure_writable(project_id)
            job = self.get(project_id, job_id, True)
            if job["state"] == "publishing":
                raise MaceError(
                    "REVISION_CONFLICT", "Publication already started; its transaction must finish.", 409
                )
            if job["state"] == "completed":
                return job
            job["cancel_requested"] = True
            if job["state"] in TERMINAL or job["state"] == "queued":
                job["state"] = "cancelled"
            self._save(job)
            return self.get(project_id, job_id)

    def retry(self, project_id, job_id):
        with self.store.lock(project_id):
            self.store.ensure_writable(project_id)
            job = self.get(project_id, job_id, True)
            if job["state"] not in ("failed", "cancelled", "needs_review"):
                raise MaceError(
                    "REVISION_CONFLICT", "Only failed, cancelled, or waiting jobs can run again.", 409
                )
            # A saved reply that failed its checks would fail the same way again: ask the model anew.
            # An unexpected failure keeps it, so a retry after fixing the installation costs no call.
            # A proposal waiting for review is synthesized again against the current pages.
            if job["state"] == "needs_review" or (
                job["state"] == "failed" and job.get("error", {}).get("code") != "INGESTION_FAILED"
            ):
                proposal = self.store.project_dir(project_id) / "staging" / job_id / "proposal.json"
                proposal.unlink(missing_ok=True)
                job.pop("proposal", None)
            job.update(state="queued", cancel_requested=False)
            job.pop("error", None)
            job.pop("dismissed_at", None)
            self._save(job)
            return self.get(project_id, job_id)

    def dismiss(self, project_id, job_id):
        """The owner has seen a failed job: it no longer counts as waiting. Retrying clears this."""
        with self.store.lock(project_id):
            job = self.get(project_id, job_id, True)
            if job["state"] != "failed":
                raise MaceError("REVISION_CONFLICT", "Only failed jobs can be dismissed.", 409)
            job.setdefault("dismissed_at", now())
            self._save(job)
            return self.get(project_id, job_id)

    def _rows(self, where, params=()):
        """Jobs across projects, without the page context they carry, with their project's name.

        Jobs of archived and removed projects are left out: nothing in them can run or be accepted.
        """
        with self.store.sql() as db:
            rows = [
                json.loads(r[0])
                for r in db.execute(
                    f"SELECT json_remove(data,'$.context') FROM jobs WHERE {where} ORDER BY rowid", params
                )
            ]
        projects, result = {}, []
        for job in rows:
            pid = job["project_id"]
            if pid not in projects:
                projects[pid] = self.store.project_summary(pid)
            project = projects[pid]
            if project and not project["archived"]:
                result.append((project, job))
        return result

    @staticmethod
    def _item(project, job):
        return {
            "project_id": project["id"],
            "project_name": project["name"],
            "job_id": job["id"],
            "title": job["title"],
            "kind": job.get("kind", "source"),
            "created_at": job["created_at"],
            "updated_at": job.get("updated_at", job["created_at"]),
        }

    def reviews(self):
        """Every proposal waiting for the owner's review, newest first, without reading page files."""
        items = []
        for project, job in self._rows("state='needs_review'"):
            pages, retired = _touched(job)
            pages, retired = pages or [], retired or []
            stale = self._stale(job["project_id"], self._review_bases(job, [*pages, *retired]))
            items.append(
                {
                    **self._item(project, job),
                    "model": job.get("model"),
                    "pages": pages,
                    "retired": retired,
                    "warnings": job.get("warnings", []),
                    "outdated": bool(stale),
                    "outdated_pages": stale,
                }
            )
        return sorted(items, key=lambda i: i["updated_at"], reverse=True)

    def failures(self, days=FAILURE_DAYS):
        """Failed jobs from the last `days` days that the owner has not dismissed, newest first."""
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat().replace("+00:00", "Z")
        rows = self._rows(
            "state='failed' AND json_extract(data,'$.dismissed_at') IS NULL "
            "AND json_extract(data,'$.updated_at') >= ?",
            (since,),
        )
        items = [{**self._item(project, job), "error": job.get("error")} for project, job in rows]
        return sorted(items, key=lambda i: i["updated_at"], reverse=True)

    def active(self):
        """Running and queued jobs across projects, in queue order, plus the number in review."""
        items, stages = [], {}
        running = queued = 0
        for project, job in self._rows("state NOT IN ('completed','cancelled','failed','needs_review')"):
            pages, retired = _touched(job)
            stage = "queued" if job["state"] == "queued" else job.get("stage") or job["state"]
            if stage == "queued":
                queued += 1
            else:
                running += 1
                stages[stage] = stages.get(stage, 0) + 1
            items.append(
                {
                    **self._item(project, job),
                    "state": job["state"],
                    "stage": stage,
                    "started_at": None if stage == "queued" else job.get("started_at"),
                    "stage_started_at": None if stage == "queued" else job.get("stage_started_at"),
                    "model": None if stage == "queued" else job.get("model"),
                    "pages": pages,
                    "retired": retired,
                    "cancel_requested": job.get("cancel_requested", False),
                }
            )
        with self.store.sql() as db:
            waiting = db.execute(
                "SELECT project, count(*) FROM jobs WHERE state='needs_review' GROUP BY project"
            ).fetchall()
        in_review = 0
        for pid, count in waiting:
            project = self.store.project_summary(pid)
            if project and not project["archived"]:
                in_review += count
        return {
            "items": items,
            "counts": {"running": running, "queued": queued, "needs_review": in_review, "stages": stages},
        }

    def _transition(self, job, state, stage=None):
        """Move a running job to a state; `stage` names a finer step within it, such as selecting."""
        with self.store.lock(job["project_id"]):
            current = self.get(job["project_id"], job["id"], True)
            if current["cancel_requested"] and state != "completed":
                raise MaceError("CANCELLED", "Cancelled before publication.")
            job["cancel_requested"] = current["cancel_requested"]
            job["state"] = state
            job["stage"] = stage or state
            job["stage_started_at"] = now()
            self._save(job)

    def _model(self):
        if not hasattr(self.provider, "credentials"):
            return None
        return self.provider.credentials.settings()["model"] or None

    def _capture(self, job, stage, fetched):
        mime = mimetypes.guess_type(job["title"])[0] or ""
        if fetched:
            data, final_url, mime = fetched
            atomic_write(stage / "input.bin", data)
            filename = Path(urlsplit(final_url).path).name or "page.html"
        else:
            data, final_url, filename = (stage / "input.bin").read_bytes(), None, job["title"]
        source_id = (
            job.get("replacement_source_id") or "src-" + digest((job["origin"] or digest(data)).encode())[:24]
        )
        atomic_write(
            stage / "capture.json",
            dumps(
                {
                    "id": source_id,
                    "hash": digest(data),
                    "origin": job["origin"],
                    "final_url": final_url,
                    "filename": filename,
                    "mime": mime,
                    "captured_at": now(),
                    "actor": job["actor"],
                }
            ).encode(),
        )

    def _duplicate(self, project_id, version):
        with self.store.sql() as db:
            row = db.execute(
                """SELECT data FROM jobs WHERE project=? AND state='completed'
                AND json_extract(data,'$.source_version')=? ORDER BY rowid LIMIT 1""",
                (project_id, version),
            ).fetchone()
        return json.loads(row["data"]) if row else None

    def source_limit(self):
        """The largest extracted source that fits the input budget with instructions and context."""
        if not hasattr(self.provider, "credentials"):
            return SOURCE_TOKENS
        budget = self.provider.credentials.settings(raw=True)["input_budget"]
        return source_limit(budget, token_count(INSTRUCTIONS), SOURCE_TOKENS)

    def _budgets(self, extracted):
        """Bytes for the wiki map and for full existing pages, beside this source in the input budget."""
        if not hasattr(self.provider, "credentials"):
            return MAP_BYTES, CONTEXT_BYTES
        budget = self.provider.credentials.settings(raw=True)["input_budget"]
        room = (
            budget
            - token_count(INSTRUCTIONS)
            - ENVELOPE_BYTES
            - token_count(json.dumps(extracted["text"], ensure_ascii=False))
        )
        # source_limit always reserves CONTEXT_BYTES; the map and extra context use what is left.
        map_bytes = max(0, min(MAP_BYTES, room - CONTEXT_BYTES))
        return map_bytes, max(CONTEXT_BYTES, min(CONTEXT_MAX, room - map_bytes))

    def _wiki_map(self, job, limit):
        """The project's page list, trimmed to the byte budget (descriptions go first, then entries)."""
        items = self.store.wiki_map(job["project_id"])
        if token_count(items) > limit:
            items = [{"concept_id": i["concept_id"], "title": i["title"]} for i in items]
        while items and token_count(items) > limit:
            items.pop()
        return items

    async def _select(self, job, extracted, wiki_map):
        """Ask the model which existing pages the source belongs with, from the wiki map."""
        if len(wiki_map) <= 4 or not hasattr(self.provider, "select_pages"):
            return []
        evidence = [{"title": job["title"], "text": extracted["text"][:24_000]}]
        try:
            selection, usage = await self.provider.select_pages(evidence, wiki_map)
        except MaceError as exc:
            # Selection only improves the context; synthesis still runs with search results.
            job["warnings"].append(f"Page selection skipped: {exc.message}")
            return []
        job["selection_usage"] = usage
        known = {i["concept_id"] for i in wiki_map}
        return [c for c in selection.get("concept_ids", []) if c in known][:20]

    def _context(self, job, source, extracted, selected=(), limit=CONTEXT_BYTES):
        project_id = job["project_id"]
        with self.store.lock(project_id):
            hits = self.store.search(project_id, job["title"] + " " + extracted["text"][:1000], 20)["items"]
            with self.store.sql() as db:
                dependent = [
                    row["source"]
                    for row in db.execute(
                        "SELECT DISTINCT source FROM edges WHERE project=? AND target GLOB ?",
                        (project_id, "references/" + source["id"] + "/*"),
                    )
                ]
            context = []
            # Pages that already cite this source come first, then the model's choice, then search.
            for cid in dict.fromkeys(dependent + list(selected) + [hit["concept_id"] for hit in hits]):
                try:
                    page = self.store.read_page(project_id, cid)
                except MaceError as exc:
                    if exc.code != "PAGE_NOT_FOUND":
                        raise
                    continue
                if not page["read_only"] and token_count(context) + token_count(page["markdown"]) < limit:
                    context.append(
                        {
                            "concept_id": cid,
                            "markdown": page["markdown"],
                            "revision": page["revision"],
                            "sources": page["sources"],
                        }
                    )
            job["bases"] = {p["concept_id"]: p["revision"] for p in context}
            job["context"] = context
        return context

    def _publish(self, job, pages, bases, extra):
        project_id = job["project_id"]
        with self.store.lock(project_id):
            self._transition(job, "publishing")
            try:
                self.store.publish(
                    project_id,
                    pages,
                    bases,
                    job["actor"],
                    "Ingest source",
                    automatic=True,
                    extra=extra,
                    key="job:" + job["id"],
                )
            except MaceError as exc:
                if exc.code != "REVISION_CONFLICT":
                    raise
                job.update(state="needs_review", error=exc.result()["error"])
                self._save(job)
                return
            job.update(state="completed", pages=list(pages))
            self._save(job)

    async def run(self, project_id, job_id):
        # File, SQLite, and project-lock work runs in worker threads. A large publication
        # must not stop the event loop that serves the browser and the agents.
        blocking = asyncio.to_thread
        job = await blocking(self.get, project_id, job_id, True)
        job.update(started_at=now(), model=await blocking(self._model))
        stage = self.store.project_dir(project_id) / "staging" / job_id
        try:
            await blocking(self.store.ensure_writable, project_id)
            receipt = await blocking(self.store.receipt, project_id, "job:" + job_id)
            if receipt:
                job["pages"] = [
                    p[5:-3] for p in receipt["paths"] if p.startswith("wiki/concepts/") and p.endswith(".md")
                ]
                job["state"] = "completed"
                await blocking(self._save, job)
                return
            if job.get("kind") == "reorganise":
                await self._reorganise(job, stage)
                return
            await blocking(self._transition, job, "capturing")
            capture = stage / "capture.json"
            if not capture.exists():
                fetched = await fetch_url(job["origin"]) if job["origin"] else None
                await blocking(self._capture, job, stage, fetched)
            source = json.loads(await blocking(capture.read_text))
            job["source_id"], job["source_version"] = source["id"], source["hash"]
            if not job["force"]:
                duplicate = await blocking(self._duplicate, project_id, source["hash"])
                if duplicate:
                    job.update(state="completed", pages=duplicate["pages"], duplicate_of=duplicate["id"])
                    await blocking(self._save, job)
                    return
            await blocking(self._transition, job, "extracting")
            extracted_file = stage / "extracted.json"
            if not extracted_file.exists():
                extracted = await extract(
                    await blocking((stage / "input.bin").read_bytes), source["filename"], source["mime"]
                )
                size, limit = (
                    token_count(json.dumps(extracted["text"], ensure_ascii=False)),
                    self.source_limit(),
                )
                if size > limit:
                    raise MaceError(
                        "LIMIT_EXCEEDED",
                        f"The extracted source is {size:,} bytes; this model and input budget allow {limit:,}. "
                        "Split it, or raise the input budget in Settings if the model allows. No content was published.",
                    )
                await blocking(atomic_write, extracted_file, dumps(extracted).encode())
            extracted = json.loads(await blocking(extracted_file.read_text))
            job["warnings"] = extracted["warnings"]
            proposal_file = stage / "proposal.json"
            if not proposal_file.exists():
                map_bytes, context_bytes = self._budgets(extracted)
                wiki_map = await blocking(self._wiki_map, job, map_bytes)
                # Choosing related pages: the model's selection from the wiki map, then search.
                await blocking(self._transition, job, "synthesizing", "selecting")
                selected = await self._select(job, extracted, wiki_map)
                context = await blocking(self._context, job, source, extracted, selected, context_bytes)
                await blocking(self._transition, job, "synthesizing")
                ref = f"/references/{source['id']}/{source['hash']}.md"
                evidence = [
                    {"id": source["id"], "resource": ref, "title": job["title"], "text": extracted["text"]}
                ]
                proposal, usage = await self.provider.synthesize(evidence, context, wiki_map)
                selection = job.get("selection_usage") or {}
                if selection:
                    usage = {**usage, "selection": selection}
                    usage["total_tokens"] = usage.get("total_tokens", 0) + selection.get("total_tokens", 0)
                await blocking(
                    atomic_write, proposal_file, dumps({"proposal": proposal, "usage": usage}).encode()
                )
            saved = json.loads(await blocking(proposal_file.read_text))
            job.update(proposal=saved["proposal"], usage=saved["usage"])
            await blocking(self._transition, job, "validating")
            pages, bases, extra, retired = await blocking(self._validate, job, source, extracted)
            if not pages:
                # The source is still evidence: store it, so pages can cite it later.
                job["warnings"].append(
                    "No page changes proposed. The source is stored in the source library."
                )
            # The model reads untrusted evidence, so it does not decide alone what is published.
            # Automatic publication covers new pages and pages that cite this source only.
            context = {p["concept_id"]: p.get("sources") or [] for p in job.get("context", [])}
            foreign = sorted(
                cid
                for cid in pages
                if bases.get(cid) is not None
                and not (
                    context.get(cid)
                    and all(isinstance(s, dict) and s.get("id") == source["id"] for s in context[cid])
                )
            )
            if job["proposal"]["needs_review"] or foreign or retired:
                job["state"] = "needs_review"
                if job["proposal"]["needs_review"]:
                    job["warnings"].append("Model flagged contradictions or uncertainty for review.")
                if retired:
                    job["warnings"].append(_merge_warning(retired))
                if foreign:
                    job["warnings"].append(
                        "Review required: this source changes pages that have other evidence: "
                        + ", ".join(foreign)
                        + "."
                    )
                await blocking(self._save, job)
                return
            await blocking(self._publish, job, pages, bases, extra)
        except MaceError as exc:
            job.update(
                state="cancelled" if exc.code == "CANCELLED" else "failed", error=exc.result()["error"]
            )
            await blocking(self._save, job)
            if exc.code != "CANCELLED":
                log.warning("Job %s in project %s failed: %s: %s", job_id, project_id, exc.code, exc.message)
        except asyncio.CancelledError:
            # The persisted stage is reconciled on startup; never claim cancellation or success here.
            raise
        except Exception:
            job.update(
                state="failed",
                error={
                    "code": "INGESTION_FAILED",
                    "message": "Unexpected pipeline failure. Captured stages are preserved; retry after checking installation.",
                },
            )
            await blocking(self._save, job)
            log.exception("Job %s in project %s failed unexpectedly", job_id, project_id)

    def _validate(self, job, source, extracted):
        """Check a proposal; returns (pages, bases, extra files, retired {concept_id: merged_into})."""
        try:
            # Proposals saved before merging existed have no retired list.
            proposal = Proposal.model_validate({"retired": [], **job["proposal"]}).model_dump()
        except ValueError:
            raise MaceError("VALIDATION_ERROR", "Synthesis proposal has an invalid schema.") from None
        if len(proposal["pages"]) > 50:
            raise MaceError("LIMIT_EXCEEDED", "Proposal exceeds 50 pages.")
        job["warnings"] = list(dict.fromkeys(job["warnings"] + proposal["warnings"]))
        evidence = {}
        if source:
            ref = f"/references/{source['id']}/{source['hash']}.md"
            evidence[source["id"]] = {"id": source["id"], "resource": ref, "title": job["title"]}
        existing = {p["concept_id"]: p for p in job.get("context", [])}
        for p in existing.values():
            for s in p.get("sources", []):
                if _source_key(s):
                    evidence[_source_key(s)] = s
        pages, bases = {}, {}
        for item in proposal["pages"]:
            cid = _concept_id(item["concept_id"])
            if cid in pages:
                raise MaceError("VALIDATION_ERROR", f"Synthesis proposed the page {cid!r} twice.")
            if okf.reserved(cid + ".md") or cid.startswith(("references/", "assets/")):
                raise MaceError(
                    "VALIDATION_ERROR",
                    f"Synthesis may not write {cid!r}: indexes, logs and sources are read-only.",
                )
            # A revision keeps the ID of the existing page it was given; new pages go under concepts/.
            if cid not in existing and not okf.is_new_concept_id(cid):
                raise MaceError(
                    "VALIDATION_ERROR",
                    f"Synthesis proposed {cid!r}, which is neither an existing page it was given nor a new ID under concepts/.",
                )
            if not item["source_ids"] or any(s not in evidence for s in item["source_ids"]):
                raise MaceError(
                    "VALIDATION_ERROR", "Every machine-authored page must cite supplied evidence."
                )
            labels = set(re.findall(r"\[\^([^\]]+)\]", item["body"]))
            definitions = set(re.findall(r"^\[\^([^\]]+)\]:", item["body"], re.M))
            if not labels or labels != definitions or labels != set(item["source_ids"]):
                raise MaceError(
                    "VALIDATION_ERROR", "Citation labels, definitions, and supplied source IDs must agree."
                )
            meta = okf.parse(existing[cid]["markdown"], cid + ".md")[0] if cid in existing else {}
            okf.expire_verification(meta, meta)
            meta.update(
                type=item["type"],
                title=item["title"],
                description=item["description"],
                tags=item["tags"],
                generated={"by": f"mace/{__version__}", "at": now()},
                sources=[evidence[s] for s in item["source_ids"]],
            )
            meta.setdefault("mace", {}).update(managed=True, model=self._model() or "test")
            if source:
                meta["mace"]["source_hash"] = source["hash"]
            pages[cid] = okf.render(meta, item["body"])
            bases[cid] = job.get("bases", {}).get(cid)
            okf.parse(pages[cid], cid + ".md")
        retired = self._retirements(proposal["retired"], pages, existing)
        if not source:
            return pages, bases, {}, retired
        stage = self.store.project_dir(job["project_id"]) / "staging" / job["id"]
        reference = okf.render(
            {
                "type": "Reference",
                "title": job["title"],
                "description": "Captured source; untrusted evidence.",
                "mace": {
                    "source": {
                        **source,
                        "converter": extracted["converter"],
                        "warnings": extracted["warnings"],
                    }
                },
            },
            f"[Download original](/assets/{source['id']}/{source['hash']}.bin)\n\n" + extracted["text"],
        )
        extra = {
            "wiki" + ref: reference.encode(),
            f"wiki/assets/{source['id']}/{source['hash']}.bin": (stage / "input.bin").read_bytes(),
        }
        # Immutable source captures are reused byte-for-byte.
        for rel in list(extra):
            if (self.store.project_dir(job["project_id"]) / rel).exists():
                extra.pop(rel)
        return pages, bases, extra, retired

    @staticmethod
    def _retirements(items, pages, existing):
        """Merges the model proposed: each retired page folds into a page this proposal writes."""
        retired = {}
        for item in items:
            cid = _concept_id(item["concept_id"])
            into = _concept_id(item["merged_into"])
            if cid in retired:
                raise MaceError("VALIDATION_ERROR", f"Synthesis retired {cid!r} twice.")
            if cid not in existing:
                raise MaceError(
                    "VALIDATION_ERROR", f"Synthesis may retire only pages it was given; {cid!r} was not."
                )
            if cid in pages or into == cid:
                raise MaceError("VALIDATION_ERROR", f"Synthesis both kept and retired {cid!r}.")
            if into not in pages:
                raise MaceError(
                    "VALIDATION_ERROR",
                    f"Synthesis retired {cid!r} into {into!r}, which it did not write in the same proposal.",
                )
            # Merging may not lose provenance: the kept page cites every source the retired page cited.
            cited = {_source_key(s) for s in existing[cid].get("sources", [])} - {None}
            kept = {_source_key(s) for s in okf.parse(pages[into], into + ".md")[0].get("sources", [])}
            missing = sorted(cited - kept)
            if missing:
                raise MaceError(
                    "VALIDATION_ERROR",
                    f"Merging {cid!r} into {into!r} would drop its sources: {', '.join(missing)}.",
                )
            retired[cid] = into
        return retired

    def _staged(self, job):
        """The capture and extraction a job's proposal was built from; none for a reorganisation."""
        if job.get("kind") == "reorganise":
            return None, None
        stage = self.store.project_dir(job["project_id"]) / "staging" / job["id"]
        return (
            json.loads((stage / "capture.json").read_text()),
            json.loads((stage / "extracted.json").read_text()),
        )

    def review(self, project_id, job_id):
        with self.store.lock(project_id):
            job = self.get(project_id, job_id, True)
            if job["state"] != "needs_review":
                raise MaceError("REVISION_CONFLICT", "Job is not waiting for review.", 409)
            pages, _, _, retired = self._validate(job, *self._staged(job))
            bases = self._review_bases(job, [*pages, *retired])
            stale = set(self._stale(project_id, bases))
            items = []
            for cid, md in [*pages.items(), *((cid, None) for cid in retired)]:
                current = self._current(project_id, cid)
                item = {
                    "concept_id": cid,
                    "before": current["markdown"] if current else "",
                    "after": md if md is not None else "",
                    # The revision the model worked from. Accepting is checked against it, so a
                    # change made since, such as another accepted proposal, is never overwritten.
                    "expected_revision": bases[cid],
                    "outdated": cid in stale,
                }
                if md is None:
                    item["retired"] = True
                    item["merged_into"] = retired[cid]
                items.append(item)
            return {
                "project_id": project_id,
                "job_id": job_id,
                "items": items,
                "warnings": job["warnings"],
                "outdated": [i["concept_id"] for i in items if i["outdated"]],
            }

    def _current(self, project_id, cid):
        try:
            return self.store.read_page(project_id, cid)
        except MaceError as exc:
            if exc.code != "PAGE_NOT_FOUND":
                raise
            return None

    def _stale(self, project_id, bases):
        """Pages whose current revision differs from the one the model worked from (none: absent)."""
        if not bases:
            return []
        marks = ",".join("?" * len(bases))
        with self.store.sql() as db:
            current = {
                r["id"]: r["revision"]
                for r in db.execute(
                    f"SELECT id,revision FROM pages WHERE project=? AND diagnostic IS NULL AND id IN ({marks})",
                    (project_id, *bases),
                )
            }
        return [cid for cid, base in bases.items() if base != current.get(cid)]

    def _review_bases(self, job, concept_ids):
        """The revision of each page when the model saw it; none for a page it did not see.

        Jobs saved before bases were recorded fall back to the current revision, as before.
        """
        if "bases" not in job:
            return {
                cid: (page["revision"] if (page := self._current(job["project_id"], cid)) else None)
                for cid in concept_ids
            }
        return {cid: job["bases"].get(cid) for cid in concept_ids}

    def _check_current(self, project_id, bases):
        changed, unseen = [], []
        for cid, base in bases.items():
            page = self._current(project_id, cid)
            if base != (page and page["revision"]):
                (changed if base else unseen).append(cid)
        if changed or unseen:
            problems = []
            if changed:
                problems.append("is based on an older version of " + ", ".join(changed))
            if unseen:
                problems.append("would replace " + ", ".join(unseen) + ", which the model did not see")
            raise MaceError(
                "REVISION_CONFLICT",
                "This proposal " + " and ".join(problems) + ". Synthesize it again to use the current pages.",
                409,
            )

    def resolve(
        self, project_id, job_id, accept, expected_revisions=None, edited_pages=None, mark_verified=False
    ):
        with self.store.lock(project_id):
            self.store.ensure_writable(project_id)
            job = self.get(project_id, job_id, True)
            if job["state"] != "needs_review":
                raise MaceError("REVISION_CONFLICT", "Job is not awaiting review.", 409)
            if not accept:
                job.update(state="cancelled", cancel_requested=True)
                self._save(job)
                return self.get(project_id, job_id)
            pages, _, extra, retired = self._validate(job, *self._staged(job))
            proposed = dict(pages)
            if edited_pages is not None:
                if set(edited_pages) != set(pages):
                    raise MaceError("VALIDATION_ERROR", "Review must include the same proposed concept IDs.")
                pages = dict(edited_pages)
            # Accepting the model's text keeps it under automatic management; a page the owner
            # rewrote during review is the owner's writing and is protected like a manual edit.
            # A page that was already protected stays protected until the owner lifts it.
            for cid, md in pages.items():
                meta, body = okf.parse(md, cid + ".md")
                try:
                    was = self.store.read_page(project_id, cid)["protected"]
                except MaceError as exc:
                    if exc.code != "PAGE_NOT_FOUND":
                        raise
                    was = False
                meta.setdefault("mace", {})["protected"] = was or _owner_edited(
                    md, proposed[cid], cid + ".md"
                )
                body = okf.redirect(cid, body, retired)
                if mark_verified:
                    # The owner vouches for the text being accepted, at the revision it is published as.
                    okf.mark_verified(meta, body, now())
                pages[cid] = okf.render(meta, body)
            # expected_revisions from the browser is no longer trusted for this: the check uses the
            # revisions the model worked from, which are never newer than what the browser saw.
            bases = self._review_bases(job, [*pages, *retired])
            self._check_current(project_id, bases)
            if retired:
                # Retired pages are removed, and every link to one now points to the page it merged into.
                for cid in retired:
                    pages[cid] = None
                linked, linked_bases = self.store.redirect_links(project_id, retired, skip=set(pages))
                pages.update(linked)
                bases.update(linked_bases)
            message = (
                "Accept reviewed reorganisation"
                if job.get("kind") == "reorganise"
                else "Accept reviewed ingestion"
            )
            self.store.publish(
                project_id,
                pages,
                bases,
                "human:owner",
                message,
                extra=extra,
                key="job:" + job_id,
            )
            job.update(
                state="completed",
                pages=[cid for cid, md in pages.items() if md is not None],
                retired=retired,
            )
            if mark_verified:
                job["verified"] = [cid for cid in proposed if cid in pages]
            self._save(job)
            return self.get(project_id, job_id)

    async def worker(self):
        with self.store.sql() as db:
            interrupted = [
                json.loads(r["data"])
                for r in db.execute(
                    "SELECT data FROM jobs WHERE state NOT IN ('completed','cancelled','failed','needs_review','queued')"
                )
            ]
        for job in interrupted:
            stage = self.store.project_dir(job["project_id"]) / "staging" / job["id"]
            if job["state"] == "synthesizing" and not (stage / "proposal.json").exists():
                job.update(
                    state="failed",
                    error={
                        "code": "PROVIDER_OUTCOME_UNKNOWN",
                        "message": "Interrupted during an OpenAI call. Retry explicitly; another charge is possible.",
                    },
                )
            else:
                job["state"] = "queued"
            self._save(job)
        try:
            while not self.stop.is_set():
                for jid, (_pid, task) in list(self.tasks.items()):
                    if task.done():
                        task.result()
                        del self.tasks[jid]
                with self.store.sql() as db:
                    queued = [
                        (r["project"], r["id"])
                        for r in db.execute("SELECT project,id FROM jobs WHERE state='queued' ORDER BY rowid")
                    ]
                busy = {pid for pid, _ in self.tasks.values()}
                for pid, jid in queued:
                    if len(self.tasks) >= 2:
                        break
                    if pid not in busy and jid not in self.tasks:
                        self.tasks[jid] = (pid, asyncio.create_task(self.run(pid, jid)))
                        busy.add(pid)
                await asyncio.sleep(0.25)
        finally:
            for _, task in self.tasks.values():
                task.cancel()
            await asyncio.gather(*(t for _, t in self.tasks.values()), return_exceptions=True)
