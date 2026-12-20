"""Isolated browser-test service. The production CLI never imports this module."""

import json
import os

import uvicorn
from test_ingestion import FakeProvider

from mace.api import create_app


class BrowserProvider(FakeProvider):
    """The ingestion fake, plus the structured calls that merge checks, reorganising and finding evidence make.

    It finds no duplicates and proposes no changes, so those runs finish cleanly in the browser tests.
    Finding evidence backs every paragraph that has a passage with that passage's opening words.
    """

    async def structured(self, content, instructions, schema):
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
        return {
            "pages": [],
            "retired": [],
            "warnings": ["Nothing to change."],
            "needs_review": False,
        }, {"total_tokens": 5}


app = create_app(os.environ["MACE_TEST_DATA"], port=7821, provider=BrowserProvider())
uvicorn.run(app, host="127.0.0.1", port=7821, access_log=False)
