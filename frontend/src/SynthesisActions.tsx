import { useEffect, useRef, useState } from "react";
import { GitMerge, RefreshCw, X } from "lucide-react";
import { api } from "./api";
import { useDialog } from "./useDialog";

type Estimate = {
  scope: string;
  provider: string | null;
  model: string | null;
  sources: number;
  model_calls: number;
  input_bytes: number;
  approx_input_tokens: number;
  max_output_tokens: number | null;
  too_large: { title?: string; source_id?: string }[];
  note: string;
};
type Batch = {
  id: string;
  scope: string;
  model: string | null;
  created_at: string;
  state: "running" | "finished" | "cancelled";
  progress: {
    total: number;
    finished: number;
    in_review: number;
    done: number;
    failed: number;
    waiting: number;
    queued: number;
    running: number;
  };
};

const fmt = (n: number) => n.toLocaleString();

// Whole-project synthesis: rerun with a cost estimate first, batch progress, and merge suggestions.
export function SynthesisActions({
  prefix,
  readOnly,
  focus = "rerun",
  onClose,
  onStarted,
}: {
  prefix: string;
  readOnly: boolean;
  // "merges" opens on the merge suggestion, ready to confirm.
  focus?: "rerun" | "merges";
  onClose: () => void;
  onStarted: (message: string) => Promise<void>;
}) {
  const [scope, setScope] = useState<"all" | "failed">("all");
  const [model, setModel] = useState("");
  const [estimate, setEstimate] = useState<Estimate | null>(null);
  const [batches, setBatches] = useState<Batch[]>([]);
  const [confirmMerges, setConfirmMerges] = useState(focus === "merges");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const dialog = useDialog<HTMLElement>(() => {
    if (!busy) onClose();
  });
  const mergeButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (focus === "merges") {
      mergeButton.current?.scrollIntoView({ block: "nearest" });
      mergeButton.current?.focus();
    }
  }, []);

  async function loadBatches() {
    setBatches((await api<{ items: Batch[] }>(prefix + "/batches")).items);
  }
  useEffect(() => {
    void loadBatches().catch(() => {});
  }, [prefix]);
  // Only a running rerun changes; poll while one runs and the tab is visible.
  const running = batches.some((b) => b.state === "running");
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => {
      if (!document.hidden) void loadBatches().catch(() => {});
    }, 3000);
    return () => clearInterval(t);
  }, [prefix, running]);
  useEffect(() => setEstimate(null), [scope, model]);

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
  const body = () => ({
    scope,
    ...(model.trim() ? { model: model.trim() } : {}),
  });

  return (
    <div className="modal-backdrop">
      <section
        className="modal wide"
        ref={dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby="synthesis-title"
      >
        <button
          className="close"
          aria-label="Close synthesis"
          onClick={onClose}
        >
          <X size={20} />
        </button>
        <h2 id="synthesis-title">Synthesis for this project</h2>
        {error && (
          <div className="banner error" role="alert">
            {error}
          </div>
        )}

        <section className="tag-section" aria-labelledby="rerun-title">
          <h3 id="rerun-title">
            <RefreshCw size={16} strokeWidth={1.75} aria-hidden="true" /> Rerun
            synthesis
          </h3>
          <p className="muted">
            Synthesizes the project's stored sources again, as one batch. Every
            proposal that touches a page you edited waits for your review.
          </p>
          <fieldset className="choice-row">
            <legend className="field-label">Sources</legend>
            <label>
              <input
                type="radio"
                name="rerun-scope"
                checked={scope === "all"}
                onChange={() => setScope("all")}
              />
              All sources
            </label>
            <label>
              <input
                type="radio"
                name="rerun-scope"
                checked={scope === "failed"}
                onChange={() => setScope("failed")}
              />
              Only sources whose synthesis failed
            </label>
          </fieldset>
          <label>
            Model for this run (optional)
            <input
              value={model}
              placeholder="Leave empty to use the model in Settings"
              onChange={(e) => setModel(e.target.value)}
            />
          </label>
          {!estimate ? (
            <button
              disabled={busy || readOnly}
              onClick={() =>
                void act(async () =>
                  setEstimate(
                    await api<Estimate>(prefix + "/rerun", "POST", {
                      ...body(),
                      confirm: false,
                    }),
                  ),
                )
              }
            >
              Estimate the cost
            </button>
          ) : (
            <div className="estimate" aria-label="Estimate">
              <p>
                <strong>
                  {estimate.sources} source{estimate.sources === 1 ? "" : "s"} ·{" "}
                  {estimate.model_calls} model call
                  {estimate.model_calls === 1 ? "" : "s"}
                </strong>{" "}
                with {estimate.model || "no model chosen"}
              </p>
              <p className="muted small">
                Up to about {fmt(estimate.approx_input_tokens)} input tokens (
                {fmt(estimate.input_bytes)} bytes)
                {estimate.max_output_tokens
                  ? ` and at most ${fmt(estimate.max_output_tokens)} output tokens`
                  : ""}
                . {estimate.note}
              </p>
              {estimate.too_large.length > 0 && (
                <p className="warning">
                  {estimate.too_large.length} source
                  {estimate.too_large.length === 1 ? " is" : "s are"} too large
                  for the input budget and will be left out.
                </p>
              )}
              <div className="actions">
                <button onClick={() => setEstimate(null)}>Cancel</button>
                <button
                  className="primary"
                  disabled={busy || readOnly || estimate.sources === 0}
                  onClick={() =>
                    void act(async () => {
                      await api(prefix + "/rerun", "POST", {
                        ...body(),
                        confirm: true,
                      });
                      setEstimate(null);
                      await loadBatches();
                      await onStarted(
                        "Rerun started. Proposals that need you will appear under the bell.",
                      );
                    })
                  }
                >
                  Start rerun
                </button>
              </div>
            </div>
          )}
          {batches.length > 0 && (
            <ul className="batches" aria-label="Reruns">
              {batches.slice(0, 5).map((b) => (
                <li key={b.id}>
                  <div>
                    <strong>
                      {b.scope === "failed" ? "Failed sources" : "All sources"}
                      {b.model ? " · " + b.model : ""}
                    </strong>
                    <span className="muted small">
                      {b.state === "running"
                        ? `${b.progress.finished} of ${b.progress.total} finished`
                        : b.state === "cancelled"
                          ? "Cancelled"
                          : "Finished"}
                      {" · "}
                      {b.progress.done} published · {b.progress.in_review} in
                      review · {b.progress.failed} failed
                      {b.progress.waiting
                        ? ` · ${b.progress.waiting} waiting`
                        : ""}
                    </span>
                    <progress
                      max={b.progress.total || 1}
                      value={b.progress.finished}
                      aria-label="Rerun progress"
                    />
                  </div>
                  {b.state === "running" && (
                    <button
                      disabled={busy}
                      onClick={() =>
                        void act(async () => {
                          await api(
                            prefix + "/batches/" + b.id + "/cancel",
                            "POST",
                          );
                          await loadBatches();
                        })
                      }
                    >
                      Cancel
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="tag-section" aria-labelledby="merges-title">
          <h3 id="merges-title">
            <GitMerge size={16} strokeWidth={1.75} aria-hidden="true" /> Suggest
            merges
          </h3>
          <p className="muted">
            Finds pages that cover the same topic and proposes merging them. It
            uses 2 model calls, and nothing changes until you review the result.
          </p>
          {!confirmMerges ? (
            <button
              disabled={busy || readOnly}
              onClick={() => setConfirmMerges(true)}
            >
              Suggest merges…
            </button>
          ) : (
            <div className="actions">
              <button disabled={busy} onClick={() => setConfirmMerges(false)}>
                Cancel
              </button>
              <button
                className="primary"
                ref={mergeButton}
                disabled={busy || readOnly}
                onClick={() =>
                  void act(async () => {
                    await api(prefix + "/suggest_merges", "POST");
                    setConfirmMerges(false);
                    await onStarted(
                      "Looking for pages to merge. Suggestions will wait for your review.",
                    );
                  })
                }
              >
                Suggest merges
              </button>
            </div>
          )}
        </section>
      </section>
    </div>
  );
}
