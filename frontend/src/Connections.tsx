import { useEffect, useState } from "react";
import { AlertTriangle, Check, Link2, Network, X } from "lucide-react";
import { api } from "./api";
import { tokensText } from "./estimate";

export type Side = {
  project_id: string;
  project_name: string;
  concept_id: string;
  title: string;
  quote?: string;
};
export type Connection = {
  id: string;
  relation: string;
  topic: string;
  status: string;
  reason: string;
  a: Side;
  b: Side;
};
export type Conflict = {
  id: string;
  topic: string;
  status: "open" | "resolved" | "scoped";
  summary: string;
  suggestion: "update_a" | "update_b" | "scoped" | "owner";
  rule: string;
  scope_note?: string;
  a: Side & { claim: string; source_date?: string; primary?: boolean };
  b: Side & { claim: string; source_date?: string; primary?: boolean };
  proposals?: string[];
};
export type PageProposal = {
  id: string;
  project_id: string;
  concept_id: string;
  kind: string;
  message: string;
  before: string;
  after: string;
  title?: string;
  reason?: string;
  correction?: "rewritten" | "note";
};
type Run = {
  id: string;
  state: string;
  created_at: string;
  finished_at?: string;
  error?: string;
  stats?: Record<string, number>;
  trigger?: string;
};
type Estimate = {
  projects: { project_id: string; name: string }[];
  pairs: number;
  topics: number;
  calls: number;
  input_tokens: number;
};

export const RELATION: Record<string, string> = {
  same_topic: "Same topic",
  part_of: "Part of",
  depends_on: "Depends on",
  refines: "Refines",
  contradicts: "Contradicts",
};
const fmt = (n: number) => n.toLocaleString();
const plural = (n: number, word: string) =>
  `${fmt(n)} ${word}${n === 1 ? "" : "s"}`;

function SideLink({
  side,
  here,
  onOpenCross,
}: {
  side: Side;
  here?: string;
  onOpenCross: (projectId: string, cid: string) => void;
}) {
  return (
    <button
      className="cross-side link-button"
      onClick={() => onOpenCross(side.project_id, side.concept_id)}
    >
      <span className="project-chip">
        {side.project_id === here ? "This project" : side.project_name}
      </span>
      {side.title}
    </button>
  );
}

// Wiki health: take part in connections between projects, and look for them.
export function ConnectionsHealth({
  project,
  readOnly,
  version,
  onProject,
  onOpenReviews,
  onOpenWorkspace,
  onError,
}: {
  project: { id: string; name: string; connected?: boolean };
  readOnly: boolean;
  version: unknown;
  onProject: (p: any) => void;
  onOpenReviews: () => void;
  // Find connections runs across every connected project, so it starts from All projects.
  onOpenWorkspace: () => void;
  onError: (message: string) => void;
}) {
  const [connected, setConnected] = useState<string[]>([]);
  const [waiting, setWaiting] = useState(0);
  const [conflicts, setConflicts] = useState(0);
  useEffect(() => {
    let live = true;
    Promise.all([
      api("/workspace/runs"),
      api("/workspace/connections?status=proposed&project_id=" + project.id),
      api("/workspace/conflicts?status=open&project_id=" + project.id).catch(
        () => ({ items: [] }),
      ),
    ])
      .then(([r, c, k]) => {
        if (!live) return;
        setConnected(r.connected);
        setWaiting(c.items.length);
        setConflicts(k.items.length);
      })
      .catch((e) => live && onError(e.message));
    return () => {
      live = false;
    };
  }, [project.id, project.connected, version]);
  async function toggle(on: boolean) {
    try {
      onProject(
        await api("/projects/" + project.id, "PATCH", { connected: on }),
      );
    } catch (e: any) {
      onError(e.message);
    }
  }
  const others = connected.filter((id) => id !== project.id).length;
  return (
    <section
      className="health-section connections-health"
      aria-labelledby="connections-heading"
    >
      <div className="section-heading">
        <h2 id="connections-heading">
          <Network size={18} /> Connections & conflicts
        </h2>
      </div>
      <p className="muted">
        Projects that connect are compared with each other: MACE finds pages
        about the same thing, proposes connections for you to accept, and lists
        claims that disagree. Nothing is copied between projects.
      </p>
      <label className="switch-row">
        <input
          type="checkbox"
          role="switch"
          checked={!!project.connected}
          disabled={readOnly}
          onChange={(e) => void toggle(e.target.checked)}
        />
        <span>
          <strong>Connect with other projects</strong>
          <small>
            {project.connected
              ? others
                ? `Connected with ${plural(others, "other project")}.`
                : "No other project connects yet."
              : "Off: this project is never sent to the model with another, and agents never see it from another project."}
          </small>
        </span>
      </label>
      <div className="connections-status">
        {waiting > 0 && (
          <button className="link-button" onClick={onOpenReviews}>
            {plural(waiting, "connection")} to review
          </button>
        )}
        {conflicts > 0 && (
          <button className="link-button is-conflict" onClick={onOpenReviews}>
            <AlertTriangle size={14} /> {plural(conflicts, "open conflict")}
          </button>
        )}
        <span className="muted small">
          Find connections compares all connected projects at once.{" "}
          <button className="link-button" onClick={onOpenWorkspace}>
            Run it from All projects
          </button>
        </span>
      </div>
    </section>
  );
}

