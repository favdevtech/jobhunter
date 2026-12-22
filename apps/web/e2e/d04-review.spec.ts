import { expect, test } from "@playwright/test";

const password = process.env.DEMO_PASSWORD ?? "";

test("reviewer resolves a review item with quoted evidence", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill("lead@example.test");
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByTestId("candidate-select")).toBeVisible();

  // A new description each run gives a new job version, so a fresh review item.
  const stamp = Date.now();
  const created = await page.request.post("/api/v1/jobs/manual", {
    data: {
      company: "E2E Review Co",
      title: "E2E Platform Engineer",
      url: "https://93.184.216.34/jobs/e2e-review",
      description: `EMEA remote. International B2B contract required. Build ${stamp}.`,
    },
  });
  expect(created.ok()).toBeTruthy();

  await page.getByRole("link", { name: "Review" }).click();
  await page.getByTestId("review-candidate").selectOption({ label: "Synthetic Candidate PL (PL)" });
  const card = page.getByTestId("review-card").filter({ hasText: "E2E Platform Engineer" });
  await expect(card).toHaveCount(1);
  await expect(card.getByTestId("review-reason")).toContainText("B2B_UNKNOWN");
  await expect(card.getByRole("checkbox", { name: "International B2B contract required." })).toBeChecked();
  await card.getByRole("button", { name: "Mark eligible" }).click();
  await expect(card).toHaveCount(0);

  await page.getByRole("link", { name: "Jobs" }).click();
  await page.getByTestId("candidate-select").selectOption({ label: "Synthetic Candidate PL (PL)" });
  const job = page.getByTestId("job-card").filter({ hasText: "E2E Platform Engineer" });
  await expect(job.getByTestId("decision")).toContainText("eligible");
  await expect(job.getByTestId("decision")).toContainText("(reviewed)");
});
