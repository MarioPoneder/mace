"""Isolated browser-test service. The production CLI never imports this module."""

import json
import os

import uvicorn
from test_ingestion import FakeProvider
from workspace_fakes import WorkspaceProvider

import mace.jobs
from mace.api import create_app
from mace.provider import IMPROVE_PART_NOTE

# Small folders are reorganised in parts, so the browser tests see a run in parts end as one review.
mace.jobs.IMPROVE_MAX_PAGES = int(os.environ.get("MACE_TEST_IMPROVE_MAX_PAGES", "2"))


class BrowserProvider(FakeProvider):
    """The ingestion fake, plus the structured calls that merge checks, reorganising and finding evidence make.

    It finds no duplicates, and a folder reorganised in one call needs no change, so those runs finish
    cleanly. Each part of a folder reorganised in parts revises its first page, so the parts end in review.
    Finding evidence backs every paragraph that has a passage with that passage's opening words.
    Find connections runs answer like the Python tests' WorkspaceProvider.
    """

    async def structured(self, content, instructions, schema):
        if schema.__name__ in ("ConnectionJudgments", "ConflictReport", "ClaimCorrection"):
            # Same titles are one topic; pages naming different "Rate:" figures conflict.
            return await WorkspaceProvider().structured(content, instructions, schema)
        if schema.__name__ == "PageClusters":
            return {"clusters": []}, {"total_tokens": 5}
        if schema.__name__ == "EvidenceFindings":
            findings = []
            for p in json.loads(content)["paragraphs"]:
                passage = p["passages"][0] if p["passages"] else None
                quote = " ".join(passage["text"].strip("\u2026").split()[:6]) if passage else ""
                findings.append(
                    {
                        "paragraph_id": p["paragraph_id"],
                        "outcome": "supported" if passage else "not_found",
                        "source_id": passage["source_id"] if passage else "",
                        "quote": quote,
                        "explanation": "",
                    }
                )
            return {"findings": findings}, {"total_tokens": 5}
        if IMPROVE_PART_NOTE in instructions:
            payload = json.loads(content)
            cid = payload["existing_pages"][0]["concept_id"]
            sid = next(e["id"] for e in payload["evidence"] if e.get("concept_id") == cid)
            title = cid.rsplit("/", 1)[-1].replace("-", " ").title()
            # A page named "duplicate" is folded into the part's first page, so a review shows a deletion.
            folded = [
                {"concept_id": p["concept_id"], "merged_into": cid, "reason": "Repeats it."}
                for p in payload["existing_pages"]
                if p["concept_id"].endswith("/duplicate") and p["concept_id"] != cid
            ]
            return {
                "pages": [
                    {
                        "concept_id": cid,
                        "title": title,
                        "type": "Concept",
                        "description": f"About {title}.",
                        "tags": [],
                        "body": f"# {title}\n\nRevised.[^{sid}]\n\n[^{sid}]: Page text.",
                        "source_ids": [sid],
                    }
                ],
                "retired": folded,
                "warnings": [],
                "needs_review": False,
            }, {"total_tokens": 5}
        return {
            "pages": [],
            "retired": [],
            "warnings": ["Nothing to change."],
            "needs_review": False,
        }, {"total_tokens": 5}


app = create_app(os.environ["MACE_TEST_DATA"], port=7821, provider=BrowserProvider())
uvicorn.run(app, host="127.0.0.1", port=7821, access_log=False)
