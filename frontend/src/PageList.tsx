import React, { useEffect, useMemo, useState } from "react";
import { ChevronRight, FileText, LockKeyhole } from "lucide-react";

export type PageSummary = {
  concept_id: string;
  title: string;
  type: string;
  description?: string;
  tags: string[];
  protected?: boolean;
  status?: string;
  excerpt?: string;
  support?: "supported" | "partial" | "unsupported";
  uncited_blocks?: number;
};

// Pages the wiki lists: captured sources live in the Source library, and the generated
// index and log are MACE's own bookkeeping.
// Sources, and the index and log MACE generates (the root ones and each folder's index), are not
// knowledge pages: they are not listed or counted with them.
export function isWikiPage(cid: string): boolean {
  const name = cid.split("/").pop()!.toLowerCase();
  return !cid.startsWith("references/") && name !== "index" && name !== "log";
}

export const SUPPORT_LABEL: Record<string, string> = {
  partial: "Partly supported",
  unsupported: "No evidence",
};

// Why a page carries an evidence badge, for its tooltip and screen readers.
export function supportHint(p: {
  support?: string;
  uncited_blocks?: number;
}): string {
  const n = p.uncited_blocks ?? 0;
  if (p.support === "unsupported" && !n)
    return "No paragraph has a supporting source";
  return `${n} paragraph${n === 1 ? " has" : "s have"} no supporting source`;
}

// The topic folder of a page: concepts/ops/runbook → concepts/ops. Root pages and
// pages directly under concepts/ have no folder of their own.
export function folderOf(cid: string): string {
  const parts = cid.split("/");
  if (parts[0] === "references") return "references";
  return parts.length > 2 ? parts.slice(0, -1).join("/") : "";
}

// The folder a page is listed under; the log sits with the sources.
function groupOf(cid: string): string {
  return cid === "log" ? "references" : folderOf(cid);
}

function folderLabel(folder: string): string {
  if (!folder) return "General";
  if (folder === "references") return "Sources & log";
  const name = folder.split("/").slice(1).join(" / ").replace(/-/g, " ");
  return name.charAt(0).toUpperCase() + name.slice(1);
}

// Wrap each searched word in <mark>. The excerpt is plain text from the server.
export function highlight(text: string, query: string): React.ReactNode {
  const words = (query.match(/[\p{L}\p{N}_]+/gu) || [])
    .filter((w) => w.length > 1)
    .map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (!words.length) return text;
  const pattern = new RegExp("(" + words.join("|") + ")", "giu");
  return text
    .split(pattern)
    .map((part, i) => (i % 2 ? <mark key={i}>{part}</mark> : part));
}

function Row({
  p,
  selected,
  query,
  onOpen,
  index,
  active,
  updating,
}: {
  updating?: boolean;
  p: PageSummary;
  selected: boolean;
  query: string;
  onOpen: (cid: string) => void;
  index?: number;
  active?: boolean;
}) {
  const inactive = p.status === "deprecated" || p.status === "draft";
  const evidence = p.support && SUPPORT_LABEL[p.support];
  const hintId = "evidence-" + p.concept_id;
  return (
    <button
      className={
        "page-link" +
        (selected ? " selected" : "") +
        (inactive ? " inactive" : "") +
        (active ? " active" : "") +
        (query ? " result" : "")
      }
      data-index={index}
      aria-current={selected ? "page" : undefined}
      aria-describedby={evidence ? hintId : undefined}
      onClick={() => onOpen(p.concept_id)}
    >
      <FileText size={15} strokeWidth={1.75} aria-hidden="true" />
      <span>
        <span className="page-title">{highlight(p.title, query)}</span>
        {query && p.excerpt ? (
          <small className="excerpt">{highlight(p.excerpt, query)}</small>
        ) : (
          <small>{p.concept_id}</small>
        )}
        {p.status === "deprecated" && (
          <span className="evidence-badge outdated">Out of date</span>
        )}
        {evidence && (
          <span
            className={"evidence-badge " + p.support}
            title={supportHint(p)}
            aria-hidden="true"
          >
            {evidence}
          </span>
        )}
        {query && (
          <small className="result-meta">
            {[
              p.type,
              folderLabel(groupOf(p.concept_id)),
              p.status === "draft" ? "draft" : "",
              ...p.tags.slice(0, 3).map((t) => "#" + t),
            ]
              .filter(Boolean)
              .join(" · ")}
          </small>
        )}
      </span>
      {evidence && (
        <span id={hintId} hidden>
          {evidence}: {supportHint(p)}
        </span>
      )}
      {updating && (
        <span
          className="updating-dot"
          role="img"
          title="Being updated"
          aria-label="Being updated"
        />
      )}
      {p.protected && (
        <LockKeyhole
          size={12}
          strokeWidth={1.75}
          aria-label="Protected"
          role="img"
          className="page-lock"
        />
      )}
    </button>
  );
}

