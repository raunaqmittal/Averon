// What happens when something goes wrong, and who may see what. Desktop only.
import { expect, test } from "@playwright/test";
import { approve, button, MONITORS, quantity, review, skipWelcome, submit, title } from "./steps";

test.beforeEach(skipWelcome);

const failure = { status: 500, contentType: "application/json", body: '{"message":"Something failed."}' };

test("a lost reply shows the recorded outcome", async ({ page }) => {
  await page.goto("/");
  await review(page, MONITORS, "Manager");
  await page.route("**/approve", async r => { await r.fetch(); await r.abort(); }, { times: 1 });
  await approve(page);
  await title(page, "Approved by Manager");
});

test("a decision that never arrived keeps the edit, and a higher tier goes to Finance", async ({ page }) => {
  await page.goto("/");
  await review(page, MONITORS, "Manager");
  await quantity(page).fill("15");
  await expect(page.getByText("Finance must approve it")).toBeVisible();
  await page.route("**/approve", r => r.abort(), { times: 1 });
  await approve(page);
  await expect(page.getByText("Decision not recorded")).toBeVisible();
  await expect(quantity(page)).toHaveValue("15");
  await approve(page);
  await title(page, "Finance review needed");
  await expect(page.getByText("Another approval is needed")).toBeVisible();
});

test("approval stays locked until the total is confirmed", async ({ page }) => {
  await page.goto("/");
  await page.route("**/preview", r => r.fulfill(failure));
  await submit(page, MONITORS);
  await button(page, "Review as Manager").click();
  await expect(page.getByText("Approval is locked")).toBeVisible();
  await expect(button(page, "Approve")).toBeDisabled();
  await expect(button(page, "Reject")).toBeEnabled();
});

test("a budget problem is not reported as a wrong AI explanation", async ({ page }) => {
  await page.goto("/");
  await review(page, "Buy one advisory retainer at $3,200 from ShadowAI Labs. Cost center RESEARCH-AI.", "Finance");
  await expect(page.getByText("The supplier is not in the registry. Approval cannot")).toBeVisible();
  await button(page, "Inspect evidence").click();
  await page.getByRole("dialog").getByRole("button", { name: "Verification" }).click();
  await expect(page.getByText("Budget insufficient")).toBeVisible();
  await expect(page.getByText("Part of the AI explanation is not confirmed")).toHaveCount(0);
});

test("a failed activity log does not hide the outcome", async ({ page }) => {
  await page.goto("/");
  await review(page, MONITORS, "Manager");
  await page.route("**/trace", r => r.fulfill(failure));
  await approve(page);
  await title(page, "Approved by Manager");
  await button(page, "Unavailable. Open to retry").click();
  await expect(page.getByText("Activity unavailable")).toBeVisible();
});

test("a rejection reason is never reused as an approval note", async ({ page }) => {
  await page.goto("/");
  await review(page, MONITORS, "Manager");
  await button(page, "Reject").click();
  await page.locator("#reviewer").fill("Too expensive");
  await button(page, "Cancel").click();
  await button(page, /^Approve \$/).click();
  await expect(page.locator("#reviewer")).toHaveValue("");
});

test("ending the demo clears the draft and the access, and shows the welcome again", async ({ page }) => {
  await page.goto("/");
  await submit(page, MONITORS);
  await button(page, "New request").click();
  await page.locator("#draft").fill("Something private I typed here.");
  await page.locator("footer").getByRole("button", { name: "Demo mode controls" }).click();
  await button(page, "End demo").click();
  await page.getByRole("dialog").getByRole("button", { name: "End demo" }).click();
  await title(page, "Welcome to Averon");
  for (let i = 0; i < 5; i++) await button(page, "Next").click();
  await expect(page.locator("#draft")).toHaveValue(/^Buy 3 monitors/);
  expect(await page.evaluate(() => sessionStorage.getItem("averon_api_key"))).toBeNull();
});

test("a new demo that cannot start leaves the current one in place", async ({ page }) => {
  await page.goto("/");
  await submit(page, MONITORS);
  await title(page, "Manager review needed");
  await page.route("**/demo/sessions", r => r.fulfill({
    status: 429, contentType: "application/json", body: '{"message":"Demo session creation limit reached."}' }));
  await page.locator("footer").getByRole("button", { name: "Demo mode controls" }).click();
  await button(page, "Start new demo").click();
  await page.getByRole("dialog").getByRole("button", { name: "Start new demo" }).click();
  await expect(page.getByText("Demo session creation limit reached.")).toBeVisible();
  await page.reload();
  await title(page, "Manager review needed");
});

test("a link to an inner page offers a session, and a private request stays private", async ({ page }) => {
  await page.goto("/#/policies");
  await button(page, "Start private demo").click();
  await expect(page.locator(".entry")).toHaveCount(6);
  await page.goto("/#/requests/00000000-0000-4000-8000-000000000000");
  await expect(page.getByText("Workflow not found.")).toBeVisible();
});

test("staff sign in with a key, see their role and get no demo controls", async ({ page }) => {
  await page.goto("/#/inbox");
  await button(page, "Staff sign in").click();
  await page.locator("#api-key").fill("wrong-key-wrong-key-wrong-key-wrong-key");
  await button(page, "Sign in").click();
  await expect(page.locator("#key-error")).toBeVisible();
  await page.locator("#api-key").fill("e2e-finance".padEnd(40, "x"));
  await button(page, "Sign in").click();
  await expect(page.locator(".role")).toContainText("Finance");
  await title(page, "Approval inbox");
  await expect(page.locator(".rolebuttons")).toHaveCount(0);
});
