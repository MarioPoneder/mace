import React, { useEffect, useMemo, useRef, useState } from "react";
import { Bot, Check, FileText, GitMerge, Trash2, X } from "lucide-react";
import { AgentText } from "./AgentAccess";
import { api } from "./api";
import {
  diffLines,
  diffStats,
  withContext,
  withoutSystemLines,
  type DiffLine,
} from "./diff";
import { useDialog } from "./useDialog";

export type ReviewItem = {
  concept_id: string;
  before: string;
  after: string;
  expected_revision: string | null;
  outdated?: boolean;
  unit?: string;
  decision?: "accept" | "reject" | null;
  retired?: boolean;
  merged_into?: string | null;
  // A deletion an agent proposed: the page goes, and links to it lead nowhere.
  deleted?: boolean;
  backlinks?: string[];
};
export type ReviewData = {
  project_id: string;
  job_id: string;
  title?: string;
  items: ReviewItem[];
  units?: {
    unit: string;
    kind: "page" | "merge" | "delete";
    concept_ids: string[];
    decision: "accept" | "reject" | null;
    // New pages of this proposal the page links to: they are accepted or rejected with it.
    needs?: string[];
    // The parts of a folder improved in parts that wrote this page, when more than one did.
    parts?: number[] | null;
  }[];
  pending?: string[];
  sources?: { job_id: string; source_id: string; title: string }[];
  change_requests?: { note: string; at?: string; by?: string }[];
  warnings: string[];
  outdated: string[];
  kind?: string;
  // An agent's page change: who proposed it, what, and the reason it gave (unverified).
  agent_change?: {
    action: "create" | "update" | "move" | "delete" | "deprecate";
    concept_id: string;
    new_concept_id?: string;
    reason?: string;
    label?: string;
  };
};

function DiffView({
  lines,
  split,
  hidden = 0,
}: {
  lines: DiffLine[];
  split: boolean;
  hidden?: number;
}) {
  const [all, setAll] = useState(false);
  const shown = all ? lines : withContext(lines);
  // Number columns as wide as the largest line number, not a fixed width.
  const digits = String(
    lines.reduce((n, l) => Math.max(n, l.old ?? 0, l.new ?? 0), 1),
  ).length;
  const ln = { width: `calc(${digits}ch + 20px)` };
  const note =
    hidden > 0 ? (
      <p className="diff-note muted small">
        {hidden} line{hidden === 1 ? "" : "s"} of MACE bookkeeping in the
        frontmatter hidden.
      </p>
    ) : null;
  const gapButton = (n: number) => (
    <button className="gap-button" onClick={() => setAll(true)}>
      Show {n} unchanged line{n === 1 ? "" : "s"}
    </button>
  );
  if (!lines.some((l) => l.kind !== "same"))
    return (
      <>
        <p className="muted small diff-empty">No changes to the text.</p>
        {note}
      </>
    );
  if (!split)
    return (
      <>
        <table className="diff-table" aria-label="Changes">
          <colgroup>
            <col style={ln} />
            <col style={ln} />
            <col />
          </colgroup>
          <tbody>
            {shown.map((l, i) =>
              "gap" in l ? (
                <tr className="diff-gap" key={i}>
                  <td colSpan={3}>{gapButton(l.gap)}</td>
                </tr>
              ) : (
                <tr className={"diff-" + l.kind} key={i}>
                  <td className="ln">{l.old ?? ""}</td>
                  <td className="ln">{l.new ?? ""}</td>
                  <td className="code">
                    <span className="sign" aria-hidden="true">
                      {l.kind === "add" ? "+" : l.kind === "del" ? "−" : " "}
                    </span>
                    <span className="sr-only">
                      {l.kind === "add"
                        ? "Added: "
                        : l.kind === "del"
                          ? "Removed: "
                          : ""}
                    </span>
                    {l.text}
                  </td>
                </tr>
              ),
            )}
          </tbody>
        </table>
        {note}
      </>
    );
  // Split view: pair removed and added lines side by side.
  const rows: { left?: DiffLine; right?: DiffLine; gap?: number }[] = [];
  let dels: DiffLine[] = [];
  let adds: DiffLine[] = [];
  const flush = () => {
    for (let k = 0; k < Math.max(dels.length, adds.length); k++)
      rows.push({ left: dels[k], right: adds[k] });
    dels = [];
    adds = [];
  };
  for (const l of shown) {
    if ("gap" in l) {
      flush();
      rows.push({ gap: l.gap });
    } else if (l.kind === "del") dels.push(l);
    else if (l.kind === "add") adds.push(l);
    else {
      flush();
      rows.push({ left: l, right: l });
    }
  }
  flush();
  return (
    <>
      <table className="diff-table split" aria-label="Changes side by side">
        <colgroup>
          <col style={ln} />
          <col />
          <col style={ln} />
          <col />
        </colgroup>
        <tbody>
          {rows.map((r, i) =>
            r.gap !== undefined ? (
              <tr className="diff-gap" key={i}>
                <td colSpan={4}>{gapButton(r.gap)}</td>
              </tr>
            ) : (
              <tr key={i}>
                <td className="ln">{r.left?.old ?? ""}</td>
                <td
                  className={
                    "code " + (r.left ? "diff-" + r.left.kind : "diff-none")
                  }
                >
                  {r.left && r.left.kind === "del" && (
                    <span className="sr-only">Removed: </span>
                  )}
                  {r.left?.text}
                </td>
                <td className="ln">{r.right?.new ?? ""}</td>
                <td
                  className={
                    "code " + (r.right ? "diff-" + r.right.kind : "diff-none")
                  }
                >
                  {r.right && r.right.kind === "add" && (
                    <span className="sr-only">Added: </span>
                  )}
                  {r.right?.text}
                </td>
              </tr>
            ),
          )}
        </tbody>
      </table>
      {note}
    </>
  );
}

