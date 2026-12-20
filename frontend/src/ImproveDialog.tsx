import { useEffect, useId, useState, type ReactNode } from "react";
import { GitMerge, RefreshCw, Sparkles, X } from "lucide-react";
import { api, ApiError } from "./api";
import { Combobox } from "./Combobox";
import { folderOf } from "./PageList";
import { useDialog } from "./useDialog";

export type ImproveOption = "rerun" | "merges" | "improve";
export type ImproveStart = { option?: ImproveOption; folders?: string[] };

type RerunEstimate = {
  model: string | null;
  sources: number;
  model_calls: number;
  input_bytes: number;
  approx_input_tokens: number;
  max_output_tokens: number | null;
  too_large: { title?: string; source_id?: string }[];
  note: string;
};
type ImproveEstimate = {
  folders: {
    folder: string;
    pages: number;
    sources: number;
    input_bytes: number;
    model_calls: number;
  }[];
  model_calls: number;
  approx_input_tokens: number;
  input_bytes: number;
  max_output_tokens: number | null;
  model: string | null;
  too_large: string[];
  note: string;
};
type Estimate =
  | { kind: "rerun"; data: RerunEstimate }
  | { kind: "improve"; data: ImproveEstimate }
  | { kind: "merges" };
type FolderCount = { folder: string; pages: number };

const fmt = (n: number | undefined) => (n ?? 0).toLocaleString();
const plural = (n: number, one: string, many = one + "s") =>
  `${fmt(n)} ${n === 1 ? one : many}`;
// A folder ID as a reader says it: concepts/ops/runbooks → ops / runbooks.
export const folderName = (f: string) =>
  f === "concepts" || !f
    ? "General"
    : f.split("/").slice(1).join(" / ").replace(/-/g, " ");

const OPTIONS: {
  id: ImproveOption;
  title: string;
  icon: ReactNode;
  text: string;
}[] = [
  {
    id: "rerun",
    title: "Synthesize sources again",
    icon: <RefreshCw size={18} strokeWidth={1.75} aria-hidden="true" />,
    text: "Runs the stored sources through synthesis again, as one batch.",
  },
  {
    id: "merges",
    title: "Merge duplicates",
    icon: <GitMerge size={18} strokeWidth={1.75} aria-hidden="true" />,
    text: "Finds pages that cover the same topic and proposes merging them.",
  },
  {
    id: "improve",
    title: "Restructure and improve",
    icon: <Sparkles size={18} strokeWidth={1.75} aria-hidden="true" />,
    text: "Merges, splits, renames, reformats and links pages folder by folder, using their sources.",
  },
];

