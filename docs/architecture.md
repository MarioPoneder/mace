# Implementation notes

MACE is one FastAPI process with a React/TypeScript UI and the official MCP Python SDK mounted at `/mcp`. HTTP and MCP share application policy and storage through `Service`. Browser administration requires a paired owner session with CSRF protection; MCP clients connect through paired-browser OAuth or manual client tokens; each connection reads and has the capabilities the owner granted (`ingest`, `pages`, `vault`). Knowledge lookups are project-scoped; named encrypted vaults belong to the local owner independently of projects. No agent request accepts a host filesystem path.

## Durable files and operational state

```
<data-dir>/
  settings.json              model and budgets
  secrets.json               optional saved provider keys: OpenAI, Anthropic, local (0600)
  state.sqlite               jobs, retry receipts, OAuth grants/credentials, browser sessions, clients and their project scopes, page history, derived pages/FTS/links
  control.sock               owner-only (0600) local pairing control
  control.path               pointer to a short socket path, only when the data path is too long: in the
                             runtime directory ($RUNTIME_DIRECTORY, $XDG_RUNTIME_DIR, /run/user/<uid>)
                             if there is one, which `mace pair` can reach under the systemd unit's
                             private /tmp; otherwise in the temporary directory
  vault/<opaque-id>.json     plaintext name plus browser-encrypted envelope
  vault/encrypted.json       legacy vault, automatically shown as Personal
  projects/<uuid>/
    project.json
    wiki/index.md
    wiki/log.md
    wiki/concepts/*.md
    wiki/references/<source-id>/<sha256>.md
    wiki/assets/<source-id>/<sha256>.bin
    journal/<transaction-id>.json
    journal/<transaction-id>.failed   journal that recovery could not replay (kept for inspection)
    staging/<job-id>/
    staging/external-conflicts/<transaction-id>/
```

Markdown and original source bytes are authoritative. Operational jobs/client records, OAuth grants and refresh credentials, remembered browser sessions, compact idempotency receipts, and page history in SQLite must be backed up. The wiki directory holds only current pages; earlier versions of concept pages are in the `revisions` table. SQLite FTS5, link edges, and page caches are derived. Schema migrations preserve operational records and rebuild derived tables; startup scans authoritative Markdown. The root directory is mode 0700 and atomic file writes create mode-0600 files. Manual tokens, OAuth access/refresh tokens, authorization codes, and OAuth pending-approval identifiers are random opaque values stored as SHA-256 hashes. The SQLite file is mode 0600; SDK-issued confidential client registration secrets are kept in this owner-protected database. OAuth tables are operational records and are never exported. An environment `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` overrides the saved key for that provider and is identified in Settings. The local provider never uses either variable, so a hosted key is not sent to a server URL that the owner chose for local use.

A process-wide advisory file lock rejects a second service on the same directory. Per-project reentrant locks serialize mutations and guard coherent reads; revision hashes are SHA-256 of exact bytes. Invalid external files are preserved and omitted from ordinary retrieval. A startup scan and five-second polling scan detect external modifications. Polling is used instead of an additional platform-specific watcher dependency.

## Publication and recovery

1. Under the project lock, rescan and validate exact base revisions and protection state. Validation includes a check that each page's metadata and links can be encoded for the index, so a page that the indexer cannot store is refused before the commit point. The check uses the encoding of the index, UTF-8 JSON. It refuses date keys, NaN and infinity, and strings that are not Unicode text: a YAML escape for a lone surrogate yields such a string from ASCII input. A page that an earlier version stored with NaN or infinity stays readable: readers receive those values as the strings `NaN` and `Infinity`, the owner can open the page and remove them, a move of another page, the link redirects of a merge, and the one-off tag normalization leave it as it is, and an import or a tag merge names the page that it refuses.
2. Produce page changes, captured references/assets, index, log, and project revision.
3. Write and fsync a journal with complete before/after images. This is the commit point.
4. Apply atomic file replacements/deletions and fsync their directories.
5. Save a compact retry receipt containing affected paths and request metadata (no page contents), update derived indexes and append the page history in one database transaction, remove the journal, and fsync the journal directory.

Readers cannot observe the intermediate service publication. After the commit point, startup recovery rolls the entire journal forward before serving projects. A publication error makes the project unavailable until restart/recovery rather than serving mixed state. The indexer never raises for page content after the commit point: a page that it cannot index is stored with empty metadata and a diagnostic. It reads the links of a page in one pass, in time that grows linearly with the page, because a pattern that backtracks would hold the interpreter and the database lock for the whole service. If recovery cannot replay a journal for a reason other than an I/O error, it renames the journal to `.failed`, reports a diagnostic, and continues, so one bad journal cannot stop each later startup. I/O errors still stop startup, because a retry can succeed. `log.md` keeps the newest 1,000 entries; older entries are replaced with one marker entry. Temporary before/after images exist only while the recovery journal is pending; completed edits do not retain them. If a direct filesystem write is observed between staging and replacement, its bytes are retained under `staging/external-conflicts`; direct editors do not participate in locks. Stop editing that bundle, inspect the saved copy, and reconcile it manually. Concurrent external writers cannot receive the transactional guarantees of API/MCP writers.

A service crash after publication but before job completion is reconciled using the job's publication receipt. On upgrade, retry metadata is migrated once from legacy history files into compact SQLite receipts. Existing legacy history files are left on disk but are no longer updated, exposed, or exported. Legacy full-project imports retain the current wiki and skip history files with a warning. Captures, extraction, and successful model proposals are persisted in job staging. An interrupted model call without a persisted proposal fails with an explicit warning that retry may incur another charge. A response cannot guarantee exactly-once provider billing.

