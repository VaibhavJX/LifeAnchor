import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { mkdir, readFile } from "node:fs/promises";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const base = new URL(process.env.LIFEANCHOR_BROWSER_BASE || "http://127.0.0.1:8000");
assert(["127.0.0.1", "[::1]", "localhost"].includes(base.hostname), "Run against an isolated local demo");
const dependency = process.env.LIFEANCHOR_PLAYWRIGHT_PATH;
const { chromium } = await import(dependency ? pathToFileURL(dependency).href : "playwright-core");
const browser = await chromium.launch({ channel: "chrome", headless: true });
const artifacts = process.env.LIFEANCHOR_BROWSER_ARTIFACTS;
const useScheduler = process.env.LIFEANCHOR_BROWSER_WAIT_SCHEDULER === "1";
const email = "demo@lifeanchor.example.com";
const password = process.env.LIFEANCHOR_BROWSER_PASSWORD || randomBytes(24).toString("hex");
const errors = [];
const unexpectedResponses = [];
let expectedInvalidLogin = false;

function monitor(page) {
  page.setDefaultTimeout(18000);
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error" && !expectedInvalidLogin) errors.push(message.text());
  });
  page.on("requestfailed", (request) => {
    if (!request.failure()?.errorText.includes("ERR_ABORTED")) {
      unexpectedResponses.push("network failure " + new URL(request.url()).pathname);
    }
  });
  page.on("response", (response) => {
    if (response.status() < 400) return;
    const path = new URL(response.url()).pathname;
    if (response.status() === 401 && path === "/api/auth/login" && expectedInvalidLogin) return;
    unexpectedResponses.push(response.status() + " " + path);
  });
}

const heading = (page, title) => page.getByRole("heading", {name: title, exact: true}).first();
const button = (page, name) => page.getByRole("button", {name, exact: true}).first();
const text = (page, value) => page.getByText(value, {exact: true}).first();

async function screenshot(page, name) {
  if (!artifacts) return;
  await mkdir(artifacts, {recursive: true});
  await page.screenshot({path: join(artifacts, name), fullPage: true});
}

async function expectResponsive(page) {
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1));
}

async function logIn(page, suppliedPassword) {
  await page.goto(new URL("/#login", base).href);
  await page.getByLabel("Email address").fill(email);
  await page.getByLabel("Password", {exact: true}).fill(suppliedPassword);
  await button(page, "Sign in").click();
}

async function confirmReceipt(page) {
  const caseId = new URL(page.url()).hash.split("/").at(-1);
  let reloadedCase = false;
  const observe = (request) => {
    if (request.method() === "GET" && new URL(request.url()).pathname === `/api/cases/${caseId}`) {
      reloadedCase = true;
    }
  };
  page.on("request", observe);
  try {
    await button(page, "Confirm I received it").click();
    await button(page, "I received the refund").click();
    await text(page, "User-confirmed receipt").waitFor();
    assert.equal(reloadedCase, false, "Confirmation should use the updated case returned by the server");
  } finally {
    page.off("request", observe);
  }
}

