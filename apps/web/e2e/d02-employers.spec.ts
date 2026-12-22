import path from "node:path";
import { expect, test } from "@playwright/test";

const password = process.env.DEMO_PASSWORD ?? "";
const sample = path.resolve(__dirname, "../../../tests/fixtures/workbooks/employers_sample.xlsx");

test("admin previews and applies an employer workbook", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill("lead@example.test");
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("link", { name: "Employers" }).click();

  await page.getByTestId("workbook-input").setInputFiles(sample);
  await page.getByRole("button", { name: "Preview" }).click();
  const preview = page.getByTestId("import-preview");
  await expect(preview).toBeVisible();
  await expect(preview).toContainText("1 invalid");
  await expect(preview).toContainText("provider: 'workday' is not supported");

  const apply = page.getByRole("button", { name: /^Apply \d+ rows?$/ });
  if (await apply.isEnabled()) {
    await apply.click();
    await expect(page.getByTestId("import-message")).toContainText("Imported:");
  } else {
    // Already imported by an earlier run: every valid row is a duplicate.
    await expect(preview).toContainText("3 duplicate");
  }
  const table = page.getByTestId("employers-table");
  await expect(table).toContainText("Synthetic GH Co");
  await expect(table).toContainText("lever/synthetic-lever");
});

test("non-admin sees employers but no import form", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill("ro.recruiter@example.test");
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("link", { name: "Employers" }).click();
  await expect(page.getByRole("heading", { name: "Employers and boards" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Import employers" })).toHaveCount(0);
});
