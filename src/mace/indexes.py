"""Generated navigation: a root index and one sub-index for each topic folder under concepts/.

Indexes are derived from page metadata on every publication, never written by a model or an agent,
so they always list exactly the pages that exist. Synthesis organizes knowledge by choosing topic
folders for new page IDs (concepts/<topic>/<page>); the folder tree becomes the index tree.
"""

from collections import defaultdict
from pathlib import PurePosixPath

from .util import link_text, page_link

HEADER = '---\nokf_version: "0.2"\n---\n\n'


def _clean(text):
    # One line for each entry, whatever a title, a description, or an ID holds: a line break
    # would start a block of its own in the generated index. No brackets, so that the text
    # cannot open or close a link of its own.
    return link_text(str(text))


def folder_title(folder):
    name = PurePosixPath(folder).name.replace("-", " ").replace("_", " ").strip()
    return name[:1].upper() + name[1:] if name else folder


def _folder_link(folder):
    # A page from a bundle or an earlier version can have any ID, and its folders any name.
    return f"[{_clean(folder_title(folder)) or 'Folder'}]({page_link(folder + '/index')})"


def _entry(cid, meta):
    title = _clean(meta.get("title", cid)) or _clean(cid) or "Page"
    description = _clean(meta.get("description", ""))
    return f"- [{title}]({page_link(cid)})" + (f" — {description}" if description else "") + "\n"


def build(pages):
    """Map of wiki-relative index paths to Markdown, for pages {concept_id: metadata}."""
    children = defaultdict(set)  # folder -> direct subfolders
    direct = defaultdict(list)  # folder -> concept IDs directly inside it
    totals = defaultdict(int)  # folder -> pages inside it at any depth
    other, sources = [], []
    for cid in sorted(pages):
        if cid.startswith("references/"):
            source = (pages[cid].get("mace") or {}).get("source") or {}
            # Page snapshots are MACE's own record of what a page said, not sources of knowledge.
            if source.get("kind") != "page":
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
            lines += f"- {_folder_link(sub)} — {count} page{'s' * (count != 1)}\n"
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
    # One entry per source: its latest captured version.
    latest = {}
    for cid in sources:
        source = (pages[cid].get("mace") or {}).get("source") or {}
        key = source.get("id") or cid
        when = str(source.get("captured_at") or "")
        if key not in latest or when >= latest[key][0]:
            latest[key] = (when, cid)
    sources = sorted(cid for _, cid in latest.values())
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
            trail.append(_folder_link(parent))
        # OKF: only the root index carries frontmatter; nested indexes are plain Markdown.
        title = _clean(folder_title(folder)) or "Folder"
        text = f"# {title}\n\n" + " › ".join(trail) + "\n\n" + listing(folder)
        result[f"{folder}/index.md"] = text.rstrip("\n") + "\n"
    return result
