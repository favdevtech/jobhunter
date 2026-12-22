import { expect, test, type Page } from "@playwright/test";

const password = process.env.DEMO_PASSWORD ?? "";

async function signIn(page: Page, email: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByTestId("candidate-select")).toBeVisible();
}

test("recruiter sees an eligible-job alert, ignores it, and Prepare stays disabled", async ({ page }) => {
  await signIn(page, "pl.recruiter@example.test");
  await expect(page.getByTestId("unread-count")).toBeVisible();
  await page.getByRole("link", { name: /^Alerts/ }).click();

  const card = page.getByTestId("alert").filter({ hasText: "Senior Backend Engineer" });
  await expect(card).toHaveCount(1);
  await expect(card).toContainText("Synthetic Candidate PL");
  await expect(card.getByRole("button", { name: "Prepare (available in V2)" })).toBeDisabled();
  await card.getByRole("button", { name: "Ignore" }).click();
  await expect(card.getByTestId("alert-action")).toHaveText("Ignored");
  await expect(card.getByRole("button", { name: "Ignore" })).toHaveCount(0);

  // Telegram is on a local test transport and needs a chat id before it can be enabled.
  await expect(page.getByTestId("telegram-transport")).toContainText("never sent");
  await page.getByLabel("Telegram", { exact: true }).check();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("status")).toContainText("chat id");
});

test("the RO recruiter gets no alert for a Poland-only role", async ({ page }) => {
  await signIn(page, "ro.recruiter@example.test");
  await page.goto("/alerts");
  await expect(page.getByRole("heading", { name: /^Alerts/ })).toBeVisible();
  await expect(page.getByTestId("alert").filter({ hasText: "Senior Backend Engineer" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Pilot" })).toHaveCount(0);
});

test("admin sees the pilot report with planned and measured coverage apart", async ({ page }) => {
  await signIn(page, "lead@example.test");
  await page.getByRole("link", { name: "Pilot" }).click();
  await expect(page.getByTestId("pilot-status")).toContainText(/Pending|Measured/);
  await expect(page.getByTestId("planned")).not.toBeEmpty();
  await expect(page.getByTestId("measured")).not.toBeEmpty();
});
