# Add sources and knowledge to MACE

Select or create a project first. MACE has three distinct ways to add content: synthesize captured sources, write pages directly, or import an existing project/wiki bundle.

For passports, certificates, and confidential documents, use the separate
**Vault**. It encrypts files and metadata in the browser, supports documents up to
20 MiB, and lets you approve individual agent disclosures in the workspace.
Vault files do not enter the project ingestion and synthesis
pipeline. Vault imports can optionally reuse PDF/OCR converters and the configured model to suggest fields, without creating knowledge jobs. Agents can supply their own extracted fields through browser-approved vault imports. See the [vault guide](vault.md).

## Choose a workflow

| What you have | Browser workflow | MCP workflow | Uses MACE's synthesis provider? |
| --- | --- | --- | --- |
| Local documents or images | Project → Add knowledge → choose/drop files | `create_upload`, then an HTTP PUT of the file to the one-time link | Yes, for synthesis |
| Public web page or downloadable document | Add knowledge → Capture public URLs | `ingest_url` | Yes, for synthesis |
| Notes, pasted text, or agent-captured evidence | Add knowledge → paste text → Synthesize text | `ingest_text` | Yes, for synthesis |
| Finished knowledge page | Knowledge wiki → Create page / edit an existing page | `create_page` / `update_page` | No |
| Confidential document | Vault → extract/review fields → encrypt/save, or manual import | `request_vault_import` with fields extracted by the calling agent; owner approval required | Optional for web field extraction; no extra MACE model call for agent imports |
| Existing OKF or full MACE project ZIP | All projects → Import bundle | No project-import tool | No |

Synthesis uses the model chosen for **MACE**, independently of the connected agent's model. In **Settings & agents**, choose a provider and model, save settings, then use **Test saved connection**. With a hosted provider, the test makes a small billable call. Each provider keeps its own saved key, and switching provider clears the selected model, since model IDs belong to one provider.

