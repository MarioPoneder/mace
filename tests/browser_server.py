"""Isolated browser-test service. The production CLI never imports this module."""

import os

import uvicorn
from test_ingestion import FakeProvider

from mace.api import create_app


class BrowserProvider(FakeProvider):
    """The ingestion fake, plus the structured calls that merge checks and reorganising make.

    It finds no duplicates and proposes no changes, so those runs finish cleanly in the browser tests.
    """

    async def structured(self, content, instructions, schema):
        if schema.__name__ == "PageClusters":
            return {"clusters": []}, {"total_tokens": 5}
        return {
            "pages": [],
            "retired": [],
            "warnings": ["Nothing to change."],
            "needs_review": False,
        }, {"total_tokens": 5}


app = create_app(os.environ["MACE_TEST_DATA"], port=7821, provider=BrowserProvider())
uvicorn.run(app, host="127.0.0.1", port=7821, access_log=False)
