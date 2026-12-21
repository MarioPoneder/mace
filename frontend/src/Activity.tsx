import { useEffect, useRef, useState } from "react";
import { Bell, LoaderCircle } from "lucide-react";
import { api } from "./api";

export type ActiveJob = {
  // None for Find connections, which runs across the connected projects.
  project_id: string | null;
  project_name: string;
  job_id: string;
  title: string;
  kind: string;
  state: string;
  stage: string;
  started_at: string | null;
  stage_started_at: string | null;
  model: string | null;
  pages: string[] | null;
  cancel_requested: boolean;
  waiting_reason?: string | null;
  // A folder improved in parts: the part this job is on.
  part?: number;
  parts?: number;
  // Find connections: how far it got.
  progress?: string | null;
};
export type Activity = {
  items: ActiveJob[];
  counts: {
    running: number;
    queued: number;
    waiting?: number;
    needs_review: number;
  };
  version: string;
};
export type Waiting = {
  reviews: {
    project_id: string;
    project_name: string;
    job_id: string;
    title: string;
    kind: string;
    updated_at: string;
    pages: string[];
    retired: string[];
    outdated: boolean;
  }[];
  vault_requests: {
    id: string;
    client_label: string;
    purpose: string;
    vault_name: string;
    expires_at: string;
  }[];
  failed_jobs: {
    project_id: string;
    project_name: string;
    job_id: string;
    title: string;
    updated_at: string;
    error: { code: string; message: string };
  }[];
  agent_approvals?: {
    client_id: string;
    client_name: string;
    expires_at: string;
  }[];
  // Connections and page proposals from Find connections, per connected project.
  connection_reviews?: {
    project_id: string;
    project_name: string;
    count: number;
  }[];
  failed_runs?: {
    run_id: string;
    title: string;
    updated_at: string;
    error: string;
  }[];
  counts: Record<string, number>;
  total: number;
  version: string;
};

const STAGES: Record<string, string> = {
  queued: "Queued",
  waiting: "Waiting",
  capturing: "Capturing the source",
  extracting: "Extracting text",
  selecting: "Choosing related pages",
  synthesizing: "Synthesizing",
  validating: "Validating",
  combining: "Combining the parts",
  connections: "Comparing pages across projects",
  publishing: "Publishing",
};

export function stageLabel(stage: string): string {
  return STAGES[stage] || stage;
}

function since(iso: string | null, now: number): string {
  if (!iso) return "";
  const s = Math.max(0, Math.round((now - Date.parse(iso)) / 1000));
  if (s < 60) return s + " s";
  if (s < 3600) return Math.round(s / 60) + " min";
  return Math.round(s / 3600) + " h";
}

// Storage may be refused (private windows, strict settings); treat that as "off".
function stored(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}
function store(key: string, value: string) {
  try {
    localStorage.setItem(key, value);
  } catch {
    // The choice then lasts until reload.
  }
}

function until(iso: string, now: number): string {
  const m = Math.max(0, Math.round((Date.parse(iso) - now) / 60000));
  return m < 1 ? "expires now" : "expires in " + m + " min";
}

// Polls what MACE is doing and what waits for the owner. Only re-renders when the
// server's version changes.
export function useActivity(enabled: boolean) {
  const [activity, setActivity] = useState<Activity | null>(null);
  const [waiting, setWaiting] = useState<Waiting | null>(null);
  const versions = useRef({ a: "", w: "" });
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    const poll = () => {
      void api<Activity>("/jobs/active")
        .then((a) => {
          if (!cancelled && a.version !== versions.current.a) {
            versions.current.a = a.version;
            setActivity(a);
          }
        })
        .catch(() => {});
      void api<Waiting>("/waiting")
        .then((w) => {
          if (!cancelled && w.version !== versions.current.w) {
            versions.current.w = w.version;
            setWaiting(w);
          }
        })
        .catch(() => {});
    };
    poll();
    // A visible tab polls every 3 seconds. A background tab polls only when desktop
    // notifications are on, every 20 seconds, so news can reach the owner while they
    // are elsewhere; coming back refreshes at once.
    let last = Date.now();
    const timer = setInterval(() => {
      const background =
        document.hidden &&
        stored("mace-desktop-notifications") === "on" &&
        Date.now() - last >= 20000;
      if (!document.hidden || background) {
        last = Date.now();
        poll();
      }
    }, 3000);
    const visible = () => {
      if (!document.hidden) poll();
    };
    document.addEventListener("visibilitychange", visible);
    return () => {
      cancelled = true;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [enabled]);
  return { activity, waiting };
}

function usePopover() {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);
  return { open, setOpen, root };
}

