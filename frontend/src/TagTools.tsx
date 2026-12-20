import { useEffect, useState } from "react";
import { Tag, X } from "lucide-react";
import { Combobox } from "./Combobox";
import { api } from "./api";
import { useDialog } from "./useDialog";

export type Count = { name: string; count: number };
export type TagStats = { tags: Count[]; types: Count[] };
type SimilarGroup = { suggested: string; tags: Count[]; reasons: string[] };

// The same rules as the server's normalize_tags, so the editor shows what will be saved.
export function normalizeTag(tag: string): string {
  return tag
    .trim()
    .replace(/^#+/, "")
    .toLowerCase()
    .replace(/[\s_]+/g, "-")
    .replace(/-+/g, "-")
    .replace(/^-|-$/g, "");
}

const FRONTMATTER = /^---\r?\n([\s\S]*?)\r?\n---(\r?\n|$)/;

// Tags from a page's frontmatter: `tags: [a, b]` or a `tags:` block list.
export function readTags(markdown: string): string[] {
  const fm = markdown.match(FRONTMATTER)?.[1];
  if (!fm) return [];
  const flow = fm.match(/^tags:[ \t]*\[(.*)\][ \t]*$/m);
  if (flow)
    return flow[1]
      .split(",")
      .map((t) => t.trim().replace(/^["']|["']$/g, ""))
      .filter(Boolean);
  const block = fm.match(/^tags:[ \t]*\r?\n((?:[ \t]*-[^\n]*\r?\n?)+)/m);
  if (block)
    return block[1]
      .split("\n")
      .map((l) =>
        l
          .replace(/^\s*-\s*/, "")
          .trim()
          .replace(/^["']|["']$/g, ""),
      )
      .filter(Boolean);
  const single = fm.match(/^tags:[ \t]*(\S.*)$/m);
  return single ? [single[1].trim()] : [];
}

// Replace the frontmatter's tags with a flow list, or add one; other lines stay as written.
export function writeTags(markdown: string, tags: string[]): string {
  const line = tags.length
    ? "tags: [" + tags.map((t) => JSON.stringify(t)).join(", ") + "]"
    : "";
  const m = markdown.match(FRONTMATTER);
  if (!m) return line ? "---\n" + line + "\n---\n\n" + markdown : markdown;
  let fm = m[1].replace(/^tags:.*(\r?\n[ \t]*-[^\n]*)*/m, "\u0000");
  if (fm.includes("\u0000"))
    fm = fm.replace(/\u0000\r?\n?/, line ? line + "\n" : "").replace(/\n$/, "");
  else if (line) fm = fm + "\n" + line;
  return "---\n" + fm + "\n---" + m[2] + markdown.slice(m[0].length);
}

const STATUS: Record<string, string> = {
  verified: "Verified",
  stale: "Changed since verified",
  unverified: "Unverified",
};

const SUPPORT: Record<string, string> = {
  supported: "Supported",
  partial: "Partly supported",
  unsupported: "No evidence",
};

// Type and tag pickers with page counts, and the active filters as removable chips.
export function TagFilters({
  stats,
  type,
  tags,
  onType,
  onTags,
  status = "",
  onStatus,
  support = "",
  onSupport,
}: {
  stats: TagStats;
  type: string;
  tags: string[];
  onType: (type: string) => void;
  onTags: (tags: string[]) => void;
  status?: string;
  onStatus?: (status: string) => void;
  // Only offered when the service reports evidence for pages.
  support?: string;
  onSupport?: (support: string) => void;
}) {
  return (
    <div className="tag-filters">
      <div className="filters">
        <Combobox
          className="filter-picker"
          label="Filter by type"
          value={type}
          searchable={stats.types.length > 6}
          searchPlaceholder="Find a type…"
          trigger={<span className="filter-trigger">{type || "Type"}</span>}
          options={[
            { value: "", label: "Any type" },
            ...stats.types.map((t) => ({
              value: t.name,
              label: t.name,
              meta: String(t.count),
            })),
          ]}
          onChange={onType}
        />
        <Combobox
          className="filter-picker"
          label="Filter by tag"
          value=""
          searchable
          searchPlaceholder="Find a tag…"
          emptyText={stats.tags.length ? "No tag matches." : "No tags yet."}
          trigger={<span className="filter-trigger">Tag</span>}
          options={stats.tags
            .filter((t) => !tags.includes(t.name))
            .map((t) => ({
              value: t.name,
              label: "#" + t.name,
              meta: String(t.count),
            }))}
          onChange={(t) => onTags([...tags, t])}
        />
        {onStatus && (
          <Combobox
            className="filter-picker status-picker"
            label="Filter by verification"
            value={status}
            searchable={false}
            trigger={
              <span className="filter-trigger">
                {STATUS[status] || "Verification"}
              </span>
            }
            options={[
              { value: "", label: "Any status" },
              ...Object.entries(STATUS).map(([value, label]) => ({
                value,
                label,
              })),
            ]}
            onChange={onStatus}
          />
        )}
        {onSupport && (
          <Combobox
            className="filter-picker support-picker"
            label="Filter by evidence"
            value={support}
            searchable={false}
            trigger={
              <span className="filter-trigger">
                {SUPPORT[support] || "Evidence"}
              </span>
            }
            options={[
              { value: "", label: "All" },
              ...Object.entries(SUPPORT).map(([value, label]) => ({
                value,
                label,
              })),
            ]}
            onChange={onSupport}
          />
        )}
      </div>
      {(type || tags.length > 0 || status || support) && (
        <div className="chips" aria-label="Active filters">
          {type && (
            <button
              className="chip"
              aria-label={"Remove type filter " + type}
              onClick={() => onType("")}
            >
              {type} <X size={12} strokeWidth={2} aria-hidden="true" />
            </button>
          )}
          {status && onStatus && (
            <button
              className="chip"
              aria-label={"Remove verification filter " + STATUS[status]}
              onClick={() => onStatus("")}
            >
              {STATUS[status]}{" "}
              <X size={12} strokeWidth={2} aria-hidden="true" />
            </button>
          )}
          {support && onSupport && (
            <button
              className="chip"
              aria-label={"Remove evidence filter " + SUPPORT[support]}
              onClick={() => onSupport("")}
            >
              {SUPPORT[support]}{" "}
              <X size={12} strokeWidth={2} aria-hidden="true" />
            </button>
          )}
          {tags.map((t) => (
            <button
              className="chip"
              key={t}
              aria-label={"Remove tag filter " + t}
              onClick={() => onTags(tags.filter((x) => x !== t))}
            >
              #{t} <X size={12} strokeWidth={2} aria-hidden="true" />
            </button>
          ))}
          {(type ? 1 : 0) + (status ? 1 : 0) + (support ? 1 : 0) + tags.length >
            1 && (
            <button
              className="chip-clear"
              onClick={() => {
                onType("");
                onTags([]);
                onStatus?.("");
                onSupport?.("");
              }}
            >
              Clear
            </button>
          )}
        </div>
      )}
    </div>
  );
}

// Tags on the page being edited: type to add, Enter or comma to confirm, suggestions with counts.
export function TagField({
  tags,
  known,
  onChange,
  disabled,
}: {
  tags: string[];
  known: Count[];
  onChange: (tags: string[]) => void;
  disabled?: boolean;
}) {
  const [text, setText] = useState("");
  // -1: Enter adds what was typed. Arrow keys pick a suggestion instead.
  const [active, setActive] = useState(-1);
  const suggestions = known
    .filter(
      (t) =>
        !tags.includes(t.name) &&
        text.trim() &&
        t.name.includes(normalizeTag(text)),
    )
    .slice(0, 6);
  function add(raw: string) {
    const t = normalizeTag(raw);
    if (t && !tags.includes(t)) onChange([...tags, t]);
    setText("");
    setActive(-1);
  }
  return (
    <div className="tag-field">
      <span className="field-label" id="tag-field-label">
        Tags
      </span>
      <div className="tag-field-box">
        {tags.map((t) => (
          <span className="chip" key={t}>
            #{t}
            <button
              type="button"
              aria-label={"Remove tag " + t}
              disabled={disabled}
              onClick={() => onChange(tags.filter((x) => x !== t))}
            >
              <X size={12} strokeWidth={2} aria-hidden="true" />
            </button>
          </span>
        ))}
        <input
          aria-labelledby="tag-field-label"
          placeholder={tags.length ? "Add a tag" : "Add tags, e.g. release"}
          value={text}
          disabled={disabled}
          onChange={(e) => {
            const v = e.target.value;
            if (v.endsWith(",")) add(v.slice(0, -1));
            else {
              setText(v);
              setActive(-1);
            }
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              if (text.trim()) add(suggestions[active]?.name ?? text);
            } else if (e.key === "ArrowDown" && suggestions.length) {
              e.preventDefault();
              setActive((i) => Math.min(suggestions.length - 1, i + 1));
            } else if (e.key === "ArrowUp" && suggestions.length) {
              e.preventDefault();
              setActive((i) => Math.max(-1, i - 1));
            } else if (e.key === "Escape" && active >= 0) {
              e.preventDefault();
              setActive(-1);
            } else if (e.key === "Backspace" && !text && tags.length)
              onChange(tags.slice(0, -1));
          }}
        />
      </div>
      {suggestions.length > 0 && (
        <div className="tag-suggestions" aria-label="Known tags">
          {suggestions.map((t, i) => (
            <button
              type="button"
              key={t.name}
              className={i === active ? "active" : ""}
              aria-current={i === active || undefined}
              onClick={() => add(t.name)}
            >
              #{t.name} <span>{t.count}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

// All tags with counts, likely duplicates to merge, and renaming.
export function ManageTags({
  prefix,
  readOnly,
  onClose,
  onChanged,
  onFilter,
}: {
  prefix: string;
  readOnly: boolean;
  onClose: () => void;
  onChanged: (
    message: string,
    renamed: { sources: string[]; target: string },
  ) => Promise<void>;
  onFilter: (tag: string) => void;
}) {
  const [stats, setStats] = useState<TagStats | null>(null);
  const [similar, setSimilar] = useState<SimilarGroup[]>([]);
  const [renaming, setRenaming] = useState("");
  const [newName, setNewName] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const dialog = useDialog<HTMLElement>(() => {
    if (!busy) onClose();
  });
  async function load() {
    const [s, g] = await Promise.all([
      api<TagStats>(prefix + "/tags"),
      api<{ groups: SimilarGroup[] }>(prefix + "/tags/similar"),
    ]);
    setStats(s);
    setSimilar(g.groups);
  }
  useEffect(() => {
    void load().catch((e) => setError(e.message));
  }, [prefix]);
  // Merge each source tag into the target in turn, stopping at the first error, and
  // report once at the end.
  async function merge(sources: string[], target: string) {
    setBusy(true);
    setError("");
    const done: string[] = [];
    const pages = new Set<string>();
    let final = target;
    try {
      for (const source of sources) {
        const r = await api<{ pages: string[]; target: string }>(
          prefix + "/tags/merge",
          "POST",
          { source, target },
        );
        done.push(source);
        r.pages.forEach((p) => pages.add(p));
        final = r.target;
      }
      setRenaming("");
    } catch (e: any) {
      setError(e.message);
    } finally {
      if (done.length) {
        await load().catch(() => {});
        await onChanged(
          `${done.map((s) => "#" + s).join(", ")} ${done.length === 1 ? "is" : "are"} now #${final} on ${pages.size} page${pages.size === 1 ? "" : "s"}.`,
          { sources: done, target: final },
        ).catch(() => {});
      }
      setBusy(false);
    }
  }
  const reasonText: Record<string, string> = {
    hyphen: "hyphens differ",
    plural: "singular and plural",
    spelling: "spelled alike",
  };
  return (
    <div className="modal-backdrop">
      <section
        className="modal wide"
        ref={dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby="tags-title"
      >
        <button className="close" aria-label="Close tags" onClick={onClose}>
          <X size={20} />
        </button>
        <h2 id="tags-title">Tags</h2>
        <p>
          MACE writes every tag in lowercase with hyphens. Merging or renaming a
          tag changes every page that has it, as one logged change.
        </p>
        {error && (
          <div className="banner error" role="alert">
            {error}
          </div>
        )}
        {similar.length > 0 && (
          <section className="tag-section" aria-labelledby="similar-title">
            <h3 id="similar-title">Possible duplicates</h3>
            {similar.map((g) => (
              <div className="similar-group" key={g.suggested}>
                <span>
                  {g.tags.map((t) => (
                    <span className="chip static" key={t.name}>
                      #{t.name} <small>{t.count}</small>
                    </span>
                  ))}
                  <small className="muted">
                    {g.reasons.map((r) => reasonText[r] || r).join(" · ")}
                  </small>
                </span>
                <button
                  disabled={busy || readOnly}
                  onClick={() =>
                    void merge(
                      g.tags
                        .map((t) => t.name)
                        .filter((name) => name !== g.suggested),
                      g.suggested,
                    )
                  }
                >
                  Merge into #{g.suggested}
                </button>
              </div>
            ))}
          </section>
        )}
        <section className="tag-section" aria-labelledby="all-tags-title">
          <h3 id="all-tags-title">
            All tags <span className="muted">{stats?.tags.length ?? ""}</span>
          </h3>
          {!stats && <span className="skeleton" style={{ height: 120 }} />}
          {stats?.tags.length === 0 && (
            <p className="muted">No page has tags yet.</p>
          )}
          <ul className="tag-table">
            {stats?.tags.map((t) => (
              <li key={t.name}>
                {renaming === t.name ? (
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      void merge([t.name], newName);
                    }}
                  >
                    <input
                      autoFocus
                      aria-label={"New name for " + t.name}
                      value={newName}
                      onChange={(e) => setNewName(e.target.value)}
                    />
                    <button className="primary" disabled={busy}>
                      Rename
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => setRenaming("")}
                    >
                      Cancel
                    </button>
                  </form>
                ) : (
                  <>
                    <button
                      className="tag-name"
                      onClick={() => onFilter(t.name)}
                      title="Show pages with this tag"
                    >
                      <Tag size={13} strokeWidth={1.75} aria-hidden="true" />#
                      {t.name}
                    </button>
                    <span className="muted">
                      {t.count} page{t.count === 1 ? "" : "s"}
                    </span>
                    <button
                      className="subtle"
                      disabled={busy || readOnly}
                      onClick={() => {
                        setRenaming(t.name);
                        setNewName(t.name);
                      }}
                    >
                      Rename or merge
                    </button>
                  </>
                )}
              </li>
            ))}
          </ul>
        </section>
      </section>
    </div>
  );
}
