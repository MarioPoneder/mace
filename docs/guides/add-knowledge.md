# Add knowledge

You add knowledge to a project as **sources**: files, public web pages or pasted text. MACE keeps each source unchanged, converts it to text, and asks the synthesis model chosen in **Settings & agents** to turn it into cited wiki pages. New pages publish on their own; a change to an existing page that is protected, or that rests on other sources, waits for you in **Reviews**. Agents add sources the same way, through MCP. To write a finished page yourself, use **New page** in the wiki instead; that needs no model.

Open a project first. An archived project takes no sources.

## From the browser

Choose **Add knowledge** in the project.

- **Files:** drag files onto **Drop in your documents**, or choose **Choose files**. Up to 20 files at a time.
- **Public URLs:** under **Capture public URLs**, enter one web page or downloadable document per line.
- **Text:** open **Or paste source text**, enter a **Source title** and the text, then choose **Synthesize text**. Use it for notes, transcripts or anything without a file.

Each item becomes a job, listed under **Ingestion activity**. Adding a source queues work; it is not published yet. When a job finishes, its pages appear in the wiki and its source in **Source library**, where **Read extraction** shows the converted text and **Original** downloads the file as captured.

## Supported formats

| Source | Notes |
| --- | --- |
| Text and Markdown | `.txt`, `.md`, UTF-8 |
| HTML, XHTML | Text and headings; scripts are removed and never run |
| PDF | Embedded text, with OCR for pages that have little text; encrypted PDFs are refused |
| Word, PowerPoint, Excel | `.docx`; `.pptx` with speaker notes; `.xlsx` rows, with formulas kept as text and never evaluated |
| CSV, JSON | Rows and cells; JSON keeps its structure |
| XML | Any vocabulary (`.xml`, `.xbrl`, `.rss`, `.svg`, …). XBRL filings become tables of reported values by period; other XML becomes an outline |
| EPUB | Chapters in reading order |
| Images | `.png`, `.jpg`, `.jpeg`, `.tif`, `.tiff` (multipage), read with OCR |
| Public URLs | One HTTP(S) page or document per URL; no crawling |

OCR needs Tesseract with English language data. Check the OCR result against the original. To test OCR without private documents, run `scripts/check-ocr.py` from a source checkout.

Not supported: legacy `.doc`, `.xls` and `.ppt`, mailboxes, audio and video, ZIP archives of documents, folders, and pages behind a sign-in. Convert or export them first. A ZIP is only for importing a whole project (see [Backups and upgrades](backups-and-upgrades.md)).

URL capture fetches public addresses only. Local and private networks, URLs with credentials, and redirects to private hosts are refused. It uses no cookies and does not run JavaScript, so for a page you can only see when signed in, save it as a document or paste its text.

Sizes, batch counts and time limits are in [Limits](../reference/limits.md).

## From an agent

An agent needs a connection with the **ingest** capability (OAuth scope `mace:write`). It calls `list_projects` once and uses the project ID. Every call returns a job.

| You have | Tool |
| --- | --- |
| Text: notes, a decision, a summary | `ingest_text` with `title` and `text` |
| Up to 20 texts | `ingest_texts` |
| A public web page or document | `ingest_url` |
| A file on the agent's computer | `create_upload`, then an HTTP PUT of the file |

```json
{ "project_id": "PROJECT_ID", "title": "Release procedure.md",
  "text": "Run staging checks before production.", "idempotency_key": "release-procedure-v1" }
```

Pass an `idempotency_key` when a call may be retried: the same key and input return the first job instead of queuing a duplicate, and the same key with different input is refused.

### Send a file

MCP never reads a path on the agent's computer. To send a file unchanged:

1. Call `create_upload` with the project and the file's name, such as `report.pdf`. It returns a one-time `upload_url` and a ready `curl` command.
2. Send the file there with HTTP PUT:

   ```bash
   curl -sS --fail-with-body -T report.pdf 'UPLOAD_URL'
   ```

3. The answer is the queued job. MACE keeps the original file and converts it itself.

The link works once, for 15 minutes, for one file, in the project and under the name given. It is queued as the agent's connection as that connection is when the file arrives, so a revoked connection is refused. An agent without a shell or HTTP client, such as one in claude.ai or ChatGPT, cannot use the link: it can extract the text and call `ingest_text`, and MACE then keeps that text, not the original file.

Tool details: [MCP tools](../reference/mcp-tools.md).

## What happens next

Follow the job in **Ingestion activity**, or with `get_job` from an agent, until it is:

- **completed:** the pages are published. If the model found the source already covered, the job still completes and keeps the source, so pages can cite it later; its warnings say why nothing changed.
- **needs_review:** the change waits in **Reviews**. See [Review changes](reviews.md).
- **waiting:** another proposal for the same page is in review. The job runs again once you decide that one.
- **failed:** the error says why. **Retry** runs it again.
- **cancelled:** stopped before publishing (`cancel_job` from an agent). Nothing changed.

Rejected, failed and cancelled work leaves the wiki as it was. After an interrupted provider request, a retry may be charged again.

### No model set up

Synthesis needs a provider and model in **Settings & agents**: OpenAI, Anthropic (Claude), or a local OpenAI-compatible server such as LM Studio or Ollama. Without one, a job fails with "Configure an OpenAI key and synthesis model in Settings." and its source is not added to **Source library**. Set up a provider, then choose **Retry** on the failed job. Manual pages, search and reading work without a model.

### What goes to the provider

MACE fetches and converts sources on your computer. Synthesis sends the extracted text, a map of the project's pages, and the pages the source most likely belongs with to the provider in **Settings & agents**. With a local server on the same computer, nothing leaves it. See [Security](../concepts/security.md).

## Update a source

- **A file:** in **Source library**, choose **Add replacement version** on the source. Earlier versions stay.
- **A web page:** submit the same URL again (from an agent, with a new `idempotency_key`). Unchanged content is reused; changed content becomes a new version.
- **Ask the model again:** **Synthesize again** on a source or finished job uses the stored capture, without fetching it again. Use it after changing the model or improving other pages.

Identical content that already completed is never synthesized twice by accident.