// The page list: search results ranked by the server, or every page grouped by topic folder.
export function PageList({
  pages,
  results,
  query,
  selectedId,
  onOpen,
  projectId,
  updating = new Set<string>(),
  onLeaveTop,
}: {
  pages: PageSummary[];
  results: PageSummary[] | null;
  query: string;
  selectedId?: string;
  onOpen: (cid: string) => void;
  projectId: string;
  updating?: Set<string>;
  // ArrowUp on the first search result hands focus back, to the search box.
  onLeaveTop?: () => void;
}) {
  const storageKey = "mace-folders-" + projectId;
  const [closed, setClosed] = useState<Record<string, boolean>>(() => {
    try {
      return (
        JSON.parse(localStorage.getItem(storageKey) || "") || {
          references: true,
        }
      );
    } catch {
      return { references: true };
    }
  });
  const [active, setActive] = useState(0);
  useEffect(() => {
    try {
      localStorage.setItem(storageKey, JSON.stringify(closed));
    } catch {
      // Storage can be unavailable in private windows.
    }
  }, [closed]);
  useEffect(() => setActive(0), [query, results]);

  const groups = useMemo(() => {
    const byFolder = new Map<string, PageSummary[]>();
    for (const p of pages) {
      const f = groupOf(p.concept_id);
      if (!byFolder.has(f)) byFolder.set(f, []);
      byFolder.get(f)!.push(p);
    }
    const order = (f: string) => (f === "" ? 0 : f === "references" ? 2 : 1);
    return [...byFolder.entries()]
      .sort(
        ([a], [b]) =>
          order(a) - order(b) || folderLabel(a).localeCompare(folderLabel(b)),
      )
      .map(([folder, items]) => {
        const overview = items.find(
          (p) => p.concept_id === (folder ? folder + "/index" : "index"),
        );
        return {
          folder,
          overview,
          items: items
            .filter((p) => p !== overview)
            .sort((a, b) => a.title.localeCompare(b.title)),
        };
      });
  }, [pages]);

  if (results) {
    return (
      <nav
        aria-label="Search results"
        onKeyDown={(e) => {
          if (e.key === "ArrowDown" || e.key === "ArrowUp") {
            e.preventDefault();
            if (e.key === "ArrowUp" && active === 0 && onLeaveTop) {
              onLeaveTop();
              return;
            }
            const next = Math.max(
              0,
              Math.min(
                results.length - 1,
                active + (e.key === "ArrowDown" ? 1 : -1),
              ),
            );
            setActive(next);
            (
              e.currentTarget.querySelector(
                `[data-index="${next}"]`,
              ) as HTMLElement | null
            )?.focus();
          }
        }}
      >
        {results.map((p, i) => (
          <Row
            key={p.concept_id}
            p={p}
            index={i}
            active={i === active}
            selected={p.concept_id === selectedId}
            query={query}
            onOpen={onOpen}
          />
        ))}
        {results.length === 0 && (
          <p className="muted small tree-empty">
            Nothing matches “{query.trim()}”. Try fewer words, or clear the type
            and tag filters.
          </p>
        )}
      </nav>
    );
  }

  return (
    <nav aria-label="Pages">
      {groups.map(({ folder, overview, items }) => {
        const isClosed = !!closed[folder];
        const count = items.length + (overview ? 1 : 0);
        return (
          <section className="folder" key={folder || "root"}>
            <button
              className="folder-toggle"
              aria-expanded={!isClosed}
              onClick={() => setClosed({ ...closed, [folder]: !isClosed })}
            >
              <ChevronRight
                size={14}
                strokeWidth={1.75}
                aria-hidden="true"
                className={isClosed ? "" : "open"}
              />
              <span>{folderLabel(folder)}</span>
              <span className="folder-count">{count}</span>
            </button>
            {!isClosed && (
              <div className="folder-items">
                {overview && (
                  <Row
                    p={{ ...overview, title: "Overview" }}
                    selected={overview.concept_id === selectedId}
                    query=""
                    onOpen={onOpen}
                  />
                )}
                {items.map((p) => (
                  <Row
                    key={p.concept_id}
                    p={p}
                    selected={p.concept_id === selectedId}
                    updating={updating.has(p.concept_id)}
                    query=""
                    onOpen={onOpen}
                  />
                ))}
              </div>
            )}
          </section>
        );
      })}
      {pages.length === 0 && (
        <p className="muted small tree-empty">
          No pages yet. Add knowledge, or create the first page with +.
        </p>
      )}
    </nav>
  );
}