A concept ID becomes a file path, an entry of `log.md`, and an entry of `index.md`, and the client chooses it. A new page goes below `concepts/` (`okf.check_new_concept_id`). Beyond that rule, an ID that is not yet a page is checked before anything is written: at most 240 characters, at most 240 bytes for each name, no control characters, no line or paragraph separators, no direction controls, no unassigned or private-use code points, no spaces around a name, and no name that ends in `.md`. A page that exists keeps its ID. An earlier version, an imported bundle, or an editor may have created it under an ID that these rules refuse; it can still be read, edited, and moved to a new ID. The one exception is a reserved name in another letter case, which `page_path` refuses in every lookup. Before the commit point the service also checks that the change set fits the files on disk: no file where a folder must be, no folder where a file must be, no name above 255 bytes, and no new path above 1,000 bytes. An import runs the same check before it creates its project. The scan indexes regular files only and skips a file name that is not UTF-8. Recovery sets aside a journal that fails with such a path error, as it does for a record that it cannot decode. Each entry of the generated indexes (the root index and the index of each topic folder, with its title and its trail) and of the change log is one line, whatever the ID, the title, or the description holds: link destinations are percent-encoded, and line breaks, control characters, and direction controls are removed from the text. The checks for unassigned code points and path length on macOS were not run on macOS.

## Agent connections: capabilities, proposals, audit

`auth.Principal` carries the connection's `capabilities` (a subset of `ingest`, `pages`, `vault`; the owner has all), `direct_publish`, and its project scope. `authorize(principal, project, action)` checks the project scope first, so an out-of-scope project stays `PROJECT_NOT_FOUND`, then the capability: `Service.TOOL_CAPABILITY` names it per tool, and `"write"` accepts either `ingest` or `pages`. Vault requests check `vault` again against the stored client row. Manual tokens store `expires` (epoch seconds or NULL) and `last_used_at`, updated at most once a minute. OAuth grants keep their capabilities in the same `clients` row; the token's scopes are derived from them (`mace:write` → ingest/pages, `mace:vault` → vault), and a grant without `mace:write` never gains ingest or pages. The migration that added the columns gave writable connections `ingest`, `pages`, `vault` and read-only ones `vault`.

An agent's `create_page`/`update_page`/`propose_page_move`/`propose_page_delete` call `Jobs.propose_page_change`, which saves a job of kind `agent_edit` directly in `needs_review` with `proposal` (page texts), `bases` (the revisions they replace), `retired` (`{old: new}` for a move, `{old: None}` for a deletion) and `agent_change`. Review, decide, resolve and stale-base checks are the ones used for synthesis proposals; a deletion is a unit of its own, and a move redirects links on acceptance. Retry, request-changes and re-synthesis refuse agent proposals. Agent proposals do not hold back scheduled upkeep. With `direct_publish` on, `_agent_write` publishes non-protected creates and updates through `Store.write_page`.

`Service.call` wraps every agent tool call: a per-connection token bucket (`RateLimiter`, weights by tool and budget) and one `audit` row with the tool, project, a target ID and the outcome. `audit.py` owns the append-only `audit` table (an `UPDATE` trigger refuses changes), its 90-day pruning at startup and daily, and the cursor listing behind `GET /api/audit`. Vault decisions record field names only; tool rows record IDs, never page text, queries or values. Content results carry `trust` (`Store.trust`, `workspace.EXTRACTED`).

`get_job` and `suggest_merges` return `Jobs.agent_view` to agents: the job without proposal, context, bases and snapshots, with a `summary` of pages and counts. `cancel_job` by an agent requires the job's `actor` to be that connection.

## OAuth connections

`OAuth` provides the authorization-server storage and owner approval; the installed MCP SDK handles authorization request validation, client authentication, PKCE verification, and standard token responses. The SDK's resource-server middleware verifies tokens and resource binding. MACE's outer boundary also maps each request to the existing per-connection principal, so write policy and attribution are shared by manual and OAuth clients. OAuth grants never map to the owner administration principal.

Public local metadata and `/register`, `/authorize`, `/token`, and `/revoke` endpoints support dynamic registration, authorization code with S256 PKCE, refresh rotation, and revocation. Authorize redirects to the normal UI with a ten-minute pending approval. Pairing establishes the owner session; the protected decision API additionally checks CSRF and requires an explicit allow/deny. Grants default to read-only and cannot exceed the scopes originally requested. At approval the owner also selects all projects or specific projects; an invalid selection is refused before the pending approval is consumed. The exact resource URL is persisted with each grant; moving MACE to a different endpoint requires a new approval. Registered HTTPS or loopback HTTP callbacks are validated by the SDK; the resource is always the canonical `/mcp` URL: the loopback one, or the configured public origin's when `--public-origin` is set. There is one issuer and one resource at a time, never per-request metadata, so a token is accepted only for the resource it was issued for, and setting or changing the public origin is a move that requires new approvals. Manual client tokens are not bound to a resource and work on every accepted Host. Issuer identifiers, including their trailing slash, match metadata and final redirects exactly.

