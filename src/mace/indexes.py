"""Generated navigation: a root index and one sub-index for each topic folder under concepts/.

Indexes are derived from page metadata on every publication, never written by a model or an agent,
so they always list exactly the pages that exist. Synthesis organizes knowledge by choosing topic
folders for new page IDs (concepts/<topic>/<page>); the folder tree becomes the index tree.
"""

from collections import defaultdict
from pathlib import PurePosixPath

HEADER = '---\nokf_version: "0.2"\n---\n\n'


def _clean(text):
    # One line for each entry: a line break in a title or description would start a block
    # of its own in the generated index. A carriage return is a line break for Markdown too.
    return " ".join(str(text).replace("[", "").replace("]", "").split())


def folder_title(folder):
    name = PurePosixPath(folder).name.replace("-", " ").replace("_", " ").strip()
    return name[:1].upper() + name[1:] if name else folder


def _entry(cid, meta):
    title = _clean(meta.get("title", cid)) or cid
    description = _clean(meta.get("description", ""))
    return f"- [{title}](/{cid}.md)" + (f" — {description}" if description else "") + "\n"


def build(pages):
    """Map of wiki-relative index paths to Markdown, for pages {concept_id: metadata}."""
    children = defaultdict(set)  # folder -> direct subfolders
    direct = defaultdict(list)  # folder -> concept IDs directly inside it
    totals = defaultdict(int)  # folder -> pages inside it at any depth
    other, sources = [], []
    for cid in sorted(pages):
        if cid.startswith("references/"):
            sources.append(cid)
            continue
        if not cid.startswith("concepts/"):
            other.append(cid)
            continue
        parts = cid.split("/")
        folders = ["/".join(parts[:i]) for i in range(1, len(parts))]
        direct[folders[-1]].append(cid)
        for parent, child in zip(folders[:-1], folders[1:], strict=True):
            children[parent].add(child)
        for folder in folders:
            totals[folder] += 1

    def topics(folder):
        lines = ""
        for sub in sorted(children[folder]):
            count = totals[sub]
            lines += f"- [{folder_title(sub)}](/{sub}/index.md) — {count} page{'s' * (count != 1)}\n"
        return lines

    def listing(folder):
        out = ""
        if children[folder]:
            out += "## Topics\n\n" + topics(folder) + "\n"
        if direct[folder]:
            out += "## Pages\n\n" + "".join(_entry(c, pages[c]) for c in direct[folder]) + "\n"
        return out

    root = HEADER + "# Knowledge index\n\n"
    body = listing("concepts")
    if other:
        body += "## Other pages\n\n" + "".join(_entry(c, pages[c]) for c in other) + "\n"
    if sources:
        body += "## Sources\n\n" + "".join(_entry(c, pages[c]) for c in sources) + "\n"
    root += body or "No pages yet.\n"
    result = {"index.md": root.rstrip("\n") + "\n"}

    for folder in sorted(totals):
        if folder == "concepts":
            continue
        trail = ["[Knowledge index](/index.md)"]
        parts = folder.split("/")
        for i in range(2, len(parts)):
            parent = "/".join(parts[:i])
            trail.append(f"[{folder_title(parent)}](/{parent}/index.md)")
        # OKF: only the root index carries frontmatter; nested indexes are plain Markdown.
        text = f"# {folder_title(folder)}\n\n" + " › ".join(trail) + "\n\n" + listing(folder)
        result[f"{folder}/index.md"] = text.rstrip("\n") + "\n"
    return result