| Provider | Credentials | Models |
| --- | --- | --- |
| OpenAI | API key in Settings, or `OPENAI_API_KEY` | Curated list: [GPT-5.6 Terra](https://developers.openai.com/api/docs/models/gpt-5.6-terra), [GPT-5.4 Mini](https://developers.openai.com/api/docs/models/gpt-5.4-mini), [GPT-6 Astra](https://developers.openai.com/api/docs/models/gpt-6-astra) |
| Anthropic (Claude) | API key in Settings, `ANTHROPIC_API_KEY`, or with neither, the sign-in from `ant auth login` on the computer that runs MACE | Curated list: Claude Opus 5.5 (recommended), Claude Sonnet 5.5, Claude Haiku 5.5, Claude Fable 5.2 |
| Local server | Server URL (LM Studio `http://127.0.0.1:1234/v1`, Ollama `http://127.0.0.1:11434/v1`); key optional | Any model the server lists: **Load models from saved server** |

The curated lists are not a live account-access check. Existing saved model IDs remain selectable even if they are outside the list. A local server must speak the OpenAI Chat Completions API with JSON-schema `response_format`, which LM Studio, Ollama, llama.cpp server, and vLLM do. MACE does not know a local model's context length, so it assumes a conservative 32,768 tokens with 8,192 for output. If you loaded the model with a larger context, set custom budgets in Settings. Smaller local models follow the citation rules less reliably; review their proposals closely.

For Claude models that support it, MACE turns on Anthropic's server-side refusal fallback, so a request one model declines for policy reasons is retried on another model in the same call.

## Ingest through the browser

1. Open a writable project and choose **Add knowledge**.
2. Upload one or more files, submit public URLs (one per line), or expand the text entry section and enter a title and source text.
3. Follow the jobs shown on the page. Submitting a source queues work; it does not mean the source has already been published.
4. Inspect completed pages in the wiki and captured evidence in **Source library**. Use **Read extraction** to check converted text and **Original** to download the capture.
5. If a job needs review, open **Add knowledge → Ingestion activity**, choose **Review changes** on the job, inspect the proposal, and accept or reject it, as a whole or page by page (see [Review page by page](#review-page-by-page)). A proposal you accept as written stays under automatic management; a page you edit before accepting becomes protected, and a page that was already protected stays protected. Tick **Also mark accepted pages as verified** before choosing **Accept reviewed changes** to also record your verification of each accepted page at the revision it is published as (`mark_verified: true` on the review request, or on a decision when deciding page by page through the API); without it, an accepted change makes a verified page stale. Verifying does not protect a page, so a verified automatic page can still be updated by later ingestion, which makes it stale. Protected content, conflicting revisions, or synthesis uncertainty can require review. A source that changes a page with evidence from other sources always requires review: the job warning names those pages. This rule does not depend on the model's own judgment.

   A proposal is checked against the pages as the model saw them, not as they are when you open the review. If one of its pages changed since, for example because you accepted another proposal for the same page, the review says the proposal is based on an older version and **Accept** is disabled. Choose **Synthesize again**: MACE asks the model anew with the current pages, which costs another call, and the new proposal waits for your review. Accepting can therefore never undo a change made after the model wrote its proposal. The same holds for a merge whose retired page changed, and for a new page whose ID someone took meanwhile.

   When the model finds a source already covered and proposes no page changes, the job still completes and stores the source, so pages can cite it later; the job's warnings give the model's reasoning. A revision keeps the ID of the existing page it revises, wherever that page lives; new pages go under `concepts/`. A failed job's error names any page ID the model got wrong. **Retry** asks the model again after a rejected reply; after an unexpected failure it reuses the saved reply, so a retry costs no new call. Each failed job is also written to the service's error log with its project and job ID.

Each item in a batch has its own result. A failed item does not roll back other successful items. Archived projects cannot ingest or edit content.

## Ingest through MCP

Use a client token with **Read and write** capability. Call `list_projects` first and retain the intended project ID. These are tool argument examples; your MCP client wraps them in protocol messages.

Capture text with `ingest_text`:

```json
{
  "project_id": "PROJECT_ID",
  "title": "Release procedure.md",
  "text": "# Release procedure\n\nRun staging checks before production. Record the release owner.",
  "idempotency_key": "release-procedure-v1"
}
```

Capture a public page or document with `ingest_url`:

```json
{
  "project_id": "PROJECT_ID",
  "url": "https://example.com/guide.pdf",
  "idempotency_key": "public-guide-v1"
}
```

Replace the example URL with an accessible public resource. Both tools return a job with an `id`. Poll `get_job` with `project_id` and `job_id` until it reaches `completed`, `needs_review`, `failed`, or `cancelled`. Inspect its warnings, affected pages, error, and usage. `cancel_job` requests cancellation before publication; it cannot undo a completed publication or an API charge already incurred.

Reuse the same idempotency key only when retrying the same submission. Reusing it with changed content produces a conflict. Previously completed identical captures can be reused without another synthesis call. Review approval, explicit retry of failed jobs, and file replacement are browser workflows; the current MCP tools do not expose those actions. To refresh a URL through MCP, submit the same URL with a new idempotency key so MACE fetches it again.

MCP never reads a file path from the agent's machine. To send a local file unchanged, an agent calls `create_upload` with the project and the file's name, and gets a one-time `upload_url`. It then sends the file's bytes there with HTTP PUT, for example `curl -sS --fail-with-body -T report.pdf '<upload_url>'`. The answer is the queued job, exactly as for a file dropped in the UI: MACE keeps the original capture and converts it itself.

- The link is the only credential the upload needs: it works once, for 15 minutes, for one file up to the input limit (50 MiB by default), in the project and under the name given to `create_upload`. A connection may hold 20 unused links at a time. Only a hash of each link is kept, in memory, so a restart ends them.
- The file is queued as the connection that asked for the link, as that connection is when the file arrives: a revoked connection, or one that has since lost the `ingest` capability or the project, is refused. The same quotas apply as to `ingest_text`.
- The link uses the address the agent connected to MCP on, so it works for local and remote connections alike. An agent with no shell or HTTP client (claude.ai, ChatGPT) cannot use it; it can extract the text itself and call `ingest_text`, and MACE then keeps that text as the capture, not the original file.

### Find connections between projects

Projects are separate until you connect them. In **Wiki health → Connections & conflicts**, turn on **Connect with other projects** in each project that should take part; it is off by default, and turning it off hides that project from everything below while keeping what was found.

**Find connections** first shows what a run would send: the candidate page pairs, the topics to compare, the model calls and the input tokens. Candidates are found locally, without a model, from matching titles and aliases, shared tags, shared identifiers (VAT numbers, URLs, e-mail addresses, company names) and full-text matches; at most 120 pairs a run, and pairs already judged at the same page revisions are not sent again. The model receives, for each pair, the two pages' titles, summaries and up to 4,000 characters of their text, judges 8 pairs a call, names the relation (same topic, part of, depends on, refines, contradicts, or unrelated) and a topic, and quotes a paragraph from each page; MACE drops quotes that are not in the page. Every connection it finds waits in Reviews. Accept one to add it to the topic index, optionally with a See also link written into both pages (a proposal on a page you protected).

The same run then compares claims: for each accepted topic whose pages are in two or more projects and changed since the last comparison, the model receives those pages and their source lists and lists claims that disagree, with the dates of their sources and whether each page is a primary document. MACE suggests a resolution and does not apply it: a scoped difference when both can be true in different scopes, otherwise the newer dated source, otherwise the primary document over a summary of it, otherwise you decide. Conflicts appear in Reviews, on the page under **In other projects**, as red edges in the graph, and to agents through `get_context`, `get_topic` and `list_conflicts`. Each conflict says in one sentence what differs and asks which side is right. **This one is right** proposes a correction to the other page: the model rewrites the outdated passage from the side you picked and cites that page; without a model, or when its rewrite does not fit the page, the page gets a note that links the other page instead. Accept the change in Reviews to resolve the conflict. **Both are right** adds a note to both pages that they cover different situations; **Not a real conflict** closes it. Only pages of connected projects are ever sent, and only to the provider configured in Settings. The API is owner only: `GET`/`POST /api/workspace/runs` (`{"confirm": false}` returns the estimate), `GET /api/workspace/connections`, `POST /api/workspace/connections/{id}` (`accept`, `see_also`), `GET /api/workspace/conflicts`, `POST /api/workspace/conflicts/{id}` (`action`: `update_a` or `update_b` names the outdated side, or `scoped`, `dismiss`), `GET`/`POST /api/workspace/proposals`, `GET /api/workspace/topics` and `GET /api/workspace/graph`.

## What runs locally and what goes to the provider

MACE fetches public URLs and extracts documents locally. It then sends the extracted text, a map of every page in the project (ID, title, and description), and the full text of the pages the source most likely belongs with to the provider and model configured in MACE: OpenAI (with `store: false`), Anthropic (under Anthropic's API data-retention policy), or the local server URL. With a local server on the same computer, source text does not leave it. MACE validates the response and either publishes it or requests review. Sources and generated concepts become available together after validation; rejected, failed, or cancelled work leaves published knowledge unchanged.

The calling agent may separately spend tokens reading or preparing a source. Its OAuth grant or manual MCP token grants access but does not pay for MACE's synthesis. Search, reading, context retrieval, direct page writes, and bundle imports do not invoke MACE's synthesis provider.

### Merging duplicate pages

When a source brings two pages that cover the same topic into synthesis, the model can merge them: it rewrites one page with the facts and footnotes of both and marks the other as retired. MACE accepts a merge only when the retired page was among the pages the model received, the kept page is rewritten in the same proposal, and the kept page still cites every source the retired page cited. A merge always waits for review. **Review changes** shows each retired page as "Removed: merged into …"; accepting deletes it and points every link to it at the kept page.

To clean up pages that already overlap, choose **Suggest merges**, or call the MCP tool `suggest_merges` with the **Propose page changes** capability. The job is titled **Merge suggestions**. MACE asks the model for groups of overlapping pages from the page map, then for one merged page per group, using only the facts and citations already in the wiki. The result always waits for review. A run uses two model calls; groups that do not fit in the input budget wait for a later run. The earlier versions of merged and removed pages remain in page history. The earlier endpoint name `POST /api/projects/{id}/reorganise` still works for one release and is deprecated; the MCP alias `reorganise_project` was removed.

### Pages without sources: snapshots and support flags

Pages that the owner wrote, that an agent wrote with `create_page` or `update_page`, or that came in an import often state facts without footnotes. MACE marks how much of each page cites evidence, without a model: every paragraph, list item, table row, and quoted paragraph is a content block (headings, code, footnote definitions, rules, comments, table headers, and blocks of links only are not). A block is cited when it has a footnote reference with a matching definition. A page is **supported** when every content block is cited, **partial** when some are, and **unsupported** when none is. Page listings, search results, and page reads include `support` and `uncited_blocks`; a page read also lists the `uncited` blocks with their lines in `markdown` and a short excerpt, so the workspace can highlight them. Filter with `support=supported|partial|unsupported` on `GET /api/projects/{id}/pages` and `/search`, or the MCP tools `list_pages` and `search`.

Before synthesis puts such a page in front of the model, MACE takes a **page snapshot**: it stores the page's current body as a source of kind `page` (`Page snapshot: <title>`, origin `page:<concept_id>`, with the page revision and who wrote it), in the same layout as any captured source. One page has one snapshot source; changed text adds a version, and unchanged text reuses it. The model receives the snapshot as evidence and is told to keep the page's facts, citing the snapshot for those without a footnote, instead of dropping what the new source does not mention; a contradiction is recorded with both attributions. **Suggest merges** snapshots the pages of each group in the same way, so a page without sources can be merged. A snapshot is what a page said, not evidence for it: a citation of a snapshot never counts as support, so the page stays flagged until a real source backs it. The source library lists snapshots with `kind: "page"`, and **Rerun synthesis** leaves them out.

### Find evidence

**Wiki health → Evidence** counts supported, partly supported, and unsupported pages, and lists each topic folder as "N pages · M lacking evidence". **Find evidence…** on a folder, **Find evidence in all folders…**, **Find evidence** on a page in an expanded folder, or **Find evidence** in a page's evidence banner looks for evidence of the paragraphs that cite no source (`POST /api/projects/{id}/find-evidence`, owner only, never over MCP). It adds footnote citations and nothing else: it never changes wording, and never moves, renames, merges, or retires a page. To restructure pages, use **Reorganise** (below).

Without a model, MACE collects the uncited paragraphs of the chosen pages (the blocks that make a page partly supported or unsupported) and, for each, a few passages of this project's own sources that share its words, from the full-text index. Page snapshots are never passages. A paragraph that no source shares words with is reported as having no evidence without a model call. The other paragraphs go to the model in batches, each call with as many paragraphs and passages as fit the input budget and at most 40 paragraphs; a paragraph's weakest passages are dropped first when it does not fit. For each paragraph the model answers **supported** (a source ID and a quote), **contradicted** (a source ID, a quote, and a short explanation), or **not found**. MACE checks every answer: a source that was not among the paragraph's passages, or a quote that the source's text does not hold, counts as not found.

However many calls a run takes, it is one job with one proposal, titled "Find evidence · <folder>" or "Find evidence · <page title>", and one batch shown in Wiki health as "Find evidence · <folder>". Each supported paragraph gains a footnote reference whose label is the source ID (in a table row, in its last cell), with one definition per source, `[^src-…]: [Title](/references/src-…/<hash>.md)`, and the source joins the page's `sources`; the rest of the text stays byte for byte. Like every change to existing pages, the proposal waits for review in **Reviews**, page by page; a protected page stays protected. The review notes say, per page, what a source contradicts (with its quote) and which paragraphs nothing backs.

Send `scope: "all"`, `scope: "folders"` with `folders`, or `scope: "page"` with `concept_id`, and optionally `model`. Without `confirm` the call only estimates: the pages and uncited paragraphs, how many have passages (`searched`) and how many share no words with any source (`without_passages`), model calls, input bytes, approximate tokens, and the largest output. With `confirm: true` it queues the batch (`scope: "find_evidence"`).

Paragraphs that nothing backs, and paragraphs a source contradicts, stay listed under their page in Wiki health (`GET /api/projects/{id}/evidence`: page, excerpt, outcome, and the source, section, and quote when there is one) until the paragraph changes or gains a citation, or until you verify the page. Beside them, **Mark as verified** vouches for the page as it is, and **Add a source** opens Add knowledge.

### Reorganise a folder

**Wiki health → Structure** lists the folders with **Reorganise…** and **Reorganise all folders…**: tidy folders by merging, splitting, renaming, moving, and linking pages. This is **improve** (`POST /api/projects/{id}/improve`, owner only, never over MCP); it rewrites pages, so to add only missing citations use **Find evidence** instead. It restructures and improves the wiki one topic folder at a time (`concepts/<topic>`, and `concepts` for the pages directly in it; `GET /api/projects/{id}/folders` lists them). For each folder the model receives every page in full, the text of the sources those pages cite, snapshots of pages with uncited content, and the page map. It may merge duplicates, split pages that cover several topics, rename or move pages (the new page retires the old ID, so links to it are redirected), rewrite pages into a consistent format, add links, and fill gaps only with facts from the supplied sources. It is also asked to organise: every page belongs in a topic folder, so pages directly under `concepts/` are moved into one, related pages are grouped in the same folder (nested where a subject has parts, such as `concepts/oss/mace/agent-connections`), and existing folders in the page map are reused. A move of a protected page is a proposal like any other and waits for your review. Facts that only a snapshot supports stay, cited to it, and are named in a warning; MACE also warns about every proposed page that is not fully supported. Every proposal waits for review, like a merge.

Send `scope: "all"` or `scope: "folders"` with `folders`, and optionally `model`. Without `confirm` the call only estimates, with no model call: per folder the pages, cited sources, and input bytes, and in total the model calls (one per folder or part of a folder), input bytes, approximate tokens, and largest output. Each call must fit three limits: its pages, sources and the page map fit the input budget; its pages fit about half the output budget, because the model returns every page it changes in full and needs room for the links and footnotes it adds; and it takes at most 12 pages, so that each call stays reasonably quick. A folder that does not fit is split by subfolder. When a folder's own pages still do not fit, for example many pages directly in one folder, they are improved in parts: consecutive pages in concept-ID order, one call per part. An estimate item for a part lists its pages in `pages_ids` and its place in `part` and `parts` (part 2 of 5); for a whole folder these are `null`. A single page that alone does not fit the input budget is listed by its ID in `too_large` and left out; when only the cited sources overflow, their texts are shortened to fit (`sources_truncated`). With `confirm: true` it queues one batch (`scope: "improve"`) with one job per folder, followed and cancelled like a rerun. Pages of a part that are gone by the time it runs are skipped.

A folder improved in parts is one job, titled like "Reorganise concepts · 5 parts", with the pages of each part in `part_pages`, all of them in `concept_ids`, and the number of parts in `parts`. Its parts run one after another, and each sees what the earlier ones proposed: `earlier_parts` in its input holds their pages (in full, or only ID, title and description when they would take more than half the room left for sources) and their moves and merges (old ID → new ID), and the page map shows that state, so a later part links to the new IDs, reuses the new folders and does not recreate a retired page. A part may revise or retire a page that an earlier part gave it in full; otherwise it may rename, merge or retire only its own pages. While a part runs, the job's `part` says which one, Wiki health shows one run as "Reorganise · Concepts · part 3 of 5", and the batch's progress lists it under `groups`; after the last part the stage is `combining`. Nothing goes to review until every part ran: then MACE combines the parts into one proposal, in order. When two parts wrote the same page, the later part's version wins (it saw the earlier one), and a review note and a "Written by parts 1 and 3" label on the file name it. Moves and merges are unioned and chains collapse (A into B, then B into C, becomes A into C; a page that an earlier part created and a later part retired is simply left out), and every link in the combined pages points to the final IDs. The combined proposal is checked once against the current wiki and goes to review as one item; the model's notes from every part are kept, prefixed "Part 2: …". From the first part until it is reviewed, the folder's pages count as pending for other jobs, exactly like a proposal in review, so a source that touches them waits. If a page of the folder is already in another review when the job starts, the job waits before the first call. If a part fails or the run is cancelled, the job stops and nothing goes to review; **Retry** resumes at that part, keeping the earlier parts' replies (when the combined proposal fails its checks, the retry asks the last part again). Cancelling the run cancels the job and so every part. **Synthesize again** and **Request changes** run every part again. Jobs saved before parts were grouped, titled like "Improve concepts (part 2 of 5)", still read and run as they did.

### Reorganise on a schedule

**Settings & agents → Scheduled upkeep** runs "Reorganise all folders" on a routine. It is off by default; with it off, nothing runs on its own. Turn on **Run on a schedule** and choose:

- **Frequency**: daily, weekly on a day of the week, or monthly on a day from 1 to 28, at a time of day in the server's local time.
- **Projects**: all projects, including new ones, or selected projects. Archived projects are always skipped.
- **What runs**: **Reorganise all folders** (on by default) and **Also check for duplicates** (off by default). The run uses the synthesis model chosen in Settings.

Each project runs as one batch, like a manual run, and every proposal waits for your review. Wiki health shows the run as "Scheduled · Reorganise" under Project runs while it works, and a line under its heading says whether the project is scheduled and when the next run is. To keep costs down, a project is skipped when none of its pages or sources changed since its last scheduled run ("Skipped: no changes since …"; snapshots that a run takes itself do not count, but accepting its proposals does), and when an improve or merge job of it is still queued, running, waiting, or in review. If MACE was not running at the scheduled time, the run happens once when it starts again, not once per missed time. Settings shows the next run, the last run with how many projects were reorganised and skipped, and a run log of the last 20 runs with the outcome for each project. **Run now** runs the saved schedule at once, with the same skips, even while the schedule is off.

The API is owner only: `GET /api/settings/schedule`, `PUT /api/settings/schedule` with any of `enabled`, `frequency` (`daily`, `weekly`, `monthly`), `weekday` (0 for Monday to 6), `day` (1–28), `time` (`HH:MM`), `projects` (a list of project IDs, or `null` for every project), `reorganise`, `duplicates` and `connections`, and `POST /api/settings/schedule/run`. Batches and jobs that the schedule starts carry `trigger: "schedule"`. Agents cannot read or change the schedule.

### Synthesize again

A source that already completed is not synthesized again when you submit the same content: MACE reuses the completed capture. To ask the model anew, for example after improving other pages or switching models, choose **Synthesize again** on the source or on a finished job (`POST /api/projects/{id}/sources/{source_id}/resynthesize`, optionally with another `model` of the selected provider). MACE uses the stored capture, so nothing is fetched again and no new source version is created.

**Refresh from sources** on a page (`POST /api/projects/{id}/pages/refresh` with `concept_id`) synthesizes the sources that page cites, from the source library, in one synthesis: the first source's job carries the others as evidence, and the others show "Runs together with …". The model receives the page first and an owner instruction to change only that page; MACE also keeps only that page (and pages merged into it) from the proposal, and the job warning names any other page the model proposed. Citations of sources that are not in the source library are skipped.

### Rerun synthesis for a project

**Rerun synthesis** (`POST /api/projects/{id}/rerun`) synthesizes every stored source again (`scope: "all"`) or only the jobs that failed (`scope: "failed"`), optionally with another model of the selected provider. Without `confirm` it only returns an estimate and starts nothing: the number of sources, model calls (a page-selection call per source once the wiki has more than four pages, plus the synthesis call), input in byte-v1 tokens with an approximate model-token count, and the largest possible output. Existing pages are counted at the full context budget, so real use is usually lower; sources too large for the model are listed and left out, and page snapshots are not sources to synthesize. With `confirm: true` it queues one batch, shown under **Project runs** in Wiki health while it works; a finished run leaves that list (its proposals wait in Reviews), unless something in it failed: it then stays with its failed count until the failures are retried or you dismiss it. Its progress (`GET /api/projects/{id}/batches/{batch_id}`) counts done, in review, failed, cancelled, waiting, queued and running jobs, and **Cancel** stops every job of the batch that has not finished. Proposals already waiting for review stay.

### Review page by page

A proposal does not have to be accepted or rejected as a whole. In **Review changes**, accept, reject, or edit and accept each page (`POST /api/projects/{id}/jobs/{job_id}/review/pages`). A merge is one decision: the kept page and the pages retired into it are accepted or rejected together. Each accepted page is checked against the revision the model worked from, like a whole proposal. Pages that belong together are decided together: when an accepted page links to a page that the same proposal creates, such as the new ID of a moved page, that page (and its move) is accepted too; rejecting such a new page also rejects the undecided pages that link to it, and a request that accepts one and rejects the other is refused. The file shows "Goes with …" for these. Each page under **Pages changed** has its own **Reject** and **Accept** buttons; after you change a page on its **Edit** tab, the button reads **Accept edited**, and an edited page becomes protected when accepted. A decided page shows **Accepted** or **Rejected**. The job finishes once every page has a decision: completed when at least one was accepted, cancelled when all were rejected.

The buttons at the bottom act on every page not decided yet. Before any page has a decision they read **Accept reviewed changes** and **Reject change set**; once you have decided some pages, they read **Accept the rest** and **Reject the rest**.

**Request changes**, on the **Notes and sources** tab, sends the proposal back with a note (`POST /api/projects/{id}/jobs/{job_id}/request-changes`). MACE synthesizes it again with the note added to the model's instructions as owner guidance, kept apart from the source text, which stays untrusted data. This costs another call, and the new proposal waits for review; your earlier notes are listed with it under **Your earlier requests**.

### One pending change per page

Jobs run one at a time per project, in order. When a job's proposal touches a page that another proposal has in review, including a page a pending merge would remove, the job does not open a second review of that page: it waits, and shows "Waiting for your review of …". Its reply is discarded. Once that review is resolved, the job is synthesized again against the page as it is then, which costs another call. Several jobs waiting for the same page run together in one synthesis when their sources fit the model's input budget; each of them then shows the outcome of that combined proposal. Rejecting a combined proposal cancels all of its sources; if the combined job fails, each source runs on its own again. Finished proposals are never merged with each other.

## Let the agent write finished pages

An agent with the **Propose page changes** capability can synthesize knowledge using its own model, then call `create_page` or `update_page`. MACE validates the supplied Markdown without a second synthesis call and puts it in **Reviews** as "Page change by <connection>"; it is published when you accept it, unless you allowed that connection to publish directly (never for protected pages). `propose_page_move` and `propose_page_delete` propose moving or deleting a page and always wait for review. New pages must include source provenance in OKF frontmatter: each `sources` entry names an existing source ID of the project or a URL, for example:

```markdown
---
type: Concept
title: Deployment checks
sources:
  - resource: https://example.com/release-policy
---
# Deployment checks

Run staging checks before production.[^policy]

[^policy]: Release policy, deployment section.
```

Use real evidence and replace the example reference. `create_page` takes `project_id`, `concept_id` (under `concepts/`, without `.md`, optionally in subfolders such as `concepts/companies/oak-security`; any other new ID is refused), `markdown`, and `idempotency_key`. For `update_page`, first read the page and send its current `revision` as `expected_revision`; stale writes fail instead of overwriting intervening edits. Direct page creation does not capture or version the referenced original document as a source-library item. Browser manual edits protect pages from automatic replacement by default. Pages that agents write this way (once accepted) are not protected, and an agent write keeps the protection a page already had. Agents cannot verify pages: no tool does it, a `verified` record in an agent's text is not accepted as current, and an agent write to a verified page makes it stale until the owner verifies it again. Each edit is kept in the page's bounded history, which records who made it; the owner can restore an earlier version under **History**. The `revision` hash prevents stale writes.

## Supported sources

| Source | Extensions / behavior |
| --- | --- |
| Plain text and Markdown | `.txt`, `.md`; UTF-8 text |
| HTML | `.html`, `.htm`; extracts text/headings, removes scripts; does not run JavaScript |
| PDF | `.pdf`; extracts text, uses Tesseract OCR for pages with little text; encrypted PDFs are rejected |
| Word | `.docx`; paragraphs and tables |
| PowerPoint | `.pptx`; slides, tables, and speaker notes |
| Excel | `.xlsx`; sheet rows; formulas retained as text, never evaluated; one million cells per sheet maximum |
| CSV | `.csv`; rows and cells |
| JSON | `.json`; validates and keeps the structure as formatted JSON |
| XML | `.xml` and any XML vocabulary (`.xbrl`, `.rss`, `.atom`, `.gpx`, `.kml`, `.svg`, `.xsd`, `.xliff`, …), also under an unknown name when its type ends in `+xml` or its content opens like XML. XBRL filings read as tables of reported values grouped by period and dimensions (item, value, unit, concept ID), with text blocks such as the notes as prose; other XML reads as an outline of elements, attributes and text. The declared encoding is honoured; a file whose bytes don't match it (common in Infocamere filings, which declare UTF-8 but carry Windows-1252 apostrophes) is read as Windows-1252 with a warning on the job; entity declarations and external references are refused |
| XHTML | `.xhtml`; read as HTML |
| EPUB | `.epub`; chapters in reading order |
| Images | `.png`, `.jpg`, `.jpeg`, `.tif`, `.tiff`; Tesseract OCR, including multipage TIFF |
| Public URLs | One public HTTP(S) page or supported downloadable document per URL; no recursive crawl |

OCR needs Tesseract with English language data. Images are streamed directly to the OCR engine; missing language data, engine failures, and empty recognition produce explicit errors. For a safe PNG/PDF installation check without private documents, run `.venv/bin/python scripts/check-ocr.py`. OCR warnings and low-confidence text should be checked against the original. Legacy `.doc`, `.xls`, and `.ppt`, email mailbox files, audio/video transcription, arbitrary ZIP archives of documents, folders, and authenticated website capture are not supported intake formats. Export or convert them to a supported format first. ZIP is reserved for project/OKF bundle import, not document extraction.

URL capture accepts public addresses on ports 80/443. It blocks local/private networks, numeric and non-ASCII spellings of their addresses, credential-bearing URLs, and redirects to private hosts. It does not use browser cookies, sign in, or render JavaScript applications. For a page you can access only in a browser, export a supported document or submit the relevant text yourself.

## Limits, updates, and imports

Default intake limits are **50 MiB per item**, **20 items per file/URL batch**, and **200 PDF pages or image frames**. MACE's `byte-v1` tokenizer counts UTF-8 bytes, not an LLM's tokenization; a byte count is never below a model's token count.

Synthesis budgets follow the selected model unless you set custom ones in **Settings & agents**:

| Model | Input budget (bytes) | Output budget (tokens) |
| --- | --- | --- |
| Claude Opus 5.5, Sonnet 5.5, Haiku 5.5, Fable 5.2 (1M-token window) | 931,904 | 64,000 |
| GPT-5.6 Terra, GPT-6 Astra (922,000-token input limit) | 917,904 | 32,000 |
| GPT-5.4 Mini (272,000-token input limit) | 267,904 | 32,000 |
| Another OpenAI or Claude model | 91,904 (OpenAI) or 163,904 (Claude): a safe guess | 32,000 |
| Local server | 20,480: a safe guess for a 32,768-token context | 8,192 |

The input budget covers the instructions, the page map (up to 48,000 bytes), existing pages for context (16,000 bytes are always reserved; up to 160,000 when the budget leaves room beside the source), and the source. A source may therefore use the input budget minus about 19 KB, measured as sent (a line break counts two bytes), and never more than 1,000,000 bytes. A larger source fails before any model call, with both numbers in the message. For a model whose limits MACE does not know, you can raise the budgets up to 2,000,000 bytes in and 128,000 tokens out. Larger inputs cost more with hosted providers. Oversized sources fail with guidance; there is no automatic chunked synthesis.

URL fetching defaults to 60 seconds and five redirects; extraction defaults to five minutes. Local administrators can adjust bounded `MACE_*` limits before startup, while synthesis budgets are editable in Settings. See the README's local-limits section. Changes to service environment variables require a restart.

To correct a file, use **Add replacement version** in **Source library**. To refresh a URL source, submit that same URL again from **Add knowledge** or through `ingest_url` with a new idempotency key. Earlier captures remain available under the same source identity; unchanged completed captures are reused. Failed jobs offer **Retry**. After an interrupted provider request with an unknown outcome, retrying may incur another charge.

For an existing wiki, use **Import bundle** from **All projects** with an OKF ZIP or full MACE export. Import creates a new project after checking paths and content; it does not merge into the selected project or regenerate concepts. Full exports add current project metadata to the portable Markdown and source assets. Page history stays local and is not exported; legacy history in an imported full export is skipped with a warning. Exports exclude global API keys, client credentials, and in-flight jobs. Editing managed Markdown directly on disk is also detected by polling, but it does not enqueue source synthesis.
