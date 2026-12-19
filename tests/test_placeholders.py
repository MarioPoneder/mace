"""SQL statements bind a sequence to plain "?" placeholders only."""

import re
import warnings
from pathlib import Path

import mace


def test_clear_history_raises_no_sqlite_warning(store, project, markdown):
    """Python 3.12.0 to 3.12.3 warn that a numbered placeholder such as ?1 with a sequence is
    deprecated and will become an error. 3.12.4 and later, 3.14 included, accept it."""
    page = store.write_page(project, "concepts/launch", markdown, None, create=True)
    store.write_page(project, "concepts/launch", markdown + "\nEdited.", page["revision"])
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        history = store.clear_history(project, "concepts/launch")
    assert [item["current"] for item in history["items"]] == [True]


def test_no_statement_uses_numbered_or_named_placeholders():
    for path in Path(mace.__file__).parent.glob("*.py"):
        for statement in re.findall(
            r'execute(?:many|script)?\(\s*f?("""[\s\S]*?"""|"[^"\n]*")', path.read_text()
        ):
            assert not re.search(r"\?\d|[:@$][A-Za-z_]\w*", statement), f"{path.name}: {statement}"
