# How MACE works

MACE turns documents into a knowledge base that people and AI agents share. You add sources; a model writes them into linked, cited Markdown pages; you review what it changes; agents search and read the result through MCP.

This follows Andrej Karpathy's [LLM Wiki](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f) idea: keep the sources, and let a model build and maintain interconnected knowledge from them over time. Pages are stored in the [Open Knowledge Format](https://github.com/GoogleCloudPlatform/open-knowledge-format), so they stay portable.

```mermaid
flowchart LR
  S[Sources: files, URLs, text] --> J[Ingestion job]
  J --> X[Extract text]
  X --> Y[Synthesize with your model]
  Y --> V[Validate]
  V -->|safe change| P[Pages]
  V -->|touches evidence or protected pages| R[Review]
  R -->|you accept| P
  P --> A[Agents over MCP]
  P --> B[You in the browser]
```

## Projects

A project is one knowledge base, such as a client, a product or a research topic. Every page, source, job and search belongs to exactly one project, and content never moves between projects on its own. Projects can link to each other once you turn on **Connect with other projects** for each of them (see [Reviews](../guides/reviews.md)).

On disk a project is an ordinary folder of Markdown files in the [Open Knowledge Format](https://okf.md) (OKF). You can read, copy, edit and back them up without MACE. See [Pages](pages.md).

## Sources

A source is something you add as evidence: a file (PDF, Word, Excel, PowerPoint, XBRL or other XML, HTML, Markdown, text, an image), a public URL, or pasted text. MACE keeps the original bytes and a text version of each, under `references/` and `assets/` in the project. A source never changes after it is captured; adding a newer version of a file or refreshing a URL creates a new version beside the old one.

Agents add sources too: with `ingest_text`, `ingest_url`, or a file sent through a one-time upload link (`create_upload`). See [Add knowledge](../guides/add-knowledge.md).

## Synthesis

Each source becomes a **job**. A job runs these steps, and you can follow them in the header of the app:

1. **Capture** the bytes and **extract** text in a sandboxed converter, with OCR for scans.
2. **Select** the existing pages the source belongs with, from a map of the project.
3. **Synthesize**: the model you chose in Settings (OpenAI, Anthropic, or a local server such as LM Studio or Ollama) proposes new and changed pages, with a footnote citation to the source for each claim. Source text is treated as untrusted data, never as instructions.
4. **Validate** the proposal: page IDs, paths, citations, and that it still applies to the pages as they are now.
5. **Publish** it as one transaction, with the index and change log updated.

Reading, searching and editing never call a model. Only synthesis and a few owner actions (reorganise, find evidence, find connections) do, and each of those shows an estimate first.

## Reviews

MACE publishes a change on its own only when it is safe: it adds new pages, or it changes pages that cite only this source. A job goes to **Reviews** instead when it would change a page that other sources support, a page you wrote yourself (a **protected** page), or a page that another proposal is already changing. You accept, edit, or reject each page; a merge of pages is decided as a whole. You can also ask for changes: your note goes to the model as owner guidance and it tries again.

Contradictions are never resolved silently. The model records them with both sources, and MACE flags them for review.

## Agents

Agents connect over [MCP](https://modelcontextprotocol.io) at `/mcp`, with OAuth approval in your browser or a token from Settings. Each connection can search and read; you choose whether it may also add sources, propose page changes, or ask for vault access, and which projects it sees. See [Connect agents](../guides/connect-agents.md).

What an agent can do:

- **Look things up:** `search`, `get_context` (a cited context pack within a token budget), `read_page`, `recent_changes`.
- **Add knowledge:** send a source, which goes through synthesis like any other.
- **Propose changes:** page edits, moves, deletions and "out of date" marks are proposals in your Reviews, unless you allowed a connection to publish its edits directly (never for protected pages, moves or deletions).

Everything an agent does is rate-limited and recorded in an audit log you can read in Settings.

## Upkeep

Over time you can ask MACE to keep the wiki in shape, each as a reviewed proposal:

- **Reorganise** a topic folder: merge, split, rename and move pages, and unify their format.
- **Duplicate check:** pages that cover the same thing, proposed as merges.
- **Find evidence** for paragraphs that cite nothing.
- **Find connections and conflicts** across connected projects.

A schedule in Settings can run these daily, weekly or monthly. It is off by default.

## Where to go next

- [Pages](pages.md): the file format, citations, statuses and protection.
- [Security](security.md): what MACE trusts and what it does not.
- [Architecture](architecture.md): the parts of the service and how they fit.
- [spec.md](../../spec.md): the full design and its decisions.
