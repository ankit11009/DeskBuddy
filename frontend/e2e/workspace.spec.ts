import { expect, test } from "@playwright/test";
import { createConversation, navigate, noOverflow, screenshot, signup, verifyIntegrationEmail } from "./helpers";

const syntheticTitle = "Atlas launch planning";

test("real DeskBuddy auth, chat, ingestion, tasks, memory, profile, and responsive layout with fake models", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveTitle("DeskBuddy");
  await expect(page.getByRole("link", { name: "DeskBuddy overview" })).toBeVisible();
  await expect(page.getByRole("status").filter({ hasText: "Service available" })).toBeVisible();
  await signup(page, "Sam Rivera");
  await page.reload();
  await expect(page.getByRole("heading", { name: /Sam/ })).toBeVisible();
  expect(await page.evaluate(() => Object.keys(localStorage).some((key) => /token|secret/i.test(key)))).toBe(false);

  await navigate(page, "Knowledge Base", "knowledge");
  await page.locator("#document-file").setInputFiles({
    name: "atlas-launch-brief.txt", mimeType: "text/plain",
    buffer: Buffer.from("Project Atlas launch uses protocol NX-441. The fallback port for the Atlas launch is 8443."),
  });
  await page.getByRole("button", { name: "Upload", exact: true }).click();
  const document = page.getByRole("listitem").filter({ hasText: "atlas-launch-brief.txt" }).first();
  await expect(document.getByText("Ready", { exact: true })).toBeVisible({ timeout: 25_000 });
  await expect(document.getByText("1 chunk", { exact: false })).toBeVisible();
  await page.getByRole("searchbox", { name: "Search documents" }).fill("nonexistent-file");
  await expect(page.getByText("No documents found")).toBeVisible();
  await page.getByRole("searchbox", { name: "Search documents" }).clear();
  await expect(document).toBeVisible();
  await screenshot(page, "knowledge");

  await createConversation(page, syntheticTitle);
  const message = page.getByRole("textbox", { name: "Message", exact: true });
  await message.fill("Help me plan the Atlas launch.");
  await message.press("Shift+Enter");
  await message.press("Enter");
  await expect(page.getByText("This is a deterministic local demonstration response.")).toBeVisible();
  await expect(message).toHaveValue("");
  await message.fill("Unsent Atlas follow-up");
  await createConversation(page, "Personal notes");
  await expect(message).toHaveValue("");
  const conversations = page.getByRole("navigation", { name: "Conversations" });
  await conversations.getByRole("button", { name: syntheticTitle }).click();
  await expect(message).toHaveValue("Unsent Atlas follow-up");
  await page.getByLabel("Mode", { exact: true }).selectOption("knowledge");
  await page.locator("summary").filter({ hasText: /^Documents/ }).click();
  await page.getByRole("checkbox", { name: "atlas-launch-brief.txt" }).check();
  await message.fill("What protocol does Project Atlas use?");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.getByRole("list", { name: "Sources" })).toBeVisible();
  await expect(page.getByRole("list", { name: "Sources" }).getByText(/atlas-launch-brief.txt/)).toBeVisible();
  await screenshot(page, "chat");

  await page.getByLabel("Mode", { exact: true }).selectOption("agent");
  await page.getByLabel("Optional action").selectOption("create_task");
  await page.getByLabel("Task title").fill("Confirm Atlas launch checklist");
  await page.getByRole("checkbox", { name: /Confirm this exact action/ }).check();
  await message.fill("Create the Atlas launch checklist task.");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.getByRole("button", { name: "Send", exact: true })).toBeDisabled({ timeout: 25_000 });
  await expect(page.getByText("Create the Atlas launch checklist task.", { exact: true })).toBeVisible();

  await navigate(page, "My Tasks", "tasks");
  await expect(page.getByText("Confirm Atlas launch checklist", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "New task" }).click();
  const task = page.getByRole("dialog", { name: "Create task" });
  await expect(task.getByLabel("Title", { exact: true })).toBeFocused();
  await task.getByLabel("Title", { exact: true }).fill("Draft release notes");
  await task.getByLabel("Priority").selectOption("high");
  await task.getByLabel("Due date and time").fill("2027-02-05T10:00");
  await task.getByRole("button", { name: "Save task" }).click();
  await expect(page.getByText("Draft release notes", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Edit Draft release notes" }).click();
  await page.getByRole("dialog", { name: "Edit task" }).getByLabel("Title", { exact: true }).fill("Review release notes");
  await page.getByRole("button", { name: "Save task" }).click();
  await page.getByRole("button", { name: "Complete Review release notes" }).click();
  await expect(page.getByRole("button", { name: "Reopen Review release notes" })).toBeVisible();
  await screenshot(page, "tasks");
  await page.getByRole("button", { name: "Delete Review release notes" }).click();
  await page.getByRole("dialog", { name: "Delete task?" }).getByRole("button", { name: "Delete task" }).click();
  await expect(page.getByText("Review release notes", { exact: true })).toHaveCount(0);

  await navigate(page, "Memory", "memory");
  await page.getByRole("checkbox", { name: /Enable persistent memory/ }).check();
  await page.getByRole("button", { name: "Save preferences" }).click();
  await expect(page.getByRole("button", { name: "Add memory" })).toBeEnabled();
  await page.getByRole("button", { name: "Add memory" }).click();
  await page.getByLabel("Key", { exact: true }).fill("answer-structure");
  await page.getByLabel("Preference", { exact: true }).fill("I prefer short examples in technical explanations.");
  await page.getByRole("button", { name: "Save memory" }).click();
  await expect(page.getByText("answer-structure", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Edit answer-structure" }).click();
  await page.getByRole("dialog", { name: "Edit memory" }).getByLabel("Preference", { exact: true }).fill("I prefer concise examples in technical explanations.");
  await page.getByRole("button", { name: "Save memory" }).click();
  await expect(page.getByText("I prefer concise examples in technical explanations.")).toBeVisible();
  await screenshot(page, "memory");
  await page.getByRole("button", { name: "Delete answer-structure" }).click();
  await page.getByRole("dialog", { name: "Delete memory?" }).getByRole("button", { name: "Delete memory" }).click();
  await expect(page.getByText("No saved memories")).toBeVisible();

  await navigate(page, "Settings", "settings");
  await page.getByLabel("Time zone", { exact: false }).fill("Asia/Kolkata");
  await page.getByRole("button", { name: "Save profile" }).click();
  await expect(page.getByRole("button", { name: "Save profile" })).toBeDisabled();
  await page.locator("select").filter({ has: page.getByRole("option", { name: "Dark", exact: true }) }).selectOption("dark");
  await expect(page.locator("html")).toHaveClass(/dark/);
  await screenshot(page, "settings");
  await page.locator("select").filter({ has: page.getByRole("option", { name: "Light", exact: true }) }).selectOption("light");

  await navigate(page, "Overview", "dashboard");
  await expect(page.getByRole("link", { name: /Pending tasks 1/ })).toBeVisible();
  await screenshot(page, "overview");
  await page.getByLabel("Ask DeskBuddy").fill("Review the release plan");
  await page.getByRole("button", { name: "Continue in workspace" }).click();
  await expect(message).toHaveValue("Review the release plan");
  for (const width of [1440, 1024, 768, 390]) {
    await page.setViewportSize({ width, height: 850 });
    await noOverflow(page);
    await expect(message).toBeInViewport();
  }
  await page.getByRole("button", { name: "Open conversations" }).click();
  await expect(page.getByRole("dialog", { name: "Conversations" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "Conversations" })).toHaveCount(0);
  await page.getByRole("button", { name: "Open conversations" }).click();
  await page.getByRole("dialog", { name: "Conversations" }).getByRole("button", { name: syntheticTitle }).click();
  await expect(page.getByRole("heading", { name: syntheticTitle, exact: true })).toBeVisible();
  await screenshot(page, "mobile-chat");
  await page.getByRole("button", { name: "Open navigation" }).click();
  await page.getByRole("dialog", { name: "Workspace navigation" }).getByRole("link", { name: "Settings" }).click();
  await expect(page.getByRole("heading", { name: "Settings", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page).toHaveURL(/\/login$/);
  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { name: "Sign in to DeskBuddy" })).toBeVisible();
  await expect(page.getByText("Sam Rivera", { exact: true })).toHaveCount(0);
  await page.setViewportSize({ width: 1440, height: 1030 });
  await signup(page, "Casey Nguyen");
  await expect(page.getByRole("link", { name: /Pending tasks 0/ })).toBeVisible();
  await expect(page.getByText("Confirm Atlas launch checklist")).toHaveCount(0);
});

test("Google approval persistence, lost stream recovery, and uncertain execution", async ({ page }) => {
  const email = await signup(page, "Taylor Reed");
  await page.route("**/api/v1/integrations", async (route) => {
    if (route.request().method() !== "GET") { await route.continue(); return; }
    const response = await route.fetch();
    const data = await response.json();
    await route.fulfill({ response, json: { ...data, enabled: false, writes_enabled: false } });
  });
  await page.goto("/integrations");
  await expect(page.getByText("Google configuration required")).toBeVisible();
  await expect(page.getByRole("button", { name: "Connect Gmail", exact: true })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Connect Google Calendar", exact: true })).toBeDisabled();
  await page.unroute("**/api/v1/integrations");
  await page.reload();
  await expect(page.getByRole("button", { name: "Connect Google Calendar", exact: true })).toBeDisabled();
  await verifyIntegrationEmail(page, email);
  const oauthCode = `browser-mock-${crypto.randomUUID()}`;
  const requestedScopes: string[][] = [];
  await page.route("https://accounts.google.com/o/oauth2/v2/auth?**", (route) => {
    const url = new URL(route.request().url());
    requestedScopes.push(url.searchParams.get("scope")!.split(" "));
    expect(url.searchParams.get("code_challenge_method")).toBe("S256");
    const callback = new URL(url.searchParams.get("redirect_uri")!);
    callback.searchParams.set("state", url.searchParams.get("state")!);
    callback.searchParams.set("code", oauthCode);
    return route.fulfill({ status: 302, headers: { location: callback.href }, body: "" });
  });
  await page.getByRole("button", { name: "Connect Google Calendar", exact: true }).click();
  await expect(page.getByText("Google account connected. Review its granted permissions below.")).toBeVisible();
  expect(requestedScopes[0].filter((scope) => scope.includes("googleapis"))).toEqual([
    "https://www.googleapis.com/auth/calendar.events.owned.readonly",
  ]);
  const gmailCallback = page.waitForResponse((response) =>
    new URL(response.url()).pathname.endsWith("/integrations/google/callback") && response.status() === 303);
  await page.getByRole("button", { name: "Reconnect Gmail", exact: true }).click();
  await gmailCallback;
  await expect(page.getByText("Google account connected. Review its granted permissions below.")).toBeVisible();
  expect(requestedScopes[1]).toContain("https://www.googleapis.com/auth/gmail.readonly");
  expect(requestedScopes[1].some((scope) => scope.includes("calendar"))).toBe(false);
  await screenshot(page, "integrations");

  await createConversation(page, "Google follow-up");
  await page.locator("summary").filter({ hasText: "Google tools" }).click();
  await page.getByLabel("Operation").selectOption("send_email");
  await page.getByLabel("Recipient").fill("fixture-recipient@example.com");
  await page.getByLabel("Subject", { exact: true }).fill("Browser draft");
  await page.getByLabel("Email body").fill("Please review the synthetic release checklist.");
  await page.getByRole("button", { name: "Request approval" }).click();
  await expect(page.getByRole("button", { name: "Open approvals" })).toBeVisible({ timeout: 24_000 });
  await page.setViewportSize({ width: 390, height: 850 });
  await page.getByRole("button", { name: "Open approvals" }).click();
  const approvalsDrawer = page.getByRole("dialog", { name: "Context & actions" });
  await expect(approvalsDrawer.getByRole("button", { name: /Email proposal.*Pending/ })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(approvalsDrawer).toHaveCount(0);
  await page.setViewportSize({ width: 1440, height: 1030 });
  await navigate(page, "Approvals", "approvals");
  await page.getByRole("button", { name: /Email proposal.*Pending/ }).click();
  await expect(page.getByText("Please review the synthetic release checklist.")).toBeVisible();
  await page.getByRole("button", { name: "Edit", exact: true }).click();
  await page.getByLabel("Subject", { exact: true }).fill("Unconfirmed browser fixture");
  await page.getByRole("button", { name: "Request fresh approval" }).click();
  await expect(page.getByText("Unconfirmed browser fixture", { exact: false })).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: /Email proposal.*v2.*Pending/ }).click();
  await expect(page.getByText("Unconfirmed browser fixture", { exact: false })).toBeVisible();
  await screenshot(page, "approvals");
  let approvalRequests = 0;
  await page.route("**/api/v1/approvals/*/approve", async (route) => {
    if (route.request().method() !== "POST") { await route.continue(); return; }
    approvalRequests += 1;
    const accepted = await route.fetch();
    expect(accepted.ok()).toBe(true);
    await route.fulfill({ response: accepted, body: ": synthetic stream interruption\n\n" });
  });
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await expect(page.getByText("The request ended early. The saved decision and execution status are shown below.")).toBeVisible();
  expect(approvalRequests).toBe(1);
  await expect(page.getByText("The external result is unconfirmed.", { exact: false })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("button", { name: "Check Google for a receipt" })).toBeVisible();
  await expect(page.getByRole("button", { name: /resend/i })).toHaveCount(0);
  await page.getByRole("button", { name: "Uncertain", exact: true }).click();
  await expect(page.getByRole("button", { name: /Email proposal.*Approved.*Outcome uncertain/ })).toBeVisible();
  await screenshot(page, "approvals-uncertain");
  for (const width of [1440, 1024, 768, 390]) {
    await page.setViewportSize({ width, height: 850 });
    await noOverflow(page);
    await expect(page.getByText("The external result is unconfirmed.", { exact: false })).toBeVisible();
  }
  await page.getByRole("button", { name: "Check Google for a receipt" }).scrollIntoViewIfNeeded();
  await expect(page.getByText("Google did not respond in time.")).toBeVisible();
  await screenshot(page, "mobile-approvals");
});

test("chat cancellation, duplicate protection, and safe Markdown rendering", async ({ page }) => {
  await signup(page, "Jordan Ellis");
  await createConversation(page, "Conversation one");
  await createConversation(page, "Conversation two");
  const message = page.getByRole("textbox", { name: "Message", exact: true });
  let requests = 0;
  page.on("request", (request) => {
    if (request.method() === "POST" && /\/conversations\/[^/]+\/chat$/.test(request.url())) requests += 1;
  });
  await message.fill("Preserve this interrupted draft.");
  await message.press("Enter");
  await expect(page.getByRole("button", { name: "Stop generation" })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Conversations" }).getByRole("button", { name: "Conversation one" })).toBeDisabled();
  await expect(page.getByText("Synthetic cancellable response", { exact: false })).toBeVisible();
  await message.evaluate((input: HTMLTextAreaElement) => input.form?.requestSubmit());
  await page.getByRole("button", { name: "Stop generation" }).click();
  await expect(page.getByRole("button", { name: "Send", exact: true })).toBeEnabled();
  await expect(message).toHaveValue("Preserve this interrupted draft.");
  await expect(page.getByText("Generating · provisional")).toHaveCount(0);
  await expect(page.getByText("Generation stopped.")).toBeVisible();
  await expect.poll(() => requests).toBe(1);
  await page.getByRole("button", { name: "Conversation one", exact: true }).click();
  await expect(message).toHaveValue("");
  await page.getByRole("button", { name: "Conversation two", exact: true }).click();
  await expect(message).toHaveValue("Preserve this interrupted draft.");

  await page.route("**/api/v1/conversations/*/messages?**", async (route) => {
    if (route.request().method() !== "GET") { await route.continue(); return; }
    const response = await route.fetch();
    await route.fulfill({ response, json: [{ id: "synthetic-markdown", role: "assistant", content: [
      "A safe response sample.",
      "<script>window.syntheticScriptRan = true</script>",
      "[Unsafe action](javascript:alert%281%29)",
      "![Remote beacon](https://example.invalid/remote-beacon.png)",
      "[Public link](https://example.com/reference)",
      "```javascript", "const result = 42;", "```",
    ].join("\n\n") }] });
  });
  await page.reload();
  await expect(page.getByText("A safe response sample.")).toBeVisible();
  await page.setViewportSize({ width: 390, height: 440 });
  await expect(page.getByRole("button", { name: "Send", exact: true })).toBeInViewport();
  await expect(page.getByRole("link", { name: "Unsafe action" })).toHaveCount(0);
  await expect(page.getByRole("img", { name: "Remote beacon" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Public link" })).toHaveAttribute("rel", "noopener noreferrer");
  await expect(page.getByRole("button", { name: "Copy code" })).toBeVisible();
  await expect(page.locator(".hljs-keyword")).toHaveText("const");
  expect(await page.evaluate(() => Reflect.get(window, "syntheticScriptRan"))).toBeUndefined();
});

test("all workspace routes fit the four responsive widths and support keyboard navigation", async ({ page }) => {
  await signup(page, "Morgan Lee");
  const routes = ["dashboard", "chat", "knowledge", "tasks", "memory", "integrations", "approvals", "settings"];
  for (const path of routes) {
    await page.goto(`/${path}`);
    await expect(page.locator("#workspace-content h1")).toBeVisible();
    for (const width of [1440, 1024, 768, 390]) {
      await page.setViewportSize({ width, height: 844 });
      await noOverflow(page);
    }
  }
  const toggle = page.getByRole("button", { name: "Open navigation" });
  await toggle.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog", { name: "Workspace navigation" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(toggle).toBeFocused();
});
