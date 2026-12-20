import { useState } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  Bot,
  ChevronDown,
  ChevronRight,
  Clock3,
  FileText,
  GitMerge,
  Inbox,
  SearchCheck,
  Sparkles,
} from "lucide-react";

type ReviewJob = {
  id: string;
  kind?: string;
  state: string;
  title: string;
  created_at?: string;
  updated_at?: string;
  pages?: string[];
  warnings?: string[];
  waiting_reason?: string;
  cancel_requested?: boolean;
};

const KIND: Record<string, { label: string; icon: React.ReactNode }> = {
  source: { label: "From a source", icon: <FileText size={18} /> },
  suggest_merges: { label: "Merge suggestions", icon: <GitMerge size={18} /> },
  reorganise: { label: "Merge suggestions", icon: <GitMerge size={18} /> },
  improve: { label: "Reorganise", icon: <Sparkles size={18} /> },
  find_evidence: { label: "Find evidence", icon: <SearchCheck size={18} /> },
  agent_edit: { label: "From an agent", icon: <Bot size={18} /> },
};

function when(iso?: string): string {
  if (!iso) return "";
  return new Date(iso).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

// Everything in a project that waits for the owner: proposals to review, and the jobs held
// behind them. Held jobs need nothing from the owner: when the proposal they wait for is
// decided, they are combined or synthesized again, and they leave this list by themselves.
export function Reviews({
  jobs,
  proposals,
  readOnly,
  busy,
  onReview,
  onDiscard,
  onOpenPage,
}: {
  jobs: ReviewJob[];
  // The bell's feed: what each proposal changes, read from the proposal itself.
  proposals: {
    job_id: string;
    pages: string[];
    retired: string[];
    outdated: boolean;
  }[];
  readOnly: boolean;
  busy: boolean;
  onReview: (jobId: string) => void;
  onDiscard: (jobId: string) => void;
  onOpenPage: (cid: string) => void;
}) {
  const [notesOpen, setNotesOpen] = useState<string[]>([]);
  const waiting = jobs.filter((j) => j.state === "needs_review");
  const held = jobs.filter((j) => j.state === "waiting");

  return (
    <section className="content reviews-view">
      <div className="page-heading">
        <div>
          <p className="eyebrow">YOU DECIDE</p>
          <h1>Reviews</h1>
          <p>
            Proposed changes waiting for you. Nothing here is published until
            you accept it.
          </p>
        </div>
      </div>

      {waiting.length === 0 ? (
        <div className="empty-state">
          <Inbox size={36} />
          <h2>Nothing waits for you.</h2>
          <p>
            When a change touches a page you edited or protected, it waits here
            for your review.
          </p>
        </div>
      ) : (
        <ul className="review-list" aria-label="Proposals waiting for review">
          {waiting.map((j) => {
            const kind = KIND[j.kind || "source"] || KIND.source;
            const notes = (j.warnings || []).filter(
              (w) => !w.startsWith("Review required:"),
            );
            const open = notesOpen.includes(j.id);
            const p = proposals.find((x) => x.job_id === j.id);
            // The pages the proposal writes; pages it folds into others are counted apart.
            const pages = p ? p.pages : j.pages || [];
            const folded = p ? p.retired.length : 0;
            return (
              <li key={j.id} className="review-card">
                <div className="review-card-icon" aria-hidden="true">
                  {kind.icon}
                </div>
                <div className="review-card-main">
                  <h2>{j.title}</h2>
                  <p className="review-card-meta">
                    {kind.label} · {when(j.updated_at || j.created_at)} ·{" "}
                    {pages.length === 1 ? "1 page" : `${pages.length} pages`}
                    {folded > 0 &&
                      ` · folds ${folded} page${folded === 1 ? "" : "s"} into others`}
                    {p?.outdated && (
                      <span className="pill outdated-pill">
                        Pages changed since
                      </span>
                    )}
                  </p>
                  {pages.length > 0 && (
                    <div className="review-card-pages">
                      {pages.slice(0, 6).map((cid) => (
                        <button
                          key={cid}
                          className="page-chip"
                          onClick={() => onOpenPage(cid)}
                        >
                          {cid.replace(/^concepts\//, "")}
                          <ArrowUpRight size={12} aria-hidden="true" />
                        </button>
                      ))}
                      {pages.length > 6 && (
                        <span className="muted small">
                          and {pages.length - 6} more
                        </span>
                      )}
                    </div>
                  )}
                  {notes.length > 0 && (
                    <>
                      <button
                        className="review-notes-toggle"
                        aria-expanded={open}
                        onClick={() =>
                          setNotesOpen(
                            open
                              ? notesOpen.filter((x) => x !== j.id)
                              : [...notesOpen, j.id],
                          )
                        }
                      >
                        {open ? (
                          <ChevronDown size={14} />
                        ) : (
                          <ChevronRight size={14} />
                        )}
                        {notes.length === 1
                          ? "1 note from the model"
                          : `${notes.length} notes from the model`}
                      </button>
                      {open && (
                        <ul className="review-notes">
                          {notes.map((w, i) => (
                            <li key={i}>
                              <AlertTriangle size={13} aria-hidden="true" />
                              <span>{w}</span>
                            </li>
                          ))}
                        </ul>
                      )}
                    </>
                  )}
                </div>
                <div className="review-card-actions">
                  <button className="primary" onClick={() => onReview(j.id)}>
                    Review changes
                  </button>
                  <button
                    disabled={busy || readOnly || j.cancel_requested}
                    onClick={() => onDiscard(j.id)}
                  >
                    Discard
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}

      {held.length > 0 && (
        <section className="held" aria-labelledby="held-title">
          <h2 id="held-title">
            <Clock3 size={16} aria-hidden="true" /> Held behind a review{" "}
            <span>{held.length}</span>
          </h2>
          <p className="muted small">
            These change the same pages as a proposal above. When you decide
            that proposal, they are combined or synthesized again; they come
            back here only if they still need you.
          </p>
          <ul>
            {held.map((j) => (
              <li key={j.id}>
                <strong>{j.title}</strong>
                {j.waiting_reason && (
                  <span className="muted small">{j.waiting_reason}</span>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
    </section>
  );
}
