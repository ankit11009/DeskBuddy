import { expect, test } from "@playwright/test";
import { createConversation, navigate, noOverflow, signup, verifyIntegrationEmail } from "./helpers";

test("Calendar chat requests use the initiating frontend and require a separate approval", async ({ page }) => {
  const email = await signup(page, "Calendar Tester");
  const origin = new URL(page.url()).origin;
  await createConversation(page, "Calendar planning");
  const request = 'Go to my calendar and set a task by name "Important" at 9 am for tomorrow';
  const message = page.getByRole("textbox", { name: "Message", exact: true });
  const chats: Record<string, unknown>[] = [];
  page.on("request", (req) => {
    if (req.method() === "POST" && req.url().endsWith("/chat")) chats.push(req.postDataJSON());
  });
  await message.fill(request);
  await page.getByRole("button", { name: "Ask in chat instead" }).click();
  await expect(page.getByRole("button", { name: "Send", exact: true })).toBeVisible();
  await message.clear();
  await message.fill(request);
  await message.press("Enter");
  await page.getByRole("link", { name: "Open Integrations" }).click();
  expect(chats).toHaveLength(0);
  await verifyIntegrationEmail(page, email);
  await page.route("https://accounts.google.com/o/oauth2/v2/auth?**", (route) => {
    const url = new URL(route.request().url());
    const scopes = url.searchParams.get("scope")!.split(" ").filter((scope) => scope.includes("googleapis"));
    expect(scopes.sort()).toEqual(["https://www.googleapis.com/auth/calendar.events.owned",
      "https://www.googleapis.com/auth/calendar.freebusy"]);
    const callback = new URL(url.searchParams.get("redirect_uri")!);
    callback.searchParams.set("state", url.searchParams.get("state")!);
    callback.searchParams.set("code", crypto.randomUUID());
    return route.fulfill({ status: 302, headers: { location: callback.href }, body: "" });
  });
  await page.getByRole("button", { name: "Enable Calendar scheduling" }).click();
  await expect(page).toHaveURL(origin + "/integrations?google=connected");
  await expect(page.getByText("Google account connected. Review its granted permissions below.")).toBeVisible();
  await navigate(page, "AI Workspace", "chat");
  await page.getByLabel("Mode", { exact: true }).selectOption("agent");
  await page.getByLabel("Optional action").selectOption("create_task");
  await message.fill(request);
  await page.getByRole("button", { name: "Review Calendar draft" }).click();
  const preview = page.getByRole("dialog", { name: "Review Calendar draft" });
  await expect(preview.getByLabel("Event title")).toHaveValue("Important");
  await expect(preview.getByLabel("Day")).toHaveValue("tomorrow");
  await expect(preview.getByLabel("Start time")).toHaveValue("09:00");
  await expect(preview.getByLabel("End time")).toHaveValue("09:30");
  await preview.getByLabel("End time").fill("10:00");
  await page.setViewportSize({ width: 390, height: 850 });
  await noOverflow(page);
  expect(chats).toHaveLength(0);
  await preview.getByRole("button", { name: "Request approval" }).click();
  await page.getByRole("button", { name: "Open approvals" }).click();
  expect(chats).toHaveLength(1);
  expect(chats[0]).toMatchObject({ consent_to_external_provider: false, google: { actions: [
    { operation: "prepare_calendar_event", title: "Important", relative: { day: "tomorrow", start: "09:00", end: "10:00" } },
  ] } });
  expect(chats[0]).not.toHaveProperty("agent_action");
  await page.getByRole("button", { name: /Calendar proposal.*Pending/ }).click();
  await expect(page.getByText("Important", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await expect(page.getByText(/Google reference /)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByText("Calendar action 1: confirmed success.")).toBeVisible();
  await expect(message).toHaveValue("");
  await expect(page.getByRole("button", { name: "Open approvals" })).toHaveCount(0);
});
