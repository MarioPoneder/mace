import { useEffect, useId, useState } from "react";
import { CalendarClock, Play } from "lucide-react";
import { api } from "./api";
import { Combobox } from "./Combobox";
import { ProjectScope } from "./ProjectScope";

type Frequency = "daily" | "weekly" | "monthly";

export type ScheduleConfig = {
  enabled: boolean;
  frequency: Frequency;
  weekday: number;
  day: number;
  time: string;
  projects: string[] | null;
  reorganise: boolean;
  duplicates: boolean;
  connections: boolean;
};

type ProjectOutcome = {
  project_id: string;
  name: string | null;
  outcome: "started" | "skipped" | "failed";
  reason?: string;
  since?: string;
  message?: string;
  jobs?: number;
};

type Run = {
  id: string;
  trigger: "schedule" | "run_now";
  started_at: string;
  error: string | null;
  projects: ProjectOutcome[];
  counts: { started: number; skipped: number; failed: number };
  connections?: { outcome: string; reason?: string };
};

export type ScheduleState = ScheduleConfig & {
  next_run_at: string | null;
  last_run: Run | null;
  runs: Run[];
  running: boolean;
  timezone: string;
};

// Monday first, numbered as the service counts them.
const WEEKDAYS = [
  "Monday",
  "Tuesday",
  "Wednesday",
  "Thursday",
  "Friday",
  "Saturday",
  "Sunday",
];

const ordinal = (n: number) =>
  n +
  (n % 10 === 1 && n !== 11
    ? "st"
    : n % 10 === 2 && n !== 12
      ? "nd"
      : n % 10 === 3 && n !== 13
        ? "rd"
        : "th");

export function describeSchedule(s: ScheduleConfig): string {
  if (s.frequency === "daily") return `daily at ${s.time}`;
  if (s.frequency === "weekly")
    return `weekly on ${WEEKDAYS[s.weekday]}s at ${s.time}`;
  return `monthly on the ${ordinal(s.day)} at ${s.time}`;
}

export const fmtWhen = (v: string) =>
  new Date(v).toLocaleString(undefined, {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });

function outcomeText(p: ProjectOutcome): string {
  if (p.outcome === "started")
    return p.jobs === 1 ? "Started 1 job" : `Started ${p.jobs ?? 0} jobs`;
  if (p.outcome === "failed") return "Failed: " + (p.message || p.reason);
  switch (p.reason) {
    case "unchanged":
      return (
        "Skipped: no changes since " +
        (p.since ? fmtWhen(p.since) : "the last run")
      );
    case "pending":
      return "Skipped: earlier proposals are still queued or waiting for your review";
    case "archived":
      return "Skipped: archived";
    case "empty":
      return "Skipped: no pages to reorganise";
    case "missing":
      return "Skipped: project removed";
    default:
      return "Skipped";
  }
}

export function runSummary(r: Run): string {
  if (r.error) return "Did not run: " + r.error;
  const n = r.counts.started;
  const parts = [`${n} ${n === 1 ? "project" : "projects"} reorganised`];
  if (r.counts.skipped) parts.push(`${r.counts.skipped} skipped`);
  if (r.counts.failed) parts.push(`${r.counts.failed} failed`);
  if (r.connections) parts.push(connectionsText(r.connections));
  return parts.join(", ");
}

// What the scheduled connection check did, and for a skip, why.
export function connectionsText(c: {
  outcome: string;
  reason?: string;
}): string {
  if (c.outcome === "started") return "connections checked";
  if (c.outcome === "failed") return "connection check failed";
  switch (c.reason) {
    case "too_few_projects":
      return "connections not checked: fewer than two projects have Connect with other projects turned on (Wiki health)";
    case "unchanged":
      return "connections not checked: no connected project changed since the last check";
    case "unavailable":
      return "connections not checked: not available";
    default:
      return "connections not checked";
  }
}

const pick = (s: ScheduleState): ScheduleConfig => ({
  enabled: s.enabled,
  frequency: s.frequency,
  weekday: s.weekday,
  day: s.day,
  time: s.time,
  projects: s.projects,
  reorganise: s.reorganise,
  duplicates: s.duplicates,
  connections: !!s.connections,
});

