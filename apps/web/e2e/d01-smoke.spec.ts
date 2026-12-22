import { expect, test, type Page } from "@playwright/test";

const password = process.env.DEMO_PASSWORD ?? "";

async function signIn(page: Page, email: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByTestId("candidate-select")).toBeVisible();
}

test.beforeAll(() => {
  expect(password.length, "DEMO_PASSWORD must be set").toBeGreaterThanOrEqual(8);
});

test("switching candidate changes the decision and shows evidence", async ({ page }) => {
  await signIn(page, "lead@example.test");
  const select = page.getByTestId("candidate-select");

  await select.selectOption({ label: "Synthetic Candidate PL (PL)" });
  const card = page.getByTestId("job-card").filter({ hasText: "Example Labs" });
  await expect(card).toHaveCount(1);
  await expect(card.getByTestId("job-title")).toHaveText("Senior Backend Engineer");
  await expect(card.getByTestId("job-company")).toHaveText("Example Labs");
  await expect(card.getByTestId("apply-link")).toHaveAttribute("href", "https://example.invalid/apply/PL-001");
  await expect(card.getByTestId("decision")).toHaveText("eligible");
  await expect(card.getByTestId("evidence")).toContainText("Applicants must reside in Poland.");

  await select.selectOption({ label: "Synthetic Candidate RO (RO)" });
  await expect(card.getByTestId("decision")).toHaveText("excluded");
  await expect(card.getByTestId("reason")).toContainText("The candidate resides in Romania.");
  await expect(card.getByTestId("reason")).toContainText("RESIDENCY_MISMATCH");
});

test("a user cannot open another profile's decision by URL", async ({ page }) => {
  await signIn(page, "lead@example.test");
  await page.getByTestId("candidate-select").selectOption({ label: "Synthetic Candidate RO (RO)" });
  await expect(page.getByTestId("job-card").filter({ hasText: "Example Labs" }).getByTestId("decision")).toHaveText("excluded");
  const roUrl = page.url();
  expect(roUrl).toContain("candidate=");

  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await signIn(page, "pl.recruiter@example.test");
  await page.goto(roUrl);
  await expect(page.getByTestId("not-available")).toBeVisible();
  await expect(page.getByTestId("job-card")).toHaveCount(0);
});