// All projects: Find connections across every connected project, its cost, its last run,
// and where its proposals wait.
export function WorkspaceConnections({
  version,
  onOpenProjectReviews,
  onError,
}: {
  version: unknown;
  onOpenProjectReviews: (projectId: string) => void;
  onError: (message: string) => void;
}) {
  const [runs, setRuns] = useState<Run[]>([]);
  const [connected, setConnected] = useState<string[]>([]);
  const [estimate, setEstimate] = useState<Estimate | null>(null);
  const [pending, setPending] = useState(false);
  const [tick, setTick] = useState(0);
  const [waitingIn, setWaitingIn] = useState<
    { project_id: string; project_name: string; count: number }[]
  >([]);
  const running = runs.some(
    (r) => r.state === "queued" || r.state === "running",
  );
  useEffect(() => {
    let live = true;
    Promise.all([api("/workspace/runs"), api("/waiting").catch(() => ({}))])
      .then(([r, w]) => {
        if (!live) return;
        setRuns(r.items);
        setConnected(r.connected);
        setWaitingIn(w.connection_reviews || []);
      })
      .catch((e) => live && onError(e.message));
    return () => {
      live = false;
    };
  }, [version, tick]);
  useEffect(() => {
    if (!running) return;
    const t = setTimeout(() => setTick((n) => n + 1), 2000);
    return () => clearTimeout(t);
  }, [running, tick]);
  const last = runs[0];
  async function find(confirm: boolean) {
    setPending(true);
    try {
      const result = await api("/workspace/runs", "POST", { confirm });
      if (confirm) {
        setEstimate(null);
        setTick((n) => n + 1);
      } else setEstimate(result);
    } catch (e: any) {
      onError(e.message);
    } finally {
      setPending(false);
    }
  }
  const lastText = !last
    ? "Not run yet."
    : last.state === "completed"
      ? `Last run ${new Date(last.finished_at || last.created_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}: ${plural(last.stats?.proposed || 0, "connection")}, ${plural(last.stats?.conflicts || 0, "conflict")}.`
      : last.state === "failed"
        ? `Last run failed: ${last.error}`
        : "Comparing pages across projects…";
  return (
    <section
      className="workspace-connections"
      aria-labelledby="workspace-connections-heading"
    >
      <div className="wc-main">
        <span className="folder-icon" aria-hidden="true">
          <Network size={18} />
        </span>
        <div className="wc-text">
          <h2 id="workspace-connections-heading">
            Connections across projects
          </h2>
          <p className="muted">
            {connected.length >= 2
              ? `Compares the ${connected.length} connected projects. Pages about the same thing become connections and disagreeing claims become conflicts, for review in each project.`
              : "Turn on “Connect with other projects” in the Wiki health of at least two projects to compare them."}
          </p>
          <p className="wc-status">
            <span
              className={last?.state === "failed" ? "is-conflict" : undefined}
            >
              {lastText}
            </span>
            {waitingIn.length > 0 && (
              <span>
                Waiting for review in{" "}
                {waitingIn.map((x, i) => (
                  <span key={x.project_id}>
                    {i > 0 && ", "}
                    <button
                      className="link-button"
                      onClick={() => onOpenProjectReviews(x.project_id)}
                    >
                      {x.project_name} ({x.count})
                    </button>
                  </span>
                ))}
              </span>
            )}
          </p>
        </div>
        {!estimate && (
          <button
            className="wc-action"
            disabled={pending || running || connected.length < 2}
            onClick={() => void find(false)}
          >
            {running ? "Finding connections…" : "Find connections…"}
          </button>
        )}
      </div>
      {estimate && (
        <div className="estimate" role="status" aria-label="Estimate">
          <p>
            {estimate.pairs || estimate.topics
              ? `${plural(estimate.pairs, "candidate pair")} across ${plural(estimate.projects.length, "project")} and ${plural(estimate.topics, "topic")} to check for conflicts: ${plural(estimate.calls, "model call")}, ${tokensText(estimate.input_tokens)}.`
              : "No new candidate pairs and no topics to check: nothing would be sent."}
          </p>
          <div className="actions">
            <button
              className="primary"
              disabled={pending || !(estimate.pairs || estimate.topics)}
              onClick={() => void find(true)}
            >
              Start
            </button>
            <button onClick={() => setEstimate(null)}>Cancel</button>
          </div>
        </div>
      )}
    </section>
  );
}