// "Synthesizing 2 · 1 queued · 1 waiting · 1 in review", opening the list of running jobs.
export function ActivityStatus({
  activity,
  onOpenJob,
  onOpenConnections,
}: {
  activity: Activity | null;
  onOpenJob: (projectId: string) => void;
  onOpenConnections: () => void;
}) {
  const { open, setOpen, root } = usePopover();
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!open) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [open]);
  const c = activity?.counts;
  const waitingJobs = c?.waiting ?? 0;
  if (!c || c.running + c.queued + waitingJobs + c.needs_review === 0)
    return (
      <span className="activity-idle">
        <span className="status-dot" /> Idle
      </span>
    );
  const connecting = activity!.items.some(
    (j) => j.kind === "connections" && j.state === "running",
  );
  const synthesizing = c.running - (connecting ? 1 : 0);
  const parts = [
    synthesizing ? "Synthesizing " + synthesizing : "",
    connecting ? "Finding connections" : "",
    c.queued ? c.queued + " queued" : "",
    waitingJobs ? waitingJobs + " waiting" : "",
    c.needs_review ? c.needs_review + " in review" : "",
  ].filter(Boolean);
  const jobs = activity!.items.filter((j) => j.state !== "needs_review");
  return (
    <div className="popover-root" ref={root}>
      <button
        className="activity-status"
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => setOpen(!open)}
      >
        {c.running > 0 ? (
          <LoaderCircle
            size={15}
            strokeWidth={1.75}
            className="spin"
            aria-hidden="true"
          />
        ) : (
          <span className="status-dot" />
        )}
        {parts.join(" · ")}
      </button>
      {open && (
        <div className="popover" role="dialog" aria-label="MACE activity">
          <p className="popover-title">Working on</p>
          {jobs.length === 0 && (
            <p className="muted small">
              Nothing is running. Reviews wait under the bell.
            </p>
          )}
          {jobs.map((j) => (
            <button
              key={j.job_id}
              className="popover-item"
              onClick={() => {
                setOpen(false);
                if (j.project_id) onOpenJob(j.project_id);
                else onOpenConnections();
              }}
            >
              <strong>{j.title}</strong>
              <span className="muted small">
                {j.project_name}
                {j.parts ? ` · part ${j.part} of ${j.parts}` : ""} ·{" "}
                {stageLabel(j.stage)}
                {j.stage_started_at
                  ? " · " + since(j.stage_started_at, now)
                  : ""}
                {j.cancel_requested ? " · cancelling" : ""}
              </span>
              {j.stage === "waiting" && j.waiting_reason && (
                <span className="muted small">{j.waiting_reason}</span>
              )}
              {(j.model || j.progress || (j.pages?.length ?? 0) > 0) && (
                <span className="popover-meta">
                  {[
                    j.model,
                    j.progress,
                    j.pages?.length ? j.pages.length + " pages" : "",
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </span>
              )}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

// The bell: every item that waits for the owner, across projects.
export function NotificationBell({
  waiting,
  onReview,
  onVault,
  onFailed,
  onDismiss,
  onConnections,
  onOpenConnections,
}: {
  waiting: Waiting | null;
  onReview: (projectId: string, jobId: string) => void;
  onVault: () => void;
  onFailed: (projectId: string) => void;
  onConnections: (projectId: string) => void;
  onOpenConnections: () => void;
  onDismiss: (projectId: string, jobId: string) => Promise<void>;
}) {
  const { open, setOpen, root } = usePopover();
  // Dismissed failures leave the list at once; they come back if dismissing fails.
  const [dismissed, setDismissed] = useState<Set<string>>(new Set());
  const failed = (waiting?.failed_jobs ?? []).filter(
    (f) => !dismissed.has(f.job_id),
  );
  const hiddenCount = (waiting?.failed_jobs.length ?? 0) - failed.length;
  const [desktop, setDesktop] = useState(
    typeof Notification !== "undefined" &&
      Notification.permission === "granted" &&
      stored("mace-desktop-notifications") === "on",
  );
  const total = Math.max(0, (waiting?.total ?? 0) - hiddenCount);
  const now = Date.now();
  const go = (f: () => void) => () => {
    setOpen(false);
    f();
  };
  return (
    <div className="popover-root" ref={root}>
      <button
        className="bell"
        aria-label={
          total
            ? total + (total === 1 ? " item waits" : " items wait") + " for you"
            : "Nothing waits for you"
        }
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => setOpen(!open)}
      >
        <Bell size={18} strokeWidth={1.75} aria-hidden="true" />
        {total > 0 && <span className="bell-count">{total}</span>}
      </button>
      {open && (
        <div
          className="popover wide"
          role="dialog"
          aria-label="Waiting for you"
        >
          <p className="popover-title">Waiting for you</p>
          {total === 0 && <p className="muted small">Nothing waits for you.</p>}
          {waiting?.reviews.map((r) => (
            <button
              key={r.job_id}
              className="popover-item"
              onClick={go(() => onReview(r.project_id, r.job_id))}
            >
              <span className="item-kind">Review</span>
              <strong>{r.title}</strong>
              <span className="muted small">
                {r.project_name} · {r.pages.length} page
                {r.pages.length === 1 ? "" : "s"}
                {r.retired.length
                  ? ` · folds ${r.retired.length} page${r.retired.length === 1 ? "" : "s"} into others`
                  : ""}
                {r.outdated ? " · based on an older version" : ""}
              </span>
            </button>
          ))}
          {waiting?.connection_reviews?.map((c) => (
            <button
              key={"c" + c.project_id}
              className="popover-item"
              onClick={go(() => onConnections(c.project_id))}
            >
              <span className="item-kind">Connections</span>
              <strong>
                {c.count} proposed connection{c.count === 1 ? "" : "s"}
              </strong>
              <span className="muted small">
                {c.project_name} · accept or dismiss in Reviews
              </span>
            </button>
          ))}
          {waiting?.failed_runs?.map((f) => (
            <button
              key={f.run_id}
              className="popover-item failed"
              onClick={go(onOpenConnections)}
            >
              <span className="item-kind">Failed</span>
              <strong>{f.title}</strong>
              <span className="muted small">{f.error}</span>
            </button>
          ))}
          {waiting?.vault_requests.map((v) => (
            <button key={v.id} className="popover-item" onClick={go(onVault)}>
              <span className="item-kind">Vault request</span>
              <strong>
                {v.client_label} · {v.vault_name}
              </strong>
              <span className="muted small">
                {v.purpose} · {until(v.expires_at, now)}
              </span>
            </button>
          ))}
          {failed.map((f) => (
            <div key={f.job_id} className="popover-item failed">
              <button
                className="popover-link"
                onClick={go(() => onFailed(f.project_id))}
              >
                <span className="item-kind">Failed</span>
                <strong>{f.title}</strong>
                <span className="muted small">
                  {f.project_name} · {f.error.message}
                </span>
              </button>
              <button
                className="subtle"
                aria-label={"Dismiss " + f.title}
                onClick={() => {
                  setDismissed((d) => new Set(d).add(f.job_id));
                  onDismiss(f.project_id, f.job_id).catch(() =>
                    setDismissed((d) => {
                      const next = new Set(d);
                      next.delete(f.job_id);
                      return next;
                    }),
                  );
                }}
              >
                Dismiss
              </button>
            </div>
          ))}
          {waiting?.agent_approvals?.map((a) => (
            // Not a link: MACE keeps only a hash of the approval link, which only the agent holds.
            <div key={a.client_id} className="popover-item is-static">
              <span className="item-kind">Agent approval</span>
              <strong>{a.client_name}</strong>
              <span className="muted small">
                Approve or deny in the browser tab your agent opened ·{" "}
                {until(a.expires_at, now)}
              </span>
              <span className="muted small">
                No tab opened? Open the sign-in link from your agent’s log, or
                restart the agent to start again.
              </span>
            </div>
          ))}
          {typeof Notification !== "undefined" && (
            <label className="desktop-toggle">
              <input
                type="checkbox"
                checked={desktop}
                onChange={async (e) => {
                  let on = e.target.checked;
                  if (on && Notification.permission !== "granted")
                    on = (await Notification.requestPermission()) === "granted";
                  store("mace-desktop-notifications", on ? "on" : "off");
                  setDesktop(on);
                }}
              />
              Desktop notifications for reviews and vault requests
            </label>
          )}
        </div>
      )}
    </div>
  );
}

// Tell the owner about new waiting items: the tab title always, a toast in the app,
// and a desktop notification when they turned that on.
export function useWaitingAlerts(
  waiting: Waiting | null,
  notify: (message: string) => void,
) {
  const seen = useRef<Set<string> | null>(null);
  useEffect(() => {
    const total = waiting?.total ?? 0;
    document.title = total ? `(${total}) MACE` : "MACE";
    if (!waiting) return;
    const items = [
      ...waiting.reviews.map((r) => ({
        key: "r" + r.job_id,
        text: "A review is waiting: " + r.title,
        desktop: true,
      })),
      ...waiting.vault_requests.map((v) => ({
        key: "v" + v.id,
        text: v.client_label + " asks for vault access.",
        desktop: true,
      })),
      ...waiting.failed_jobs.map((f) => ({
        key: "f" + f.job_id,
        text: "A job failed: " + f.title,
        desktop: false,
      })),
      // A new key when the number changes, so a later run's proposals are news too.
      ...(waiting.connection_reviews ?? []).map((c) => ({
        key: "c" + c.project_id + ":" + c.count,
        text:
          c.count +
          (c.count === 1 ? " connection is" : " connections are") +
          " waiting for review in " +
          c.project_name,
        desktop: true,
      })),
      ...(waiting.failed_runs ?? []).map((f) => ({
        key: "w" + f.run_id,
        text: "Find connections failed: " + f.error,
        desktop: false,
      })),
    ];
    if (seen.current === null) {
      // The first poll only records what already waits; it isn't news.
      seen.current = new Set(items.map((i) => i.key));
      return;
    }
    const fresh = items.filter((i) => !seen.current!.has(i.key));
    items.forEach((i) => seen.current!.add(i.key));
    if (!fresh.length) return;
    notify(
      fresh.length === 1
        ? fresh[0].text
        : fresh.length + " new items wait for you.",
    );
    if (
      typeof Notification !== "undefined" &&
      Notification.permission === "granted" &&
      stored("mace-desktop-notifications") === "on" &&
      document.hidden
    )
      for (const i of fresh.filter((i) => i.desktop))
        new Notification("MACE", { body: i.text });
  }, [waiting?.version]);
}
