// The whole product on phones, end to end (driven by tests/test_stage9_journey_e2e.py).
// Usage: node journey_e2e.cjs <base_url> <talk.wav> [screenshot_dir]
// Admin (iPhone size) adds a talk with consent -> pairs the room phone by link -> the room phone (Android size,
// microphone fed from talk.wav) records; the admin sees it live on Home -> the hub processes it -> the admin reviews:
// speakers, summary, quotes, audience question, a misheard word, plays the audio -> Approve -> the published
// document is checked -> Unpublish -> People and Hub health. Every page: fits the screen, no console errors,
// every form field has a label.
"use strict";
const { chromium, devices } = require("playwright");

const [base, wav, shotDir] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (...a) => console.error("[journey]", ...a);
const steps = [];
const problems = [];
const TITLE = "Journey test: delivering value with hybrid teams";

function step(name, ok, detail = "") {
  steps.push({ name, ok: !!ok, detail });
  log(ok ? "ok  " : "FAIL", name, detail);
}

async function checkPage(page, label) {
  const r = await page.evaluate(() => {
    const overflow = document.documentElement.scrollWidth - window.innerWidth;
    const unlabeled = [...document.querySelectorAll("input, select, textarea")].filter((el) => {
      if (el.type === "hidden" || el.hidden || el.closest("[hidden]")) return false;
      if (el.getAttribute("aria-label") || el.closest("label")) return false;
      return !(el.id && document.querySelector(`label[for="${el.id}"]`));
    }).map((el) => el.name || el.id || el.outerHTML.slice(0, 60));
    const nameless = [...document.querySelectorAll("button, a[href]")].filter((el) =>
      el.offsetParent !== null && !(el.textContent.trim() || el.getAttribute("aria-label") || el.title)).length;
    const small = [...document.querySelectorAll("button:not(.link)")].filter((el) => {
      const b = el.getBoundingClientRect(); return el.offsetParent !== null && b.height > 0 && b.height < 32;
    }).length;
    return { overflow, unlabeled, nameless, small };
  });
  if (r.overflow > 0) problems.push(`${label}: wider than the screen by ${r.overflow}px`);
  if (r.unlabeled.length) problems.push(`${label}: fields without a label: ${r.unlabeled.join(", ")}`);
  if (r.nameless) problems.push(`${label}: ${r.nameless} button(s)/link(s) without a name`);
  if (r.small) problems.push(`${label}: ${r.small} button(s) smaller than 32px`);
  if (shotDir) await page.screenshot({ path: `${shotDir}/${label}.png`, fullPage: true }).catch(() => {});
}

function localParts(tz, offsetMin) {
  const d = new Date(Date.now() + offsetMin * 60000);
  const f = new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(d);
  const g = (t) => f.find((p) => p.type === t).value;
  return { day: `${g("year")}-${g("month")}-${g("day")}`, time: `${g("hour")}:${g("minute")}` };
}