Codes expire after two minutes and are consumed transactionally. Access tokens expire after fifteen minutes. Refresh tokens expire after thirty days, rotate transactionally, cannot expand scopes, and retain spent hashes until expiry to detect replay. Reuse revokes the entire grant. Settings revocation invalidates both kinds immediately. Tokens/grants and owner browser sessions survive restart. Browser sessions persist only a token hash, CSRF value, and wall-clock expiry in SQLite. The HttpOnly, SameSite=Strict cookie and server expiry last one year and renew together on `/api/session` when the workspace opens; ordinary API requests only validate the session. Disconnecting a browser deletes its session and clears its cookie, so a replay fails. `/api/session` returns 401 without a valid cookie; it never creates a session. A session is created only by `POST /api/pair` with a one-time code (18 random bytes, ten minutes, single use, compared in constant time; the right code is compared first and always pairs; wrong guesses never spend it, and beyond ten wrong guesses a minute `/api/pair` answers 429 to slow a guesser down). The code is printed at startup and issued again by `mace pair` through `control.sock`, which only the owning OS account can open. Loopback reachability is therefore not owner authority: a local process of another account, or an agent that can only send HTTP requests, cannot obtain an owner session. A process that runs as the owner's account can read the data directory and is inside the trust boundary. Expired sessions are pruned on startup and at pairing. Every new OAuth connection still requires explicit consent. Fetch Metadata checks reject cross-site and same-site requests to browser APIs, in addition to exact Origin and Host validation. Expired ephemeral records are pruned during registration, authorization, and token issuance. OAuth request bodies are capped at 64 KiB. Registrations (256) and pending approvals (100, at most three per client, whose older ones make room first) are bounded: when full, the oldest clients without a grant and the oldest pending approvals are dropped, but never a client registered or an approval requested in the last five minutes, which may be in the middle of connecting; if only such entries remain, the new registration or approval is refused. `/register` and `/authorize` answer 429 `slow_down` beyond 120 requests a minute each, counted for the whole service: every local client shares the loopback address and every client behind a proxy shares the proxy's, so a per-address count would not separate clients. A client that floods these endpoints can still delay new OAuth connections while it goes on; manual tokens are not affected. Client names are untrusted display strings, stripped of control, bidi and zero-width characters, and callbacks are shown before approval.

This is a single-owner local authorization server. It does not add remote ingress, third-party sign-in, identity assertions, or client-metadata fetching. Current clients use DCR; CIMD-only clients require a future addition. Host/Origin enforcement and loopback binding remain in place.

The boundary maps each accepted `Host` to the one `Origin` a browser may send with it: `127.0.0.1`, `localhost`, and `[::1]` at the service port pair with `http://` and that host. `--public-origin` adds exactly one more pair, an `https://` DNS name (no IP literal, wildcard, path, query, fragment, or userinfo; port 443 is normalized away) for a trusted private reverse proxy such as `tailscale serve`. Cross-pairings (the public Host with an `http://` Origin, or a loopback Host with the public Origin) and every other Host are rejected, so DNS rebinding protection still holds. The MCP SDK's own Host/Origin check receives the same exact lists instead of its loopback default. The bind address stays loopback, uvicorn's `proxy_headers` stays off, and no `X-Forwarded-*` header is trusted. Fetch Metadata, CSRF, the Origin requirement for browser mutations, and pairing apply unchanged: pairing codes still come only from `control.sock`, so reaching the page is not owner authority. The session cookie is `Secure` on the public origin. Vault request pages keep the loopback origin because they open on the server's own desktop. MACE cannot verify that the proxy is private; a public tunnel such as Tailscale Funnel exposes the pairing page to the internet.

## Project scopes

`clients.projects` holds `NULL` (all projects, which includes later ones) or a JSON list of 1–200 project IDs. Manual tokens and OAuth grants share this column, and connections from before this feature keep `NULL`. Each request resolves the principal again, so a change in Settings applies to the next call and to tokens that are already issued. `authorize(principal, project, action)` checks the scope before the capability and answers `PROJECT_NOT_FOUND`, the same result as for an unknown ID: a scoped client cannot use the difference between 403 and 404 to find other projects. `list_projects` filters before pagination. MCP resources use the same path. Vault requests are owner-scoped and not project-scoped; each one still needs an unlock and explicit consent.

## Tags

`okf.normalize_tags` is the one definition of a tag's spelling, and `Store.publish`, which every service write goes through, applies it to each page it writes, including `extra` files from synthesis; bundle imports, which write through `_transaction` directly, apply it too. A page whose tags are already normalized is written byte for byte as given. A page may carry at most 64 tags of at most 64 characters each: page writes beyond that are refused with `VALIDATION_ERROR`, and imported or legacy pages are cut to the same limits. The idempotency hash of `create_page` is computed from the request as sent, so a retry still matches its receipt.

Browser API (owner session only):

- `GET /api/projects/{id}/tags` → `{"project_id", "tags": [{"name", "count"}], "types": [{"name", "count"}]}`, sorted by count (highest first), then name. Counts are pages, excluding generated indexes and logs; reference pages count.
- `GET /api/projects/{id}/pages` and `GET /api/projects/{id}/search` accept `tags` repeated (`?tags=a&tags=b`) in addition to the single `tag`; a page must carry all of them (at most 20). Filters are normalized before comparison.
- `GET /api/projects/{id}/tags/similar` → `{"project_id", "groups": [{"suggested", "tags": [{"name", "count"}], "reasons": ["hyphen" | "plural" | "spelling"]}]}`. Tags that are similar in pairs form one group; `suggested` is the most used spelling (then the shorter, then the first by name). Spelling allows an edit distance of 1 when the shorter tag has 5–8 characters, 2 from 9 characters, and none below 5; tags whose numbers differ never match.
- `POST /api/projects/{id}/tags/merge` with `{"source", "target"}` replaces `source` with `target` on every page that has it, removes the duplicate that this can create, and publishes one owner change, `Merge tag <source> into <target>`. Both names are normalized first; the target may be a new tag. It answers `TAG_NOT_FOUND` (404) when no page has the source tag, `VALIDATION_ERROR` when both name the same tag, and `FORBIDDEN` for an archived project. The result is the publication (`project_id`, `project_revision`, `pages`) with the normalized `source` and `target`. Protection is not changed. MCP has no merge tool; agents get the read-only `list_tags`.

