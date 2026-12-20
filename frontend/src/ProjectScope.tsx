import { Combobox } from "./Combobox";

type ScopeProject = { id: string; name: string; archived: boolean };

export function scopeSummary(
  scope: string[] | null,
  projects: ScopeProject[],
): string {
  if (!scope) return "All projects";
  const names = scope.map(
    (id) => projects.find((p) => p.id === id)?.name ?? "Removed project",
  );
  return names.length > 3
    ? names.length + " projects"
    : "Only " + names.join(", ");
}

// null: every project, including later ones. A list: only those projects.
export function ProjectScope({
  label,
  projects,
  value,
  onChange,
  legend = "Projects this agent can use",
  disabled = false,
}: {
  label: string;
  projects: ScopeProject[];
  value: string[] | null;
  onChange: (value: string[] | null) => void;
  legend?: string;
  disabled?: boolean;
}) {
  return (
    <div className="project-scope">
      <div className="field">
        <span className="field-label" aria-hidden="true">
          {label}
        </span>
        <Combobox
          label={label}
          className="input-sized"
          value={value ? "selected" : "all"}
          searchable={false}
          disabled={disabled}
          options={[
            { value: "all", label: "All projects, including new ones" },
            ...(projects.length
              ? [{ value: "selected", label: "Selected projects only" }]
              : []),
          ]}
          onChange={(v) => onChange(v === "all" ? null : (value ?? []))}
        />
      </div>
      {value && (
        <fieldset disabled={disabled}>
          <legend>{legend}</legend>
          {projects.map((p) => (
            <label className="check" key={p.id}>
              <input
                type="checkbox"
                checked={value.includes(p.id)}
                onChange={(e) =>
                  onChange(
                    e.target.checked
                      ? [...value, p.id]
                      : value.filter((id) => id !== p.id),
                  )
                }
              />
              {p.name}
              {p.archived ? " (archived)" : ""}
            </label>
          ))}
          {!value.length && (
            <p className="muted small">Select at least one project.</p>
          )}
        </fieldset>
      )}
    </div>
  );
}