// One place to improve a whole project: pick what to do, check the cost, then start.
// Every change waits for review where it touches a page you edited; progress shows in
// Ingestion activity, not here.
export function ImproveDialog({
  prefix,
  readOnly,
  start = {},
  pages,
  hostedModels,
  onClose,
  onStarted,
}: {
  prefix: string;
  readOnly: boolean;
  start?: ImproveStart;
  // Wiki pages, to list folders when the service has no folder list.
  pages: { concept_id: string }[];
  // Models known for each hosted provider, by provider ID.
  hostedModels: Record<string, { id: string; label: string }[]>;
  onClose: () => void;
  onStarted: (message: string) => Promise<void>;
}) {
  const [option, setOption] = useState<ImproveOption>(start.option || "rerun");
  const [rerunScope, setRerunScope] = useState<"all" | "failed">("all");
  const [improveScope, setImproveScope] = useState<"all" | "folders">(
    start.folders?.length ? "folders" : "all",
  );
  const [chosen, setChosen] = useState<string[]>(start.folders || []);
  const [folders, setFolders] = useState<FolderCount[] | null>(null);
  const [settings, setSettings] = useState<{
    provider?: string;
    model?: string;
  } | null>(null);
  const [localModels, setLocalModels] = useState<string[]>([]);
  const [model, setModel] = useState("");
  const [custom, setCustom] = useState(false);
  const [estimate, setEstimate] = useState<Estimate | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const id = useId();
  const dialog = useDialog<HTMLElement>(() => {
    if (!busy) onClose();
  });

  // Focus starts on the chosen option, so arrow keys move between options at once.
  useEffect(() => {
    dialog.current
      ?.querySelector<HTMLInputElement>(".option-head input:checked")
      ?.focus();
  }, []);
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
  useEffect(() => {
    if (option !== "improve" || folders) return;
    api<{ items: FolderCount[] }>(prefix + "/folders")
      .then((d) => setFolders(d.items))
      .catch(() => {
        // An older service has no folder list: count the wiki's own pages instead.
        const counts = new Map<string, number>();
        for (const p of pages) {
          const f = folderOf(p.concept_id) || "concepts";
          counts.set(f, (counts.get(f) || 0) + 1);
        }
        setFolders(
          [...counts]
            .map(([folder, n]) => ({ folder, pages: n }))
            .sort((a, b) => a.folder.localeCompare(b.folder)),
        );
      });
  }, [option, prefix]);
  useEffect(
    () => setEstimate(null),
    [option, rerunScope, improveScope, chosen.join("\n"), model],
  );

  async function act(f: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await f();
    } catch (e) {
      if (e instanceof ApiError && e.status === 404 && option === "improve")
        setError(
          "This MACE service can't restructure projects yet. Update MACE, then try again.",
        );
      else setError(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }
  const modelBody = () => (model.trim() ? { model: model.trim() } : {});
  const improveBody = () => ({
    scope: improveScope,
    ...(improveScope === "folders" ? { folders: chosen } : {}),
    ...modelBody(),
  });
  const needsFolders = option === "improve" && improveScope === "folders";
  const canEstimate = !needsFolders || chosen.length > 0;

  function runEstimate() {
    void act(async () => {
      if (option === "merges") setEstimate({ kind: "merges" });
      else if (option === "rerun")
        setEstimate({
          kind: "rerun",
          data: await api<RerunEstimate>(prefix + "/rerun", "POST", {
            scope: rerunScope,
            ...modelBody(),
            confirm: false,
          }),
        });
      else
        setEstimate({
          kind: "improve",
          data: await api<ImproveEstimate>(prefix + "/improve", "POST", {
            ...improveBody(),
            confirm: false,
          }),
        });
    });
  }
  function begin() {
    void act(async () => {
      let message: string;
      if (option === "merges") {
        await api(prefix + "/suggest_merges", "POST");
        message =
          "Looking for pages to merge. Suggestions will wait for your review.";
      } else if (option === "rerun") {
        await api(prefix + "/rerun", "POST", {
          scope: rerunScope,
          ...modelBody(),
          confirm: true,
        });
        message =
          "Synthesis started. Follow it in Ingestion activity; proposals that need you appear under the bell.";
      } else {
        await api(prefix + "/improve", "POST", {
          ...improveBody(),
          confirm: true,
        });
        message =
          "Restructuring started. Follow it in Ingestion activity; proposals that need you appear under the bell.";
      }
      await onStarted(message);
      onClose();
    });
  }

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
  const nothingToDo =
    (estimate?.kind === "rerun" && estimate.data.sources === 0) ||
    (estimate?.kind === "improve" && estimate.data.model_calls === 0);

  return (
    <div className="modal-backdrop">
      <section
        className="modal improve-dialog"
        ref={dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby={id + "title"}
        aria-describedby={id + "intro"}
        aria-busy={busy}
      >
        <button
          className="close"
          aria-label="Close"
          disabled={busy}
          onClick={onClose}
        >
          <X size={20} />
        </button>
        <h2 id={id + "title"}>Improve this project</h2>
        <p id={id + "intro"}>
          Nothing changes until you review it: every proposal that touches a
          page you edited waits for you.
        </p>
        {error && (
          <div className="banner error" role="alert">
            {error}
          </div>
        )}
        <fieldset className="option-cards" disabled={busy}>
          <legend className="mono-label">What to do</legend>
          {OPTIONS.map((o) => {
            const selected = option === o.id;
            return (
              <div
                key={o.id}
                className={"option-card" + (selected ? " selected" : "")}
              >
                <label className="option-head">
                  <input
                    type="radio"
                    name={id + "option"}
                    value={o.id}
                    checked={selected}
                    aria-describedby={id + o.id}
                    onChange={() => setOption(o.id)}
                  />
                  <span className="option-icon">{o.icon}</span>
                  <span className="option-text">
                    <strong>{o.title}</strong>
                    <small id={id + o.id}>{o.text}</small>
                  </span>
                </label>
                {selected && o.id === "rerun" && (
                  <fieldset className="option-sub">
                    <legend className="sr-only">Which sources</legend>
                    <label>
                      <input
                        type="radio"
                        name={id + "rerun"}
                        checked={rerunScope === "all"}
                        onChange={() => setRerunScope("all")}
                      />
                      All sources
                    </label>
                    <label>
                      <input
                        type="radio"
                        name={id + "rerun"}
                        checked={rerunScope === "failed"}
                        onChange={() => setRerunScope("failed")}
                      />
                      Only sources whose synthesis failed
                    </label>
                  </fieldset>
                )}
                {selected && o.id === "merges" && (
                  <p className="option-sub muted small">
                    About 2 model calls, with the model in Settings.
                  </p>
                )}
                {selected && o.id === "improve" && (
                  <fieldset className="option-sub">
                    <legend className="sr-only">Which part of the wiki</legend>
                    <label>
                      <input
                        type="radio"
                        name={id + "improve"}
                        checked={improveScope === "all"}
                        onChange={() => setImproveScope("all")}
                      />
                      The whole project
                    </label>
                    <label>
                      <input
                        type="radio"
                        name={id + "improve"}
                        checked={improveScope === "folders"}
                        onChange={() => setImproveScope("folders")}
                      />
                      Selected folders
                    </label>
                    {improveScope === "folders" && (
                      <div
                        className="folder-checklist"
                        role="group"
                        aria-label="Folders"
                      >
                        {folders === null ? (
                          <p className="muted small">Loading folders…</p>
                        ) : folders.length === 0 ? (
                          <p className="muted small">No folders yet.</p>
                        ) : (
                          folders.map((f) => (
                            <label key={f.folder}>
                              <input
                                type="checkbox"
                                checked={chosen.includes(f.folder)}
                                onChange={(e) =>
                                  setChosen(
                                    e.target.checked
                                      ? [...chosen, f.folder]
                                      : chosen.filter((x) => x !== f.folder),
                                  )
                                }
                              />
                              <span className="folder-name">
                                {folderName(f.folder)}
                              </span>
                              <span className="folder-count">
                                {plural(f.pages, "page")}
                              </span>
                            </label>
                          ))
                        )}
                      </div>
                    )}
                  </fieldset>
                )}
              </div>
            );
          })}
        </fieldset>

        <div className="improve-model">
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
                disabled={busy || option === "merges"}
                onChange={(e) => setModel(e.target.value)}
              />
              <button
                type="button"
                disabled={busy}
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
              disabled={busy || option === "merges"}
              actions={[{ label: "Custom model…", run: () => setCustom(true) }]}
              onChange={setModel}
            />
          )}
          {option === "merges" && (
            <small className="muted">
              Merge suggestions always use the model in Settings.
            </small>
          )}
        </div>

        {estimate && (
          <div className="estimate" role="status" aria-label="Estimate">
            {estimate.kind === "merges" ? (
              <p>
                <strong>About 2 model calls</strong> with{" "}
                {settingsModel || "the model in Settings"}. Suggestions wait for
                your review.
              </p>
            ) : estimate.kind === "rerun" ? (
              <>
                <p>
                  <strong>
                    {plural(estimate.data.sources, "source")} ·{" "}
                    {plural(estimate.data.model_calls, "model call")}
                  </strong>{" "}
                  with {estimate.data.model || "the model in Settings"}
                </p>
                <p className="muted small">
                  Up to about {fmt(estimate.data.approx_input_tokens)} input
                  tokens ({fmt(estimate.data.input_bytes)} bytes)
                  {estimate.data.max_output_tokens
                    ? ` and at most ${fmt(estimate.data.max_output_tokens)} output tokens`
                    : ""}
                  . {estimate.data.note}
                </p>
                {estimate.data.too_large.length > 0 && (
                  <p className="warning">
                    {plural(estimate.data.too_large.length, "source")}{" "}
                    {estimate.data.too_large.length === 1 ? "is" : "are"} too
                    large for the input budget and will be left out.
                  </p>
                )}
              </>
            ) : (
              <>
                <p>
                  <strong>
                    {plural(estimate.data.folders?.length || 0, "folder")} ·{" "}
                    {plural(estimate.data.model_calls, "model call")}
                  </strong>{" "}
                  with {estimate.data.model || "the model in Settings"}
                </p>
                {estimate.data.folders?.length > 0 && (
                  <div className="estimate-table">
                    <table>
                      <thead>
                        <tr>
                          <th scope="col">Folder</th>
                          <th scope="col">Pages</th>
                          <th scope="col">Sources</th>
                          <th scope="col">Calls</th>
                          <th scope="col">Input</th>
                        </tr>
                      </thead>
                      <tbody>
                        {estimate.data.folders.map((f) => (
                          <tr key={f.folder}>
                            <th scope="row">{folderName(f.folder)}</th>
                            <td>{fmt(f.pages)}</td>
                            <td>{fmt(f.sources)}</td>
                            <td>{fmt(f.model_calls)}</td>
                            <td>{fmt(Math.ceil(f.input_bytes / 1024))} KiB</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                <p className="muted small">
                  Up to about {fmt(estimate.data.approx_input_tokens)} input
                  tokens ({fmt(estimate.data.input_bytes)} bytes)
                  {estimate.data.max_output_tokens
                    ? ` and at most ${fmt(estimate.data.max_output_tokens)} output tokens`
                    : ""}
                  . {estimate.data.note}
                </p>
                {estimate.data.too_large?.length > 0 && (
                  <p className="warning">
                    Too large for one model call, left out:{" "}
                    {estimate.data.too_large.map(folderName).join(", ")}. Split
                    these folders or choose a model with a larger context.
                  </p>
                )}
              </>
            )}
          </div>
        )}

        <div className="actions improve-footer">
          <button disabled={busy} onClick={onClose}>
            Cancel
          </button>
          {!estimate ? (
            <button
              className="primary"
              disabled={busy || readOnly || !canEstimate}
              onClick={runEstimate}
            >
              {busy ? "Estimating…" : "Estimate cost"}
            </button>
          ) : (
            <button
              className="primary"
              disabled={busy || readOnly || nothingToDo}
              onClick={begin}
            >
              {busy ? "Starting…" : "Start"}
            </button>
          )}
        </div>
        {needsFolders && !chosen.length && (
          <p className="muted small improve-hint">
            Choose at least one folder.
          </p>
        )}
      </section>
    </div>
  );
}