The once-per-project normalization of existing pages runs at startup after recovery and the scan, and records completion in the SQLite `maintenance` table, so it never runs twice for a project; an archived project is skipped and normalized when it is unarchived. It publishes only the pages whose tags change, as one change with the actor `mace:system` and the message `Normalize tags`, and does not touch `mace.protected`.

## Graph

`GET /api/projects/{id}/graph?sources=0|1&around=<concept_id>&depth=1` (owner) and the MCP tool `get_graph` (read scope, same project scope check as every tool) call `Store.graph`. It reads only the index: the `pages` rows (title, description, tags and status through `json_extract`, and the derived `support`), the `edges` table that `_index_changes` keeps for every write, move, merge redirect and import, and the `retired` map that accepted merges record on their job. No page file is read per request. The answer is

```json
{"project_id": "…", "truncated": false,
 "nodes": [{"id": "concepts/ops/deploy", "kind": "page", "title": "Deploy", "folder": "concepts/ops",
            "tags": ["ops"], "evidence": "partial", "status": "stable", "summary": "…", "degree": 3},
           {"id": "references/src-…", "kind": "source", "source_id": "src-…", "title": "Guide", "folder": "references",
            "tags": [], "evidence": null, "degree": 1}],
 "edges": [{"source": "concepts/ops/deploy", "target": "concepts/gamma", "kind": "link"},
           {"source": "concepts/ops/deploy", "target": "references/src-…", "kind": "cites"}]}
```

Nodes are knowledge pages (`knowledge_page`: no generated `index`/`log`, references or assets). Edges are deduplicated page links without self-links or links to missing pages; a link to a page that a merge retired follows the merges' `retired` maps (chains included) to the kept page. With `sources=1`, each captured source cited by a page is one node (`references/<source_id>`, all versions together) with `cites` edges; page snapshots are not evidence and are left out. `around` keeps that page and those within `depth` (1–3) links in either direction (`PAGE_NOT_FOUND` for an unknown page). Above 5,000 nodes the best connected are kept, pages before sources, and `truncated` is true. The browser's Graph view loads `force-graph` (2D) and `3d-force-graph` (3D) with dynamic imports, so neither is in the main bundle; their injected `<style>` tags are refused by the page's CSP, so `style.css` carries the rules they need.

## Connections between projects

`src/mace/workspace.py` holds everything that spans projects; the per-project store and jobs stay as they were. SQLite carries it, never page files:

- `participants(project, since)`: the projects whose owner turned on **Connect with other projects** (`PATCH /api/projects/{id}` with `connected`). `Store.connected_projects()` leaves archived projects out. Every workspace query filters its rows through `Workspace.visible(principal)`: the connected, non-archived projects that the principal may read. A row with one side outside that set is dropped whole, so neither the other project's name, ID nor a count reaches the caller.
- `xlinks(project, source, target_project, target)`: the `mace://<project-id>/<concept-id>` links of every page, kept by `_index_changes` with the `edges` table. When a page moves (`Store.move`) or an accepted merge retires it (`Jobs._accept`, flushed after the project lock is released), `Store.redirect_cross_links` rewrites the links in the other projects, each under its own lock, as `mace:system`. `read_page` resolves them in `cross_links` (`linked`, or `outside` for a target that is missing, not connected or out of scope).
- `connections(id, a_project, a_page, b_project, b_page, relation, topic, status, data)`: proposed, accepted and rejected connections, side `a` being the smaller (project, page). Accepted connections form the topic index (`topics`, `get_topic`).
- `conflicts(id, topic, a_project, a_page, b_project, b_page, status, data)` and `topic_checks(key, fingerprint, at)`: contradictions with both claims, source dates, the suggestion and its rule, and the page revisions each topic was last compared at.
- `page_proposals(id, project, page, state, data)`: page changes from See also links and conflict resolutions that wait for the owner (protected pages, and every conflict update). Accepting one publishes through the normal page write path as `human:owner`, re-checking the base revision.
- `workspace_runs(id, state, data)`: Find connections runs (the last 20), executed by one worker task in the app's lifespan. A run calls the configured provider's `structured` with `ConnectionJudgments` (8 pairs a call, at most 120 pairs) and then `ConflictReport` (one call per changed topic). Cross-project calls never hold one project's lock while reading another.

`search` and `get_context` with `projects` (`"all"` or IDs) run without a project lock: the results of each visible connected project, labelled with `project_id` and `project_name`; `get_context` splits `max_tokens` equally between the projects (at least 512 tokens each, `project_id` first) and adds `conflicts`. The graph endpoint adds outlined external nodes (`id` `mace://<project>/<page>`, `external: true`) with `connection` and `conflict` edges for a connected project; `GET /api/workspace/graph` draws every visible connected project, colour by project in the UI. Owner endpoints: `/api/workspace/runs`, `/connections`, `/conflicts`, `/proposals`, `/topics`, `/graph`, and `GET /api/projects/{id}/connections?concept_id=` for the page panel. MCP: `list_connections`, `get_topic`, `list_conflicts` (read scope). Scheduled upkeep's `connections` option starts a run when the connected projects' fingerprints changed since the last scheduled one.

## Page history

