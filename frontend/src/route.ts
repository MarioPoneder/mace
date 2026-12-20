// The address keeps the open screen, project, and page, so a reload or a shared link reopens them
// and the browser's back and forward buttons move between them. A hash needs no server routes.
export type RouteView =
  | "projects"
  | "wiki"
  | "graph"
  | "ingest"
  | "sources"
  | "health"
  | "reviews"
  | "settings"
  | "vault";

export type Route = {
  view: RouteView;
  projectId?: string;
  pageId?: string;
  // An open review: #/projects/<id>/reviews/<job>.
  jobId?: string;
  // The graph across connected projects: #/projects/<id>/graph/workspace.
  graphScope?: "workspace";
};

const projectViews: Record<string, RouteView> = {
  wiki: "wiki",
  graph: "graph",
  add: "ingest",
  sources: "sources",
  health: "health",
  reviews: "reviews",
};
const projectPaths: Partial<Record<RouteView, string>> = {
  wiki: "wiki",
  graph: "graph",
  ingest: "add",
  sources: "sources",
  health: "health",
  reviews: "reviews",
};

export function parseRoute(hash: string): Route {
  const parts = hash
    .replace(/^#\/?/, "")
    .split("/")
    .map((part) => {
      try {
        return decodeURIComponent(part);
      } catch {
        return "";
      }
    });
  if (parts[0] === "settings") return { view: "settings" };
  if (parts[0] === "vault") return { view: "vault" };
  if (parts[0] === "projects" && parts[1]) {
    const view = projectViews[parts[2] || "wiki"];
    if (!view) return { view: "projects" };
    const route: Route = { view, projectId: parts[1] };
    const pageId = parts.slice(3).join("/");
    if (view === "wiki" && pageId) route.pageId = pageId;
    if (view === "reviews" && parts[3]) route.jobId = parts[3];
    if (view === "graph" && parts[3] === "workspace")
      route.graphScope = "workspace";
    return route;
  }
  return { view: "projects" };
}

export function formatRoute(route: Route): string {
  const path = projectPaths[route.view];
  if (path && route.projectId) {
    let hash = "#/projects/" + encodeURIComponent(route.projectId) + "/" + path;
    if (route.view === "wiki" && route.pageId)
      hash += "/" + route.pageId.split("/").map(encodeURIComponent).join("/");
    if (route.view === "reviews" && route.jobId)
      hash += "/" + encodeURIComponent(route.jobId);
    if (route.view === "graph" && route.graphScope === "workspace")
      hash += "/workspace";
    return hash;
  }
  if (route.view === "settings" || route.view === "vault")
    return "#/" + route.view;
  return "#/projects";
}
