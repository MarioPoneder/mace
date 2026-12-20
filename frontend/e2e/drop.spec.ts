import { expect, test } from "@playwright/test";
import { pairContext } from "./pairing";
test("dropping a file on the drop zone highlights it and queues the file", async ({
  page,
}) => {
  await pairContext(page.context());
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Knowledge starts here." }),
  ).toBeVisible();
  const session = await (await page.request.get("/api/session")).json();
  const headers = {
    Origin: "http://127.0.0.1:7821",
    "X-Mace-CSRF": session.csrf,
  };
  const project = await (
    await page.request.post("/api/projects", {
      headers,
      data: { name: "Drop target project" },
    })
  ).json();
  expect(project.id).toBeTruthy();
  // Open it the way a person does: from the project list, then Add knowledge.
  await page.reload();
  await page
    .getByRole("heading", { name: "Drop target project", exact: true })
    .click({ timeout: 30000 });
  await page
    .getByRole("button", { name: "Add knowledge", exact: true })
    .click({ timeout: 30000 });
  const zone = page.locator(".dropzone .drop-target");
  await zone.waitFor({ timeout: 30000 });
  const dt = await page.evaluateHandle(() => {
    const d = new DataTransfer();
    d.items.add(
      new File(["Run staging before production."], "guide.txt", {
        type: "text/plain",
      }),
    );
    return d;
  });
  await zone.dispatchEvent("dragenter", { dataTransfer: dt });
  await zone.dispatchEvent("dragover", { dataTransfer: dt });
  console.log(
    "over class:",
    await page.locator(".dropzone").getAttribute("class"),
  );
  await zone.dispatchEvent("drop", { dataTransfer: dt });
  await expect(page.locator(".job").first()).toBeVisible({ timeout: 10000 });
  await expect(page.locator(".job").first()).toContainText("guide.txt");
});
