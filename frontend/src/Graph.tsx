import { useEffect, useMemo, useRef, useState } from "react";
import { List, Network, X } from "lucide-react";
import { api } from "./api";
import { Combobox } from "./Combobox";
import { SUPPORT_LABEL } from "./PageList";
import { folderName } from "./WikiHealth";

export type GraphNode = {
  id: string;
  kind: "page" | "source";
  title: string;
  folder: string;
  tags: string[];
  evidence: "supported" | "partial" | "unsupported" | null;
  degree: number;
  summary?: string;
  status?: string;
  source_id?: string;
  // Set on nodes of another project, in the workspace graph and for cross-project links.
  project_id?: string;
  project_name?: string;
  concept_id?: string;
  external?: boolean;
};
export type GraphEdge = {
  source: string;
  target: string;
  kind: "link" | "cites" | "connection" | "conflict";
  relation?: string;
};
export type GraphData = {
  nodes: GraphNode[];
  edges: GraphEdge[];
  truncated: boolean;
};

// Calm categories drawn from the brand's paper and ink: muted enough to sit on Paper,
// light enough to read on Ink. Gold stays the one accent, for the selected page.
const PALETTE = [
  "#5b7db1",
  "#5f9473",
  "#c0785a",
  "#8e6c9e",
  "#4f9696",
  "#b5677a",
  "#8a8a4a",
  "#7a8699",
];
const SOURCE_COLOR = "#9aa0a6";
const GOLD = "#f5c518";
const CONFLICT = "#c8463f";

const EVIDENCE_LABEL: Record<string, string> = {
  supported: "Supported",
  partial: "Partly supported",
  unsupported: "No evidence",
};

const idOf = (v: any): string => (typeof v === "object" && v ? v.id : v);
const radius = (n: GraphNode) =>
  n.kind === "source" ? 2.4 : 3.2 + Math.sqrt(n.degree) * 1.7;

