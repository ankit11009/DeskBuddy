import { expect, test } from "@playwright/test";
import { createConversation, navigate, signup } from "./helpers";

test("document filters preserve the selected upload while a search is in flight", async ({ page }) => {
  await signup(page, "Riley Chen");
  await navigate(page, "Knowledge Base", "knowledge");
  await page.locator("#document-file").setInputFiles({
    name: "staged-review.txt", mimeType: "text/plain", buffer: Buffer.from("A synthetic staged upload."),
  });
  const upload = page.getByRole("button", { name: "Upload", exact: true });
  await expect(upload).toBeEnabled();
  const started = Promise.withResolvers<void>();
  const filter = Promise.withResolvers<void>();
  await page.route("**/api/v1/documents?**", async (route) => {
    if (!new URL(route.request().url()).searchParams.has("q")) {
      await route.continue();
      return;
    }
    started.resolve();
    await filter.promise;
    await route.continue().catch(() => undefined);
  });
  await page.getByRole("searchbox", { name: "Search documents" }).fill("none");
  try {
    await started.promise;
    await expect(upload).toBeEnabled({ timeout: 1500 });
  } finally { filter.resolve(); }
  await expect(page.getByText("No documents found")).toBeVisible();
  await expect(page.getByText("staged-review.txt")).toBeVisible();
});

test("General chat does not depend on the ready documents request", async ({ page }) => {
  await signup(page, "Jamie Shah");
  let documentRequests = 0;
  let historyRequests = 0;
  page.on("request", (request) => {
    if (request.method() === "GET" && new URL(request.url()).pathname.endsWith("/messages")) historyRequests += 1;
  });
  await page.route("**/api/v1/documents?status=ready&limit=100", async (route) => {
    if (route.request().method() !== "GET") { await route.continue(); return; }
    documentRequests += 1;
    await route.fulfill({ status: 503, json: { error: { code: "synthetic_service_unavailable" } } });
  });
  await navigate(page, "AI Workspace", "chat");
  await expect(page.getByRole("heading", { name: "Start a conversation", level: 1 })).toBeVisible({ timeout: 4000 });
  expect(documentRequests).toBe(0);
  await createConversation(page, "General is available");
  await page.getByRole("textbox", { name: "Message", exact: true }).fill("This is a synthetic check.");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.getByText("This is a deterministic local demonstration response.")).toBeVisible();
  await page.getByLabel("Mode", { exact: true }).selectOption("knowledge");
  await page.locator("summary").filter({ hasText: /^Documents/ }).click();
  await expect(page.getByText("Could not load ready documents.")).toBeVisible();
  expect(documentRequests).toBeGreaterThan(0);
  expect(historyRequests).toBe(1);
});

test("a delayed history response never replaces the conversation selected afterward", async ({ page }) => {
  await signup(page, "Avery Hill");
  await createConversation(page, "Earlier conversation");
  await page.getByRole("textbox", { name: "Message", exact: true }).fill("Saved earlier marker.");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.getByText("This is a deterministic local demonstration response.")).toBeVisible();
  await createConversation(page, "Current conversation");
  const oldHistory = Promise.withResolvers<void>();
  const release = Promise.withResolvers<void>();
  const completed = Promise.withResolvers<void>();
  await page.route("**/api/v1/conversations/*/messages?**", async (route) => {
    const response = await route.fetch();
    if ((await response.text()).includes("Saved earlier marker.")) {
      oldHistory.resolve();
      await release.promise;
      await route.fulfill({ response }).catch(() => undefined);
      completed.resolve();
      return;
    }
    await route.fulfill({ response });
  });
  const list = page.getByRole("navigation", { name: "Conversations" });
  await list.getByRole("button", { name: "Earlier conversation" }).click();
  try {
    await oldHistory.promise;
    await list.getByRole("button", { name: "Current conversation" }).click();
    await expect(page.getByRole("heading", { name: "Current conversation" })).toBeVisible();
  } finally { release.resolve(); }
  await completed.promise;
  await expect(page.getByText("Saved earlier marker.")).toHaveCount(0);
  await expect(page.getByText("How can DeskBuddy help?")).toBeVisible();
});

test("signing into another account in a second tab clears the first tab's private results", async ({ page, context }) => {
  await signup(page, "Sydney Frost");
  await navigate(page, "My Tasks", "tasks");
  await page.getByRole("button", { name: "New task" }).click();
  await page.getByRole("dialog").getByLabel("Title", { exact: true }).fill("Private first account task");
  await page.getByRole("button", { name: "Save task" }).click();
  await expect(page.getByText("Private first account task", { exact: true })).toBeVisible();

  const sent = Promise.withResolvers<void>();
  const release = Promise.withResolvers<void>();
  const completed = Promise.withResolvers<void>();
  await page.route("**/api/v1/tasks?**", async (route) => {
    if (!new URL(route.request().url()).searchParams.has("q")) { await route.continue(); return; }
    const response = await route.fetch();
    if ((await response.text()).includes("Private first account task")) {
      sent.resolve();
      await release.promise;
      await route.fulfill({ response }).catch(() => undefined);
      completed.resolve();
      return;
    }
    await route.fulfill({ response });
  });
  await page.getByRole("searchbox", { name: "Search tasks" }).fill("Private");
  let other;
  try {
    await sent.promise;
    other = await context.newPage();
    await signup(other, "Blake Moss");
    await expect(page.getByRole("button", { name: "Account menu" }).getByText("Blake Moss")).toBeVisible();
    await expect(page.getByText("No tasks found")).toBeVisible();
  } finally {
    release.resolve();
    await other?.close();
  }
  await completed.promise;
  await expect(page.getByText("Private first account task", { exact: true })).toHaveCount(0);
});
