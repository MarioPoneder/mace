import { expect, test } from "@playwright/test";
import { pairContext } from "./pairing";

const origin = "http://127.0.0.1:7821";
const vat = (rate: string, date: string) =>
  `---\ntype: Concept\ntitle: VAT\n---\n\n# VAT\n\nThe VAT rate for invoices.\n\nRate: ${rate}\n\nDate: ${date}\n`;

test("connect two projects, accept a connection, and resolve a conflict", async ({
  page,
}) => {
  test.setTimeout(120000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await pairContext(page.context());
  await page.goto("/");
  const session = await (await page.request.get("/api/session")).json();
  const headers = { Origin: origin, "X-Mace-CSRF": session.csrf };
  const ids: string[] = [];
  for (const [name, rate, date] of [
    ["Harbor Ltd", "20%", "2024-01-01"],
    ["Fleet Ops", "22%", "2025-06-01"],
  ]) {
    const p = await (
      await page.request.post("/api/projects", { headers, data: { name } })
    ).json();
    ids.push(p.id);
    expect(
      (
        await page.request.post(`/api/projects/${p.id}/pages`, {
          headers,
          data: { concept_id: "concepts/vat", markdown: vat(rate, date) },
        })
      ).ok(),
    ).toBe(true);
  }
  const [harbor, fleet] = ids;
  await page.request.patch(`/api/projects/${fleet}`, {
    headers,
    data: { connected: true },
  });

  // Participation is the owner's switch, off by default.
  await page.goto("about:blank");
  await page.goto(`/#/projects/${harbor}/health`);
  const toggle = page.getByRole("switch", {
    name: /Connect with other projects/,
  });
  await expect(toggle).not.toBeChecked();
  // The switch shows the saved state once the server has it.
  await toggle.click();
  await expect(toggle).toBeChecked();
  await expect(page.getByText("Connected with 1 other project.")).toBeVisible();

  // The run covers every connected project, so it starts from All projects:
  // an estimate first, then the run, and a link to where its proposals wait.
  await page.getByRole("button", { name: "Run it from All projects" }).click();
  const across = page.getByRole("region", {
    name: "Connections across projects",
  });
  await across.getByRole("button", { name: "Find connections…" }).click();
  await expect(across.getByRole("status")).toContainText("1 candidate pair");
  await expect(across.getByRole("status")).toContainText("tokens (");
  await across.getByRole("button", { name: "Start", exact: true }).click();
  await across
    .getByRole("button", { name: "Harbor Ltd (1)" })
    .click({ timeout: 30000 });

  // Reviews: accept the connection with See also links.
  const card = page.getByRole("article", { name: "Connection: VAT and VAT" });
  await expect(card).toContainText("Same topic");
  await card.getByLabel("Also add a See also link to the pages").check();
  await card.getByRole("button", { name: "Accept connection" }).click();
  await expect(page.getByText("Connection accepted.")).toBeVisible();
  // The owner's own page is protected: the link arrives as a page change to review.
  const change = page.getByRole("article", {
    name: "Page change: concepts/vat",
  });
  // The preview names the linked page rather than showing its internal link.
  await expect(change.locator("ins").last()).toContainText("VAT");
  await expect(change).not.toContainText("mace://");
  await change.getByRole("button", { name: "Accept change" }).click();
  await expect(page.getByText("Page change accepted.")).toBeVisible();

  // The page links to the other project and lists it.
  await page.goto("about:blank");
  await page.goto(`/#/projects/${harbor}/wiki/concepts/vat`);
  const panel = page.getByRole("region", { name: "In other projects" });
  await expect(panel).toContainText("Fleet Ops");
  await expect(
    page.locator(".document .cross-link").filter({ hasText: "Fleet Ops" }),
  ).toBeVisible();

  // The workspace graph draws the connection as a dashed edge between the projects.
  await page
    .getByRole("button", { name: "Graph", exact: true })
    .first()
    .click();
  await page
    .getByRole("group", { name: "Graph scope" })
    .getByRole("button", { name: "Workspace" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Workspace graph" }),
  ).toBeVisible();
  // The address keeps the workspace graph across a reload.
  await expect(page).toHaveURL(/\/graph\/workspace$/);
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "Workspace graph" }),
  ).toBeVisible();
  await expect(page.locator(".graph-legend")).toContainText("Other project");
  await expect(page.locator(".graph-legend")).toContainText("Fleet Ops");

  // A second run compares the claims on the topic and finds the conflict.
  await page.goto("about:blank");
  await page.goto(`/#/projects/${harbor}/health`);
  await page.getByRole("button", { name: "Run it from All projects" }).click();
  await across.getByRole("button", { name: "Find connections…" }).click();
  await expect(across.getByRole("status")).toContainText("1 topic");
  await across.getByRole("button", { name: "Start", exact: true }).click();
  await expect(across).toContainText(": 0 connections, 1 conflict.", {
    timeout: 30000,
  });
  await page.goto("about:blank");
  await page.goto(`/#/projects/${harbor}/health`);
  await page.getByRole("button", { name: "1 open conflict" }).click();
  const conflict = page.getByRole("article", { name: "Conflict: VAT" });
  await expect(conflict).toContainText("Rate: 20%");
  await conflict.screenshot({
    path: "/private/tmp/claude-502/s/534443440633/scratchpad/conflict-card.png",
  });
  await expect(conflict).toContainText("What differs:");
  await expect(conflict).toContainText("Which one is right?");
  // Harbor's claim relies on the older source: the other side is suggested as right.
  const suggested = conflict.locator(".conflict-side.is-suggested");
  await expect(suggested).toContainText("Newer source");
  await expect(suggested).not.toContainText("Harbor Ltd");
  await suggested
    .getByRole("button", { name: /is right$/ })
    .and(page.locator(".primary"))
    .click();
  await expect(page.getByText("Correction proposed")).toBeVisible();
  const correction = page.getByRole("article", {
    name: "Page change: concepts/vat",
  });
  // The outdated claim is replaced, citing the other page by name, not by its internal link.
  await expect(correction.locator("del")).toContainText("Rate: 20%");
  await expect(correction.locator("ins")).toContainText(
    "Rate: 22% (see VAT in",
  );
  await expect(correction).not.toContainText("mace://");
  await correction.screenshot({
    path: "/private/tmp/claude-502/s/534443440633/scratchpad/conflict-change.png",
  });
  expect(errors).toEqual([]);
});
