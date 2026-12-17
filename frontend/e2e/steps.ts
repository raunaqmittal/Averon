import { expect, type Page } from "@playwright/test";

export const MONITORS = "Buy 3 monitors at $400 each from Dell Technologies. Cost center MARKETING.";
export const MICE = "Order 4 wireless mice at $95 each from CDW Corp. Cost center IT-HARDWARE.";
export const SEATS = "Buy 20 analytics licenses from EuroMetric at €450 per seat. The software handles employee data. Cost center SAAS-EU.";

export const button = (page: Page, name: string | RegExp) =>
  page.getByRole("button", { name, exact: typeof name === "string" }).first();
export const title = (page: Page, name: string) =>
  expect(page.getByRole("heading", { level: 1 })).toHaveText(name);
export const quantity = (page: Page) => page.getByLabel("Proposed quantity");

/** The welcome screens have their own tests; the others start in the app. */
export const skipWelcome = ({ page }: { page: Page }) =>
  page.addInitScript(() => sessionStorage.setItem("averon_welcomed", "1"));

/** Write a request and submit it. Starts a private demo session when there is none. */
export async function submit(page: Page, text: string) {
  await page.locator("#draft").fill(text);
  await button(page, "Run purchase checks").click();
  await expect(page).toHaveURL(/#\/requests\/[0-9a-f-]{36}$/);
}

/** Submit, wait for the pause and open the same request as its reviewer. */
export async function review(page: Page, text: string, role: "Manager" | "Finance") {
  await submit(page, text);
  await title(page, `${role} review needed`);
  await button(page, `Review as ${role}`).click();
  await title(page, "Review the purchase");
  await expect(button(page, /^Approve \$/)).toBeEnabled();
}

export async function approve(page: Page) {
  await button(page, /^Approve \$/).click();
  await button(page, "Confirm approval").click();
}

/** No page may need sideways scrolling. */
export async function fits(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
}