try {
  const desktop = await browser.newPage({viewport: {width: 1440, height: 980}});
  monitor(desktop);
  await desktop.goto(base.href);
  await desktop.getByRole("heading", {name: /Follow promises through to proof/i}).waitFor();
  await desktop.locator(".hero-example img").evaluate((image) => image.decode());
  await expectResponsive(desktop);
  await screenshot(desktop, "landing-desktop.png");
  await desktop.getByRole("link", {name: "Get started", exact: true}).first().click();
  await desktop.getByLabel("Email address").fill(email);
  await desktop.getByLabel("Password", {exact: true}).fill(password);
  await button(desktop, "Create account").click();
  await heading(desktop, "Responsibilities").waitFor();
  await desktop.getByRole("link", {name: /New responsibility/}).click();
  await button(desktop, "Use order #1042 example").click();
  await button(desktop, "Track responsibility").click();
  await heading(desktop, "ProofGap").waitFor();
  await text(desktop, "Return acknowledged").waitFor();
  await text(desktop, "Simulated evidence").waitFor();

  await button(desktop, "Check for refund evidence").click();
  await text(desktop, "Refund claimed").waitFor();
  await desktop.locator("summary").filter({hasText: "mail-credit-unrelated"}).click();
  await text(desktop, "The message names a different order.").waitFor();
  assert.equal(await text(desktop, "Credit corroborated").count(), 0);
  const [exported] = await Promise.all([
    desktop.waitForEvent("download"),
    button(desktop, "Download provenance").click(),
  ]);
  const snapshot = JSON.parse(await readFile(await exported.path(), "utf8"));
  assert.equal(snapshot.source_mode, "fixture_demo");
  assert.equal(snapshot.simulated, true);
  assert(snapshot.decisions.some((item) => item.decision === "CLAIMED_PROCESSING"));
  await button(desktop, "Prepare draft").click();
  await desktop.getByLabel("Edit follow-up draft").fill("Please confirm the refund date and reference for order #1042.");
  await button(desktop, "Approve draft").click();
  await text(desktop, "Approved · Unsent").waitFor();

  const future = new Date(Date.now() + 3600000);
  const localDate = new Date(future.getTime() - future.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  await desktop.getByLabel("Check at (your local time)").fill(localDate);
  await button(desktop, "Schedule follow-up").click();
  await button(desktop, "Cancel check").click();
  await text(desktop, "Cancelled").waitFor();

  if (useScheduler) {
    await desktop.getByLabel("Synthetic inbox").selectOption("matching bank credit");
    await button(desktop, "Schedule follow-up").click();
    await text(desktop, "Follow-up scheduled.").waitFor();
    const deadline = Date.now() + 42000;
    do {
      await desktop.waitForTimeout(2000);
      await desktop.reload();
      await heading(desktop, "ProofGap").waitFor();
    } while (!(await text(desktop, "Credit corroborated").count()) && Date.now() < deadline);
    await text(desktop, "Credit corroborated").waitFor();
    await text(desktop, "Succeeded").waitFor();
    await text(desktop, "Simulated evidence").waitFor();
  } else {
    await confirmReceipt(desktop);
  }
  await button(desktop, "Explain my case").click();
  await desktop.locator("#audio-result").waitFor({state: "visible"});
  assert.match(await desktop.locator("#audio-result").innerText(), /simulat/i);
  await screenshot(desktop, "case-desktop.png");
  console.log("Desktop refund, evidence rejection, unsent approval, cancellation and final case state passed.");
  if (useScheduler) {
    await desktop.getByRole("link", {name: "Responsibilities", exact: true}).click();
    await desktop.getByRole("link", {name: /New responsibility/}).click();
    await button(desktop, "Use order #1042 example").click();
    await button(desktop, "Track responsibility").click();
    await text(desktop, "Return acknowledged").waitFor();
    await button(desktop, "Check for refund evidence").click();
    await text(desktop, "Refund claimed").waitFor();
    await confirmReceipt(desktop);
  }

  const mobile = await browser.newPage({viewport: {width: 390, height: 844}, hasTouch: true, isMobile: true});
  monitor(mobile);
  expectedInvalidLogin = true;
  await logIn(mobile, "invalid-demo-password");
  await mobile.locator("#auth-error").waitFor({state: "visible"});
  expectedInvalidLogin = false;
  await logIn(mobile, password);
  await heading(mobile, "Responsibilities").waitFor();
  await expectResponsive(mobile);
  await screenshot(mobile, "dashboard-mobile.png");
  await mobile.getByRole("link", {name: "Integrations", exact: true}).click();
  await heading(mobile, "Integration health").waitFor();
  await heading(mobile, "Gmail MCP").waitFor();
  assert(await mobile.getByText("Demo mode", {exact: true}).count() >= 1);
  await expectResponsive(mobile);
  await mobile.getByRole("link", {name: "Settings", exact: true}).click();
  await heading(mobile, "Settings").waitFor();
  await text(mobile, "Synthetic Gmail inbox").waitFor();
  await button(mobile, "Sign out").click();
  await heading(mobile, "Welcome back").waitFor();
  assert.equal(await mobile.evaluate(() => sessionStorage.getItem("lifeanchor.session")), null);
  console.log("Mobile layout, invalid login, sign-in, integration status, settings, and logout passed.");
  assert.deepEqual(errors, [], "Unexpected browser errors");
  assert.deepEqual(unexpectedResponses, [], "Unexpected failed requests");
  console.log("No unexpected browser console errors or failed requests.");
} catch (error) {
  if (errors.length || unexpectedResponses.length) console.error({errors, unexpectedResponses});
  throw error;
} finally {
  await browser.close();
}