// A review laid out like a pull request: notes and sources on one tab, every changed page as
// a diff on the other, decided page by page or all at once.
export function Review({
  review,
  prefix,
  readOnly,
  protectedPages,
  render,
  onClose,
  onDone,
  onReload,
}: {
  review: ReviewData;
  prefix: string;
  readOnly: boolean;
  protectedPages: Set<string>;
  render: (markdown: string, cid: string) => React.ReactNode;
  onClose: () => void;
  onDone: (message: string) => Promise<void>;
  onReload: () => Promise<void>;
}) {
  const [tab, setTab] = useState<"files" | "conversation">("files");
  const [split, setSplit] = useState(false);
  // Side by side needs room: on a narrow screen the diff is always unified.
  const [wide, setWide] = useState(
    () => window.matchMedia?.("(min-width: 900px)").matches ?? true,
  );
  useEffect(() => {
    const query = window.matchMedia?.("(min-width: 900px)");
    if (!query) return;
    const change = () => setWide(query.matches);
    query.addEventListener("change", change);
    return () => query.removeEventListener("change", change);
  }, []);
  const [viewed, setViewed] = useState<Record<string, boolean>>({});
  const [mode, setMode] = useState<Record<string, "diff" | "preview" | "edit">>(
    {},
  );
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [note, setNote] = useState("");
  const [markVerified, setMarkVerified] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const perPage = !!review.units;
  // An agent's change has no model behind it: it is accepted, edited or rejected, never synthesized again.
  const agent = review.kind === "agent_edit" ? review.agent_change : undefined;
  const base = prefix + "/jobs/" + review.job_id;
  // Typed work that closing would lose: edited proposals or a change request note.
  const unsaved = Object.keys(edits).length > 0 || note.trim() !== "";
  function close() {
    if (busy) return;
    if (
      unsaved &&
      !window.confirm("Close the review and discard your edits and note?")
    )
      return;
    onClose();
  }
  const dialog = useDialog<HTMLElement>(close);
  // Diffs are the slow part: keep each unit's until its text changes.
  const diffs = useRef(
    new Map<string, { before: string; after: string; lines: DiffLine[] }>(),
  );
  const tabIds = {
    conversation: "review-tab-notes",
    files: "review-tab-pages",
  };

  // One card per unit: a page, or a merge (the kept page plus the pages it retires).
  const units = useMemo(() => {
    const list =
      review.units ??
      review.items
        .filter((i) => !i.retired)
        .map((i) => ({
          unit: i.concept_id,
          kind: review.items.some((r) => r.merged_into === i.concept_id)
            ? ("merge" as const)
            : ("page" as const),
          concept_ids: [
            i.concept_id,
            ...review.items
              .filter((r) => r.merged_into === i.concept_id)
              .map((r) => r.concept_id),
          ],
          decision: null,
          needs: [] as string[],
          parts: null as number[] | null,
        }));
    return list.map((u) => {
      const kept =
        review.items.find((i) => i.concept_id === u.unit && !i.retired) ??
        review.items.find((i) => u.concept_ids.includes(i.concept_id))!;
      const retired = review.items.filter(
        (i) => i.retired && u.concept_ids.includes(i.concept_id),
      );
      const after = edits[u.unit] ?? kept.after;
      // A page that only moves or is renamed is new under its new ID: compare it with the page
      // it replaces, so the diff shows what changed instead of every line as added.
      const movedFrom =
        !kept.retired && !kept.before && retired.length === 1
          ? retired[0]
          : null;
      const before = movedFrom ? movedFrom.before : kept.before;
      let lines: DiffLine[] = [];
      if (!kept.retired) {
        const cached = diffs.current.get(u.unit);
        if (cached && cached.before === before && cached.after === after)
          lines = cached.lines;
        else {
          lines = diffLines(before, after);
          diffs.current.set(u.unit, { before, after, lines });
        }
      }
      const shown = withoutSystemLines(lines, before, after);
      // Every other page this unit retires is a deletion: its whole text, removed.
      const folded = retired
        .filter((r) => r !== movedFrom)
        .map((r) => {
          const gone = withoutSystemLines(
            diffLines(r.before, ""),
            r.before,
            "",
          );
          return {
            ...r,
            lines: gone.lines,
            hidden: gone.hidden,
            stats: diffStats(gone.lines),
          };
        });
      const stats = diffStats(shown.lines);
      for (const f of folded) {
        stats.added += f.stats.added;
        stats.removed += f.stats.removed;
      }
      return {
        ...u,
        kept,
        retired,
        movedFrom,
        folded,
        after,
        lines: shown.lines,
        hidden: shown.hidden,
        stats,
      };
    });
  }, [review, edits]);
  const totals = units.reduce(
    (t, u) => ({
      added: t.added + u.stats.added,
      removed: t.removed + u.stats.removed,
    }),
    { added: 0, removed: 0 },
  );
  const pending = units.filter((u) => !u.decision);
  const outdated = new Set(review.outdated);

  async function act(f: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await f();
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  async function decide(
    list: {
      concept_id: string;
      decision: "accept" | "reject";
      markdown?: string;
    }[],
  ) {
    const job: any = await api(base + "/review/pages", "POST", {
      decisions: list.map((d) =>
        d.decision === "accept" ? { ...d, mark_verified: markVerified } : d,
      ),
    });
    if (job.state && job.state !== "needs_review")
      await onDone(
        job.state === "published" || job.state === "completed"
          ? "Reviewed changes published."
          : "Review finished.",
      );
    else await onReload();
  }
  async function acceptAll() {
    await api(base + "/review", "POST", {
      accept: true,
      ...(markVerified ? { mark_verified: true } : {}),
      expected_revisions: Object.fromEntries(
        review.items.map((i) => [i.concept_id, i.expected_revision]),
      ),
      edited_pages: Object.fromEntries(
        units
          .filter((u) => !u.kept.retired)
          .map((u) => [u.kept.concept_id, u.after]),
      ),
    });
    await onDone("Reviewed changes published.");
  }

  return (
    <div className="modal-backdrop">
      <section
        className="modal review-modal"
        ref={dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby="review-title"
      >
        <button
          className="close"
          aria-label="Close review"
          disabled={busy}
          onClick={close}
        >
          <X size={20} />
        </button>
        <p className="eyebrow">REVIEW</p>
        <h2 id="review-title">Review proposed changes</h2>
        <p className="review-summary review-stats">
          {review.title ? <strong>{review.title}</strong> : null}
          {review.title ? " · " : ""}
          {units.length} page{units.length === 1 ? "" : "s"} ·{" "}
          <span className="added">+{totals.added}</span>{" "}
          <span className="removed">−{totals.removed}</span>
          {perPage && pending.length < units.length
            ? ` · ${units.length - pending.length} of ${units.length} decided`
            : ""}
        </p>
        {error && (
          <div className="banner error" role="alert">
            {error}
          </div>
        )}
        {agent && (
          <div className="agent-change">
            <Bot size={16} strokeWidth={1.75} aria-hidden="true" />
            <span>
              Proposed by <strong>{agent.label}</strong>, an agent connection.
              Its text is untrusted: read it before you accept.
            </span>
          </div>
        )}
        {review.outdated.length > 0 && agent && (
          <div className="banner error" role="alert">
            <p>
              This change is based on an older version of{" "}
              {review.outdated.join(", ")}. Accepting it would undo the changes
              made since: reject it, and ask the agent to propose it again.
            </p>
          </div>
        )}
        {review.outdated.length > 0 && !agent && (
          <div className="banner error" role="alert">
            <p>
              This proposal is based on an older version of{" "}
              {review.outdated.join(", ")}. Accepting it would undo the changes
              made since, so synthesize it again against the current pages.
            </p>
            <button
              className="primary"
              disabled={busy || readOnly}
              onClick={() =>
                void act(async () => {
                  await api(base + "/retry", "POST");
                  await onDone(
                    "Synthesizing again against the current pages. The new proposal will wait for your review.",
                  );
                })
              }
            >
              Synthesize again
            </button>
          </div>
        )}
        <div
          className="tabs"
          role="tablist"
          aria-label="Review sections"
          onKeyDown={(e) => {
            if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key))
              return;
            e.preventDefault();
            const next =
              e.key === "Home"
                ? "conversation"
                : e.key === "End"
                  ? "files"
                  : tab === "files"
                    ? "conversation"
                    : "files";
            setTab(next);
            document.getElementById(tabIds[next])?.focus();
          }}
        >
          <button
            role="tab"
            id={tabIds.conversation}
            aria-controls="review-panel-notes"
            aria-selected={tab === "conversation"}
            tabIndex={tab === "conversation" ? 0 : -1}
            onClick={() => setTab("conversation")}
          >
            Notes and sources
            {review.warnings.length > 0 && (
              <span className="tab-count">{review.warnings.length}</span>
            )}
          </button>
          <button
            role="tab"
            id={tabIds.files}
            aria-controls="review-panel-pages"
            aria-selected={tab === "files"}
            tabIndex={tab === "files" ? 0 : -1}
            onClick={() => setTab("files")}
          >
            Pages changed <span className="tab-count">{units.length}</span>
          </button>
        </div>

        {tab === "conversation" ? (
          <div
            className="review-conversation"
            role="tabpanel"
            id="review-panel-notes"
            aria-labelledby={tabIds.conversation}
          >
            {agent?.reason && (
              <AgentText
                label="Reason given by the agent"
                text={agent.reason}
              />
            )}
            <h3>{agent ? "Notes" : "What the model noted"}</h3>
            {review.warnings.length === 0 && (
              <p className="muted">No warnings or contradictions.</p>
            )}
            <ul className="review-notes">
              {review.warnings.map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
            {review.sources && review.sources.length > 0 && (
              <>
                <h3>Sources</h3>
                <ul className="review-notes">
                  {review.sources.map((s) => (
                    <li key={s.job_id}>
                      <FileText
                        size={14}
                        strokeWidth={1.75}
                        aria-hidden="true"
                      />{" "}
                      {s.title}{" "}
                      <span className="popover-meta">{s.source_id}</span>
                    </li>
                  ))}
                </ul>
              </>
            )}
            {(review.change_requests?.length ?? 0) > 0 && (
              <>
                <h3>Your earlier requests</h3>
                <ul className="review-notes">
                  {review.change_requests!.map((c, i) => (
                    <li key={i}>{c.note}</li>
                  ))}
                </ul>
              </>
            )}
            {perPage && !agent && (
              <form
                className="request-changes"
                onSubmit={(e) => {
                  e.preventDefault();
                  void act(async () => {
                    await api(base + "/request-changes", "POST", { note });
                    await onDone(
                      "Synthesizing again with your note. The new proposal will wait for your review.",
                    );
                  });
                }}
              >
                <label>
                  Request changes
                  <textarea
                    rows={3}
                    maxLength={4000}
                    value={note}
                    placeholder="Tell the model what to change, e.g. keep the existing section on rollbacks."
                    onChange={(e) => setNote(e.target.value)}
                  />
                </label>
                <button disabled={busy || readOnly || !note.trim()}>
                  Request changes
                </button>
              </form>
            )}
          </div>
        ) : (
          <div
            role="tabpanel"
            id="review-panel-pages"
            aria-labelledby={tabIds.files}
          >
            <div className="review-toolbar">
              {wide && (
                <div
                  className="segmented"
                  role="group"
                  aria-label="Diff layout"
                >
                  <button aria-pressed={!split} onClick={() => setSplit(false)}>
                    Unified
                  </button>
                  <button aria-pressed={split} onClick={() => setSplit(true)}>
                    Split
                  </button>
                </div>
              )}
              <span className="muted small">
                {Object.values(viewed).filter(Boolean).length} of {units.length}{" "}
                viewed
              </span>
            </div>
            {units.map((u) => {
              const m = mode[u.unit] ?? "diff";
              const isNew = !u.kept.before;
              const decided = u.decision;
              return (
                <article
                  className={"review-file" + (decided ? " decided" : "")}
                  key={u.unit}
                  aria-label={u.unit}
                >
                  <header className="review-file-header">
                    <label className="viewed">
                      <input
                        type="checkbox"
                        checked={!!viewed[u.unit]}
                        onChange={(e) =>
                          setViewed({ ...viewed, [u.unit]: e.target.checked })
                        }
                      />
                      <span aria-hidden="true">Viewed</span>
                      <span className="sr-only"> {u.unit}</span>
                    </label>
                    {u.kind === "merge" ? (
                      <GitMerge
                        size={15}
                        strokeWidth={1.75}
                        aria-hidden="true"
                      />
                    ) : u.kind === "delete" ? (
                      <Trash2 size={15} strokeWidth={1.75} aria-hidden="true" />
                    ) : (
                      <FileText
                        size={15}
                        strokeWidth={1.75}
                        aria-hidden="true"
                      />
                    )}
                    <code>{u.unit}</code>
                    <span className="added">+{u.stats.added}</span>
                    <span className="removed">−{u.stats.removed}</span>
                    {u.movedFrom ? (
                      <span className="pill" title={u.movedFrom.concept_id}>
                        Moved from {u.movedFrom.concept_id}
                      </span>
                    ) : u.kind === "delete" ? (
                      <span className="pill pill-removed">Delete page</span>
                    ) : (
                      isNew && <span className="pill">New page</span>
                    )}
                    {u.folded.length > 0 && u.kind !== "delete" && (
                      <span className="pill pill-removed">
                        Folds in {u.folded.length} page
                        {u.folded.length === 1 ? "" : "s"}
                      </span>
                    )}
                    {u.parts && (
                      <span
                        className="pill"
                        title="Several parts of this run wrote this page; the later part saw the earlier version, and its version is proposed"
                      >
                        Written by parts {u.parts!.join(" and ")}
                      </span>
                    )}
                    {!decided && (u.needs?.length ?? 0) > 0 && (
                      <span
                        className="pill"
                        title="This page links to new pages of this proposal: accepting it accepts them too, and rejecting them rejects it"
                      >
                        Goes with {u.needs!.join(", ")}
                      </span>
                    )}
                    {protectedPages.has(u.unit) && (
                      <span
                        className="pill"
                        title="You edited this page, so changes to it wait for you"
                      >
                        Protected · you edited it
                      </span>
                    )}
                    {u.concept_ids.some((c) => outdated.has(c)) && (
                      <span className="pill outdated">
                        Based on an older version
                      </span>
                    )}
                    {decided && (
                      <span className={"decision " + decided}>
                        {decided === "accept" ? "Accepted" : "Rejected"}
                      </span>
                    )}
                    <span className="review-file-actions">
                      {!decided && !u.kept.retired && (
                        <div
                          className="segmented"
                          role="group"
                          aria-label={"View " + u.unit}
                        >
                          {(["diff", "preview", "edit"] as const).map((v) => (
                            <button
                              key={v}
                              aria-pressed={m === v}
                              onClick={() => setMode({ ...mode, [u.unit]: v })}
                            >
                              {v === "diff"
                                ? "Changes"
                                : v === "preview"
                                  ? "Preview"
                                  : "Edit"}
                            </button>
                          ))}
                        </div>
                      )}
                      {perPage && !decided && (
                        <>
                          <button
                            disabled={busy || readOnly}
                            onClick={() =>
                              void act(() =>
                                decide([
                                  { concept_id: u.unit, decision: "reject" },
                                ]),
                              )
                            }
                          >
                            Reject
                          </button>
                          <button
                            className="primary"
                            disabled={
                              busy ||
                              readOnly ||
                              u.concept_ids.some((c) => outdated.has(c))
                            }
                            onClick={() =>
                              void act(() =>
                                decide([
                                  {
                                    concept_id: u.unit,
                                    decision: "accept",
                                    ...(edits[u.unit] !== undefined
                                      ? { markdown: edits[u.unit] }
                                      : {}),
                                  },
                                ]),
                              )
                            }
                          >
                            <Check size={14} /> Accept
                            {edits[u.unit] !== undefined ? " edited" : ""}
                          </button>
                        </>
                      )}
                    </span>
                  </header>
                  {!viewed[u.unit] && !decided && (
                    <div className="review-file-body">
                      {m === "diff" && u.kind !== "delete" && (
                        <DiffView
                          lines={u.lines}
                          split={split && wide}
                          hidden={u.hidden}
                        />
                      )}
                      {m === "preview" && (
                        <div className="review-preview">
                          {render(u.after, u.unit)}
                        </div>
                      )}
                      {m === "edit" && (
                        <label className="review-edit">
                          Proposed Markdown
                          <textarea
                            rows={16}
                            value={u.after}
                            onChange={(e) =>
                              setEdits({ ...edits, [u.unit]: e.target.value })
                            }
                          />
                        </label>
                      )}
                      {u.folded.map((r) => (
                        <section
                          className="review-deleted"
                          key={r.concept_id}
                          aria-label={"Deleted: " + r.concept_id}
                        >
                          <header>
                            <Trash2 size={14} aria-hidden="true" />
                            <code>{r.concept_id}</code>
                            <span className="removed">−{r.stats.removed}</span>
                            {r.deleted ? (
                              <span className="muted small">
                                Deleted.{" "}
                                {r.backlinks?.length
                                  ? `${r.backlinks.length} page${r.backlinks.length === 1 ? " links" : "s link"} to it: ${r.backlinks.join(", ")}. Those links will lead nowhere.`
                                  : "No page links to it."}
                              </span>
                            ) : (
                              <span className="muted small">
                                Deleted: folded into <code>{u.unit}</code>;
                                links to it will point there.
                              </span>
                            )}
                          </header>
                          <DiffView
                            lines={r.lines}
                            split={false}
                            hidden={r.hidden}
                          />
                        </section>
                      ))}
                      {u.movedFrom && (
                        <p className="muted small review-moved-note">
                          <code>{u.movedFrom.concept_id}</code> is replaced by{" "}
                          <code>{u.unit}</code>; links to it will point there.
                        </p>
                      )}
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}

        <footer className="review-footer">
          <button
            disabled={busy || readOnly}
            onClick={() =>
              void act(async () => {
                if (perPage && pending.length < units.length)
                  await decide(
                    pending.map((u) => ({
                      concept_id: u.unit,
                      decision: "reject" as const,
                    })),
                  );
                else {
                  if (
                    !window.confirm(
                      "Reject every change in this proposal? Nothing is published.",
                    )
                  )
                    return;
                  await api(base + "/review", "POST", { accept: false });
                  await onDone("Change set rejected.");
                }
              })
            }
          >
            {perPage && pending.length < units.length
              ? "Reject the rest"
              : "Reject change set"}
          </button>
          <label className="review-verify">
            <input
              type="checkbox"
              checked={markVerified}
              onChange={(e) => setMarkVerified(e.target.checked)}
            />
            Also mark accepted pages as verified
          </label>
          <button
            className="primary"
            disabled={busy || readOnly || review.outdated.length > 0}
            onClick={() =>
              void act(async () => {
                if (perPage && pending.length < units.length)
                  await decide(
                    pending.map((u) => ({
                      concept_id: u.unit,
                      decision: "accept" as const,
                      ...(edits[u.unit] !== undefined
                        ? { markdown: edits[u.unit] }
                        : {}),
                    })),
                  );
                else await acceptAll();
              })
            }
          >
            {perPage && pending.length < units.length
              ? "Accept the rest"
              : "Accept reviewed changes"}
          </button>
        </footer>
      </section>
    </div>
  );
}
