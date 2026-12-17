// What a visitor does. Runs on a desktop and a phone screen.
import { expect, test } from "@playwright/test";
import { approve, button, fits, MICE, MONITORS, quantity, review, SEATS, skipWelcome, submit, title } from "./steps";

test.beforeEach(skipWelcome);

test("nothing is sent before the visitor submits, and the draft is kept", async ({ page }) => {
  const calls: string[] = [];
  page.on("request", r => { if (r.url().includes(":8011") && !r.url().endsWith("/ready")) calls.push(r.url()); });
  await page.goto("/");
  await page.locator("#draft").fill("Too short");
  await button(page, "Run purchase checks").click();
  await expect(page.getByRole("alert")).toContainText("at least 10 characters");
  await page.locator("#draft").fill(MONITORS + " Edited.");
  await button(page, /Wireless mice/).click();
  await expect(page.getByText("Replace edited draft?")).toBeVisible();
  await page.keyboard.press("Escape");
  await page.reload();
  await expect(page.locator("#draft")).toHaveValue(MONITORS + " Edited.");
  expect(calls).toEqual([]);
  await fits(page);
});

test("request, change the quantity as Manager, approve, return as Requester", async ({ page }) => {
  await page.goto("/");
  await review(page, MONITORS, "Manager");
  const url = page.url();
  await button(page, "Decrease quantity").click();
  await expect(button(page, "Approve $800.00")).toBeEnabled();
  await expect(page.locator(".compareline")).toContainText("$1,200.00");
  await fits(page);
  await approve(page);
  await title(page, "Approved by Manager");
  await expect(page.getByText("$800.00 reserved from MARKETING")).toBeVisible();
  await button(page, "Back to Requester").click();
  await expect(page.locator(".role")).toContainText("Requester");
  await page.reload();
  await title(page, "Approved by Manager");
  expect(page.url()).toBe(url);
  await fits(page);
});

test("a small purchase from a preferred supplier is approved automatically", async ({ page }) => {
  await page.goto("/");
  await submit(page, MICE);
  await title(page, "Approved automatically");
  await expect(page.getByText("3 of 3 claims supported")).toBeVisible();
});

test("a Manager cannot decide Finance work, and a rejection needs a reason", async ({ page }) => {
  await page.goto("/");
  await submit(page, SEATS);
  await title(page, "Finance review needed");
  await page.locator(".role").click();
  await page.getByRole("dialog").getByRole("button", { name: "Switch role" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Manager" }).click();
  await expect(page.locator(".role")).toContainText("Manager");
  await title(page, "Finance review needed");
  await expect(quantity(page)).toHaveCount(0);
  await button(page, "Review as Finance").click();
  await button(page, "Reject").click();
  await button(page, "Confirm rejection").click();
  await expect(page.getByRole("alert")).toHaveText("Enter a reason before rejecting.");
  await page.locator("#reviewer").fill("Use the existing licenses.");
  await button(page, "Confirm rejection").click();
  await title(page, "Rejected by Finance");
  await expect(page.getByText("No order issued. No funds reserved.")).toBeVisible();
});

test("an unconfirmed claim is shown before the decision", async ({ page }) => {
  await page.goto("/");
  await review(page, MONITORS.replace("Technologies.", "Technologies for Friday."), "Manager");
  await expect(page.getByText("1 claim has no proof")).toBeVisible();
  await button(page, "See what").click();
  const panel = page.getByRole("dialog");
  await expect(panel.getByText("Not confirmed")).toHaveCount(1);
  await expect(panel.getByText("Supported", { exact: true })).toHaveCount(2);
  await panel.getByRole("button", { name: "Sources" }).click();
  await expect(panel.locator("blockquote").first()).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(button(page, "See what")).toBeFocused();   // keyboard users keep their place
  await fits(page);
});

test("missing details come back as an editable draft", async ({ page }) => {
  await page.goto("/");
  await submit(page, "Buy 3 monitors from Dell Technologies. Cost center MARKETING.");
  await title(page, "Some details are missing");
  await button(page, "Complete details").click();
  await expect(page.locator("#draft")).toHaveValue(/^Buy 3 monitors from Dell/);
});
