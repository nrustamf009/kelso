// Browser end-to-end test of the web recorder (driven by tests/test_stage5_recorder_e2e.py).
// Usage: node recorder_e2e.cjs <base_url> <pairing_code> <record_seconds>
// Scenario: pair by link -> record -> network drop mid-recording (setOffline) -> back online ->
// hub unreachable while stopping (requests aborted) -> page reload with chunks still queued ->
// hub back -> all chunks uploaded and the recording finalized.
"use strict";
const { chromium } = require("playwright");

const [base, code, secondsArg] = process.argv.slice(2);
const seconds = parseFloat(secondsArg || "12");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (...a) => console.error("[e2e]", ...a);

(async () => {
  const browser = await chromium.launch({
    args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", "--autoplay-policy=no-user-gesture-required"],
  });
  const context = await browser.newContext();
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error" && !/Failed to load resource|ERR_/.test(m.text())) errors.push(m.text()); });

  await page.goto(`${base}/recorder?pair=${code}&slice=1000`);
  await page.waitForSelector("#rec-card:not([hidden])", { timeout: 15000 });
  const room = await page.textContent("#room-name");
  // the first scheduled talk with recording consent
  const key = await page.$eval("#talk", (sel) => [...sel.options].find((o) => o.dataset.consent === "1").value);
  await page.selectOption("#talk", key);
  await page.click("#start");
  await page.waitForSelector("#stop:not([hidden])");
  const third = (seconds * 1000) / 3;

  await sleep(third);
  log("network down (Wi-Fi pulled)");
  await context.setOffline(true);
  await sleep(third);
  const waitingOffline = await page.evaluate(() => window.__recorder.waiting);
  log("queued while offline:", waitingOffline);
  await context.setOffline(false);
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  log("network back");
  await sleep(third);

  // the hub becomes unreachable just before stop; then the operator reloads the page
  await page.route("**/api/recordings/**", (route) => route.abort("connectionrefused"));
  await page.click("#stop");
  await sleep(2500);
  const before = await page.evaluate(() => ({ recorded: window.__recorder.recorded, durationMs: window.__recorder.durationMs }));
  log("recorded chunks:", before.recorded, "ms:", before.durationMs);
  page.removeAllListeners("dialog");
  page.on("dialog", (d) => d.accept());
  await page.reload();
  await page.waitForSelector("#rec-card:not([hidden])");
  await sleep(1500);
  const waitingAfterReload = await page.evaluate(() => window.__recorder.waiting);
  log("still queued after reload:", waitingAfterReload);
  await page.unroute("**/api/recordings/**");

  const deadline = Date.now() + 60000;
  let st;
  for (;;) {
    st = await page.evaluate(() => ({ waiting: window.__recorder.waiting, finalized: window.__recorder.finalized || 0 }));
    if (st.waiting === 0 && st.finalized >= 1) break;
    if (Date.now() > deadline) break;
    await sleep(500);
  }
  await page.screenshot({ path: process.env.E2E_SCREENSHOT || "/dev/null" }).catch(() => {});
  await browser.close();
  const result = { room, key, waitingOffline, waitingAfterReload, recorded: before.recorded,
                   durationMs: before.durationMs, final: st, errors };
  console.log(JSON.stringify(result));
  process.exit(st.waiting === 0 && st.finalized >= 1 ? 0 : 1);
})().catch((e) => { console.error(e); process.exit(2); });