// Reviews: connections that involve this project, conflicts, and page changes they lead to.
export function ConnectionReviews({
  projectId,
  readOnly,
  version,
  onOpenCross,
  onChanged,
  onError,
}: {
  projectId: string;
  readOnly: boolean;
  version: unknown;
  onOpenCross: (projectId: string, cid: string) => void;
  onChanged: (message: string) => void;
  onError: (message: string) => void;
}) {
  const [connections, setConnections] = useState<Connection[]>([]);
  const [conflicts, setConflicts] = useState<Conflict[]>([]);
  const [proposals, setProposals] = useState<PageProposal[]>([]);
  const [seeAlso, setSeeAlso] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState("");
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let live = true;
    Promise.all([
      api("/workspace/connections?status=proposed&project_id=" + projectId),
      api("/workspace/conflicts?status=open&project_id=" + projectId).catch(
        () => ({ items: [] }),
      ),
      api("/workspace/proposals?project_id=" + projectId),
    ])
      .then(([c, k, p]) => {
        if (!live) return;
        setConnections(c.items);
        setConflicts(k.items);
        setProposals(p.items);
      })
      .catch((e) => live && onError(e.message));
    return () => {
      live = false;
    };
  }, [projectId, version, tick]);
  async function act(key: string, path: string, body: unknown, done: string) {
    setBusy(key);
    try {
      await api(path, "POST", body);
      onChanged(done);
      setTick((n) => n + 1);
    } catch (e: any) {
      onError(e.message);
    } finally {
      setBusy("");
    }
  }
  if (!connections.length && !conflicts.length && !proposals.length)
    return null;
  return (
    <section className="content cross-reviews" aria-labelledby="cross-heading">
      <div className="section-heading">
        <h2 id="cross-heading">
          <Link2 size={18} /> Connections
          <span>
            {connections.length + conflicts.length + proposals.length}
          </span>
        </h2>
      </div>
      {connections.map((c) => (
        <article
          key={c.id}
          className="cross-card"
          aria-label={`Connection: ${c.a.title} and ${c.b.title}`}
        >
          <header>
            <span className="relation">
              {RELATION[c.relation] || c.relation}
            </span>
            <strong>{c.topic}</strong>
          </header>
          <div className="cross-sides">
            {[c.a, c.b].map((side) => (
              <div key={side.project_id + side.concept_id}>
                <SideLink
                  side={side}
                  here={projectId}
                  onOpenCross={onOpenCross}
                />
                {side.quote && <blockquote>{side.quote}</blockquote>}
              </div>
            ))}
          </div>
          {c.reason && <p className="muted small">{c.reason}</p>}
          <footer>
            <label className="check">
              <input
                type="checkbox"
                checked={!!seeAlso[c.id]}
                onChange={(e) =>
                  setSeeAlso({ ...seeAlso, [c.id]: e.target.checked })
                }
              />
              Also add a See also link to the pages
            </label>
            <div className="actions">
              <button
                disabled={!!busy || readOnly}
                onClick={() =>
                  void act(
                    c.id,
                    "/workspace/connections/" + c.id,
                    { accept: false },
                    "Connection rejected.",
                  )
                }
              >
                <X size={15} /> Reject
              </button>
              <button
                className="primary"
                disabled={!!busy || readOnly}
                onClick={() =>
                  void act(
                    c.id,
                    "/workspace/connections/" + c.id,
                    { accept: true, see_also: !!seeAlso[c.id] },
                    "Connection accepted.",
                  )
                }
              >
                <Check size={15} /> Accept connection
              </button>
            </div>
          </footer>
        </article>
      ))}
      {conflicts.map((k) => (
        <ConflictCard
          key={k.id}
          conflict={k}
          projectId={projectId}
          busy={!!busy || readOnly}
          onOpenCross={onOpenCross}
          onAct={(action) =>
            void act(
              k.id,
              "/workspace/conflicts/" + k.id,
              { action },
              action === "scoped"
                ? "Marked as a scoped difference."
                : action === "dismiss"
                  ? "Conflict closed."
                  : "Correction proposed: review the page change below.",
            )
          }
        />
      ))}
      {proposals.map((p) => (
        <article
          key={p.id}
          className="cross-card"
          aria-label={"Page change: " + p.concept_id}
        >
          <header>
            <span className="relation">Page change</span>
            <strong>{p.message}</strong>
          </header>
          <p className="small">
            <button
              className="link-button"
              onClick={() => onOpenCross(p.project_id, p.concept_id)}
            >
              {p.title || p.concept_id}
            </button>
            {p.reason && <span className="muted"> · {p.reason}</span>}
          </p>
          <PageChangePreview before={p.before} after={p.after} />
          <footer>
            <span />
            <div className="actions">
              <button
                disabled={!!busy || readOnly}
                onClick={() =>
                  void act(
                    p.id,
                    "/workspace/proposals/" + p.id,
                    { accept: false },
                    "Page change rejected.",
                  )
                }
              >
                <X size={15} /> Reject
              </button>
              <button
                className="primary"
                disabled={!!busy || readOnly}
                onClick={() =>
                  void act(
                    p.id,
                    "/workspace/proposals/" + p.id,
                    { accept: true },
                    "Page change accepted.",
                  )
                }
              >
                <Check size={15} /> Accept change
              </button>
            </div>
          </footer>
        </article>
      ))}
    </section>
  );
}

