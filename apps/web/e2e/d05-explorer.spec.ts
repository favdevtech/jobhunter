import { expect, test, type Page } from "@playwright/test";

const password = process.env.DEMO_PASSWORD ?? "";

async function signIn(page: Page) {
  await page.goto("/login");
  await page.getByLabel("Email").fill("lead@example.test");
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByTestId("candidate-select")).toBeVisible();
}

test("eligible view, filters, keyboard navigation and export agree", async ({ page }) => {
  await signIn(page);
  await page.getByTestId("candidate-select").selectOption({ label: "Synthetic Candidate PL (PL)" });
  await page.getByRole("tab", { name: "Eligible" }).click();
  await expect(page.getByRole("tab", { name: "Eligible" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("result-count")).toHaveText(/\d+ jobs?/);
  const total = Number((await page.getByTestId("result-count").innerText()).split(" ")[0]);
  await expect(page.getByTestId("job-card")).toHaveCount(Math.min(total, 25));
  for (const badge of await page.getByTestId("decision").allInnerTexts()) {
    expect(badge.toLowerCase().startsWith("eligible")).toBeTruthy();
  }

  // The export uses the same filters as the list.
  const href = await page.getByTestId("export-link").getAttribute("href");
  expect(href).toContain("view=eligible");
  const exported = await page.request.get(href!);
  expect(exported.ok()).toBeTruthy();
  expect(Number(exported.headers()["x-row-count"])).toBe(total);
  const [download] = await Promise.all([page.waitForEvent("download"), page.getByTestId("export-link").click()]);
  expect(download.suggestedFilename()).toMatch(/^jobs-pl-\d{8}-\d{4}\.xlsx$/);

  // Search narrows the list; the URL keeps the state.
  await page.getByLabel("Search").fill("Senior Backend");
  await page.getByRole("button", { name: "Apply" }).click();
  await expect(page).toHaveURL(/q=Senior\+Backend/);
  await expect(page.getByTestId("job-card").filter({ hasText: "Example Labs" })).toHaveCount(1);

  // Keyboard: j moves focus to the first result.
  await page.getByTestId("result-count").click();
  await page.locator("#results").focus();
  await page.keyboard.press("j");
  await expect(page.getByTestId("job-card").first()).toBeFocused();

  // Arrow keys move between view tabs.
  await page.getByRole("tab", { name: "Eligible" }).focus();
  await page.keyboard.press("ArrowRight");
  await expect(page.getByRole("tab", { name: "Needs review" })).toHaveAttribute("aria-selected", "true");
});

test("empty results show an empty state", async ({ page }) => {
  await signIn(page);
  await page.getByLabel("Search").fill("zz-no-such-job-zz");
  await page.getByRole("button", { name: "Apply" }).click();
  await expect(page.getByTestId("empty")).toBeVisible();
  await expect(page.getByTestId("result-count")).toHaveText("0 jobs");
});

test("employers page shows source health", async ({ page }) => {
  await signIn(page);
  await page.getByRole("link", { name: "Employers" }).click();
  await expect(page.getByRole("heading", { name: "Source health" })).toBeVisible();
  await expect(page.getByTestId("source-health")).toContainText("greenhouse/synthetic-gh");
});
