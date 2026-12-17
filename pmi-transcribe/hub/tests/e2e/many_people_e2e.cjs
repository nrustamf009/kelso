// Many people open the same hub address at the same time (phones and laptops), browse, and decide on the
// same quotes in parallel. Prints JSON: {people, pages, median_ms, p95_ms, chain_ok, errors}.
const { chromium, devices } = require("playwright");
const base = process.argv[2], N = +(process.argv[3] || 12), password = process.argv[4] || "demo";
// the demo hub opens without signing in; a hub started with --sign-in asks for the password
async function signIn(p) {
  await p.goto(base + "/");
  if (new URL(p.url()).pathname !== "/login") return;
  await p.fill("input[name=password]", password);
  await p.click('form[action="/auth/password"] button'); await p.waitForURL(base + "/");
}
(async () => {
  const b = await chromium.launch();
  const errs = [], times = [];
  await Promise.all([...Array(N).keys()].map(async (i) => {
    const ctx = await b.newContext(i % 2 ? { ...devices["iPhone 13"] } : { viewport: { width: 1280, height: 800 } });
    const p = await ctx.newPage(); p.on("dialog", (d) => d.accept());
    p.on("console", (m) => { if (m.type() === "error") errs.push(`${i}: ${m.text()}`); });
    try {
      await signIn(p);
      for (const u of ["/", "/sessions", "/sessions/1", "/sessions/2", "/admin", "/admin/hub"]) {
        const s = Date.now(); const r = await p.goto(base + u); times.push(Date.now() - s);
        if (r.status() !== 200) errs.push(`${i} ${u} ${r.status()}`);
      }
      await p.goto(base + "/sessions/1");
      const q = p.locator(".quote").nth(i % 2);
      await q.locator("button:has-text('Approve'), button:has-text('Undo')").first().click();
      await p.waitForTimeout(400);
      await p.goto(base + "/"); await p.waitForTimeout(1500); // live board (server-sent events) stays open
    } catch (e) { errs.push(`${i}: ${e.message.split("\n")[0]}`); }
  }));
  const ctx = await b.newContext(); const p = await ctx.newPage();
  await signIn(p);
  await p.goto(base + "/admin/audit");
  const chainOk = await p.isVisible("text=Tamper check OK");
  times.sort((a, c) => a - c);
  console.log(JSON.stringify({ people: N, pages: times.length, median_ms: times[times.length >> 1],
    p95_ms: times[Math.floor(times.length * 0.95)], chain_ok: chainOk, errors: errs }));
  await b.close();
})();
