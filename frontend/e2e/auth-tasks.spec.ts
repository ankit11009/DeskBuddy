import { expect, test } from "@playwright/test";
import { navigate, signup } from "./helpers";

test("sign-in distinguishes invalid credentials, connection failures, and service errors", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email", { exact: true }).fill("unknown-sign-in@example.com");
  await page.getByLabel("Password", { exact: true }).fill("synthetic-wrong-password");
  const signIn = page.getByRole("button", { name: "Sign in", exact: true });
  await signIn.click();
  await expect(page.getByRole("alert").filter({ hasText: "Check your email and password" })).toBeVisible();

  const login = "**/api/v1/auth/login";
  await page.route(login, (route) => route.abort("internetdisconnected"));
  await signIn.click();
  await expect(page.getByRole("alert").filter({ hasText: "Could not connect to DeskBuddy" })).toBeVisible();
  await page.unroute(login);

  await page.context().setOffline(true);
  await signIn.click();
  await expect(page.getByRole("alert").filter({ hasText: "You’re offline" })).toBeVisible();
  await page.context().setOffline(false);

  const origin = new URL(page.url()).origin;
  await page.route(login, (route) => route.fulfill({
    status: 503,
    headers: { "Access-Control-Allow-Origin": origin, "Access-Control-Allow-Credentials": "true" },
    json: { error: { code: "unavailable" } },
  }));
  await signIn.click();
  await expect(page.getByRole("alert").filter({ hasText: "DeskBuddy is temporarily unavailable" })).toBeVisible();
});

test("task drafts survive outside clicks and validate and save typed dates", async ({ page }) => {
  await signup(page, "Jordan Park");
  await navigate(page, "My Tasks", "tasks");
  const newTask = page.getByRole("button", { name: "New task" });
  await newTask.click();
  const create = page.getByRole("dialog", { name: "Create task" });
  const confirmation = page.getByRole("dialog", { name: "Save task changes?" });
  await page.keyboard.press("Escape");
  await expect(create).toBeHidden();
  await newTask.click();
  await create.getByLabel("Title", { exact: true }).fill("Validate a typed task date");

  await page.mouse.click(5, 5);
  await expect(create.getByLabel("Title", { exact: true })).toHaveValue("Validate a typed task date");
  await expect(confirmation).toBeHidden();
  await create.getByRole("button", { name: "Close dialog" }).click();
  await expect(confirmation).toBeVisible();
  await confirmation.getByRole("button", { name: "Keep editing" }).click();
  await expect(confirmation).toBeHidden();

  const due = create.getByRole("textbox", { name: "Due date and time" });
  await due.fill("2027-02-30 08:30");
  await page.keyboard.press("Escape");
  await confirmation.getByRole("button", { name: "Save changes" }).click();
  await expect(create.getByRole("alert")).toContainText("Enter a valid date and time");
  await expect(create).toBeVisible();
  await due.fill("2028-02-29 08:30");
  await page.keyboard.press("Escape");
  await confirmation.getByRole("button", { name: "Save changes" }).click();
  await expect(create).toBeHidden();

  const editButton = page.getByRole("button", { name: "Edit Validate a typed task date" });
  await editButton.click();
  const edit = page.getByRole("dialog", { name: "Edit task" });
  const editedDue = edit.getByRole("textbox", { name: "Due date and time" });
  await expect(editedDue).toHaveValue("2028-02-29 08:30");
  await edit.getByRole("button", { name: "Use calendar" }).click();
  await edit.getByLabel("Calendar date and time").fill("2028-03-01T09:30");
  await expect(editedDue).toHaveValue("2028-03-01 09:30");
  await editedDue.fill("2028-04-02");
  await edit.getByRole("button", { name: "Save task" }).click();
  await expect(edit).toBeHidden();

  await editButton.click();
  await expect(editedDue).toHaveValue("2028-04-02 00:00");
  await editedDue.fill("");
  await page.keyboard.press("Escape");
  await confirmation.getByRole("button", { name: "Discard changes" }).click();
  await expect(edit).toBeHidden();
  await editButton.click();
  await expect(editedDue).toHaveValue("2028-04-02 00:00");
});
