"""The MCP tool reference in the docs is what the server serves today."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_mcp_tool_reference_is_up_to_date():
    spec = importlib.util.spec_from_file_location(
        "gen_mcp_reference", ROOT / "scripts" / "gen_mcp_reference.py"
    )
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)
    assert generator.OUTPUT.read_text() == generator.render(), (
        "docs/reference/mcp-tools.md is out of date. Run: PYTHONPATH=src python scripts/gen_mcp_reference.py"
    )
