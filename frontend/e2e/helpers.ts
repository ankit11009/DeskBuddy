import { expect, type Page } from "@playwright/test";

const password = "DeskBuddy-M6-fixture-only-826";
const captureDirectory = process.env.M6_SCREENSHOTS;

export async function signup(page: Page, fullName: string) {
  const email = `m6-${crypto.randomUUID()}@example.com`;
  await page.goto("/register");
  await page.getByLabel("Full name").fill(fullName);
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Create account", exact: true }).click();
  await expect(page.getByRole("heading", { name: new RegExp(fullName.split(" ")[0]) })).toBeVisible();
  return email;
}

export async function verifyIntegrationEmail(page: Page, email: string) {
  await expect(page.getByRole("heading", { name: "Verify your email" })).toBeVisible();
  await expect(page.getByRole("link", { name: "local test inbox" })).toBeVisible();
  await page.getByRole("button", { name: "Send code", exact: true }).click();
  await expect(page.getByRole("status").filter({ hasText: "Code sent to the local test inbox." })).toBeVisible();
  const mailbox = new URL(process.env.M6_MAIL_URL ?? "http://127.0.0.1:8025");
  if (!["localhost", "127.0.0.1"].includes(mailbox.hostname)) throw new Error("Use a local test inbox.");
  const search = new URL("/api/v1/search", mailbox);
  search.searchParams.set("query", `to:${email}`);
  let code: string | undefined;
  await expect.poll(async () => {
    const received = await page.request.get(search.toString());
    const match = ((await received.json()) as { messages: { ID: string }[] }).messages?.[0];
    if (!match) return false;
    const response = await page.request.get(new URL(`/api/v1/message/${match.ID}`, mailbox).toString());
    const mail = await response.json() as { Subject: string; Text: string };
    expect(mail.Subject).toBe("Your DeskBuddy verification code");
    code = /verification code is ([0-9]{6})/.exec(mail.Text)?.[1];
    return Boolean(code);
  }).toBe(true);
  await page.getByLabel("Verification code").fill(code!);
  await page.getByRole("button", { name: "Verify email" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Email verified." })).toBeVisible();
}

export async function navigate(page: Page, name: string, path: string) {
  await page.getByRole("navigation", { name: "Workspace navigation" }).getByRole("link", { name, exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`/${path}$`));
}
export async function screenshot(page: Page, name: string) {
  if (captureDirectory) {
    await expect(page.locator("[data-sonner-toast]")).toHaveCount(0, { timeout: 9_000 });
    if (name === "mobile-chat") {
      await page.locator(".chat-history").evaluate((history) => { history.scrollTop = history.scrollHeight; });
    }
    await page.screenshot({ path: `${captureDirectory}/${name}.png`, animations: "disabled", fullPage: !name.startsWith("mobile-") });
  }
}
export async function noOverflow(page: Page) {
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
}
export async function createConversation(page: Page, title: string) {
  await page.getByRole("link", { name: "New conversation", exact: true }).first().click();
  const dialog = page.getByRole("dialog", { name: "New conversation" });
  await dialog.getByLabel("Conversation title").fill(title);
  await dialog.getByRole("button", { name: "Create conversation" }).click();
  await expect(page.getByRole("heading", { name: title, exact: true })).toBeVisible();
}