// What a page change removes and adds, as readable text rather than Markdown.
function changedLines(before: string, after: string) {
  const was = new Set(before.split("\n"));
  const now = new Set(after.split("\n"));
  const pick = (lines: string[], other: Set<string>) =>
    lines.filter((l) => !other.has(l) && l.trim()).map(readable);
  return {
    removed: pick(before.split("\n"), now),
    added: pick(after.split("\n"), was),
  };
}

function readable(line: string) {
  return line
    .replace(/^>\s?/, "")
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\*\*([^*]+)\*\*/g, "$1");
}

function PageChangePreview({
  before,
  after,
}: {
  before: string;
  after: string;
}) {
  const { removed, added } = changedLines(before, after);
  return (
    <div className="cross-diff">
      {removed.map((l, i) => (
        <p key={"r" + i} className="is-removed">
          <span aria-hidden="true">−</span>
          <del>{l}</del>
        </p>
      ))}
      {added.map((l, i) => (
        <p key={"a" + i} className="is-added">
          <span aria-hidden="true">+</span>
          <ins>{l}</ins>
        </p>
      ))}
    </div>
  );
}

export const SUGGESTION: Record<string, string> = {
  scoped: "Both can be true in different scopes",
  owner: "No rule decides: your call",
};

function ConflictCard({
  conflict: k,
  projectId,
  busy,
  onOpenCross,
  onAct,
}: {
  conflict: Conflict;
  projectId: string;
  busy: boolean;
  onOpenCross: (projectId: string, cid: string) => void;
  onAct: (action: string) => void;
}) {
  // The side MACE thinks is right: the other one relies on an older source or a summary.
  const right =
    k.suggestion === "update_a"
      ? "b"
      : k.suggestion === "update_b"
        ? "a"
        : null;
  const why = /newer/i.test(k.rule)
    ? "Newer source"
    : /primary/i.test(k.rule)
      ? "Primary document"
      : "Suggested";
  return (
    <article
      className="cross-card is-conflict conflict-card"
      aria-label={`Conflict: ${k.topic}`}
    >
      <header>
        <span className="relation is-conflict">
          <AlertTriangle size={13} /> Conflict
        </span>
        <strong>{k.topic}</strong>
      </header>
      {k.summary && (
        <p className="conflict-summary">
          <strong>What differs: </strong>
          {k.summary}
        </p>
      )}
      <p className="conflict-question">
        {k.suggestion === "scoped"
          ? "MACE thinks both can be true" +
            (k.scope_note ? `: ${k.scope_note}` : ".")
          : "Which one is right?"}
      </p>
      <div className="cross-sides">
        {(["a", "b"] as const).map((key) => {
          const side = k[key];
          const suggested = right === key;
          return (
            <div
              key={key}
              className={"conflict-side" + (suggested ? " is-suggested" : "")}
            >
              <SideLink
                side={side}
                here={projectId}
                onOpenCross={onOpenCross}
              />
              <blockquote>{side.claim}</blockquote>
              <small className="muted">
                {[
                  side.source_date ? "Source dated " + side.source_date : "",
                  side.primary ? "Primary document" : "",
                ]
                  .filter(Boolean)
                  .join(" · ") || "No source date"}
              </small>
              <div className="conflict-pick">
                <button
                  className={suggested ? "primary" : ""}
                  disabled={busy}
                  aria-label={`${side.title} (${side.project_name}) is right`}
                  onClick={() => onAct(key === "a" ? "update_b" : "update_a")}
                >
                  <Check size={15} /> This one is right
                </button>
                {suggested && <span className="conflict-tag">{why}</span>}
              </div>
            </div>
          );
        })}
      </div>
      <p className="small muted">
        Picking one proposes a correction to the other page. Nothing changes
        until you accept it.
      </p>
      <div className="conflict-other">
        <button
          className={
            k.suggestion === "scoped" ? "primary" : "link-button conflict-link"
          }
          disabled={busy}
          onClick={() => onAct("scoped")}
        >
          Both are right: they cover different situations
        </button>
        <button
          className="link-button conflict-link"
          disabled={busy}
          onClick={() => onAct("dismiss")}
        >
          Not a real conflict: dismiss
        </button>
      </div>
    </article>
  );
}

