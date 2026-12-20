"""Link extraction runs in the indexer, after the journal commit point and under the database lock."""

import random
import re
import subprocess
import sys

import pytest

from mace import okf
from mace.store import Store

# The pattern that okf.links used before. It is correct and quadratic: from each "[" it scans
# to the end of the text when no "]" or ")" follows. It stays here as the reference.
REFERENCE = re.compile(r"(?<!!)\[[^\]]*\]\(([^\s)]+)(?:\s+[^)]*)?\)")
FRONT = "---\ntype: Concept\ntitle: T\nsources:\n  - resource: https://example.com/x\n---\n\n"
# Shapes that make a scanner look far ahead or far back. With the pattern above, the first four
# took minutes at the size of this test, and hours at the 2 MiB that a page may hold.
HOSTILE = ["[a](", "[", "[a](b", "[a](b c", "](", "[a]( ", "![", "[[a]", "[a](b) ", "](x) ", "[a]() ", "]]("]
MARKDOWN = [
    "See [the plan](/concepts/plan.md) and [notes](notes.md#top).",
    'A [link](/a.md "with a title") and an image ![alt](/assets/x.png), then [b](../b.md).',
    "[outer [inner](/in.md) text](/out.md)",
    "![image [nested](/n.md)",
    "[a] [b](c) [d]\n(e) [f](g\nh)",
    "[text](<angle brackets>) [empty]() [space]( x) [x](y)z)",
    "[one](1)[two](2)![three](3)[four](4 'title with ] and [ inside')[five](5)",
    "](orphan) [real](r.md) ]( [late](l.md)",
]


def reference(body):
    return [(m.start(), m.end(), m.group(1)) for m in REFERENCE.finditer(body)]


@pytest.mark.parametrize("body", MARKDOWN)
def test_inline_links_match_the_reference_pattern(body):
    assert list(okf.inline_links(body)) == reference(body)
    assert okf.rewrite_links(body, lambda link, href: link) == body
    assert okf.rewrite_links(body, lambda link, href: "") == REFERENCE.sub("", body)


def test_inline_links_match_the_reference_pattern_on_random_text():
    generator = random.Random(20261217)
    alphabet = ["[", "]", "(", ")", "!", " ", "\n", "a", "](", "[a](", ")", "]"]
    for _ in range(20000):
        body = "".join(generator.choice(alphabet) for _ in range(generator.randrange(0, 40)))
        assert list(okf.inline_links(body)) == reference(body), repr(body)


def reference_redirect(concept_id, body, redirects):
    """okf.redirect as it was written with the reference pattern."""

    def replace(match):
        href = match.group(1)
        target = okf.target_id(concept_id + ".md", href)
        if target not in redirects:
            return match.group(0)
        suffix = "#" + href.split("#", 1)[1] if "#" in href else ""
        return match.group(0).replace(href, "/" + redirects[target] + ".md" + suffix)

    return REFERENCE.sub(replace, body)


def test_redirect_matches_the_reference_pattern():
    """A merge points links to a retired page at the page it merged into, in every other page."""
    redirects = {"concepts/plan": "concepts/kept", "concepts/a": "concepts/topic/b", "b": "concepts/kept"}
    assert okf.redirect(
        "concepts/x", "See [the plan](plan.md#goals), ![p](plan.md) and [a](/concepts/a.md 't').", redirects
    ) == ("See [the plan](/concepts/kept.md#goals), ![p](plan.md) and [a](/concepts/topic/b.md 't').")
    assert okf.redirect("concepts/x", "[the plan](plan.md)", {}) == "[the plan](plan.md)"
    for body in MARKDOWN:
        assert okf.redirect("concepts/x", body, redirects) == reference_redirect(
            "concepts/x", body, redirects
        )
    generator = random.Random(20261219)
    alphabet = [
        "[",
        "]",
        "(",
        ")",
        "!",
        " ",
        "\n",
        "a",
        "](",
        "[a](",
        "plan.md",
        "/concepts/a.md",
        "#s",
        "](a.md)",
    ]
    for _ in range(20000):
        body = "".join(generator.choice(alphabet) for _ in range(generator.randrange(0, 40)))
        assert okf.redirect("concepts/x", body, redirects) == reference_redirect(
            "concepts/x", body, redirects
        ), repr(body)


@pytest.mark.parametrize("unit", ["[a](", "[", "[a](b c"])
def test_redirect_is_linear(unit):
    """Accepting a merge rewrites links in every page of the project, under the project lock."""
    code = (
        "import sys; from mace import okf; "
        "okf.redirect('concepts/x', sys.argv[1] * int(sys.argv[2]), {'concepts/a': 'concepts/b'})"
    )
    assert completes(code, 20, unit, str(512 * 1024 // len(unit)))


def completes(code, seconds, *arguments):
    """Run code in a process of its own and report whether it ended in time.

    A pattern that backtracks never releases the interpreter lock. A thread of this process
    could not time it, and in the service it stops the event loop with every other thread.
    """
    try:
        subprocess.run([sys.executable, "-c", code, *arguments], timeout=seconds, check=True)
    except subprocess.TimeoutExpired:
        return False
    return True


@pytest.mark.parametrize("unit", HOSTILE)
def test_link_extraction_is_linear(unit):
    code = "import sys; from mace import okf; okf.links('concepts/x.md', sys.argv[1] * int(sys.argv[2]), {})"
    assert completes(code, 20, unit, str(512 * 1024 // len(unit)))


def test_page_of_brackets_cannot_stall_the_service(tmp_path):
    """The indexer extracts links after the commit point, so a restart would run it again."""
    code = """
import sys
from mace.auth import Principal
from mace.jobs import Jobs
from mace.service import Service
from mace.store import Store

store = Store(__import__("pathlib").Path(sys.argv[1]))
project = store.create_project("Research")["id"]
Service(store, Jobs(store, None)).call(
    "create_page",
    Principal("abc123", "agent:abc123", True, direct_publish=True),
    project_id=project,
    concept_id="concepts/brackets",
    markdown=sys.argv[2] + "[a](" * (128 * 1024),
    idempotency_key="k",
)
assert store.read_page(project, "concepts/brackets")["links"] == []
store.close()
"""
    assert completes(code, 30, str(tmp_path / "data"), FRONT)
    store = Store(tmp_path / "data")
    # The page itself; the generated index and log are not counted as pages.
    assert store.projects()["items"][0]["page_count"] == 1
    store.close()


@pytest.mark.parametrize("pattern,unit", [("CITATION", "[^"), ("DEFINITION", "[^x\n"), ("CITATION", "[^a] ")])
def test_citation_patterns_are_linear(pattern, unit):
    """The model writes the text that these patterns read, and a hostile source can steer it."""
    code = "import sys; from mace import jobs; getattr(jobs, sys.argv[1]).findall(sys.argv[2] * int(sys.argv[3]))"
    assert completes(code, 20, pattern, unit, str(256 * 1024 // len(unit)))


def test_citation_patterns_read_labels_and_definitions():
    from mace.jobs import CITATION, DEFINITION

    body = "A claim.[^src-1] Another.[^release-guide][^src-1]\n\n[^src-1]: Report, page 2.\n[^release-guide]: Guide.\n"
    assert set(CITATION.findall(body)) == {"src-1", "release-guide"}
    assert DEFINITION.findall(body) == ["src-1", "release-guide"]
    assert CITATION.findall("[^a\nb] [^a[^b]") == ["b"]
