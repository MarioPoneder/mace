"""Every relative link in the project's Markdown points at a file that exists, and at a heading
that exists when it names one."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP = {"node_modules", ".git", ".venv", "dist", "build", ".claude", "assets-ui"}
LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
FENCE = re.compile(r"^(```|~~~).*?^\1", re.S | re.M)


def markdown_files():
    for path in ROOT.rglob("*.md"):
        if not SKIP & set(path.relative_to(ROOT).parts):
            yield path


def slug(heading):
    """GitHub's anchor for a heading: lower case, punctuation dropped, spaces as hyphens."""
    text = re.sub(r"<[^>]+>|`", "", heading).strip().lower()
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def anchors(path):
    text = FENCE.sub("", path.read_text(encoding="utf-8"))
    found, seen = set(), {}
    for heading in re.findall(r"^#{1,6}\s+(.+?)\s*#*$", text, re.M):
        base = slug(heading)
        count = seen.get(base, 0)
        found.add(base if count == 0 else f"{base}-{count}")
        seen[base] = count + 1
    return found


def test_relative_links_and_anchors_resolve():
    broken = []
    for path in markdown_files():
        text = FENCE.sub("", path.read_text(encoding="utf-8"))
        for target in LINK.findall(text):
            if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.I):
                continue  # http:, https:, mailto:, mace: and other schemes.
            if target.startswith("/"):
                continue  # A path inside a MACE project, as page examples and skills write links.
            file_part, _, anchor = target.partition("#")
            linked = (path.parent / file_part).resolve() if file_part else path
            where = f"{path.relative_to(ROOT)} -> {target}"
            if not linked.exists():
                broken.append(where + " (no such file)")
            elif anchor and linked.suffix == ".md" and anchor not in anchors(linked):
                broken.append(where + " (no such heading)")
    assert not broken, "\n".join(broken)


def test_install_instructions_name_the_current_version():
    from mace import __version__

    for doc in ("README.md", "docs/get-started/install.md"):
        lines = (ROOT / doc).read_text(encoding="utf-8").splitlines()
        assert f"VERSION={__version__}" in lines, doc
