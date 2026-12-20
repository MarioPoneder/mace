"""Locally configurable intake bounds; validated before accepting work."""

import os


def integer(name, default, minimum, maximum):
    value = os.environ.get(name, str(default))
    try:
        parsed = int(value)
    except ValueError:
        raise ValueError(f"{name} must be an integer.") from None
    if not minimum <= parsed <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}.")
    return parsed


MAX_INPUT = integer("MACE_MAX_INPUT_MIB", 50, 1, 200) * 1024 * 1024
BATCH_ITEMS = integer("MACE_BATCH_ITEMS", 20, 1, 100)
PDF_PAGES = integer("MACE_PDF_PAGES", 200, 1, 1000)
FETCH_SECONDS = integer("MACE_FETCH_SECONDS", 60, 1, 300)
REDIRECTS = integer("MACE_REDIRECTS", 5, 0, 10)
EXTRACT_SECONDS = integer("MACE_EXTRACT_SECONDS", 300, 10, 900)
# A hard cap on any source; the selected model and input budget usually allow less (budgets.py).
SOURCE_TOKENS = integer("MACE_SOURCE_TOKENS", 1000000, 512, 1000000)
PAGE_REVISIONS = integer("MACE_PAGE_REVISIONS", 50, 2, 500)
REVISION_BYTES = integer("MACE_REVISION_MIB", 16, 4, 256) * 1024 * 1024
CONVERTER_ENV = ("MACE_PDF_PAGES", "MACE_EXTRACT_SECONDS")
# Per agent (each MCP client or OAuth grant), across projects: jobs queued, waiting or running at a
# time, and new input stored per hour. Each job can make paid model calls. The owner is not limited.
AGENT_ACTIVE_JOBS = integer("MACE_AGENT_ACTIVE_JOBS", 20, 1, 1000)
AGENT_INPUT_BYTES_PER_HOUR = integer("MACE_AGENT_INPUT_MIB_PER_HOUR", 200, 1, 10000) * 1024 * 1024
# Page changes one agent may have waiting for the owner's review at a time.
AGENT_OPEN_PROPOSALS = integer("MACE_AGENT_OPEN_PROPOSALS", 50, 1, 1000)
# MCP calls per agent: a token bucket refilled at this rate per minute, holding at most BURST calls.
# get_context with a large budget, searches across projects and get_graph count as several calls.
AGENT_CALLS_PER_MINUTE = integer("MACE_AGENT_CALLS_PER_MINUTE", 120, 1, 100000)
AGENT_CALL_BURST = integer("MACE_AGENT_CALL_BURST", 30, 5, 100000)
