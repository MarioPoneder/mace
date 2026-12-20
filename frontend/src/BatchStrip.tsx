import { useEffect, useState } from "react";
import { api } from "./api";
import { folderName } from "./WikiHealth";

export type Batch = {
  id: string;
  scope: string;
  model: string | null;
  folders?: string[];
  // A Find evidence run for one page: that page's title.
  page_title?: string | null;
  // "schedule" when the scheduled upkeep in Settings started the run.
  trigger?: string;
  created_at: string;
  state: "running" | "finished" | "cancelled";
  progress: {
    total: number;
    finished: number;
    queued?: number;
    running?: number;
    in_review: number;
    done: number;
    failed: number;
    waiting: number;
    // Folders improved in parts that are still working: one job each, on part `part` of `parts`.
    groups?: {
      job_id: string;
      folder: string;
      part: number;
      parts: number;
      stage: string;
    }[];
  };
};

function label(b: Batch): string {
  if (b.trigger === "schedule")
    return b.scope === "improve"
      ? "Scheduled · Reorganise"
      : "Scheduled · Duplicate check";
  if (b.scope === "suggest_merges") return "Duplicate check";
  if (b.scope === "find_evidence")
    return (
      "Find evidence · " +
      (b.page_title ||
        (b.folders?.length
          ? [...new Set(b.folders.map(folderName))].join(", ")
          : "all folders"))
    );
  if (b.scope === "improve")
    return (
      "Reorganise" +
      (b.folders?.length
        ? " · " + [...new Set(b.folders.map(folderName))].join(", ")
        : "")
    );
  return b.scope === "failed"
    ? "Retry failed sources"
    : "Rebuild from all sources";
}

// A folder improved in parts is one job; its progress is the part it is on.
function partText(g: NonNullable<Batch["progress"]["groups"]>[number]) {
  return `${folderName(g.folder)} · part ${g.part} of ${g.parts}`;
}

// What a run is doing now, in words: a running model call can take minutes.
function counts(b: Batch): string {
  const p = b.progress;
  const parts = [];
  // With several folders, the one working in parts says which part it is on.
  if (p.groups?.length && (b.folders?.length ?? 0) > 1)
    parts.push(...p.groups.map(partText));
  if (p.running) parts.push(`${p.running} working`);
  if (p.queued) parts.push(`${p.queued} queued`);
  if (p.waiting) parts.push(`${p.waiting} waiting`);
  if (p.in_review) parts.push(`${p.in_review} in review`);
  if (p.done) parts.push(`${p.done} published`);
  if (p.failed) parts.push(`${p.failed} failed`);
  return parts.join(" · ") || "Starting";
}

// Finished runs with failures the owner has put away, by batch ID, in this browser.
const DISMISSED = "mace-dismissed-runs";
function dismissedRuns(): string[] {
  try {
    return JSON.parse(localStorage.getItem(DISMISSED) || "[]");
  } catch {
    return [];
  }
}
function dismissRun(id: string) {
  try {
    localStorage.setItem(
      DISMISSED,
      JSON.stringify([id, ...dismissedRuns()].slice(0, 100)),
    );
  } catch {
    // Storage refused: the run stays hidden until reload.
  }
}

// Whole-project runs still working, above the ingestion activity list. A finished run
// leaves the strip (its proposals wait in Reviews), unless something in it failed: it
// stays, with its failed count, until the failures are retried or the run is dismissed.
// It polls while a run is running and the tab is visible; `version` reloads it after a change.
export function BatchStrip({
  prefix,
  version,
  readOnly,
  onError,
}: {
  prefix: string;
  version: unknown;
  readOnly: boolean;
  onError: (message: string) => void;
}) {
  const [batches, setBatches] = useState<Batch[]>([]);
  const [cancelling, setCancelling] = useState<string | null>(null);
  const [dismissed, setDismissed] = useState<string[]>(dismissedRuns);
  async function load() {
    try {
      setBatches((await api<{ items: Batch[] }>(prefix + "/batches")).items);
    } catch {
      // An older service or a failed poll leaves the strip as it was.
    }
  }
  useEffect(() => {
    void load();
  }, [prefix, version]);
  const running = batches.some((b) => b.state === "running");
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => {
      if (!document.hidden) void load();
    }, 2000);
    return () => clearInterval(t);
  }, [prefix, running]);

  const shown = batches
    .filter(
      (b) =>
        b.state === "running" ||
        (b.progress.failed > 0 && !dismissed.includes(b.id)),
    )
    .slice(0, 3);
  if (!shown.length) return null;
  return (
    <ul className="batch-strip" aria-label="Project runs">
      {shown.map((b) => {
        const p = b.progress;
        const groups = p.groups ?? [];
        // One folder working in parts reads as one run: "Reorganise · Ops · part 3 of 5".
        const name =
          label(b) +
          (groups.length === 1 && (b.folders?.length ?? 0) <= 1
            ? ` · part ${groups[0].part} of ${groups[0].parts}`
            : "");
        // Parts count as steps of the run, so the bar moves part by part.
        const total = p.total + groups.reduce((n, g) => n + g.parts - 1, 0);
        const finished =
          p.finished + groups.reduce((n, g) => n + g.part - 1, 0);
        return (
          <li key={b.id} className={"batch " + b.state}>
            <div className="batch-main">
              <div className="batch-title">
                <strong>{name}</strong>
                <span className="mono-label">
                  {b.state === "running"
                    ? `${finished} of ${total}`
                    : b.state === "cancelled"
                      ? "Cancelled"
                      : "Finished"}
                </span>
              </div>
              <progress
                max={total || 1}
                // While nothing has finished yet, the bar moves instead of sitting empty.
                value={
                  b.state !== "running"
                    ? total || 1
                    : finished || (p.running ? undefined : 0)
                }
                aria-label={name + " progress"}
              />
              <span className="batch-counts small">
                {counts(b)}
                {b.state === "running" && !!p.running && (
                  <span className="muted">
                    {" "}
                    — a model call can take several minutes.
                  </span>
                )}
              </span>
            </div>
            {b.state !== "running" && (
              <button
                aria-label={"Dismiss " + name}
                onClick={() => {
                  dismissRun(b.id);
                  setDismissed([b.id, ...dismissed]);
                }}
              >
                Dismiss
              </button>
            )}
            {b.state === "running" && (
              <button
                disabled={readOnly || cancelling === b.id}
                aria-label={"Cancel " + name}
                onClick={async () => {
                  setCancelling(b.id);
                  try {
                    await api(prefix + "/batches/" + b.id + "/cancel", "POST");
                    await load();
                  } catch (e) {
                    onError((e as Error).message);
                  } finally {
                    setCancelling(null);
                  }
                }}
              >
                Cancel
              </button>
            )}
          </li>
        );
      })}
    </ul>
  );
}