(async () => {
  const browser = await chromium.launch({
    args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", `--use-file-for-fake-audio-capture=${wav}`,
           "--autoplay-policy=no-user-gesture-required"],
  });
  const errors = [];
  const watch = (page, who) => {
    page.on("pageerror", (e) => errors.push(`${who}: ${e}`));
    page.on("console", (m) => { if (m.type() === "error" && !/Failed to load resource|ERR_|favicon/.test(m.text())) errors.push(`${who}: ${m.text()}`); });
    page.on("dialog", (d) => d.accept());
  };
  const adminCtx = await browser.newContext({ ...devices["iPhone 13"] });
  const admin = await adminCtx.newPage(); watch(admin, "admin");
  const phoneCtx = await browser.newContext({ ...devices["Pixel 7"] });
  const phone = await phoneCtx.newPage(); watch(phone, "phone");
  const toast = async (page, text) => {
    try { await page.waitForSelector(`.toast:has-text("${text}")`, { timeout: 5000 }); return true; } catch (_) { return false; }
  };

  // 1. sign in
  await admin.goto(`${base}/login`);
  await checkPage(admin, "01-login");
  await admin.fill("input[name=password]", "admin-pass");
  await admin.click('form[action="/auth/password"] button');
  await admin.waitForURL(`${base}/`);
  step("admin signs in with the hub password", true);
  await checkPage(admin, "02-home-empty");

  // 2. add a talk happening now, with consent, from the phone
  const tz = "America/Vancouver"; // config/event.yaml of the test hub
  await admin.click('nav.tabs a[href="/admin"]');
  await checkPage(admin, "03-admin");
  await admin.click('a[href="/admin/schedule"]');
  await admin.click('a:has-text("Add a talk")');
  const start = localParts(tz, -5), end = localParts(tz, 55);
  await admin.fill("input[name=title]", TITLE);
  await admin.fill("textarea[name=speakers]", "Taylor Quinn (Fictional Co)");
  await admin.selectOption("select[name=room]", "A");
  await admin.fill("input[name=day]", start.day);
  await admin.fill("input[name=start]", start.day === end.day ? start.time : "00:00");
  await admin.fill("input[name=end]", start.day === end.day ? end.time : "23:59");
  for (const n of ["recording", "ai_processing", "publish_quotes", "publish_full"]) await admin.check(`input[name=${n}]`);
  await admin.fill("input[name=note]", "signed form #1");
  await checkPage(admin, "04-add-talk");
  await admin.click('button:has-text("Save talk")');
  await admin.waitForURL(/\/admin\/schedule/);
  step("admin adds a talk with consent", (await toast(admin, "Talk saved")) && (await admin.isVisible(`text=${TITLE}`)));

  // 3. pair the room phone by link
  await admin.goto(`${base}/admin/rooms`);
  await admin.click("#room-A button:has-text('Pair a phone')");
  await admin.waitForSelector("#room-A [data-copy]");
  const link = await admin.getAttribute("#room-A [data-copy]", "data-copy");
  await checkPage(admin, "05-pair");
  step("pairing link shown with Share/Copy", link.includes("/recorder?pair="), link);
  await phone.goto(`${link}&slice=1000`);
  await phone.waitForSelector("#rec-card:not([hidden])", { timeout: 15000 });
  step("room phone pairs from the link", (await phone.textContent("#room-name")) === "Room A");
  let paired = false;
  try { await admin.waitForSelector("#room-A :text('Paired')", { timeout: 8000 }); paired = true; } catch (_) { /* below */ }
  step("admin sees the phone paired", paired);
  const sel = await phone.$eval("#talk", (s) => s.selectedOptions[0]?.textContent || "");
  step("the talk happening now is preselected", sel.includes(TITLE), sel);
  await checkPage(phone, "06-phone-ready");

  // 4. record; admin watches it live
  await phone.click("#start");
  await phone.waitForSelector("#stop:not([hidden])");
  await admin.goto(`${base}/`);
  let live = false;
  try { await admin.waitForSelector(".room-card.is-rec", { timeout: 15000 }); live = true; } catch (_) { /* below */ }
  step("Home shows Room A recording, live", live);
  await checkPage(admin, "07-home-recording");
  await sleep(9000);
  const level = await phone.$eval("#level", (el) => parseFloat(el.style.width) || 0);
  step("the level meter moves", level > 0, `${level}%`);
  const homeLevel = await admin.$eval(".room-card.is-rec", (c) => ({ meter: !!c.querySelector(".meter"), silent: c.textContent.includes("silent?") }));
  step("Home shows the room's sound level, no false alarm", homeLevel.meter && !homeLevel.silent, JSON.stringify(homeLevel));
  await checkPage(phone, "08-phone-recording");
  const awake = await phone.evaluate(() => window.__recorder.awake);
  step("the screen is kept on while recording", awake === "lock" || awake === "video", String(awake));
  await phone.goBack({ waitUntil: "commit", timeout: 3000 }).catch(() => {});
  await sleep(500);
  const stayed = await phone.evaluate(() => location.pathname === "/recorder" && !document.getElementById("stop").hidden);
  step("the Back gesture does not leave or stop the recording", stayed);
  await phone.click("#stop");
  await phone.waitForSelector("#stop-sheet:not([hidden])");
  await phone.click("#stop-cancel");
  await sleep(1500);
  const still = await phone.evaluate(() => ({ rec: !document.getElementById("stop").hidden, n: window.__recorder.recorded }));
  step("Stop asks first; Keep recording carries on", still.rec, JSON.stringify(still));
  await checkPage(phone, "08b-phone-stop-sheet");
  await phone.click("#stop");
  await phone.click("#stop-confirm");
  const t0 = Date.now();
  let s;
  for (;;) {
    s = await phone.evaluate(() => ({ waiting: window.__recorder.waiting, finalized: window.__recorder.finalized }));
    if ((s.waiting === 0 && s.finalized >= 1) || Date.now() - t0 > 30000) break;
    await sleep(500);
  }
  step("everything uploaded and finalized", s.waiting === 0 && s.finalized >= 1, JSON.stringify(s));

  // 5. the hub processes it; the admin finds it under "To review"
  let found = false;
  const t1 = Date.now();
  while (Date.now() - t1 < 120000) {
    await admin.goto(`${base}/sessions?show=review`);
    if (await admin.isVisible(`.row-link:has-text("${TITLE}")`)) { found = true; break; }
    await sleep(2000);
  }
  step("the talk is ready for review", found, `${Math.round((Date.now() - t1) / 1000)} s`);
  await checkPage(admin, "09-talks-review");
  await admin.click(`.row-link:has-text("${TITLE}")`);
  await admin.waitForSelector("#next");
  await checkPage(admin, "10-session-review");
  const doneCount = async () => admin.$$eval("#checklist li.done", (l) => l.length);

  // 6. review
  await admin.click('button:has-text("Save speakers")');
  step("speakers saved", await toast(admin, "Speakers saved"));
  const afterSpeakers = await doneCount();
  await admin.fill("textarea[name=summary]", (await admin.inputValue("textarea[name=summary]")) + "\n\nChecked by the editor.");
  await admin.click('button:has-text("Save summary")');
  step("summary saved", await toast(admin, "Summary saved"));
  const quotes = await admin.$$(".quote");
  step("quotes were found and verified", quotes.length >= 1, `${quotes.length} quotes`);
  await admin.click(".quote >> nth=0 >> button:has-text('Approve')");
  await admin.waitForSelector(".quote >> nth=0 >> .badge:has-text('Approved')");
  for (let i = 1; i < quotes.length; i++) {
    const q = admin.locator(".quote").nth(i);
    await q.locator("button:has-text('Reject')").click();
    await q.locator(".badge:has-text('Rejected')").waitFor();
  }
  const approvedQuote = (await admin.textContent(".quote >> nth=0 >> blockquote")).replace(/[“”]/g, "").trim();
  step("quotes decided; checklist updates without reload", (await doneCount()) > afterSpeakers);
  const aud = await admin.$$("textarea[name^=paraphrase_]");
  for (const t of aud) await t.fill("Someone asked how to run a RACI chart with rotating volunteers.");
  if (aud.length) {
    await admin.click('button:has-text("Save audience questions")');
    step("audience question rewritten without names", await toast(admin, "Audience questions saved"));
  }
  await admin.click("#terms summary");
  await admin.fill("input[name=wrong]", "backbone");
  await admin.fill("input[name=right]", "foundation");
  await admin.click('button:has-text("Fix everywhere in this talk")');
  await toast(admin, "Word fixed");
  step("misheard word fixed in the transcript", (await admin.textContent(".transcript")).includes("foundation"));
  const allDone = await admin.$$eval("#checklist li", (l) => l.every((x) => x.classList.contains("done")));
  step("review checklist complete", allDone);
  await admin.click("button.play >> nth=0");
  await sleep(2500);
  const playing = await admin.$eval("#player", (p) => p.currentTime > 0);
  step("audio plays from a voice", playing);
  await checkPage(admin, "11-session-reviewed");

  // 7. approve -> published document
  await admin.click('#next button:has-text("Approve and publish")');
  step("approved", await toast(admin, "Published to Approved"));
  await checkPage(admin, "12-session-published");
  const docUrl = await admin.getAttribute('a:has-text("Open the document")', "href");
  const doc = await (await adminCtx.request.get(new URL(docUrl, base).href)).text();
  step("published document has the approved quote", doc.includes(approvedQuote.slice(0, 30)), approvedQuote.slice(0, 40));
  step("published document has no audience names", !doc.includes("Pat from Contoso") && doc.includes("rotating volunteers"));
  step("published document has the editor's fix", doc.includes("foundation"));

  // 8. unpublish
  await admin.click('summary:has-text("Remove from Approved")');
  await admin.fill("input[name=reason]", "speaker asked (test)");
  await admin.click('button:has-text("Unpublish")');
  step("unpublished: back to review", (await toast(admin, "Removed from Approved")) && (await admin.isVisible("#next")));

  // 9. people, hub health, audit
  await admin.goto(`${base}/admin/people`);
  await admin.fill("input[name=email]", "new.editor@example.org");
  await admin.click('form[action="/admin/people"] button');
  step("editor added", (await toast(admin, "Person saved")) && (await admin.isVisible("text=new.editor@example.org")));
  await checkPage(admin, "13-people");
  await admin.click('form[action="/admin/people/remove"] button');
  step("editor removed", (await toast(admin, "Person removed")) && !(await admin.isVisible("text=new.editor@example.org")));
  await admin.goto(`${base}/admin/hub`);
  step("hub health lists checks", (await admin.$$(".health li")).length >= 6);
  await checkPage(admin, "14-hub-health");
  await admin.goto(`${base}/admin/audit`);
  step("audit log intact", await admin.isVisible("text=Tamper check OK"));
  await checkPage(admin, "15-audit");
  await admin.goto(`${base}/`);
  await checkPage(admin, "16-home-after");

  await browser.close();
  const result = { steps, problems, errors };
  console.log(JSON.stringify(result));
  process.exit(steps.every((x) => x.ok) && !problems.length && !errors.length ? 0 : 1);
})().catch((e) => { console.error(e); console.log(JSON.stringify({ steps, problems, errors: [String(e)] })); process.exit(2); });