// Settings: reorganise chosen projects every day, week or month. Off until the owner turns it on.
export function ScheduleSettings({
  projects,
  onNotice,
  onError,
}: {
  projects: { id: string; name: string; archived: boolean }[];
  onNotice: (message: string) => void;
  onError: (message: string) => void;
}) {
  const id = useId();
  const [state, setState] = useState<ScheduleState | null>(null);
  const [draft, setDraft] = useState<ScheduleConfig | null>(null);
  const [pending, setPending] = useState<"save" | "run" | null>(null);

  useEffect(() => {
    api<ScheduleState>("/settings/schedule")
      .then((s) => {
        setState(s);
        setDraft(pick(s));
      })
      .catch(() => {
        // An older service has no schedule; the section stays hidden.
      });
  }, []);
  if (!state || !draft) return null;

  const dirty = JSON.stringify(draft) !== JSON.stringify(pick(state));
  const invalid =
    draft.projects?.length === 0 ||
    !(draft.reorganise || draft.duplicates || draft.connections);
  const set = (change: Partial<ScheduleConfig>) =>
    setDraft({ ...draft, ...change });

  async function save(): Promise<ScheduleState> {
    const saved = await api<ScheduleState>("/settings/schedule", "PUT", draft);
    setState(saved);
    setDraft(pick(saved));
    return saved;
  }
  async function act(kind: "save" | "run", f: () => Promise<void>) {
    setPending(kind);
    try {
      await f();
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setPending(null);
    }
  }

  const last = state.last_run;
  return (
    <form
      className="panel schedule"
      aria-labelledby={id + "title"}
      onSubmit={(e) => {
        e.preventDefault();
        void act("save", async () => {
          const saved = await save();
          onNotice(
            saved.enabled
              ? "Schedule saved: " + describeSchedule(saved) + "."
              : "Schedule saved. Nothing runs on its own.",
          );
        });
      }}
    >
      <div className="section-heading">
        <h2 id={id + "title"}>
          <CalendarClock size={20} strokeWidth={1.75} /> Scheduled upkeep
        </h2>
        <span className={"pill" + (state.enabled ? " pill-on" : "")}>
          {state.enabled ? "On · " + state.frequency : "Off"}
        </span>
      </div>
      <p>
        Reorganise projects on a routine, the same as Wiki health's "Reorganise
        all folders". Every proposal waits for your review, and a project with
        nothing new since its last run is skipped.
      </p>
      <label className="schedule-toggle">
        <input
          type="checkbox"
          role="switch"
          checked={draft.enabled}
          onChange={(e) => set({ enabled: e.target.checked })}
        />
        <span>
          <strong>Run on a schedule</strong>
          <small>Off means nothing runs on its own.</small>
        </span>
      </label>

      <div className="schedule-when">
        <div className="field">
          <span className="field-label" aria-hidden="true">
            Frequency
          </span>
          <Combobox
            label="Frequency"
            value={draft.frequency}
            searchable={false}
            options={[
              { value: "daily", label: "Daily" },
              { value: "weekly", label: "Weekly" },
              { value: "monthly", label: "Monthly" },
            ]}
            onChange={(v) => set({ frequency: v as Frequency })}
          />
        </div>
        {draft.frequency === "weekly" && (
          <div className="field">
            <span className="field-label" aria-hidden="true">
              Day of the week
            </span>
            <Combobox
              label="Day of the week"
              value={String(draft.weekday)}
              searchable={false}
              options={WEEKDAYS.map((d, i) => ({
                value: String(i),
                label: d,
              }))}
              onChange={(v) => set({ weekday: Number(v) })}
            />
          </div>
        )}
        {draft.frequency === "monthly" && (
          <div className="field">
            <span className="field-label" aria-hidden="true">
              Day of the month
            </span>
            <Combobox
              label="Day of the month"
              value={String(draft.day)}
              searchable={false}
              options={Array.from({ length: 28 }, (_, i) => ({
                value: String(i + 1),
                label: ordinal(i + 1),
              }))}
              onChange={(v) => set({ day: Number(v) })}
            />
          </div>
        )}
        <label className="field">
          <span className="field-label">
            Time{state.timezone ? ` (server time, ${state.timezone})` : ""}
          </span>
          <input
            type="time"
            step={60}
            required
            value={draft.time}
            onChange={(e) => e.target.value && set({ time: e.target.value })}
          />
        </label>
      </div>

      <ProjectScope
        label="Projects"
        legend="Projects to reorganise"
        projects={projects}
        value={draft.projects}
        onChange={(projects) => set({ projects })}
      />
      <p className="muted small schedule-note">
        Archived projects are always skipped.
      </p>

      <fieldset className="schedule-what">
        <legend className="field-label">What runs</legend>
        <label className="check">
          <input
            type="checkbox"
            checked={draft.reorganise}
            onChange={(e) => set({ reorganise: e.target.checked })}
          />
          Reorganise all folders
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={draft.duplicates}
            onChange={(e) => set({ duplicates: e.target.checked })}
          />
          Also check for duplicates
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={!!draft.connections}
            onChange={(e) => set({ connections: e.target.checked })}
          />
          Also find connections and conflicts across projects
        </label>
        {!(draft.reorganise || draft.duplicates || draft.connections) && (
          <p className="muted small">Choose at least one.</p>
        )}
      </fieldset>
      <p className="muted small">
        Uses the synthesis model above. Each folder is a paid model call with
        hosted providers. Projects with earlier proposals still queued or in
        review are skipped, so proposals never pile up.
      </p>

      <div className="schedule-status" aria-live="polite">
        <div>
          <span className="mono-label">Next run</span>
          <span>
            {state.enabled && state.next_run_at
              ? fmtWhen(state.next_run_at)
              : "Not scheduled"}
          </span>
        </div>
        <div>
          <span className="mono-label">Last run</span>
          <span>
            {last
              ? fmtWhen(last.started_at) + " — " + runSummary(last)
              : "Never"}
          </span>
        </div>
      </div>
      {state.runs.length > 0 && (
        <details className="schedule-log">
          <summary>Run log</summary>
          <ol>
            {state.runs.map((r) => (
              <li key={r.id}>
                <strong>
                  {fmtWhen(r.started_at)}
                  {r.trigger === "run_now" ? " · Run now" : " · Scheduled"}
                </strong>
                <span className="muted small">{runSummary(r)}</span>
                {r.projects.length > 0 && (
                  <ul>
                    {r.projects.map((p) => (
                      <li key={p.project_id}>
                        <span>{p.name ?? "Removed project"}</span>
                        <span className="muted small">{outcomeText(p)}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            ))}
          </ol>
        </details>
      )}
      <div className="actions schedule-actions">
        <button className="primary" disabled={!!pending || !dirty || invalid}>
          {pending === "save" ? "Saving…" : "Save schedule"}
        </button>
        <button
          type="button"
          disabled={!!pending || invalid || state.running}
          onClick={() =>
            void act("run", async () => {
              if (dirty) await save();
              const done = await api<ScheduleState & { run: Run }>(
                "/settings/schedule/run",
                "POST",
              );
              setState(done);
              setDraft(pick(done));
              onNotice("Run started: " + runSummary(done.run) + ".");
            })
          }
        >
          <Play size={15} strokeWidth={1.75} />
          {pending === "run" ? "Starting…" : "Run now"}
        </button>
        {dirty && <span className="muted small">Unsaved changes</span>}
      </div>
    </form>
  );
}

// One line in Wiki health: whether this project is on the schedule, with a way to Settings.
export function SchedulePointer({
  projectId,
  onOpenSettings,
}: {
  projectId: string;
  onOpenSettings: () => void;
}) {
  const [state, setState] = useState<ScheduleState | null>(null);
  useEffect(() => {
    api<ScheduleState>("/settings/schedule")
      .then(setState)
      .catch(() => setState(null));
  }, [projectId]);
  if (!state) return null;
  const included =
    state.enabled && (!state.projects || state.projects.includes(projectId));
  return (
    <p className="schedule-pointer small">
      <CalendarClock size={15} strokeWidth={1.75} aria-hidden="true" />
      <span>
        {included
          ? "Scheduled: " +
            describeSchedule(state) +
            (state.next_run_at
              ? " · next run " + fmtWhen(state.next_run_at)
              : "")
          : state.enabled
            ? "Not scheduled for this project"
            : "Not scheduled"}
      </span>
      <button type="button" className="link-button" onClick={onOpenSettings}>
        {state.enabled ? "Change in Settings" : "Set up in Settings"}
      </button>
    </p>
  );
}