function reducedMotion() {
  return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
}
function hasWebGL() {
  try {
    const c = document.createElement("canvas");
    return !!(c.getContext("webgl2") || c.getContext("webgl"));
  } catch {
    return false;
  }
}
function cssVar(name: string, fallback: string) {
  return (
    getComputedStyle(document.documentElement).getPropertyValue(name).trim() ||
    fallback
  );
}
// "#rrggbb" with an alpha, for dimming nodes that are not near the hovered one.
function fade(hex: string, alpha: number) {
  if (!hex.startsWith("#") || hex.length !== 7) return hex;
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${alpha})`;
}
function nodeLabel(n: GraphNode) {
  const div = document.createElement("div");
  div.className = "graph-tooltip";
  const strong = document.createElement("strong");
  strong.textContent = n.title;
  const small = document.createElement("small");
  small.textContent =
    n.kind === "source"
      ? "Source"
      : [
          n.project_name,
          folderName(n.folder),
          n.evidence ? EVIDENCE_LABEL[n.evidence] : "",
        ]
          .filter(Boolean)
          .join(" · ");
  div.append(strong, small);
  return div;
}

export function folderLabel(folder: string) {
  if (folder === "references") return "Sources";
  return folderName(folder);
}

const loadWorkspace = () => api<GraphData>("/workspace/graph");

export function Graph({
  prefix,
  connected = false,
  onOpenPage,
  onOpenHealth,
  version,
}: {
  prefix: string;
  // The project connects with others: the workspace graph is on offer too.
  connected?: boolean;
  onOpenPage: (cid: string, projectId?: string) => void;
  onOpenHealth?: () => void;
  version?: unknown;
}) {
  const [scope, setScope] = useState<"project" | "workspace">("project");
  const load = connected && scope === "workspace" ? loadWorkspace : undefined;
  const colorBy = load ? "project" : "folder";
  const title = load ? "Workspace graph" : "Graph";
  const eyebrow = load ? "HOW PROJECTS CONNECT" : "HOW PAGES CONNECT";
  const [data, setData] = useState<GraphData | null>(null);
  const [error, setError] = useState("");
  const [mode, setMode] = useState<"2d" | "3d">("2d");
  const [showSources, setShowSources] = useState(false);
  const [folder, setFolder] = useState("");
  const [tag, setTag] = useState("");
  const [evidence, setEvidence] = useState("");
  const [focusDepth, setFocusDepth] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);
  const [listView, setListView] = useState(false);
  const [webgl] = useState(hasWebGL);
  const [ready, setReady] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const graph = useRef<any>(null);
  const hovered = useRef<string | null>(null);
  const selectedRef = useRef<string | null>(null);
  selectedRef.current = selected;

  useEffect(() => {
    let live = true;
    setError("");
    (load
      ? load()
      : api<GraphData>(prefix + "/graph?sources=" + (showSources ? 1 : 0))
    )
      .then((d) => live && setData(d))
      .catch((e) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [prefix, showSources, version, scope, connected]);
  useEffect(() => {
    setSelected(null);
    setFolder("");
    setFocusDepth(0);
  }, [scope]);

  const byId = useMemo(
    () => new Map((data?.nodes || []).map((n) => [n.id, n])),
    [data],
  );
  const pageCount = (data?.nodes || []).filter((n) => n.kind === "page").length;
  const pageLinks = (data?.edges || []).filter(
    (e) => e.kind !== "cites",
  ).length;
  const folders = useMemo(
    () =>
      [
        ...new Set(
          (data?.nodes || [])
            .filter((n) => n.kind === "page")
            .map((n) => (colorBy === "project" ? n.project_id! : n.folder)),
        ),
      ].sort(),
    [data, colorBy],
  );
  const colorOf = useMemo(() => {
    const index = new Map(folders.map((f, i) => [f, i]));
    return (n: GraphNode) =>
      n.kind === "source"
        ? SOURCE_COLOR
        : PALETTE[
            (index.get(colorBy === "project" ? n.project_id! : n.folder) || 0) %
              PALETTE.length
          ];
  }, [folders, colorBy]);
  const tags = useMemo(
    () =>
      [...new Set((data?.nodes || []).flatMap((n) => n.tags))].sort((a, b) =>
        a.localeCompare(b),
      ),
    [data],
  );
  const neighbours = useMemo(() => {
    const m = new Map<string, Set<string>>();
    for (const e of data?.edges || []) {
      if (!m.has(e.source)) m.set(e.source, new Set());
      if (!m.has(e.target)) m.set(e.target, new Set());
      m.get(e.source)!.add(e.target);
      m.get(e.target)!.add(e.source);
    }
    return m;
  }, [data]);

  // The nodes and edges the filters and focus leave.
  const shown = useMemo(() => {
    if (!data) return { nodes: [] as GraphNode[], edges: [] as GraphEdge[] };
    let keep = new Set(
      data.nodes
        .filter(
          (n) =>
            n.kind === "page" &&
            (!folder ||
              (colorBy === "project" ? n.project_id : n.folder) === folder) &&
            (!tag || n.tags.includes(tag)) &&
            (!evidence || n.evidence === evidence),
        )
        .map((n) => n.id),
    );
    if (focusDepth && selected && byId.get(selected)?.kind === "page") {
      let frontier = new Set([selected]);
      const near = new Set([selected]);
      for (let d = 0; d < focusDepth; d++) {
        const next = new Set<string>();
        for (const id of frontier)
          for (const n of neighbours.get(id) || [])
            if (!near.has(n) && byId.get(n)?.kind === "page") {
              near.add(n);
              next.add(n);
            }
        frontier = next;
      }
      keep = new Set([...near].filter((id) => keep.has(id) || id === selected));
    }
    // A source stays when a page it supports stays.
    for (const e of data.edges)
      if (e.kind === "cites" && keep.has(e.source)) keep.add(e.target);
    return {
      nodes: data.nodes.filter((n) => keep.has(n.id)),
      edges: data.edges.filter((e) => keep.has(e.source) && keep.has(e.target)),
    };
  }, [
    data,
    folder,
    tag,
    evidence,
    focusDepth,
    selected,
    byId,
    neighbours,
    colorBy,
  ]);
  // Labels for the best connected pages only, so a large graph stays legible.
  const labelled = useMemo(() => {
    const ranked = shown.nodes
      .filter((n) => n.kind === "page" && n.degree > 0)
      .sort((a, b) => b.degree - a.degree);
    const narrow = (box.current?.clientWidth || 1000) < 600;
    const count = shown.nodes.length <= 30 ? ranked.length : narrow ? 6 : 12;
    return new Set(ranked.slice(0, count).map((n) => n.id));
  }, [shown]);

  const lit = (id: string) => {
    const h = hovered.current || selectedRef.current;
    if (!h) return true;
    return id === h || !!neighbours.get(h)?.has(id);
  };
  const helpers = useRef({ lit, colorOf, labelled });
  helpers.current = { lit, colorOf, labelled };

  const empty = !!data && (pageCount === 0 || pageLinks === 0);
  const canRender = mode === "2d" || webgl;

  // One graph instance per mode, made after its library loads on demand.
  useEffect(() => {
    if (!box.current || empty || !canRender || !data) return;
    let cancelled = false;
    const el = box.current;
    const still = reducedMotion();
    setReady(false);
    const loading =
      mode === "2d" ? import("force-graph") : import("3d-force-graph");
    loading.then((module: any) => {
      if (cancelled) return;
      const Kind = module.default;
      const g = new Kind(el);
      const ink = cssVar("--text", "#0e1116");
      const bg = cssVar("--bg", "#faf6ee");
      const line = cssVar("--line-strong", "rgba(14,17,22,0.24)");
      g.width(el.clientWidth)
        .height(el.clientHeight)
        .backgroundColor(mode === "2d" ? "rgba(0,0,0,0)" : bg)
        .nodeId("id")
        .nodeLabel((n: GraphNode) => nodeLabel(n))
        .linkColor((l: any) => {
          const lit = helpers.current.lit;
          const near =
            lit(idOf(l.source)) &&
            lit(idOf(l.target)) &&
            (!hovered.current && !selectedRef.current
              ? true
              : [idOf(l.source), idOf(l.target)].includes(
                  hovered.current || selectedRef.current!,
                ));
          if (l.kind === "conflict")
            return near ? CONFLICT : fade(CONFLICT, 0.2);
          return near ? line : fade("#808080", 0.12);
        })
        .linkWidth((l: any) =>
          l.kind === "cites" ? 0.6 : l.kind === "conflict" ? 1.6 : 1,
        )
        .onNodeHover((n: GraphNode | null) => {
          hovered.current = n ? n.id : null;
          el.style.cursor = n ? "pointer" : "";
          if (mode === "3d") refresh3d(g);
        })
        .onNodeClick((n: GraphNode) => setSelected(n.id))
        .onBackgroundClick(() => setSelected(null));
      if (still) g.warmupTicks(200).cooldownTicks(0);
      else g.cooldownTime(6000);
      if (mode === "2d") {
        g.linkLineDash((l: any) =>
          l.kind === "connection" || l.kind === "conflict" ? [3, 2] : null,
        )
          .nodeRelSize(1)
          .nodeVal((n: GraphNode) => radius(n) ** 2)
          .nodeCanvasObject(
            (n: any, ctx: CanvasRenderingContext2D, scale: number) => {
              const { lit, colorOf, labelled } = helpers.current;
              const r = radius(n);
              const on = lit(n.id);
              const color = colorOf(n);
              ctx.beginPath();
              ctx.arc(n.x, n.y, r, 0, 2 * Math.PI);
              ctx.fillStyle = n.external ? bg : on ? color : fade(color, 0.18);
              ctx.fill();
              if (n.external) {
                ctx.lineWidth = 1.2 / Math.min(scale, 2);
                ctx.strokeStyle = on ? color : fade(color, 0.3);
                ctx.stroke();
              }
              if (n.evidence === "unsupported") {
                // A ring marks a page whose paragraphs cite no evidence.
                ctx.beginPath();
                ctx.arc(n.x, n.y, r + 1.6, 0, 2 * Math.PI);
                ctx.lineWidth = 0.9;
                ctx.strokeStyle = on ? ink : fade("#808080", 0.25);
                ctx.stroke();
              }
              if (n.id === selectedRef.current) {
                ctx.beginPath();
                ctx.arc(n.x, n.y, r + 3.2, 0, 2 * Math.PI);
                ctx.lineWidth = 2;
                ctx.strokeStyle = GOLD;
                ctx.stroke();
              }
              const h = hovered.current || selectedRef.current;
              const showLabel =
                n.kind === "page" &&
                (labelled.has(n.id) ? on : h ? on && scale > 0.6 : false);
              if (showLabel || n.id === h) {
                const size = Math.max(11 / scale, 2.2);
                ctx.font = `${n.id === h ? 600 : 500} ${size}px Inter, ui-sans-serif, sans-serif`;
                ctx.textAlign = "center";
                ctx.textBaseline = "top";
                const text =
                  n.title.length > 32 ? n.title.slice(0, 30) + "…" : n.title;
                ctx.lineWidth = 3 / scale;
                ctx.strokeStyle = bg;
                ctx.strokeText(text, n.x, n.y + r + 2.5);
                ctx.fillStyle = ink;
                ctx.fillText(text, n.x, n.y + r + 2.5);
              }
            },
          )
          .nodePointerAreaPaint(
            (n: any, color: string, ctx: CanvasRenderingContext2D) => {
              ctx.fillStyle = color;
              ctx.beginPath();
              ctx.arc(n.x, n.y, radius(n) + 2, 0, 2 * Math.PI);
              ctx.fill();
            },
          )
          .minZoom(0.3)
          .maxZoom(12);
      } else {
        g.showNavInfo(false)
          .nodeRelSize(1.4)
          .nodeVal((n: GraphNode) => radius(n) ** 2 / 4)
          .nodeOpacity(0.95)
          .linkOpacity(0.5)
          .nodeColor((n: GraphNode) => {
            const { lit, colorOf } = helpers.current;
            if (n.id === selectedRef.current) return GOLD;
            return lit(n.id) ? colorOf(n) : fade(colorOf(n), 0.15);
          });
      }
      g.graphData({
        nodes: shown.nodes.map((n) => ({ ...n })),
        links: shown.edges.map((e) => ({ ...e })),
      });
      if (still) g.zoomToFit(0, 40);
      else g.onEngineStop(() => fitOnce(g));
      graph.current = g;
      setReady(true);
    });
    const resize = new ResizeObserver(() => {
      graph.current?.width(el.clientWidth).height(el.clientHeight);
    });
    resize.observe(el);
    return () => {
      cancelled = true;
      resize.disconnect();
      graph.current?._destructor?.();
      graph.current = null;
      el.replaceChildren();
    };
    // The instance is rebuilt for a new mode or a new data set; filters update it below.
  }, [mode, data, empty, canRender]);

  const fitted = useRef(false);
  function fitOnce(g: any) {
    if (fitted.current) return;
    fitted.current = true;
    g.zoomToFit(400, 40);
  }
  useEffect(() => {
    fitted.current = false;
  }, [mode, data]);

  // Filters and focus change which nodes the instance draws, without a new layout for the rest.
  useEffect(() => {
    const g = graph.current;
    if (!g || !ready) return;
    const current = new Map<string, any>(
      g.graphData().nodes.map((n: any) => [n.id, n]),
    );
    g.graphData({
      nodes: shown.nodes.map((n) => current.get(n.id) || { ...n }),
      links: shown.edges.map((e) => ({ ...e })),
    });
  }, [shown, ready]);

  function refresh3d(g: any) {
    g.nodeColor(g.nodeColor()).linkColor(g.linkColor());
  }
  // A new selection redraws the highlight; in 3D the colours are rebuilt.
  useEffect(() => {
    const g = graph.current;
    if (!g) return;
    if (mode === "3d") refresh3d(g);
    else g.nodeCanvasObject(g.nodeCanvasObject());
  }, [selected, mode]);

  function focusOn(id: string) {
    setSelected(id);
    const g = graph.current;
    if (!g) return;
    const node = g.graphData().nodes.find((n: any) => n.id === id);
    if (!node || node.x === undefined) return;
    const ms = reducedMotion() ? 0 : 600;
    if (mode === "2d") {
      g.centerAt(node.x, node.y, ms);
      g.zoom(Math.max(g.zoom(), 3), ms);
    } else {
      const distance = 90;
      const ratio =
        1 + distance / Math.max(1, Math.hypot(node.x, node.y, node.z));
      g.cameraPosition(
        { x: node.x * ratio, y: node.y * ratio, z: node.z * ratio },
        node,
        ms,
      );
    }
  }

  const sel = selected ? byId.get(selected) : undefined;
  const outgoing = (data?.edges || []).filter(
    (e) => sel && e.source === sel.id,
  );
  const incoming = (data?.edges || []).filter(
    (e) => sel && e.target === sel.id,
  );
  const options = (data?.nodes || [])
    .filter((n) => n.kind === "page")
    .map((n) => ({
      value: n.id,
      label: n.title,
      description: n.project_name || folderLabel(n.folder),
    }));
  const chip = (id: string, kind?: string) => {
    const n = byId.get(id);
    if (!n) return null;
    return (
      <button
        key={id + (kind || "")}
        className={"chip static" + (kind === "conflict" ? " conflict" : "")}
        onClick={() => focusOn(id)}
        title={kind === "conflict" ? "Open conflict" : undefined}
      >
        {n.title}
        {n.project_name && <small>{n.project_name}</small>}
      </button>
    );
  };

  return (
    <section className="content graph-content">
      <div className="page-heading">
        <div>
          <p className="eyebrow">{eyebrow}</p>
          <h1>{title}</h1>
          <p>
            {data
              ? `${pageCount} page${pageCount === 1 ? "" : "s"} · ${pageLinks} link${pageLinks === 1 ? "" : "s"}` +
                (data.truncated
                  ? " · showing the 5,000 best connected nodes"
                  : "")
              : "Loading…"}
          </p>
        </div>
        <div className="graph-modes">
          {connected && (
            <div className="segmented" role="group" aria-label="Graph scope">
              {(
                [
                  ["project", "This project"],
                  ["workspace", "Workspace"],
                ] as const
              ).map(([k, label]) => (
                <button
                  key={k}
                  aria-pressed={scope === k}
                  onClick={() => setScope(k)}
                >
                  {label}
                </button>
              ))}
            </div>
          )}
          <div className="segmented" role="group" aria-label="Graph view">
            {(
              [
                ["2d", "2D"],
                ["3d", "3D"],
              ] as const
            ).map(([k, label]) => (
              <button
                key={k}
                aria-pressed={mode === k}
                onClick={() => setMode(k)}
              >
                {label}
              </button>
            ))}
          </div>
          <button
            aria-pressed={listView}
            className={listView ? "toggle-on" : ""}
            onClick={() => setListView(!listView)}
          >
            {listView ? <Network size={16} /> : <List size={16} />}
            {listView ? "Graph" : "List view"}
          </button>
        </div>
      </div>
      {error && <p className="error">{error}</p>}
      {data && !empty && (
        <div className="graph-toolbar">
          <Combobox
            className="graph-search"
            label="Find a page"
            value={
              selected && byId.get(selected)?.kind === "page" ? selected : ""
            }
            placeholder="Find a page…"
            searchPlaceholder="Page title…"
            searchable
            options={options}
            onChange={focusOn}
          />
          <Combobox
            className="filter-picker"
            label={colorBy === "project" ? "Project" : "Folder"}
            value={folder}
            placeholder={colorBy === "project" ? "All projects" : "All folders"}
            options={[
              {
                value: "",
                label: colorBy === "project" ? "All projects" : "All folders",
              },
              ...folders.map((f) => ({
                value: f,
                label:
                  colorBy === "project"
                    ? data.nodes.find((n) => n.project_id === f)
                        ?.project_name || f
                    : folderLabel(f),
                leading: (
                  <span
                    className="graph-swatch"
                    style={{
                      background: PALETTE[folders.indexOf(f) % PALETTE.length],
                    }}
                  />
                ),
              })),
            ]}
            onChange={setFolder}
          />
          {tags.length > 0 && (
            <Combobox
              className="filter-picker"
              label="Tag"
              value={tag}
              placeholder="All tags"
              options={[
                { value: "", label: "All tags" },
                ...tags.map((t) => ({ value: t, label: t })),
              ]}
              onChange={setTag}
            />
          )}
          <Combobox
            className="filter-picker"
            label="Evidence"
            value={evidence}
            placeholder="Any evidence"
            options={[
              { value: "", label: "Any evidence" },
              ...Object.entries(EVIDENCE_LABEL).map(([value, label]) => ({
                value,
                label,
              })),
            ]}
            onChange={setEvidence}
          />
          <div className="segmented" role="group" aria-label="Focus">
            {(
              [
                [0, "All"],
                [1, "Focus 1"],
                [2, "Focus 2"],
              ] as const
            ).map(([d, label]) => (
              <button
                key={d}
                aria-pressed={focusDepth === d}
                disabled={d > 0 && !sel}
                title={
                  d
                    ? `Only the selected page and pages within ${d} link${d > 1 ? "s" : ""}`
                    : "Every page"
                }
                onClick={() => setFocusDepth(d)}
              >
                {label}
              </button>
            ))}
          </div>
          {!load && (
            <label className="graph-check">
              <input
                type="checkbox"
                checked={showSources}
                onChange={(e) => setShowSources(e.target.checked)}
              />
              Show sources
            </label>
          )}
        </div>
      )}
      {data && empty && (
        <div className="empty-state">
          <div className="empty-icon">
            <Network size={28} />
          </div>
          <h2>
            {pageCount === 0 ? "No pages yet" : "No links between pages yet"}
          </h2>
          <p>
            {pageCount === 0
              ? "Add knowledge, and the pages MACE writes appear here with the links between them."
              : "Reorganise links related pages."}
          </p>
          {pageCount > 0 && onOpenHealth && (
            <button onClick={onOpenHealth}>Open Wiki health</button>
          )}
        </div>
      )}
      {data && !empty && (
        <div className={"graph-stage" + (sel ? " with-panel" : "")}>
          <div
            className="graph-canvas"
            ref={box}
            hidden={listView || !canRender}
            role="img"
            aria-label={`Graph of ${shown.nodes.length} nodes and ${shown.edges.length} links. Use List view for a readable list.`}
            data-mode={mode}
            data-ready={ready ? "true" : "false"}
          />
          {!canRender && !listView && (
            <div className="graph-canvas graph-fallback">
              <p>
                <strong>3D needs WebGL.</strong> This browser has it turned off.
                The 2D graph works without it.
              </p>
              <button onClick={() => setMode("2d")}>Show 2D</button>
            </div>
          )}
          {listView && (
            <div className="graph-list">
              <table>
                <caption className="sr-only">
                  Pages and the pages they link to
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Page</th>
                    <th scope="col">
                      {colorBy === "project" ? "Project" : "Folder"}
                    </th>
                    <th scope="col">Evidence</th>
                    <th scope="col">Links to</th>
                    <th scope="col">Linked from</th>
                  </tr>
                </thead>
                <tbody>
                  {[...shown.nodes]
                    .sort((a, b) => a.title.localeCompare(b.title))
                    .map((n) => (
                      <tr key={n.id}>
                        <th scope="row">
                          <button
                            className="link-button"
                            onClick={() => setSelected(n.id)}
                          >
                            {n.title}
                          </button>
                        </th>
                        <td>
                          {n.kind === "source"
                            ? "Source"
                            : n.project_name || folderLabel(n.folder)}
                        </td>
                        <td>{n.evidence ? EVIDENCE_LABEL[n.evidence] : "—"}</td>
                        <td>
                          {shown.edges
                            .filter((e) => e.source === n.id)
                            .map((e) => byId.get(e.target)?.title)
                            .join(", ") || "—"}
                        </td>
                        <td>
                          {shown.edges
                            .filter((e) => e.target === n.id)
                            .map((e) => byId.get(e.source)?.title)
                            .join(", ") || "—"}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          )}
          {!listView && (
            <ul className="graph-legend" aria-hidden="true">
              {folders.length <= PALETTE.length &&
                folders.map((f, i) => (
                  <li key={f}>
                    <span
                      className="graph-swatch"
                      style={{ background: PALETTE[i] }}
                    />
                    {colorBy === "project"
                      ? data.nodes.find((n) => n.project_id === f)
                          ?.project_name || f
                      : folderLabel(f)}
                  </li>
                ))}
              <li>
                <span className="graph-ring" /> No evidence
              </li>
              {showSources && (
                <li>
                  <span
                    className="graph-swatch"
                    style={{ background: SOURCE_COLOR }}
                  />
                  Source
                </li>
              )}
              {data.edges.some((e) => e.kind === "connection") && (
                <li>
                  <span className="graph-dash" /> Other project
                </li>
              )}
              {data.edges.some((e) => e.kind === "conflict") && (
                <li>
                  <span className="graph-dash conflict" /> Open conflict
                </li>
              )}
            </ul>
          )}
          {sel && (
            <aside
              className="graph-panel"
              aria-label={"About " + sel.title}
              role="region"
            >
              <div className="graph-panel-head">
                <div>
                  <p className="eyebrow">
                    {sel.kind === "source"
                      ? "SOURCE"
                      : (sel.project_name ? sel.project_name + " · " : "") +
                        folderLabel(sel.folder).toUpperCase()}
                  </p>
                  <h2>{sel.title}</h2>
                </div>
                <button
                  className="icon-button"
                  aria-label="Close details"
                  onClick={() => setSelected(null)}
                >
                  <X size={16} />
                </button>
              </div>
              {sel.evidence && (
                <p
                  className={
                    "graph-evidence" +
                    (sel.evidence !== "supported" ? " weak" : "")
                  }
                >
                  {SUPPORT_LABEL[sel.evidence] || "Supported by sources"}
                </p>
              )}
              {sel.summary && <p className="graph-summary">{sel.summary}</p>}
              {outgoing.length > 0 && (
                <>
                  <h3>Links to</h3>
                  <div className="chips">
                    {outgoing.map((e) => chip(e.target, e.kind))}
                  </div>
                </>
              )}
              {incoming.length > 0 && (
                <>
                  <h3>Linked from</h3>
                  <div className="chips">
                    {incoming.map((e) => chip(e.source, e.kind))}
                  </div>
                </>
              )}
              {sel.kind === "page" && (
                <button
                  className="primary"
                  onClick={() =>
                    onOpenPage(sel.concept_id || sel.id, sel.project_id)
                  }
                >
                  Open page
                </button>
              )}
            </aside>
          )}
        </div>
      )}
    </section>
  );
}

export default Graph;
