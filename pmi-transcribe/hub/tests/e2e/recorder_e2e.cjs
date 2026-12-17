// Phone recorder end-to-end test (driven by tests/test_stage5_recorder_e2e.py), on an emulated phone.
// Usage: node recorder_e2e.cjs <base_url> <pairing_code> <record_seconds> <file_to_upload>
// Scenario: pair by link -> record -> Wi-Fi drop mid-recording -> back online -> microphone interrupted (as when
// a phone locks) and recording resumes automatically -> hub unreachable while stopping -> page reload with
// queued parts -> hub back -> everything uploaded; then a recording file from another app is uploaded.
"use strict";
const { chromium, devices } = require("playwright");

const [base, code, secondsArg, uploadFile] = process.argv.slice(2);
const seconds = parseFloat(secondsArg || "12");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (...a) => console.error("[e2e]", ...a);

(async () => {
  const browser = await chromium.launch({
    args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", "--autoplay-policy=no-user-gesture-required"],
  });
  const context = await browser.newContext({ ...devices["Pixel 7"] });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error" && !/Failed to load resource|ERR_/.test(m.text())) errors.push(m.text()); });
  page.on("dialog", (d) => d.accept());
  const st = () => page.evaluate(() => ({ ...window.__recorder, me: undefined, rec: undefined, group: undefined }));

  await page.goto(`${base}/recorder?pair=${code}&slice=1000&part=65536`);
  await page.waitForSelector("#rec-card:not([hidden])", { timeout: 15000 });
  const room = await page.textContent("#room-name");
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  const key = await page.$eval("#talk", (sel) => [...sel.options].find((o) => o.dataset.consent === "1").value);
  await page.selectOption("#talk", key);
  await page.click("#start");
  await page.waitForSelector("#stop:not([hidden])");
  const part = (seconds * 1000) / 4;

  await sleep(part);
  log("network down (Wi-Fi pulled)");
  await context.setOffline(true);
  await sleep(part);
  const waitingOffline = (await st()).waiting;
  log("queued while offline:", waitingOffline);
  await context.setOffline(false);
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await sleep(part);

  log("microphone interrupted (screen lock)");
  await page.evaluate(() => window.__recorderTest.interrupt());
  await page.waitForSelector("#stop:not([hidden])");
  await sleep(part);
  const afterResume = await st();
  log("interruptions:", afterResume.interruptions);

  // the hub becomes unreachable just before stop; then the volunteer reloads the page
  await page.route("**/api/recordings/**", (route) => route.abort("connectionrefused"));
  await page.click("#stop");
  await page.click("#stop-confirm");
  await sleep(2500);
  const before = await st();
  log("parts in last recording:", before.recorded, "ms:", before.durationMs);
  await page.reload();
  await page.waitForSelector("#rec-card:not([hidden])");
  await sleep(1500);
  const waitingAfterReload = (await st()).waiting;
  log("still queued after reload:", waitingAfterReload);
  await page.unroute("**/api/recordings/**");

  const until = async (pred, ms = 60000) => {
    const end = Date.now() + ms;
    let s;
    for (;;) { s = await st(); if (pred(s) || Date.now() > end) return s; await sleep(500); }
  };
  let s = await until((x) => x.waiting === 0 && x.finalized >= 2);
  log("recordings finalized:", s.finalized);
  if (s.finalized < 2) log("debug:", JSON.stringify(await page.evaluate(async () => (await window.__recorderTest.recs())
    .map(({ rid, created, total, hold, sent }) => ({ rid, created, total, hold, sent })))), await page.textContent("#last-error"));

  // a file recorded with another app (e.g. iPhone Voice Memos)
  await page.selectOption("#talk", key);
  await page.setInputFiles("#file", uploadFile);
  await page.click("#send-file");
  s = await until((x) => x.waiting === 0 && x.finalized >= 3);
  const fileStatus = await page.textContent("#file-status");
  await page.screenshot({ path: process.env.E2E_SCREENSHOT || "/dev/null", fullPage: true }).catch(() => {});
  await browser.close();
  const result = { room, key, overflow, waitingOffline, waitingAfterReload, interruptions: afterResume.interruptions,
                   recorded: before.recorded, durationMs: before.durationMs, final: s, fileStatus, errors };
  console.log(JSON.stringify(result));
  process.exit(s.waiting === 0 && s.finalized >= 3 ? 0 : 1);
})().catch((e) => { console.error(e); process.exit(2); });
