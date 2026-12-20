---
name: mace-reviews
description: Check what is waiting in the user's MACE knowledge base - proposals waiting for the owner's review, running or failed jobs, and the outcome of something sent earlier. Use when the user asks what is pending, whether a change or source went through, or why something did not appear in MACE.
---

# What is waiting in MACE

1. `list_reviews` for a project lists the proposals that wait for the owner: synthesis and merge jobs, and page edits, with their pages, who proposed them and whether they are outdated.
2. `list_jobs` lists recent jobs (filter by `state`, e.g. `failed`); `get_job` gives one job's stage, warnings, affected pages and error.
3. Summarise per project: what waits, since when, and what failed and why.

Only the owner accepts or discards proposals, in MACE's **Reviews** in the browser; you cannot. A proposal that waits for review cannot be cancelled with `cancel_job`; a job still queued can be, if this connection queued it.
