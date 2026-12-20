import { useEffect, useId, useRef, useState } from "react";
import {
  AlertTriangle,
  ChevronRight,
  CopyCheck,
  FileText,
  FilePlus2,
  FolderTree,
  RefreshCw,
  SearchCheck,
  ShieldCheck,
} from "lucide-react";
import { api, ApiError } from "./api";
import { tokensText } from "./estimate";
import {
  EVIDENCE_STARTED,
  EvidenceEstimate,
  EvidenceEstimateView,
  EvidenceResult,
  EvidenceTarget,
  evidenceEstimate,
  startEvidence,
} from "./FindEvidence";
import { BatchStrip } from "./BatchStrip";
import { SchedulePointer } from "./Schedule";
import { Combobox } from "./Combobox";
import { SUPPORT_LABEL, supportHint } from "./PageList";

// What a page in the wiki list carries that this screen reads.
type HealthPage = {
  concept_id: string;
  revision?: string;
  title?: string;
  support?: "supported" | "partial" | "unsupported" | null;
  uncited_blocks?: number | null;
};
type HealthJob = {
  id: string;
  kind?: string;
  state: string;
  title: string;
  source_id?: string;
  replacement_source_id?: string;
  origin?: string;
  created_at?: string;
  error?: { message?: string };
};
type EstimateFolder = {
  folder: string;
  pages: number;
  sources: number;
  input_bytes: number;
  model_calls: number;
  part?: number | null;
  parts?: number | null;
};
type ImproveEstimate = {
  folders: EstimateFolder[];
  model_calls: number;
  approx_input_tokens: number;
  input_bytes: number;
  max_output_tokens: number | null;
  model: string | null;
  too_large: string[];
  note: string;
};
type RerunEstimate = {
  model: string | null;
  sources: number;
  model_calls: number;
  input_bytes: number;
  approx_input_tokens: number;
  max_output_tokens: number | null;
  too_large: unknown[];
  note: string;
};
// One action waiting for the owner to start it, with what it would cost.
type Plan =
  | { kind: "improve"; folders: string[] | "all"; data: ImproveEstimate }
  | { kind: "rerun"; scope: "all" | "failed"; data: RerunEstimate }
  | {
      kind: "evidence";
      key: string;
      target: EvidenceTarget;
      data: EvidenceEstimate;
    };

const fmt = (n: number | undefined | null) => (n ?? 0).toLocaleString();
const plural = (n: number, one: string, many = one + "s") =>
  `${fmt(n)} ${n === 1 ? one : many}`;

// The topic folder the service groups a page under: concepts/<topic>, or concepts.
export function topicFolder(cid: string): string | null {
  const parts = cid.split("/");
  if (parts.length < 2 || parts[0] !== "concepts") return null;
  return parts.length === 2 ? "concepts" : "concepts/" + parts[1];
}
// A folder ID as a reader says it: concepts/ops/runbooks → Ops / runbooks.
export const folderName = (f: string) => {
  if (f === "concepts" || !f) return "General";
  if (!f.startsWith("concepts/")) return f;
  const name = f.split("/").slice(1).join(" / ").replace(/-/g, " ");
  return name.charAt(0).toUpperCase() + name.slice(1);
};
const partName = (f: EstimateFolder) =>
  folderName(f.folder) +
  (f.parts && f.parts > 1 ? ` (part ${f.part} of ${f.parts})` : "");

// The sources whose latest synthesis failed and has not succeeded since, newest first:
// the same set the service retries for "only failed".
function failedSources(jobs: HealthJob[]): HealthJob[] {
  const seen = new Set<string>();
  const failed: HealthJob[] = [];
  for (const j of jobs) {
    if (j.kind && j.kind !== "source") continue;
    const key = j.source_id || j.replacement_source_id || j.origin || j.id;
    if (seen.has(key)) continue;
    seen.add(key);
    if (j.state === "failed") failed.push(j);
  }
  return failed;
}

const UNFINISHED = ["queued", "running", "waiting"];

