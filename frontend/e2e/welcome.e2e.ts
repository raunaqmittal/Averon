// The introduction and the About page. Runs on a desktop and a phone screen.
import { expect, test } from "@playwright/test";
import { button, fits, MONITORS, skipWelcome, submit, title } from "./steps";

const slides = ["Welcome to Averon", "This is a demo", "What Averon does", "What makes it different", "Limits of free hosting"];

test("the welcome screens lead to the editor and stay away after a refresh", async ({ page }) => {
  await page.goto("/");
  await expect(button(page, "Previous")).toBeDisabled();
  for (const slide of slides) {
    await title(page, slide);
    await fits(page);
    await expect(button(page, "Next")).toBeInViewport();
    await button(page, "Next").click();
  }
  await expect(page.locator("#draft")).toBeVisible();
  await page.reload();
  await expect(page.locator("#draft")).toBeVisible();

  const opened = await page.context().newPage();   // opening the site again shows it again
  await opened.goto("/");
  await button(opened, "Next").click();
  await title(opened, slides[1]);
  await button(opened, "Previous").click();
  await title(opened, slides[0]);
});

test("a refresh during the welcome opens the app", async ({ page }) => {
  await page.goto("/");
  await title(page, slides[0]);
  await page.reload();
  await expect(page.locator("#draft")).toBeVisible();
});

test("the logo opens About, without a session and as a reviewer", async ({ page }) => {
  await skipWelcome({ page });
  await page.goto("/");
  await button(page, "About Averon").click();
  await title(page, "About Averon");
  for (const slide of slides.slice(1)) await expect(page.getByRole("heading", { name: slide })).toBeVisible();
  await fits(page);
  expect(await page.evaluate(() => sessionStorage.getItem("averon_api_key"))).toBeNull();

  await page.goto("/#/new");
  await submit(page, MONITORS);
  await button(page, "Review as Manager").click();
  await title(page, "Review the purchase");
  await button(page, "About Averon").click();
  await title(page, "About Averon");
  await expect(page.locator(".role")).toContainText("Manager");
  await page.reload();
  await title(page, "About Averon");
});

test("the account menu starts a fresh demo at the editor", async ({ page }) => {
  await skipWelcome({ page });
  await page.goto("/");
  await submit(page, MONITORS);
  await button(page, "Review as Manager").click();
  await title(page, "Review the purchase");
  const first = await page.evaluate(() => sessionStorage.getItem("averon_api_key"));

  const menu = page.getByRole("dialog");
  await page.locator(".role").click();
  await expect(menu.locator(".dlgbtn")).toHaveText(["Switch role", "Demo mode controls"]);
  await menu.getByRole("button", { name: "Switch role" }).click();
  await menu.getByRole("button", { name: "Back" }).click();
  await menu.getByRole("button", { name: "Demo mode controls" }).click();
  await menu.getByRole("button", { name: "End demo" }).click();
  await menu.getByRole("button", { name: "Back" }).click();        // from the confirmation
  await menu.getByRole("button", { name: "Start new demo" }).click();
  await menu.getByRole("button", { name: "Start new demo" }).click();   // confirm

  await expect(page.locator("#draft")).toBeVisible();
  await expect(page.locator(".usage")).toContainText("5 runs left");
  await expect(page.locator(".role")).toContainText("Requester");
  expect(await page.evaluate(() => sessionStorage.getItem("averon_api_key"))).not.toBe(first);
  const old = await page.request.get("http://127.0.0.1:8011/api/v1/me", { headers: { Authorization: `Bearer ${first}` } });
  expect(old.status()).toBe(401);
  await page.goto("/#/requests");
  await expect(page.locator(".entry")).toHaveCount(0);
  await expect(page.locator(".emptybox")).toBeVisible();
});

test("a policy can be read in full", async ({ page }) => {
  await skipWelcome({ page });
  await page.goto("/#/policies");
  await button(page, "Start private demo").click();
  const dialog = page.getByRole("dialog");
  await page.locator(".entry", { hasText: "v1.8" }).click();
  await dialog.getByRole("button", { name: "View document" }).click();
  await expect(dialog.getByText("Sample policy for this demo")).toBeVisible();
  await expect(dialog.getByText("No longer in force")).toBeVisible();
  await expect(dialog.getByRole("heading", { name: "1. Purpose" })).toBeVisible();
  await expect(dialog.getByRole("cell", { name: "Tier 1 max" })).toBeVisible();
  await fits(page);
  await dialog.getByRole("button", { name: "Back" }).click();
  await expect(dialog.getByText("Indexed passages")).toBeVisible();
});