// The page reader's "In other projects" panel.
export function OtherProjects({
  projectId,
  conceptId,
  version,
  onOpenCross,
}: {
  projectId: string;
  conceptId: string;
  version: unknown;
  onOpenCross: (projectId: string, cid: string) => void;
}) {
  const [items, setItems] = useState<Connection[]>([]);
  const [conflicts, setConflicts] = useState<Conflict[]>([]);
  useEffect(() => {
    let live = true;
    api(
      "/projects/" +
        projectId +
        "/connections?concept_id=" +
        encodeURIComponent(conceptId),
    )
      .then((d) => {
        if (!live) return;
        setItems(d.items.filter((c: Connection) => c.status === "accepted"));
        setConflicts(d.conflicts.filter((k: Conflict) => k.status === "open"));
      })
      .catch(() => live && setItems([]));
    return () => {
      live = false;
    };
  }, [projectId, conceptId, version]);
  if (!items.length && !conflicts.length) return null;
  return (
    <div
      className="other-projects"
      role="region"
      aria-label="In other projects"
    >
      <h3>
        <Network size={16} /> In other projects
        {conflicts.length > 0 && (
          <span className="conflict-count">
            <AlertTriangle size={13} />{" "}
            {plural(conflicts.length, "open conflict")}
          </span>
        )}
      </h3>
      <ul>
        {items.map((c) => {
          const there =
            c.a.project_id === projectId && c.a.concept_id === conceptId
              ? c.b
              : c.a;
          return (
            <li key={c.id}>
              <SideLink side={there} onOpenCross={onOpenCross} />
              <small className="muted">
                {RELATION[c.relation] || c.relation} · {c.topic}
              </small>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