// Wiki health: what needs attention in a project, each with the fix beside it. Nothing
// here changes a page on its own: every proposal goes through the usual checks, and one
// that touches a page you edited waits for your review.
export function WikiHealth({
  prefix,
  readOnly,
  pages,
  jobs,
  hostedModels,
  focus,
  version,
  onStarted,
  onError,
  onOpenSettings,
  onOpenPage,
  onReview,
  onAddSource,
  onChanged,
  children,
}: {
  children?: React.ReactNode;
  prefix: string;
  readOnly: boolean;
  pages: HealthPage[];
  jobs: HealthJob[];
  hostedModels: Record<string, { id: string; label: string }[]>;
  // A folder to open with its estimate, from a page's evidence banner.
  focus: string | null;
  version: unknown;
  onStarted: (message: string) => Promise<void>;
  onError: (message: string) => void;
  onOpenSettings: () => void;
  onOpenPage: (cid: string) => void;
  onReview: (jobId: string) => void;
  // Add knowledge, for a paragraph no source backs.
  onAddSource: () => void;
  // Reload the project's pages after a change made here, such as a verification.
  onChanged: () => Promise<void>;
}) {
  const id = useId();
  const [settings, setSettings] = useState<{
    provider?: string;
    model?: string;
  } | null>(null);
  const [localModels, setLocalModels] = useState<string[]>([]);
  const [model, setModel] = useState("");
  const [custom, setCustom] = useState(false);
  const [plan, setPlan] = useState<Plan | null>(null);
  // Which action is estimating or starting, so only its button shows progress.
  const [pending, setPending] = useState<string | null>(null);
  const [open, setOpen] = useState<string[]>(focus ? [focus] : []);
  const [batchesVersion, setBatchesVersion] = useState(0);
  // Paragraphs a Find evidence run found nothing for, or found contradicted.
  const [results, setResults] = useState<EvidenceResult[]>([]);
  const focused = useRef<HTMLLIElement>(null);

  async function loadResults() {
    try {
      setResults(
        (await api<{ items: EvidenceResult[] }>(prefix + "/evidence")).items,
      );
    } catch {
      // An older service keeps no results: the list stays empty.
    }
  }
  useEffect(() => {
    void loadResults();
  }, [prefix, version]);

  useEffect(() => {
    api("/settings")
      .then((s) => {
        setSettings(s);
        if (s.provider === "local")
          api("/settings/models")
            .then((d) => setLocalModels(d.items || []))
            .catch(() => {});
      })
      .catch(() => setSettings({}));
  }, []);
  // A changed model changes every estimate.
  useEffect(() => setPlan(null), [model]);
  // Arriving from a page's banner: open that folder's pages lacking evidence.
  useEffect(() => {
    if (!focus) return;
    setOpen((o) => (o.includes(focus) ? o : [...o, focus]));
    focused.current?.scrollIntoView({ block: "center" });
  }, [focus]);

  const modelBody = () => (model.trim() ? { model: model.trim() } : {});
  async function act(key: string, f: () => Promise<void>) {
    setPending(key);
    try {
      await f();
    } catch (e) {
      if (e instanceof ApiError && e.status === 404)
        onError(
          "This MACE service can't do that yet. Update MACE, then try again.",
        );
      else onError(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setPending(null);
    }
  }
  function estimateImprove(folders: string[] | "all") {
    const key = folders === "all" ? "improve:all" : "improve:" + folders[0];
    return act(key, async () => {
      const data = await api<ImproveEstimate>(prefix + "/improve", "POST", {
        ...(folders === "all"
          ? { scope: "all" }
          : { scope: "folders", folders }),
        ...modelBody(),
        confirm: false,
      });
      setPlan({ kind: "improve", folders, data });
    });
  }
  function estimateRerun(scope: "all" | "failed") {
    return act("rerun:" + scope, async () => {
      const data = await api<RerunEstimate>(prefix + "/rerun", "POST", {
        scope,
        ...modelBody(),
        confirm: false,
      });
      setPlan({ kind: "rerun", scope, data });
    });
  }
  function estimateEvidence(key: string, target: EvidenceTarget) {
    return act(key, async () => {
      const data = await evidenceEstimate(prefix, target, model.trim());
      setPlan({ kind: "evidence", key, target, data });
    });
  }
  function verify(p: EvidenceResult) {
    void act("verify:" + p.concept_id, async () => {
      await api(prefix + "/verification", "POST", {
        concept_id: p.concept_id,
        expected_revision: p.revision,
      });
      await onChanged();
      await loadResults();
    });
  }
  function start() {
    if (!plan) return;
    void act("start", async () => {
      let message: string;
      if (plan.kind === "evidence") {
        await startEvidence(prefix, plan.target, model.trim());
        message = EVIDENCE_STARTED;
      } else if (plan.kind === "improve") {
        await api(prefix + "/improve", "POST", {
          ...(plan.folders === "all"
            ? { scope: "all" }
            : { scope: "folders", folders: plan.folders }),
          ...modelBody(),
          confirm: true,
        });
        message =
          "Reorganising started. Proposals that need you appear under the bell.";
      } else {
        await api(prefix + "/rerun", "POST", {
          scope: plan.scope,
          ...modelBody(),
          confirm: true,
        });
        message =
          plan.scope === "failed"
            ? "Retrying the failed sources. Proposals that need you appear under the bell."
            : "Rebuilding from all sources. Proposals that need you appear under the bell.";
      }
      setPlan(null);
      setBatchesVersion((v) => v + 1);
      await onStarted(message);
    });
  }
  function checkDuplicates() {
    void act("merges", async () => {
      await api(prefix + "/suggest_merges", "POST");
      await onStarted(
        "Checking for duplicates. Suggestions will wait for your review.",
      );
    });
  }

  // Evidence, by topic folder.
  const rated = pages.filter((p) => p.support);
  const counts = { supported: 0, partial: 0, unsupported: 0 };
  const byFolder = new Map<string, HealthPage[]>();
  for (const p of rated) counts[p.support!] += 1;
  for (const p of pages) {
    const f = topicFolder(p.concept_id);
    // A folder's generated index is not one of its pages.
    if (!f || p.concept_id.split("/").pop() === "index") continue;
    byFolder.set(f, [...(byFolder.get(f) || []), p]);
  }
  const folders = [...byFolder].sort(([a], [b]) =>
    a === "concepts" ? -1 : b === "concepts" ? 1 : a.localeCompare(b),
  );
  const lacking = counts.partial + counts.unsupported;
  const failed = failedSources(jobs);
  const merges = jobs.find((j) => j.kind === "suggest_merges");
  const checking = !!merges && UNFINISHED.includes(merges.state);

  // Model choice, shared by every action that calls a model.
  const settingsModel = settings?.model || "";
  const known =
    settings?.provider === "local"
      ? localModels.map((m) => ({ value: m, label: m }))
      : (hostedModels[settings?.provider || ""] || []).map((m) => ({
          value: m.id,
          label: m.label,
          meta: m.id,
        }));
  const modelOptions = [
    {
      value: "",
      label: settings
        ? `Model in Settings (${settingsModel || "none chosen"})`
        : "Model in Settings",
    },
    ...known.filter((m) => m.value !== settingsModel),
    ...(model && !known.some((m) => m.value === model)
      ? [{ value: model, label: model, description: "Custom model" }]
      : []),
  ];

  const busy = pending !== null;
  const planFor = (key: string) =>
    plan &&
    (plan.kind === "evidence"
      ? key === plan.key
      : plan.kind === "improve"
        ? key ===
          (plan.folders === "all"
            ? "improve:all"
            : "improve:" + plan.folders[0])
        : key === "rerun:" + plan.scope);

  // The estimate of one action and its Start, shown where that action was asked for.
  function Estimate() {
    if (!plan) return null;
    if (plan.kind === "evidence")
      return (
        <EvidenceEstimateView
          data={plan.data}
          settingsModel={settingsModel}
          busy={busy}
          readOnly={readOnly}
          starting={pending === "start"}
          onCancel={() => setPlan(null)}
          onStart={start}
        />
      );
    const usage = (d: ImproveEstimate | RerunEstimate) => (
      <p className="muted small">
        Input up to {tokensText(d.approx_input_tokens)}
        {d.max_output_tokens
          ? ` and at most ${fmt(d.max_output_tokens)} output tokens`
          : ""}
        , with {d.model || settingsModel || "the model in Settings"}. Proposals
        that touch a page you edited wait for your review.
      </p>
    );
    const empty =
      plan.kind === "rerun"
        ? plan.data.sources === 0
        : plan.data.model_calls === 0;
    return (
      <div className="estimate" role="status" aria-label="Estimate">
        {plan.kind === "improve" ? (
          <>
            <p>
              <strong>{plural(plan.data.model_calls, "model call")}</strong>
              {plan.data.folders.length > 1 &&
                ` over ${plural(plan.data.folders.length, "group")} of pages`}
            </p>
            {plan.data.folders.length > 1 && (
              <div className="estimate-table">
                <table>
                  <thead>
                    <tr>
                      <th scope="col">Pages</th>
                      <th scope="col">Count</th>
                      <th scope="col">Sources</th>
                      <th scope="col">Input</th>
                    </tr>
                  </thead>
                  <tbody>
                    {plan.data.folders.map((f, i) => (
                      <tr key={f.folder + i}>
                        <th scope="row">{partName(f)}</th>
                        <td>{fmt(f.pages)}</td>
                        <td>{fmt(f.sources)}</td>
                        <td>{fmt(Math.ceil(f.input_bytes / 1024))} KiB</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {usage(plan.data)}
            {plan.data.too_large?.length > 0 && (
              <p className="warning">
                Too large for one model call, left out:{" "}
                {plan.data.too_large.join(", ")}.
              </p>
            )}
          </>
        ) : (
          <>
            <p>
              <strong>
                {plural(plan.data.sources, "source")} ·{" "}
                {plural(plan.data.model_calls, "model call")}
              </strong>
            </p>
            {usage(plan.data)}
            {plan.data.too_large.length > 0 && (
              <p className="warning">
                {plural(plan.data.too_large.length, "source")}{" "}
                {plan.data.too_large.length === 1 ? "is" : "are"} too large for
                the model's input and will be left out.
              </p>
            )}
          </>
        )}
        <div className="actions">
          <button disabled={busy} onClick={() => setPlan(null)}>
            Cancel
          </button>
          <button
            className="primary"
            disabled={busy || readOnly || empty}
            onClick={start}
          >
            {pending === "start" ? "Starting…" : "Start"}
          </button>
        </div>
      </div>
    );
  }

  return (
    <section className="content wiki-health">
      <div className="page-heading">
        <div>
          <p className="eyebrow">KEEP THE WIKI TRUE</p>
          <h1>Wiki health</h1>
          <p>
            What needs attention, and the fix beside it. You see the cost before
            anything runs.
          </p>
        </div>
        <div className="health-model">
          <span className="mono-label" id={id + "model"}>
            Model
          </span>
          {custom ? (
            <div className="custom-model">
              <input
                aria-labelledby={id + "model"}
                autoFocus
                value={model}
                placeholder="Model ID, as the provider names it"
                onChange={(e) => setModel(e.target.value)}
              />
              <button
                type="button"
                onClick={() => {
                  setCustom(false);
                  if (!model.trim()) setModel("");
                }}
              >
                Done
              </button>
            </div>
          ) : (
            <Combobox
              label="Model"
              value={model}
              options={modelOptions}
              searchable={modelOptions.length > 6}
              searchPlaceholder="Find a model…"
              disabled={busy}
              actions={[{ label: "Custom model…", run: () => setCustom(true) }]}
              onChange={setModel}
            />
          )}
        </div>
      </div>

      <SchedulePointer
        projectId={prefix.split("/").pop() || ""}
        onOpenSettings={onOpenSettings}
      />
      <BatchStrip
        prefix={prefix}
        version={[version, batchesVersion].join(":")}
        readOnly={readOnly}
        onError={onError}
      />
      {children}

      <section className="health-section" aria-labelledby={id + "evidence"}>
        <div className="section-heading">
          <h2 id={id + "evidence"}>
            <ShieldCheck size={18} /> Evidence
          </h2>
          {lacking > 0 && (
            <div className="actions">
              <button
                disabled={busy || readOnly}
                onClick={() =>
                  void estimateEvidence("evidence:all", { scope: "all" })
                }
              >
                {pending === "evidence:all"
                  ? "Estimating…"
                  : "Find evidence in all folders…"}
              </button>
            </div>
          )}
        </div>
        <p className="muted small">
          A paragraph is supported when it cites a source. Find evidence looks
          for each paragraph without a citation in this project's sources and
          proposes a footnote where one backs it. It never changes wording or
          moves pages, and you review every citation.
        </p>
        {planFor("evidence:all") && <Estimate />}
        {rated.length > 0 && (
          <div className="health-totals" aria-label="Evidence in this project">
            <span>
              <strong>{fmt(counts.supported)}</strong> supported
            </span>
            <span>
              <strong>{fmt(counts.partial)}</strong> partly supported
            </span>
            <span>
              <strong>{fmt(counts.unsupported)}</strong> no evidence
            </span>
          </div>
        )}
        {folders.length === 0 ? (
          <div className="quiet-empty">
            <FolderTree size={24} />
            <p>No pages under concepts/ yet.</p>
          </div>
        ) : (
          <ul className="health-folders">
            {folders.map(([folder, list]) => {
              const weak = list.filter(
                (p) => p.support && p.support !== "supported",
              );
              const expanded = open.includes(folder) && weak.length > 0;
              const key = "evidence:folder:" + folder;
              return (
                <li
                  key={folder}
                  ref={folder === focus ? focused : undefined}
                  className={folder === focus ? "focused" : ""}
                >
                  <div className="health-row">
                    <button
                      className="health-toggle"
                      aria-expanded={weak.length ? expanded : undefined}
                      disabled={!weak.length}
                      onClick={() =>
                        setOpen(
                          expanded
                            ? open.filter((f) => f !== folder)
                            : [...open, folder],
                        )
                      }
                    >
                      {weak.length ? (
                        <ChevronRight
                          size={16}
                          strokeWidth={1.75}
                          aria-hidden="true"
                          className={expanded ? "open" : ""}
                        />
                      ) : (
                        <span className="chevron-space" />
                      )}
                      <span className="health-name">{folderName(folder)}</span>
                    </button>
                    <span
                      className={
                        "health-status" + (weak.length ? " weak" : " ok")
                      }
                    >
                      {plural(list.length, "page")} ·{" "}
                      {weak.length
                        ? `${fmt(weak.length)} lacking evidence`
                        : "all supported"}
                    </span>
                    {weak.length > 0 ? (
                      <button
                        disabled={busy || readOnly}
                        onClick={() =>
                          void estimateEvidence(key, {
                            scope: "folders",
                            folders: [folder],
                          })
                        }
                      >
                        {pending === key ? "Estimating…" : "Find evidence…"}
                      </button>
                    ) : (
                      <span />
                    )}
                  </div>
                  {planFor(key) && <Estimate />}
                  {expanded && (
                    <ul className="health-pages">
                      {weak.map((p) => {
                        const pageKey = "evidence:page:" + p.concept_id;
                        const found = results.filter(
                          (r) => r.concept_id === p.concept_id,
                        );
                        const missing = found.filter(
                          (r) => r.outcome === "not_found",
                        );
                        return (
                          <li key={p.concept_id}>
                            <div className="health-page">
                              <button
                                className="link-button"
                                onClick={() => onOpenPage(p.concept_id)}
                              >
                                <FileText size={14} />
                                {p.title || p.concept_id}
                              </button>
                              <span
                                className={"evidence-badge " + p.support}
                                title={supportHint(p as any)}
                              >
                                {SUPPORT_LABEL[p.support!]}
                              </span>
                              <span className="muted small">
                                {supportHint(p as any)}
                              </span>
                              <button
                                className="small-button"
                                disabled={busy || readOnly}
                                aria-label={
                                  "Find evidence for " +
                                  (p.title || p.concept_id)
                                }
                                onClick={() =>
                                  void estimateEvidence(pageKey, {
                                    scope: "page",
                                    concept_id: p.concept_id,
                                  })
                                }
                              >
                                <SearchCheck size={14} />
                                {pending === pageKey
                                  ? "Estimating…"
                                  : "Find evidence"}
                              </button>
                            </div>
                            {planFor(pageKey) && <Estimate />}
                            {found.length > 0 && (
                              <div className="evidence-results">
                                <ul
                                  aria-label={
                                    "Checked paragraphs of " +
                                    (p.title || p.concept_id)
                                  }
                                >
                                  {found.map((r, i) => (
                                    <li key={i} className={r.outcome}>
                                      <span className="mono-label">
                                        {r.outcome === "contradicted"
                                          ? "Contradicted"
                                          : "No evidence found"}
                                      </span>
                                      <span className="evidence-excerpt">
                                        {r.excerpt}
                                      </span>
                                      {r.outcome === "contradicted" && (
                                        <blockquote>
                                          “{r.quote}”
                                          <cite>
                                            {r.source_title}
                                            {r.section ? " · " + r.section : ""}
                                          </cite>
                                          {r.explanation && (
                                            <span className="muted">
                                              {r.explanation}
                                            </span>
                                          )}
                                        </blockquote>
                                      )}
                                    </li>
                                  ))}
                                </ul>
                                {missing.length > 0 && (
                                  <div className="actions">
                                    <button
                                      className="small-button"
                                      disabled={busy || readOnly}
                                      title="You vouch for this page as it is now"
                                      onClick={() => verify(missing[0])}
                                    >
                                      <ShieldCheck size={14} />
                                      {pending === "verify:" + p.concept_id
                                        ? "Verifying…"
                                        : "Mark as verified"}
                                    </button>
                                    <button
                                      className="small-button"
                                      disabled={readOnly}
                                      onClick={onAddSource}
                                    >
                                      <FilePlus2 size={14} /> Add a source
                                    </button>
                                  </div>
                                )}
                              </div>
                            )}
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section className="health-section" aria-labelledby={id + "structure"}>
        <div className="section-heading">
          <h2 id={id + "structure"}>
            <FolderTree size={18} /> Structure
          </h2>
          {folders.length > 0 && (
            <div className="actions">
              <button
                disabled={busy || readOnly}
                onClick={() => void estimateImprove("all")}
              >
                {pending === "improve:all"
                  ? "Estimating…"
                  : "Reorganise all folders…"}
              </button>
            </div>
          )}
        </div>
        <p className="muted small">
          Tidy folders: merge, split, rename, move and link pages. Each folder
          is rewritten from its pages and their sources, and every proposal
          waits for your review.
        </p>
        {planFor("improve:all") && <Estimate />}
        {folders.length > 0 && (
          <ul className="health-structure">
            {folders.map(([folder, list]) => {
              const key = "improve:" + folder;
              return (
                <li key={folder}>
                  <div className="health-row">
                    <span className="health-name">{folderName(folder)}</span>
                    <span className="health-count">
                      {plural(list.length, "page")}
                    </span>
                    <button
                      disabled={busy || readOnly}
                      onClick={() => void estimateImprove([folder])}
                    >
                      {pending === key ? "Estimating…" : "Reorganise…"}
                    </button>
                  </div>
                  {planFor(key) && <Estimate />}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section className="health-section" aria-labelledby={id + "dupes"}>
        <div className="section-heading">
          <h2 id={id + "dupes"}>
            <CopyCheck size={18} /> Duplicates
          </h2>
          <div className="actions">
            {merges?.state === "needs_review" ? (
              <button className="primary" onClick={() => onReview(merges.id)}>
                Review suggestions
              </button>
            ) : (
              <button
                disabled={busy || readOnly || checking}
                onClick={checkDuplicates}
              >
                {checking || pending === "merges"
                  ? "Checking…"
                  : "Check for duplicates"}
              </button>
            )}
          </div>
        </div>
        <p className="muted small">
          Looks at every page's title and summary, across folders, and suggests
          pages to merge. About 2 model calls, always with the model in
          Settings.
          {merges?.state === "completed" &&
            " The last check found nothing to merge."}
          {merges?.state === "failed" &&
            " The last check failed: " +
              (merges.error?.message || "see Add knowledge.")}
        </p>
      </section>

      {failed.length > 0 && (
        <section className="health-section" aria-labelledby={id + "failed"}>
          <div className="section-heading">
            <h2 id={id + "failed"}>
              <AlertTriangle size={18} /> Failed sources{" "}
              <span>{failed.length}</span>
            </h2>
            <div className="actions">
              <button
                disabled={busy || readOnly}
                onClick={() => void estimateRerun("failed")}
              >
                {pending === "rerun:failed" ? "Estimating…" : "Retry failed…"}
              </button>
            </div>
          </div>
          {planFor("rerun:failed") && <Estimate />}
          <ul className="health-failed">
            {failed.slice(0, 20).map((j) => (
              <li key={j.id}>
                <strong>{j.title}</strong>
                <span className="error small">{j.error?.message}</span>
              </li>
            ))}
          </ul>
          {failed.length > 20 && (
            <p className="muted small">And {failed.length - 20} more.</p>
          )}
        </section>
      )}

      <details className="health-section health-advanced">
        <summary>
          <RefreshCw size={16} /> Rebuild from all sources
        </summary>
        <p className="muted small">
          Runs every stored source through synthesis again, as if you had just
          added it. Use it after you change the model. One model call per
          source.
        </p>
        <div className="actions">
          <button
            disabled={busy || readOnly}
            onClick={() => void estimateRerun("all")}
          >
            {pending === "rerun:all" ? "Estimating…" : "Estimate rebuild"}
          </button>
        </div>
        {planFor("rerun:all") && <Estimate />}
      </details>
    </section>
  );
}