`_index_changes` appends to `revisions` in the transaction that updates the index, for service publications, recovery replays, and external edits that a scan finds. A row holds the exact bytes, their SHA-256, the time, the actor (`human:owner`, `agent:<connection id>`, `external:filesystem`, or `mace:system` for MACE's own maintenance such as tag normalization), and the publication message. A deletion is a row without bytes. A replay does not add a second row, because a state equal to the newest row is skipped. The first change to a page from before this feature also stores the replaced content from the page cache, marked `unknown`. Generated `index.md`/`log.md` and immutable `references/` pages are not versioned.

Each page keeps at most 50 versions and 16 MiB (`MACE_PAGE_REVISIONS`, `MACE_REVISION_MIB`); the oldest go first and the newest always stays. A file above the 2 MiB page limit is recorded without bytes. History is local operational state: exports and imports do not carry it, and it is lost if `state.sqlite` is deleted. Only the owner's browser session can list, read, restore, or delete versions. Restore publishes the stored content through the normal page write, with the current revision as the base, as a new protected owner edit. An earlier version can hold content that the owner removed on purpose, such as a secret or injected instructions; **Delete earlier versions** removes those rows. This differs from the transaction-record history that commit `b17573f` removed: that one kept complete before/after images of each publication, with indexes, logs, and assets, and had no bound.

## Ingestion and trust

Jobs progress through queued, capturing, extracting, synthesizing, validating, publishing, and completed. Failure, cancellation, review, and waiting are explicit states. A job waits (`waiting`, with `waiting.reason` `review` and the blocking jobs and pages) when its validated proposal touches a page that another job holds in review, including a page that a pending merge retires; its reply is discarded, and resolving that review queues it again, so it is synthesized against the new page state. Jobs released together for overlapping pages run as one synthesis when their extracted sources fit the input budget: the oldest is the lead and lists the others in `combined_jobs`; they wait with `waiting.reason` `combined` and take the lead's outcome. A per-job `model` overrides the saved model of the selected provider for that run only (a context variable read by `Credentials.settings`), so budgets and the recorded `mace.model` follow it. Whole-project reruns are batches in SQLite (`batches`), whose progress is computed from their jobs. A job also records a `stage`: the state, except `selecting` while it chooses the related pages for its context inside `synthesizing`, with the time each stage started, the job's start time, and the configured model (see [Waiting items and job activity](#waiting-items-and-job-activity)). One job per project and at most two jobs across the service run concurrently. Provider retries are bounded by the SDK (two retries; one for a local server); source intake failures can be retried by the owner. Cancellation is checked before publication, including a cancel that arrives while the model call is running. Once a publication starts, it completes or recovers. Cancelling a lead cancels the jobs combined into it; only a failed lead releases them to run alone. A cancel of a job in review is the owner's discard: its undecided pages are rejected, so a partly accepted proposal ends `completed` with `review_outcome` `partial`; agents cannot cancel a job in review. Agents (any principal but the owner) may hold at most 20 queued, waiting or active jobs and add at most 200 MiB of input an hour (`MACE_AGENT_ACTIVE_JOBS`, `MACE_AGENT_INPUT_MIB_PER_HOUR`); beyond that, ingestion returns `LIMIT_EXCEEDED` with HTTP 429. At service start the staged original (`input.bin`) of a job completed more than seven days ago is deleted; captures, extractions and proposals stay.

The provider selected in Settings handles each request. OpenAI uses the official Responses API with schema-constrained output, `store=false`, and no conversation object. Anthropic uses the official Messages API at a fixed endpoint, streaming, with a JSON-schema output format; MACE checks the stop reason (refusal, output budget) before it parses the reply. A local server uses Chat Completions with a JSON-schema response format at the owner's URL (http or https; no credentials, query, or fragment). No provider gets tool permissions. Extracted sources and existing pages are explicitly untrusted data. Before synthesis, a small schema-constrained call shows the model the source and the wiki map (every page's ID, title, and description, up to 48,000 bytes) and asks which existing pages the source belongs with; it is skipped for wikis of four pages or fewer, and a failed selection falls back to search. Context is then filled with pages that already cite the source, the selected pages, and full-text search hits, up to the room the input budget leaves (16,000 to 160,000 bytes). Synthesis receives the wiki map too, so it can link to and avoid duplicating pages it cannot revise, and it places new pages in topic folders (`concepts/<topic>/<page>`). A proposal may also retire pages into a page it rewrites (`retired`: concept ID, `merged_into`, reason). Validation refuses a retirement of a page the model did not receive, into a page the proposal does not write, or that would drop one of the retired page's source IDs; any retirement forces review. Accepting deletes the retired pages and rewrites links to them in every other page (`Store.redirect_links`) in the same publication. A `suggest_merges` job ("Merge suggestions"; older jobs have kind `reorganise`), started by the owner or a write-capable agent, has no source: one call clusters overlapping pages from the wiki map, a second merges each cluster that fits the context budget, citing only sources already on those pages, and the result always goes to review. Before a page with uncited content enters a synthesis or a merge, `Store.snapshot_page` captures its body as a source of kind `page` (`references/<id>/<hash>.md` and `assets/<id>/<hash>.bin`, ID `src-` plus 24 hex digits of the digest of `page:<concept_id>`, with the page revision and the actor of that revision from page history); the job lists the snapshots it supplied (`snapshots`) so validation accepts citations of them, and the instructions tell the model to keep a page's facts cited to its snapshot instead of dropping them. An `improve` job, one per topic folder in an owner-confirmed batch (`scope: "improve"`), has no source either: it sends the folder's pages, the latest text of the sources they cite, their snapshots and the wiki map in one call, under `IMPROVE_INSTRUCTIONS`, with the usual `Proposal` schema, so renames are retirements and the existing redirects rewrite links; its proposal always goes to review. Indexes are never model output: every publication regenerates the root `index.md` and one plain-Markdown `index.md` per topic folder from page metadata, and removes the index of a folder that no longer holds pages. Proposals are constrained to concept paths with known citation IDs and keyed footnotes. No structural check establishes factual correctness; generated knowledge remains unverified. Contradictions can be attributed in the text or sent to review. Live-model synthesis quality remains a separate release gate.

Review decides units: each written page, and each merge (the kept page with the pages retired into it). Accepting units publishes them in one transaction checked against the model's base revisions; links redirected by an accepted merge move the bases of pages still waiting for a decision in the same proposal, since that change is MACE's own. A change request appends an owner note to the job; the providers add the notes to the system instructions under an "OWNER GUIDANCE" heading, never to the untrusted payload. A refresh is a job with `focus`: the page goes first into the context, the model is told to change only it, and validation keeps only the focus pages and the merges into them.

Only owner writing protects a page: a manual edit, or a reviewed proposal that the owner changed before accepting it. Accepting a proposal unchanged keeps the page's previous protection state. Agent writes through MCP never set or clear protection; frontmatter that claims it is ignored. Independently of the model's `needs_review` flag, the service sends a job to review when it changes an existing page whose sources are not all the job's own source. One hostile or mistaken document therefore cannot silently rewrite knowledge that other evidence supports. Imported verifications are assertions, not authenticated identity: import renames a MACE-issued record to `imported:mace/owner` and drops its fingerprint, since anyone can compute one. MACE-issued verification of a previous revision is removed when content changes; retained imported verifications are marked stale.

Only the owner's browser session verifies a page (`Store.verify_page`, or `mark_verified` when accepting a review). The record, `{by: mace/owner, at, content}`, is kept in the page's `verified` frontmatter, so exports carry it; `content` is a fingerprint of the frontmatter without `verified` and `mace`, plus the body (`okf.fingerprint`). The index stores each page's status (`verified`, `stale`, `unverified`) in a derived `pages.verification` column, computed from the Markdown at indexing, so listings and filters need no page bodies; a database without the column gains it at startup. `Store.write_page` and synthesis expire verification on every write (`okf.expire_verification`), whatever the incoming text claims, and an edit on disk no longer matches the fingerprint. The fingerprint counts tags in their normalized spelling, so the tag normalization in `Store.publish` (including on the verify write) leaves it unchanged. A move, the link redirects of a merge, and a tag merge carry a current record to the rewritten text (`okf.relinked`). Verification never sets or clears protection. Support is derived the same way into `pages.support` (`supported`, `partial`, `unsupported`; none for indexes, logs and source pages) and `pages.uncited`, by `okf.support` from the body and the project's snapshot source IDs: a citation counts when its label has a definition that does not name a snapshot. When a reference page makes a source ID a snapshot, pages that already cited it are counted again in the same index update. Captured source pages and indexes/logs are read-only through write interfaces.

Native adapters use Python document libraries rather than MarkItDown, which the draft identified as a candidate. No conversion code fetches embedded URLs. The converter is a separate process because the parsers (pypdf, pdfium, Pillow, Tesseract, Office readers) handle hostile bytes. Isolation covers network and files. macOS starts the converter through `/usr/bin/sandbox-exec` with a Seatbelt profile, inherited by OCR children, that denies network access, allows writes only to the temporary work directory, and denies reads of `/Users`, `/Volumes`, and the MACE data directory except for the interpreter and library paths that the converter needs. Paths are passed as profile parameters, not interpolated into the profile text. Linux applies a seccomp filter that denies socket operations, `io_uring`, `ptrace`, and cross-process memory calls, and a Landlock ruleset with the same file policy. Missing seccomp or `sandbox-exec` fails closed. Landlock is best effort: a kernel without it (before 5.13) still converts, and the job carries a warning that file confinement was absent. ZIP containers are inflated in bounded steps and a member that exceeds its declared size is rejected, so declared sizes cannot hide a decompression bomb. PDF pages are rendered for OCR at no more than 40 megapixels. Resource limits cap CPU and output on both platforms; Linux additionally caps address space at 1.5 GiB. macOS has no equivalent hard memory cap in this implementation. The parent enforces a five-minute wall-clock timeout. OCR streams PNG bytes to Tesseract's standard input, avoiding temporary image paths and their per-file size limit. Empty recognition is checked using actual document text, excluding generated page/frame headings. Inputs are treated as documents, never executable programs. The OS account remains the trust boundary; this is not a multi-user hostile-code hosting sandbox.

## Waiting items and job activity

Two owner-only browser endpoints feed the header status and the notification count. They read job rows from SQLite (without their page context), project names from `project.json`, vault requests from memory, and OAuth approvals from SQLite, so the browser can poll them every few seconds. Neither reads page files. Jobs of archived or removed projects are left out: nothing in them can run or be accepted. Each response carries a `version`, a short hash of its content without countdowns (`expires_in`, `expires_at`); it changes only when something changes state, so the browser can skip re-rendering.

`GET /api/waiting` lists everything that waits for the owner:

```json
{
  "reviews": [{
    "project_id": "…", "project_name": "Research", "job_id": "…", "title": "guide.pdf",
    "kind": "source",
    "created_at": "2026-12-19T10:00:00.000000Z", "updated_at": "2026-12-19T10:01:00.000000Z",
    "model": "gpt-5.4-mini",
    "pages": ["concepts/deployment"], "retired": [],
    "warnings": ["Model flagged contradictions or uncertainty for review."],
    "outdated": false, "outdated_pages": []
  }],
  "vault_requests": [{
    "id": "…", "client_id": "…", "client_label": "Claude Code", "purpose": "Fill visa form",
    "mode": "fields", "fields": ["passport_number"], "vault_id": null, "vault_name": null,
    "expires_in": 241, "expires_at": "2026-12-19T10:05:00.000000Z"
  }],
  "failed_jobs": [{
    "project_id": "…", "project_name": "Research", "job_id": "…", "title": "bad.pdf",
    "kind": "source", "created_at": "…", "updated_at": "…",
    "error": {"code": "VALIDATION_ERROR", "message": "…"}
  }],
  "agent_approvals": [{
    "client_id": "…", "client_name": "Codex", "requested_scopes": ["mace:read", "mace:write"],
    "expires_at": "…", "expires_in": 540
  }],
  "counts": {"reviews": 1, "vault_requests": 1, "failed_jobs": 1, "agent_approvals": 1},
  "total": 4,
  "version": "3f9a0c1b2d4e5f60"
}
```

- `reviews` are jobs in `needs_review`, newest first. `kind` is `source` for an ingested source and `suggest_merges` for merge suggestions (`reorganise` for merge-suggestion jobs created before the rename). `pages` are the pages the proposal writes and `retired` the pages a merge removes. `outdated` is true when one of those pages changed since the model saw it (`outdated_pages`), by the same check as the review screen; accepting such a proposal is refused until it is synthesized again. `model` is absent for jobs that ran before MACE recorded it.
- `vault_requests` are pending vault disclosures and imports, soonest to expire first. `id` opens the approval page as `/?vault_request=<id>`.
- `failed_jobs` are jobs that failed in the last seven days and that the owner has not dismissed, newest first. `POST /api/projects/{project_id}/jobs/{job_id}/dismiss` dismisses one (it returns the job with `dismissed_at`; only failed jobs can be dismissed, otherwise 409). Retrying a job clears its dismissal.
- `agent_approvals` are OAuth connections waiting for consent. MACE stores approval request IDs only as hashes, so this list cannot open an approval: the agent's login flow opened the approval page itself, and an abandoned one disappears when it expires after ten minutes.

`GET /api/jobs/active` lists running, queued, and waiting jobs across projects, in queue order:

```json
{
  "items": [{
    "project_id": "…", "project_name": "Research", "job_id": "…", "title": "guide.pdf",
    "kind": "source", "created_at": "…", "updated_at": "…",
    "state": "synthesizing", "stage": "selecting",
    "started_at": "…", "stage_started_at": "…", "model": "gpt-5.4-mini",
    "pages": null, "retired": null, "cancel_requested": false
  }],
  "counts": {"running": 1, "queued": 0, "waiting": 0, "needs_review": 1, "stages": {"selecting": 1}},
  "version": "…"
}
```

`state` is the job's lifecycle state. `stage` is one of `queued`, `capturing`, `extracting`, `selecting` (choosing related pages; for merge suggestions, grouping overlapping pages), `synthesizing`, `validating`, and `publishing`; it differs from `state` only while a job chooses related pages. A queued job has no `started_at`, `stage_started_at`, or `model`. `pages` and `retired` are `null` until the model's proposal exists, from `validating` on. A job that waits for the review of a page it touches (one pending change per page) has `state` and `stage` `waiting`, no `started_at`, `stage_started_at`, or `model`, and adds `waiting` (`reason`, and the blocking jobs and pages or the job it runs together with) and `waiting_reason`; `counts.waiting` counts these, apart from `running` and `queued`. `counts.needs_review` is the number of reviews, so the header can show "Synthesizing 2 · 1 queued · 1 in review" from this endpoint alone.

## Bounds

- Knowledge inputs: 50 MiB each, 20 per batch; HTTP batch/archive limit 256 MiB.
- Archives: 512 MiB expanded, 20,000 entries, no symlinks/traversal/duplicate paths/encryption.
- Document containers: 200 MiB expanded, 10,000 entries.
- PDF and image documents: 200 pages/frames.
- Extraction: 280 CPU seconds, 300 wall seconds, 1.5 GiB address space on Linux, and 8 MiB per output file. OCR image bytes travel through a pipe.
- Normalized text and synthesis input: budgets follow the selected model (`budgets.py`): input in byte-v1 tokens up to the context window minus the output budget and a 4,096 margin, and below any separate input limit; output up to the model's maximum. A byte count is never below a model's token count, so these budgets always fit. Sources are capped at the input budget minus the instructions, 16,000 bytes of reserved context and a 1,024-byte envelope, and at most 1,000,000 bytes; no silent truncation.
- URL retrieval: 60 seconds, five redirects, public HTTP(S) ports 80/443, validated numeric DNS destinations, no proxy environment. The host is checked in the form that the HTTP client connects to, after its IDNA mapping, so a full-width or other non-ASCII spelling of a private address is refused. Legacy numeric IPv4 spellings (`2130706433`, `127.1`, `0x7f.0.0.1`) are refused. A socket is opened only for a numeric public address. Public means outside the IANA special-purpose blocks for IPv4 and IPv6, multicast, and the deprecated site-local range. The blocks are listed in the code, because the answer of `ipaddress.is_global` for some of them depends on the Python release. A NAT64 address is also judged by the IPv4 address that it carries. Requests ask for uncompressed transfer; servers insisting on compression fail explicitly, avoiding decompression amplification.
- Page history: 50 versions and 16 MiB per concept page; connection scopes: 200 projects.
- Context: 512–32,000 byte-v1 tokens; stable compact JSON serialization, whole-section fallback, citations retained, explicit truncation. Up to 200 initial search matches/seeds and bounded link expansion; search pagination remains available for larger result sets. A search query holds at most 32,000 characters. A context query that cannot fit its budget is refused before the search. A search uses the first 30 different words of the query, and the same words rank the sections of a page that does not fit. The excerpt of a search result is about 40 words around the first of those words, cut from the stored text in one pass; the snippet function of FTS5 is not used, because its time grows with the square of the matches in a page.
- MCP: about 26.7 MiB plus metadata for base64-expanded document imports, supporting 20 MiB decoded files. A connection without `ingest`, `pages` or `vault` may send 1 MiB, because only a vault import carries a document. A larger MCP body gets a structured `LIMIT_EXCEEDED` with `limit_bytes`. The pairing request, which needs no session, is capped at 64 KiB. A declared `Content-Length` above the limit of its endpoint is refused before the body is read. A body without `Content-Length` is counted while it is read; above the limit the application sees the request end, and the client gets the same 413 answer.
- Vaults: at most 32 independently encrypted named vaults; each supports 20 MiB per file, 200 documents, and 64 MiB of encrypted data. Field disclosures are capped at 1 MiB of JSON. Full-file browser deliveries have a separate HTTP allowance for base64 expansion; MCP imports have a matching allowance. Pending imports and approved, uncollected responses share a 64 MiB aggregate JSON budget.

Source/converter limits are configurable through validated `MACE_*` environment variables (see README); synthesis budgets are configurable in Settings. Context scores use FTS title/tag weighting, an exact-title preference, deterministic tie-breaking, and link expansion among current concepts. Captured reference text and generated indexes/logs are excluded from automatic context selection and expansion; a source can still be requested with explicit seed pages or `read_source`. Context packs omit change hashes; `read_page` retains the current hash for conditional writes. Draft/deprecated pages are excluded by default.

## Named encrypted vaults and transient imports

Each [vault](vault.md) has independent browser-side encryption, passphrase and
recovery wrapping, and a ciphertext store outside project retrieval. Owner-visible
names are plaintext metadata. The legacy snapshot remains readable as Personal.
New vault snapshots contain `{name, envelope}` and use opaque filenames; each
write is atomic with SHA-256 optimistic concurrency. Renames/deletion use the same
revision protection. Each vault has its own in-memory approval epoch; locking or
mutating one vault preserves other vaults' disclosures. Disconnecting the browser
clears all uncollected disclosures.

Three MCP tools request access, request import, and collect one-time results.
Requests bind the requesting client, optional destination vault, purpose, scope,
and deadline. Tool responses contain no approval URL: a link that an agent shows
cannot be told apart from a look-alike page that collects the passphrase, so the
service shows the page itself. `Vault.opener` is set only by `mace serve`; it
starts `/usr/bin/open` (macOS) or `xdg-open` (Linux with a display, outside a
systemd unit) with the configured origin and the request ID, at most once each 10
seconds, and only while the `open_vault_requests` setting is on. The response does
not report whether a page opened. The workspace also lists pending requests
(sidebar count, banner, and the Vault request list), so a failed launch loses
nothing. A page that opens unasked is not proof of origin for the owner: an agent
with shell access on the same account can open tabs too, and that agent is inside
the OS-account trust boundary. A `vault_name` that matches no vault creates an
ordinary pending request, and only the owner sees the mismatch, so the tool is not
an oracle for vault names. Browser owner APIs validate the paired session, Origin,
Fetch Metadata, and CSRF.
Reading request details never approves access or consumes a result. Unlocking
happens locally and consent remains explicit. The approval page cancels only its
own in-progress delivery when hidden/closed; completed results survive closing.

For web imports, `POST /api/vault/extract-fields` accepts bounded in-memory base64
input, uses the existing isolated PDF/OCR/document converters, then requests
structured fields from the configured provider. At most two extractions run at
once. Conversion uses private temporary files, preferring memory-backed storage
on Linux; these are cleaned on completion, failure, or cancellation. Results are
not placed in knowledge jobs, wiki/FTS, or durable staging. The browser reviews
and edits the fields before encrypting and saving. Provider calls use the same
budgets and safe error handling as synthesis, with `store=false` and no tools.
An empty field result returns `FIELDS_NOT_FOUND`. Progress, field counts, and
errors appear beside the browser import controls. OCR failures expose safe stage
and reason codes, with raw engine stderr and document contents omitted. The
`scripts/check-ocr.py` diagnostic exercises PNG and scanned-PDF conversion using
generated samples without vault access or model calls.

For MCP imports, the calling agent provides extracted fields and file bytes to
`request_vault_import`. Bounded transient memory holds them while the owner opens
the approval page. An owner-only endpoint supplies the pending bytes to that page;
the agent cannot collect them through it. The browser encrypts locally, and one
locked server operation checks request state, vault binding, epochs, and revision,
then writes the encrypted snapshot and records a one-time import receipt. No
additional model call is made. Import payloads are dropped on decision, error,
expiry, revocation, or shutdown. Receipts contain no document or field data and
survive locking after successful import.

Disclosures likewise exist only in bounded process memory and are requester-bound,
single-use, and expiring. A five-second janitor runs even with ingestion workers
disabled. Errors are retained briefly after plaintext removal so MCP agents see
precise failures. Oversize, missing-field, decryption, and import failures reach
agents through structured MCP tool errors. Browser callbacks use fixed error codes,
never local exception messages. All vaults are excluded from ordinary knowledge
context, search, and project/OKF exports; operational data-directory backups include
the encrypted snapshots. Passphrases, recovery keys, and decrypted catalogs never
leave the browser. Explicit model extraction, incoming agent imports, and approved
disclosures are the plaintext transport exceptions.
