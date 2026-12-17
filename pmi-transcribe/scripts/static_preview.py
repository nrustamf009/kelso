"""Build a one-file interactive preview of the hub from the sample data: `make preview` (writes .demo/preview.html).

The page needs no hub, no sign-in and no network: every screen of the sample hub (Home, Talks, each talk, Admin,
the published documents and the room-phone recorder) is rendered by the real templates, then packed into one HTML
file with hash navigation. Buttons work on the page only: nothing is stored.

"Try a recording" records for real where the page may use speech-to-text (a Claude artifact in Chrome or the
Claude desktop app offers `dictation`): the viewer's words appear live, then the hub's steps run on them (glossary,
word-for-word quote check, review). Elsewhere it plays the bundled synthetic talk with its real timed words.
On a real hub, Whisper runs on the hub itself; the preview says so. Sample talks and people are fictional.
"""

from __future__ import annotations

import base64
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://preview.invalid"


def boot(tmp: Path):
    shutil.copytree(ROOT / "config", tmp / "config", ignore=shutil.ignore_patterns(".history"))
    fixture = ROOT / "hub" / "tests" / "fixtures" / "talk_two_voices.m4a"
    os.environ.update({
        "HUB_DATA_DIR": str(tmp / "data"), "HUB_CONFIG_DIR": str(tmp / "config"), "ASR_ENGINE": "fake",
        "LLM_BACKEND": "fake", "STORAGE_BACKEND": "local", "DIARIZATION": "auto", "PAID_FALLBACK_ENABLED": "false",
        "HUB_RUN_WORKERS": "false", "HUB_OPEN_DEMO": "true", "HUB_SECRET_KEY": "preview", "HUB_BASE_URL": BASE,
        "HUB_ADMIN_PASSWORD": "", "FAKE_ASR_SIDECAR": str(fixture.with_suffix(".asr.json")),
        "FAKE_DIAR_SIDECAR": str(fixture.with_suffix(".diar.json")),
    })
    from pmi_hub.context import get_context
    from pmi_hub.demo import seed
    from pmi_hub.settings import get_settings

    get_settings.cache_clear()
    ctx = get_context()
    seed(ctx)
    return ctx, fixture


class Site:
    """Fetches pages from the hub and maps hub URLs to view names (#name)."""

    def __init__(self, client):
        self.c = client
        self.views: dict[str, tuple[str, str]] = {}  # name -> (main class, inner html)
        self.titles: dict[str, str] = {}
        self.edit_keys: dict[str, str] = {}
        self.docs: dict[str, str] = {}
        self.todo: list[str] = []

    def route(self, url: str) -> str | None:
        u = urlsplit(url.replace(BASE, ""))
        path, q = u.path, parse_qs(u.query)
        if path == "" and u.query:  # the filter chips on Talks are relative links ("?show=review")
            path = "/sessions"
        if path in ("", "/"):
            return "home"
        if path == "/sessions":
            show = (q.get("show") or [""])[0]
            return f"talks-{show.replace('_', '-')}" if show else "talks"
        if m := re.fullmatch(r"/sessions/(\d+)", path):
            return f"talk-{m.group(1)}"
        fixed = {"/admin": "admin", "/admin/rooms": "rooms", "/admin/schedule": "schedule", "/admin/people": "people",
                 "/admin/hub": "hub", "/admin/audit": "audit", "/recorder": "recorder"}
        if path in fixed:
            return fixed[path]
        if path == "/admin/schedule/edit":
            key = (q.get("key") or [""])[0]
            if not key:
                return "talk-new"
            return self.edit_keys.setdefault(key, f"talk-edit-{len(self.edit_keys) + 1}")
        if path.startswith("/drive/"):
            return self.docs.setdefault(path, f"doc-{len(self.docs) + 1}")
        return None

    def url_of(self, name: str) -> str:
        if name == "home":
            return "/"
        if name == "talks":
            return "/sessions"
        if name.startswith("talks-"):
            return f"/sessions?show={name[6:].replace('-', '_')}"
        if name.startswith("talk-edit-"):
            key = next(k for k, v in self.edit_keys.items() if v == name)
            return "/admin/schedule/edit?key=" + __import__("urllib.parse").parse.quote(key)
        if name == "talk-new":
            return "/admin/schedule/edit"
        if name.startswith("talk-"):
            return f"/sessions/{name[5:]}"
        if name.startswith("doc-"):
            return next(p for p, v in self.docs.items() if v == name)
        back = {"admin": "/admin", "rooms": "/admin/rooms", "schedule": "/admin/schedule", "people": "/admin/people",
                "hub": "/admin/hub", "audit": "/admin/audit"}
        return back[name]

    def rewrite(self, text: str) -> str:
        def href(m: re.Match) -> str:
            url = html.unescape(m.group(1))
            if url.startswith(("#", "mailto:")) or (url.startswith("http") and not url.startswith(BASE)):
                return m.group(0)
            anchor = ""
            if "#" in url:
                url, anchor = url.split("#", 1)
            name = self.route(url)
            if name is None:
                return 'href="#home"'
            if name not in self.views and name not in self.todo:
                self.todo.append(name)
            return f'href="#{name}"' + (f' data-anchor="{anchor}"' if anchor else "")
        text = re.sub(r'href="([^"]*)"', href, text)
        text = re.sub(r'\s(hx-ext|sse-connect|sse-swap|data-poll|hx-trigger|hx-get|target|rel)="[^"]*"', "", text)
        return text

    def fetch(self, name: str) -> None:
        url = self.url_of(name)
        r = self.c.get(url)
        if r.status_code != 200:
            raise RuntimeError(f"{url}: {r.status_code}")
        if name.startswith("doc-"):
            body = re.search(r"<body[^>]*>(.*)</body>", r.text, re.S)
            inner = body.group(1) if body else r.text
            title = re.search(r"<title>(.*?)</title>", r.text, re.S)
            self.titles[name] = html.unescape(title.group(1)) if title else "Document"
            self.views[name] = ("page narrow doc-view", self.rewrite(
                '<div class="page-head"><a class="back" href="/sessions">‹ Talks</a>'
                '<p class="meta">This is how the Google Doc looks in the chapter\'s Shared Drive.</p></div>'
                f'<article class="card doc-page">{inner}</article>'))
            return
        m = re.search(r'<main class="([^"]*)"[^>]*>(.*)</main>', r.text, re.S)
        title = re.search(r"<title>(.*?)</title>", r.text, re.S)
        self.titles[name] = html.unescape(title.group(1)) if title else "PMI Transcribe"
        self.views[name] = (m.group(1), self.rewrite(m.group(2)))

    def crawl(self, start: list[str]) -> None:
        self.todo = list(start)
        while self.todo:
            name = self.todo.pop(0)
            if name not in self.views and name != "recorder":
                self.fetch(name)


def build(out: Path) -> Path:
    from fastapi.testclient import TestClient

    tmp = Path(tempfile.mkdtemp(prefix="pmi-preview-"))
    try:
        ctx, fixture = boot(tmp)
        from pmi_hub.api.app import app

        with TestClient(app(ctx), base_url=BASE) as c:
            site = Site(c)
            home = c.get("/").text
            site.crawl(["home", "talks", "admin", "rooms", "schedule", "people", "hub", "audit", "talk-new"])
            shell = re.search(r'(<header class="app-bar">.*?</header>)', home, re.S).group(1)
            csrf = re.search(r'"X-CSRF-Token": "([^"]+)"', home).group(1)
            pair = c.post("/admin/pair", data={"room": ctx.event.rooms[0].id}, headers={"X-CSRF-Token": csrf}).text
            recorder = c.get("/recorder").text
            schedule = [{"key": e.key, "label": f"{e.start.strftime('%a %H:%M')} · {e.title}", "room": e.room}
                        for e in ctx.event.schedule]
            rooms = {r.id: r.name for r in ctx.event.rooms}
            event = ctx.event.name
            glossary = dict(ctx.event.glossary.replacements)
        audio_b64 = mp3_of(fixture, tmp)
        sample = {"words": json.loads(fixture.with_suffix(".asr.json").read_text())["words"],
                  "turns": json.loads(fixture.with_suffix(".diar.json").read_text())["turns"]}
    finally:
        from pmi_hub.db.engine import dispose_engines

        dispose_engines()
        shutil.rmtree(tmp, ignore_errors=True)

    web = ROOT / "hub" / "pmi_hub" / "web" / "static"
    css = (web / "app.css").read_text()
    font = base64.b64encode((web / "fonts" / "inter-var.woff2").read_bytes()).decode()
    css = css.replace('url("/static/fonts/inter-var.woff2")', f'url("data:font/woff2;base64,{font}")')
    css = themeable(css)
    logo = "data:image/svg+xml;base64," + base64.b64encode((web / "logo.svg").read_bytes()).decode()

    shell = site.rewrite(shell).replace('src="/static/logo.svg"', f'src="{logo}"')
    from pmi_hub.api.icons import icon

    shell = shell.replace("</nav>", f'<a href="#recorder">{icon("mic")}<span>Record</span></a></nav>', 1)
    rec_main = re.search(r'<main class="rec-ui"[^>]*>(.*)</main>', recorder, re.S).group(1)
    rec_main = re.sub(r'<video id="keepawake".*?</video>', "", rec_main, flags=re.S)
    rec_main = re.sub(r'<section class="card" id="file-card".*?</section>', "", rec_main, flags=re.S)
    rec_main = rec_main.replace('<p id="awake" class="awake" hidden></p>', '<p id="awake" class="awake" hidden></p>'
                                '<p id="live-mini" class="live-mini" aria-hidden="true" hidden></p>')
    site.views["recorder"] = ("page try", TRY.format(phone=rec_main, mic=icon("mic", 16), play=icon("play", 16)))
    site.titles["recorder"] = "Try a recording · PMI Transcribe"
    icons = {n: icon(n, 18) for n in ("check", "edit", "x", "play", "refresh", "chevron-right", "mic", "lock")}

    templates = "\n".join(
        f'<template id="v-{n}" data-class="{html.escape(cls)}" data-title="{html.escape(site.titles[n])}">{body}</template>'
        for n, (cls, body) in site.views.items())
    pair_card = site.rewrite(pair)
    page = PAGE.format(
        css=css, shell=shell, templates=templates, audio=audio_b64, event=html.escape(event),
        pair=json.dumps(pair_card), schedule=json.dumps(schedule), rooms=json.dumps(rooms), js=JS,
        words=json.dumps(sample["words"]), turns=json.dumps(sample["turns"]), glossary=json.dumps(glossary),
        icons=json.dumps(icons).replace("<", "\\u003c"),
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page)
    return out


def mp3_of(src: Path, tmp: Path) -> str:
    """The synthetic talk as a small MP3 (every sample talk uses it), embedded so Play works without a hub."""
    out = tmp / "talk.mp3"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(src), "-ac", "1", "-ar", "22050", "-b:a", "32k",
                    str(out)], check=True)
    return base64.b64encode(out.read_bytes()).decode()


def themeable(css: str) -> str:
    """Follow the viewer's theme switch (data-theme on <html>) as well as the system setting."""
    m = re.search(r"@media \(prefers-color-scheme: dark\) \{\s*:root \{(.*?)\}\s*\}", css, re.S)
    dark = m.group(1)
    css = css.replace(m.group(0), "@media (prefers-color-scheme: dark) {\n  :root:not([data-theme=light]) {" + dark
                      + "}\n}\n:root[data-theme=dark] {" + dark + "}")
    css = css.replace("@media (prefers-color-scheme: dark) { .brand img, .login .logo { filter: invert(1); } }",
                      "@media (prefers-color-scheme: dark) { :root:not([data-theme=light]) .brand img { filter: invert(1); } }"
                      "\n:root[data-theme=dark] .brand img { filter: invert(1); }")
    return css


TRY = """<div class="page-head"><h1>Try a recording</h1>
<p class="meta">The phone in the room, and what the hub does with its recording, live.</p></div>
<div class="src-pick" role="group" aria-label="What to record">
  <button type="button" data-src="mic" aria-pressed="false">{mic} Your voice</button>
  <button type="button" data-src="sample" aria-pressed="true">{play} Sample talk</button>
</div>
<p class="small muted" id="src-note">Press Start on the phone. The sample talk (47 seconds, two speakers and an audience question) plays and is transcribed as it goes.</p>
<div class="try-grid">
  <div class="phone-frame"><div class="rec-ui">{phone}</div></div>
  <div class="hub-side">
    <section class="card live" id="live-card">
      <div class="card-head"><h2>Live transcript</h2><span class="badge" id="live-badge">Waiting</span></div>
      <div class="transcript" id="live-tr"><p class="muted" id="live-empty">Press <b>Start</b> on the phone. Words appear here as they are heard.</p></div>
    </section>
    <section class="card" id="proc-card" hidden>
      <h2>On the hub</h2>
      <ol class="proc-steps" id="proc-steps"></ol>
      <div id="proc-done"></div>
    </section>
    <section class="card" id="how-card">
      <h2>How it works at the event</h2>
      <ol class="how">
        <li>A volunteer opens the pairing link on any phone and puts it near the speaker.</li>
        <li>They press <b>Start</b>. The phone saves the audio in short parts and uploads each one to the hub. Wi-Fi drops are fine.</li>
        <li>After <b>Stop</b>, the hub computer transcribes on its own (Whisper), separates speakers and drafts a summary (Ollama). No audio goes to an outside service.</li>
        <li>Code checks every quote word for word against the transcript. An editor reviews and presses <b>Approve</b>, then the Google Doc is published.</li>
      </ol>
    </section>
  </div>
</div>
"""


PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PMI Transcribe preview</title>
<meta name="claude:search" content="An interactive preview of PMI Transcribe, a tool that records talks in several rooms, transcribes them on one hub computer and publishes reviewed summaries and word-for-word quotes. Browse the overview of rooms, review a sample talk with its checklist, open the admin screens and try the room-phone recorder. Minimal black-and-white app interface with sample data.">
<style>
{css}
.preview-bar {{ display:flex; align-items:center; gap:.6rem; flex-wrap:wrap; padding:.55rem 1rem; font-size:.8rem; color:var(--fg-2);
  background:var(--surface-2); border-bottom:1px solid var(--line); }}
@media (min-width:1024px) {{ .preview-bar {{ margin-left:var(--side-w); padding-left:2.5rem; }} }}
.phone-frame {{ max-width:420px; margin:0 auto; border:1px solid var(--line-2); border-radius:28px; padding:.4rem .2rem 1rem; background:var(--bg); }}
.doc-page {{ line-height:1.6; overflow-x:auto; }} .doc-page table {{ border-collapse:collapse; width:100%; font-size:.875rem; }}
.doc-page td, .doc-page th {{ border:1px solid var(--line); padding:.4rem .6rem; text-align:left; vertical-align:top; }} .doc-page h1 {{ font-size:1.4rem; }} .doc-page h2 {{ margin-top:1.2rem; }}
#pv-player {{ display:none; }}
.try-link {{ font-weight:600; color:var(--fg); }}
main.page.try > * {{ max-width:1100px; }}
.try-grid {{ display:grid; gap:1.25rem; align-items:start; }}
@media (min-width:900px) {{ .try-grid {{ grid-template-columns:minmax(330px,400px) 1fr; }} .try-grid .phone-frame {{ position:sticky; top:1rem; }} }}
.try-grid .phone-frame {{ margin:0; width:100%; }}
.src-pick {{ display:inline-flex; border:1px solid var(--line-2); border-radius:10px; padding:3px; gap:3px; background:var(--surface-2); margin:.2rem 0 .5rem; }}
.src-pick button {{ background:none; border:0; color:var(--fg-2); min-height:36px; padding:0 .85rem; border-radius:7px; font-size:.85rem; }}
.src-pick button[aria-pressed=true] {{ background:var(--surface); color:var(--fg); box-shadow:0 1px 2px rgba(0,0,0,.08); border:1px solid var(--line); }}
.src-pick button:disabled {{ opacity:.45; }}
#src-note {{ margin:0 0 1rem; }}
.live .card-head {{ display:flex; align-items:center; justify-content:space-between; gap:.6rem; }}
.live .card-head h2 {{ margin:0; }}
#live-tr {{ max-height:420px; overflow-y:auto; scroll-behavior:smooth; }}
#live-tr .turn .ts {{ font-size:.75rem; color:var(--fg-3); font-variant-numeric:tabular-nums; }}
#live-tr .partial {{ color:var(--fg-3); }}
#live-tr .w-new {{ animation:wfade .35s ease-out; }}
@keyframes wfade {{ from {{ opacity:0; }} to {{ opacity:1; }} }}
.proc-steps {{ list-style:none; margin:.4rem 0 0; padding:0; }}
.proc-steps li {{ display:flex; gap:.7rem; align-items:flex-start; padding:.55rem 0; border-top:1px solid var(--line); font-size:.9rem; color:var(--fg-3); }}
.proc-steps li:first-child {{ border-top:0; }}
.proc-steps .mk {{ width:20px; height:20px; border-radius:50%; border:1.5px solid var(--line-2); flex:none; display:grid; place-items:center; margin-top:1px; }}
.proc-steps .mk .i {{ width:12px; height:12px; stroke-width:3; }}
.proc-steps li.active {{ color:var(--fg); }} .proc-steps li.active .mk {{ border-color:var(--info); border-top-color:transparent; animation:spin .8s linear infinite; }}
.proc-steps li.done {{ color:var(--fg); }} .proc-steps li.done .mk {{ background:var(--fg); border-color:var(--fg); color:var(--bg); }}
.proc-steps .d {{ display:block; font-size:.8rem; color:var(--fg-3); margin-top:.1rem; }}
@keyframes spin {{ to {{ transform:rotate(360deg); }} }}
.live-mini {{ margin:.8rem auto 0; max-width:30ch; min-height:2.9em; font-size:.85rem; line-height:1.45; color:var(--fg-2);
  overflow:hidden; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; }}
.live-mini[hidden] {{ display:none !important; }}
@media (min-width:900px) {{ .live-mini {{ display:none !important; }} }}
.how {{ margin:0; padding-left:1.1rem; color:var(--fg-2); font-size:.875rem; }} .how li {{ margin:.3rem 0; }}
mark.fix {{ background:color-mix(in srgb, var(--ok) 14%, transparent); color:inherit; border-radius:3px; padding:0 .15rem; }}
</style>
</head>
<body>
{shell}
<div class="preview-bar" role="note"><span>Sample event: the talks and people are fictional.</span>
  <a class="try-link" href="#recorder">Try a recording &rarr;</a></div>
<main class="page" id="view"></main>
<audio id="pv-player" preload="none" src="data:audio/mpeg;base64,{audio}"></audio>
{templates}
<script>
const PAIR = {pair};
const SCHEDULE = {schedule};
const ROOMS = {rooms};
const WORDS = {words};
const TURNS = {turns};
const GLOSSARY = {glossary};
const ICONS = {icons};
{js}
</script>
</body>
</html>
"""

JS = r"""
{
  const $ = (s, r = document) => r.querySelector(s);
  const view = $("#view");
  const audio = $("#pv-player");
  const toast = (text, bad) => {
    document.querySelectorAll(".toast").forEach((t) => t.remove());
    const t = document.createElement("div");
    t.className = "toast" + (bad ? " bad" : "");
    t.setAttribute("role", "status");
    t.textContent = text;
    document.body.appendChild(t);
    setTimeout(() => t.remove(), 3400);
  };

  function show(name, anchor) {
    const tpl = document.getElementById("v-" + name) || document.getElementById("v-home");
    view.className = tpl.dataset.class;
    view.innerHTML = tpl.innerHTML;
    document.title = tpl.dataset.title.replace("PMI Transcribe", "PMI Transcribe preview");
    const top = name === "new-talk" || (name.startsWith("talk") && !name.startsWith("talk-edit") && name !== "talk-new") ? "talks"
      : ["rooms", "schedule", "people", "hub", "audit", "talk-new"].includes(name) || name.startsWith("talk-edit") ? "admin"
      : name.startsWith("talks") ? "talks" : name;
    document.querySelectorAll(".tabs a").forEach((a) => {
      if (a.getAttribute("href") === "#" + top) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
    if (name === "recorder") recorder();
    else if (recording) { if (src === "sample") audio.pause(); else dict?.stop().catch(() => {}); stopUI(); toast("Recording stopped: you left the phone screen"); }
    decorate(name);
    const target = anchor && document.getElementById(anchor);
    if (target) target.scrollIntoView(); else window.scrollTo(0, 0);
  }
  const route = () => show((location.hash || "#home").slice(1) || "home");
  window.addEventListener("hashchange", route);

  document.addEventListener("click", (ev) => {
    const a = ev.target.closest("a[href^='#']");
    if (a) {
      const name = a.getAttribute("href").slice(1);
      if (a.classList.contains("seek")) { ev.preventDefault(); play(parseFloat(a.dataset.t)); return; }
      if (!document.getElementById("v-" + name)) {         // an anchor on this view (#speakers, #details …)
        ev.preventDefault();
        document.getElementById(name)?.scrollIntoView({ behavior: "smooth" });
        return;
      }
      if (a.dataset.anchor) { ev.preventDefault(); location.hash = name; setTimeout(() => show(name, a.dataset.anchor)); }
      return;
    }
    const seek = ev.target.closest("[data-seek]");
    if (seek) { play(parseFloat(seek.dataset.seek)); return; }
    const hx = ev.target.closest("[hx-post]");
    if (hx) { ev.preventDefault(); htmx(hx); return; }
    const copy = ev.target.closest("[data-copy], [data-share]");
    if (copy) { toast("The admin sends this link to the room phone."); return; }
    document.querySelectorAll("details.account[open]").forEach((d) => { if (!d.contains(ev.target)) d.open = false; });
  });

  function play(t) {
    try { audio.currentTime = Math.max(0, t - 1); } catch (_) { /* not loaded yet */ }
    audio.play().then(() => toast("Playing the sample audio from " + new Date(Math.max(0, t - 1) * 1000).toISOString().slice(14, 19)))
      .catch(() => toast("Tap again to play the sample audio"));
    clearTimeout(play.stop); play.stop = setTimeout(() => audio.pause(), 8000);
  }

  const SAID = {
    speakers: "Speakers saved", editorial: "Saved", terms: "Fixed everywhere in this talk", approve: "Published to Approved",
    unpublish: "Removed from Approved", consent: "Consent saved", retry: "Trying again…", assign: "Talk assigned",
    quotes: "Quote added", people: "Person saved", remove: "Person removed", rooms: "Room saved", save: "Talk saved",
    delete: "Talk deleted", revoke: "Phone removed", reload: "Config reloaded",
  };
  document.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const action = ev.target.getAttribute("action") || "";
    const key = action.split("/").filter((x) => x && !/^\d+$/.test(x)).pop();
    toast((SAID[key] || "Saved") + " (preview: nothing is stored)");
  });

  function htmx(btn) {
    const url = btn.getAttribute("hx-post");
    if (url === "/admin/pair") {
      const box = btn.closest("[id^=pair-]");
      box.innerHTML = PAIR;
      setTimeout(() => { const w = box.querySelector(".wait"); if (w) w.outerHTML =
        '<p class="paired" role="status">Paired: Room A phone. It can record now.</p>'; }, 2500);
      return;
    }
    const m = url.match(/quotes\/\d+\/(approve|reject|reset)$/);
    if (!m) { toast("Done (preview)"); return; }
    const q = btn.closest(".quote");
    q.classList.remove("q-approved", "q-rejected", "q-pending");
    const by = q.querySelector(".by");
    by.querySelectorAll(".badge.state").forEach((b) => b.remove());
    by.querySelectorAll(".badge").forEach((b) => { if (/^(Approved|Rejected)$/.test(b.textContent.trim())) b.remove(); });
    const verified = !!by.querySelector(".has-icon");
    const row = q.querySelector(".btn-row");
    const b = (cls, act, label) => `<button class="${cls}" hx-post="/q/${act === "approve" ? "quotes/0/approve" : act === "reject" ? "quotes/0/reject" : "quotes/0/reset"}">${label}</button>`;
    if (m[1] === "approve") {
      q.classList.add("q-approved");
      by.insertAdjacentHTML("beforeend", '<span class="badge tone-ok state">Approved</span>');
      row.innerHTML = b("danger", "reject", "Reject") + b("ghost", "reset", "Undo");
      toast("Quote approved");
    } else if (m[1] === "reject") {
      q.classList.add("q-rejected");
      by.insertAdjacentHTML("beforeend", '<span class="badge tone-bad state">Rejected</span>');
      row.innerHTML = (verified ? b("", "approve", "Approve") : "") + b("ghost", "reset", "Undo");
      toast("Quote rejected");
    } else {
      row.innerHTML = (verified ? b("", "approve", "Approve") : "") + b("danger", "reject", "Reject");
    }
  }

  document.addEventListener("change", (ev) => {
    const sel = ev.target.closest("select[data-other]");
    if (sel) { const box = document.getElementById(sel.dataset.other); if (box) box.hidden = sel.value !== "__other__"; }
  });

  // ---- Try a recording: the room phone on the left, the hub on the right ----
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const mmss = (s) => new Date(Math.max(0, s) * 1000).toISOString().slice(14, 19);
  const norm = (w) => w.toLowerCase().replace(/[^\p{L}\p{N}']+/gu, "");
  let dict = null, src = "sample", picked = false, wired = false;
  let timer = null, raf = 0, t0 = 0, recording = false, levelBoost = 0, audioCtx = null, analyser = null;
  let lines = [], partialText = "", lastFinalAt = 0, NEW = null;

  try {
    if (window.claude && typeof window.claude.use === "function") {
      Promise.resolve(window.claude.use("dictation")).then((d) => {
        dict = d || null;
        if (dict && !picked && !recording) src = "mic";
        if (document.getElementById("src-note")) srcUI();
      }).catch(() => {});
    }
  } catch (_) { /* not on claude.ai: the sample talk still works */ }

  function srcUI() {
    const r = (id) => document.getElementById(id);
    document.querySelectorAll(".src-pick button").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.src === src));
      b.disabled = recording || (b.dataset.src === "mic" && !dict);
    });
    r("src-note").innerHTML = src === "mic"
      ? "Press Start on the phone and talk for half a minute, as if you were giving a talk. Your words appear as you speak. " +
        "<span class=\"tiny\">In this preview the browser recognizes your speech and nothing is kept; at the event the hub transcribes on its own computer.</span>"
      : "Press Start on the phone. The sample talk (47 seconds, two speakers and an audience question) plays and is transcribed as it goes." +
        (dict ? "" : " <span class=\"tiny\">Recording your own voice works when this page is opened in Chrome or the Claude desktop app.</span>");
  }

  function recorder() {
    const r = (id) => document.getElementById(id);
    r("pair-card").hidden = true; r("rec-card").hidden = false;
    r("room-name").textContent = ROOMS.A || "Room A";
    const sel = r("talk");
    sel.innerHTML = SCHEDULE.filter((e) => e.room === "A").map((e) => `<option>${esc(e.label)}</option>`).join("") +
      '<option value="">Not in the schedule</option>';
    srcUI();
    document.querySelectorAll(".src-pick button").forEach((b) => b.onclick = () => { picked = true; src = b.dataset.src; srcUI(); });
    const n = { rec: 0, up: 0 };
    const counts = () => { r("n-rec").textContent = n.rec; r("n-up").textContent = n.up; r("n-wait").textContent = n.rec - n.up; };
    counts();
    if (NEW) doneCard();

    r("start").onclick = () => {
      lines = []; partialText = ""; lastFinalAt = 0;
      if (src === "mic" && dict) {
        wire();
        dict.start().catch((e) => {          // called straight from the tap, as the browser requires
          const why = (e && (e.code || e.message || e.reason)) || "";
          stopUI();
          if (/not_granted/.test(String(why))) { dict = null; src = "sample"; srcUI(); toast("No microphone access: try the sample talk"); }
          else toast("The microphone did not start. Tap Start again.");
        });
      } else {
        startSample();
      }
      recording = true; t0 = Date.now();
      r("start").hidden = true; r("start-hint").hidden = true; r("stop").hidden = false;
      r("clock").hidden = false; r("rec-state").hidden = false; r("awake").hidden = false;
      r("awake").className = "awake ok"; r("awake").textContent = "The screen stays on while recording.";
      sel.disabled = true; document.body.classList.add("is-recording"); srcUI();
      r("proc-card").hidden = true; r("live-badge").className = "badge tone-rec"; r("live-badge").textContent = "Listening";
      renderLive();
      if (innerWidth < 900) r("stop").closest(".rec-stage").scrollIntoView({ behavior: "smooth", block: "center" });
      n.rec = n.up = 0; counts();
      clearInterval(timer);
      timer = setInterval(() => {
        const s = Math.floor(elapsed());
        r("clock").textContent = new Date(s * 1000).toISOString().slice(11, 19);
        if (s && s % 3 === 0 && Math.floor(s / 3) !== n.rec) { n.rec = Math.floor(s / 3); n.up = Math.max(0, n.rec - (Math.random() < .3 ? 1 : 0)); counts(); }
        if (src === "sample" && audio.ended && recording) { r("awake").className = "awake"; r("awake").textContent = "The sample talk is over. Tap Stop."; }
      }, 250);
      cancelAnimationFrame(raf); raf = requestAnimationFrame(meter);
    };
    r("stop").onclick = () => { r("stop-sheet").hidden = false; r("stop").hidden = true; };
    r("stop-cancel").onclick = () => { r("stop-sheet").hidden = true; r("stop").hidden = false; };
    r("stop-confirm").onclick = async () => {
      r("stop-sheet").hidden = true;
      const secs = elapsed();
      if (src === "mic" && dict) { try { await dict.stop(); } catch (_) { /* already stopped */ } }
      else audio.pause();
      if (partialText) { addFinal(partialText); partialText = ""; }
      stopUI(); n.up = n.rec; counts(); renderLive();
      const title = sel.value === "" ? `${ROOMS.A || "Room A"} recording, ${new Date().toTimeString().slice(0, 5)}` : sel.value.split(" · ").slice(1).join(" · ");
      if (!lines.length) { r("live-badge").className = "badge"; r("live-badge").textContent = "Nothing heard"; toast("No words were heard. Try again, closer to the microphone."); return; }
      process(title, secs, sel.value === "");
    };
    r("unpair").onclick = () => toast("On a real phone this unpairs it from the room.");
  }

  const elapsed = () => src === "sample" ? audio.currentTime : (Date.now() - t0) / 1000;

  function stopUI() {
    const r = (id) => document.getElementById(id);
    recording = false; clearInterval(timer); cancelAnimationFrame(raf);
    if (!r("start")) return;
    r("start").hidden = false; r("start-hint").hidden = false; r("stop").hidden = true; r("stop-sheet").hidden = true;
    r("clock").hidden = true; r("rec-state").hidden = true; r("awake").hidden = true; r("level").style.width = "0";
    if (r("live-mini")) r("live-mini").hidden = true;
    r("talk").disabled = false; document.body.classList.remove("is-recording");
    r("live-badge").className = "badge"; r("live-badge").textContent = "Stopped";
    srcUI();
  }

  // your voice: the platform's dictation gives phrases; each gets the time it was first heard
  function wire() {
    if (wired) return; wired = true;
    let firstHeard = null;
    dict.onPartial(({ text }) => {
      if (!recording) return;
      if (firstHeard === null) firstHeard = elapsed();
      partialText = text || ""; levelBoost = 1; renderLive();
    });
    dict.onFinal(({ text }) => {
      if (!recording && !text) return;
      addFinal(text || "", firstHeard); firstHeard = null; partialText = ""; levelBoost = 1; renderLive();
    });
    dict.onState(({ state, reason }) => {
      if (state === "idle" && recording && reason && reason !== "stopped") {
        const a = document.getElementById("awake");
        if (a) { a.className = "awake"; a.textContent = "Listening paused (" + reason.replace(/_/g, " ") + "). Tap Stop, then Start again."; }
      }
    });
  }
  function addFinal(text, at) {
    text = text.trim(); if (!text) return;
    const t = at ?? elapsed();
    const last = lines[lines.length - 1];
    if (last && last.who === "You" && t - lastFinalAt < 6 && last.text.split(" ").length < 60) last.text += " " + text;
    else lines.push({ who: "You", t, text });
    lastFinalAt = elapsed();
  }

  // the sample talk: real timed words and speaker turns from the bundled synthetic recording
  const VOICE = {}; TURNS.forEach(([, , sp]) => { if (!(sp in VOICE)) VOICE[sp] = Object.keys(VOICE).length; });
  const whoAt = (t) => { const turn = TURNS.find(([a, b]) => t >= a - .3 && t <= b + .3); const v = turn ? VOICE[turn[2]] : 0;
    return ["Moderator", "Speaker", "Audience"][v] || "Voice " + (v + 1); };
  function startSample() {
    try { audio.currentTime = 0; } catch (_) { /* metadata not loaded yet */ }
    if (!audioCtx) {
      try {
        audioCtx = new (window.AudioContext || window.webkitAudioContext)();
        const node = audioCtx.createMediaElementSource(audio);
        analyser = audioCtx.createAnalyser(); analyser.fftSize = 512;
        node.connect(analyser); analyser.connect(audioCtx.destination);
      } catch (_) { analyser = null; }
    }
    if (audioCtx && audioCtx.state === "suspended") audioCtx.resume();
    audio.play().catch(() => toast("Tap Start again to play the sample talk"));
  }
  function sampleLines() {
    const now = audio.currentTime, out = [];
    for (const [w, a] of WORDS) {
      if (a > now) break;
      const who = whoAt(a), last = out[out.length - 1];
      if (last && last.who === who) last.text += " " + w; else out.push({ who, t: a, text: w });
    }
    return out;
  }

  const buf = new Uint8Array(512);
  function meter() {
    const el = document.getElementById("level");
    if (!el || !recording) return;
    let v;
    if (src === "sample" && analyser) {
      analyser.getByteTimeDomainData(buf);
      let sum = 0; for (const x of buf) sum += ((x - 128) / 128) ** 2;
      v = Math.min(1, Math.sqrt(sum / buf.length) * 4.5);
    } else if (src === "sample") v = audio.paused ? 0 : .3 + Math.random() * .5;
    else { levelBoost *= .93; v = Math.min(1, .06 + levelBoost * (.55 + Math.random() * .4)); }
    meter.v = Math.max(v, (meter.v || 0) * .88);
    el.style.width = Math.round(meter.v * 100) + "%";
    if (src === "sample") { const before = lines.reduce((n, l) => n + l.text.length, 0); lines = sampleLines();
      if (lines.reduce((n, l) => n + l.text.length, 0) !== before) renderLive(); }
    raf = requestAnimationFrame(meter);
  }

  function renderLive() {
    const box = document.getElementById("live-tr");
    if (!box) return;
    if (!lines.length && !partialText) {
      box.innerHTML = recording ? '<p class="muted">Listening…</p>' : '<p class="muted">Press <b>Start</b> on the phone. Words appear here as they are heard.</p>';
      return;
    }
    box.innerHTML = lines.map((l) => `<p class="turn${l.who === "Audience" ? " aud" : ""}"><span class="who">${esc(l.who)}</span> <span class="ts">${mmss(l.t)}</span><br>${esc(l.text)}</p>`).join("") +
      (partialText ? `<p class="turn partial"><span class="who">You</span> <span class="ts">${mmss(elapsed())}</span><br>${esc(partialText)}…</p>` : "");
    box.scrollTop = box.scrollHeight;
    const mini = document.getElementById("live-mini");
    if (mini) { mini.hidden = !recording; const all = lines.map((l) => l.text).join(" ") + (partialText ? " " + partialText : ""); mini.textContent = all.length > 64 ? "…" + all.slice(-64).replace(/^\S*\s/, "") : all; }
  }

  // ---- after Stop: the hub's steps, run on what was just recorded ----
  function fixTerms(text) {
    const fixes = [], marks = [];
    let out = text;
    for (const [wrong, right] of Object.entries(GLOSSARY).sort((a, b) => b[0].length - a[0].length)) {
      const re = new RegExp("(^|[^\\p{L}\\p{N}\\u0001])(" + wrong.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/\s+/g, "\\s+") + ")(?=$|[^\\p{L}\\p{N}'])", "giu");
      out = out.replace(re, (m, pre, hit) => { fixes.push(`${hit} → ${right}`); marks.push([hit, right]); return `${pre}\u0001${marks.length - 1}\u0002`; });
    }
    const html = esc(out).replace(/\u0001(\d+)\u0002/g, (m, i) => `<mark class="fix" title="was: ${esc(marks[i][0])}">${esc(marks[i][1])}</mark>`);
    return { html, fixes };
  }
  const plain = (h) => h.replace(/<[^>]+>/g, "").replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#39;/g, "'");
  const sentences = (s) => s.split(/(?<=[.!?])\s+/).map((x) => x.trim()).filter((x) => x.split(/\s+/).length >= 6);
  function findWords(quote, segs) {            // the same rule as the hub: every word, in order, in one turn
    const q = quote.split(/\s+/).map(norm).filter(Boolean);
    for (const s of segs) {
      const w = plain(s.html).split(/\s+/).map(norm).filter(Boolean);
      for (let i = 0; i + q.length <= w.length; i++) if (q.every((x, j) => w[i + j] === x)) return s;
    }
    return null;
  }

  function process(title, secs, unscheduled) {
    const r = (id) => document.getElementById(id);
    const segs = lines.map((l) => ({ ...l, ...fixTerms(l.text) }));
    const fixes = segs.flatMap((s) => s.fixes);
    const speakerText = segs.filter((s) => s.who !== "Audience" && s.who !== "Moderator").map((s) => plain(s.html)).join(" ");
    const all = sentences(speakerText.length ? speakerText : segs.map((s) => plain(s.html)).join(" "));
    const summary = all.slice(0, 3).join(" ") || segs.map((s) => plain(s.html)).join(" ").split(/\s+/).slice(0, 40).join(" ");
    const quotes = [...all].sort((a, b) => b.length - a.length).slice(0, 2).map((q) => {
      const at = findWords(q, segs); return { text: q, ok: !!at, t: at ? at.t : null, who: at ? at.who : "" };
    });
    const voices = new Set(segs.map((s) => s.who)).size;
    const aud = segs.filter((s) => s.who === "Audience").length;
    NEW = { title, secs, unscheduled, segs, summary, quotes, fixes, voices, aud, sample: src === "sample", at: new Date(), status: "review" };
    const steps = [
      ["Preparing audio", `${mmss(secs)} of audio, ${Math.max(1, Math.ceil(secs / 3))} parts joined`],
      ["Transcribing", `${segs.reduce((n, s) => n + plain(s.html).split(/\s+/).length, 0)} words with their times`],
      ["Separating speakers", voices > 1 ? `${voices} voices found` : "One voice"],
      ["Fixing PMI terms", fixes.length ? `Glossary fixed ${fixes.length}: ${fixes.slice(0, 3).join(", ")}` : "Nothing to fix"],
      ["Writing the summary", NEW.sample ? "A local model drafts it on the hub (here: first sentences of the talk)" : "Here: the first sentences of what you said. At the event a local model writes it"],
      ["Checking quotes", `${quotes.filter((q) => q.ok).length} of ${quotes.length} found word for word in the transcript`],
      ["Making documents", unscheduled ? "Kept private until an admin picks the talk" : "Draft documents ready for review"],
    ];
    r("proc-card").hidden = false; r("proc-done").innerHTML = "";
    r("proc-steps").innerHTML = steps.map(([a]) => `<li><span class="mk"></span><span>${esc(a)}<span class="d"></span></span></li>`).join("");
    r("proc-card").scrollIntoView({ behavior: "smooth", block: "nearest" });
    const items = [...r("proc-steps").children];
    let i = 0;
    const tick = () => {
      if (!document.getElementById("proc-steps")) return;
      if (i > 0) { items[i - 1].className = "done"; items[i - 1].querySelector(".mk").innerHTML = ICONS.check; items[i - 1].querySelector(".d").textContent = steps[i - 1][1]; }
      if (i < items.length) { items[i].className = "active"; i++; setTimeout(tick, 650 + Math.random() * 450); return; }
      addTalk(); doneCard();
    };
    tick();
  }

  function doneCard() {
    const box = document.getElementById("proc-done");
    if (!box || !NEW) return;
    box.innerHTML = `<div class="callout tone-next" style="margin:1rem 0 0">${ICONS.edit}<div class="body"><h2>${NEW.unscheduled ? "Saved: an admin picks the talk" : "Ready for review"}</h2>
      <p class="small">“${esc(NEW.title)}” is now on Home and in Talks, like at the event. An editor checks it and presses Approve.</p>
      <div class="btn-row"><a class="btn" href="#new-talk">Open the talk</a><a class="btn secondary" href="#home">See it on Home</a></div></div></div>`;
    const steps = document.getElementById("proc-steps");
    if (steps && !steps.children.length) {
      steps.innerHTML = '<li class="done"><span class="mk">' + ICONS.check + '</span><span>All 7 steps done<span class="d">' + esc(NEW.title) + "</span></span></li>";
      document.getElementById("proc-card").hidden = false;
    }
  }

  function addTalk() {
    let tpl = document.getElementById("v-new-talk");
    if (!tpl) { tpl = document.createElement("template"); tpl.id = "v-new-talk"; tpl.dataset.class = "page narrow"; document.body.appendChild(tpl); }
    tpl.dataset.title = NEW.title + " · PMI Transcribe";
    tpl.innerHTML = talkPage();
  }

  function talkPage() {
    const N = NEW, when = N.at.toTimeString().slice(0, 5);
    const ts = (s) => N.sample ? `<a href="#t=${Math.floor(s.t)}" class="ts seek" data-t="${s.t}">${ICONS.play}${mmss(s.t)}</a>` : `<span class="ts">${mmss(s.t)}</span>`;
    const pending = N.quotes.filter((q) => q.ok).length;
    const head = N.status === "published"
      ? `<section class="callout tone-ok">${ICONS.check}<div class="body"><h2>Published</h2><p>The approved document is in the Approved folder of the Shared Drive.</p></div></section>`
      : `<section class="callout tone-next" id="next">${ICONS.edit}<div class="body"><h2>Ready for review</h2>
         <p>About 10 minutes. Then <b>Approve</b> publishes it to the Approved folder.</p>
         <ul class="small" style="margin:.3rem 0 .6rem;padding-left:1.1rem"><li>Check who is speaking (${N.voices} voice${N.voices > 1 ? "s" : ""})</li><li>Read the summary</li>${pending ? `<li>Approve or reject ${pending} quote${pending > 1 ? "s" : ""}</li>` : ""}${N.aud ? "<li>Rewrite the audience question without names</li>" : ""}</ul>
         <div class="btn-row"><button id="nt-approve" class="lg">Approve and publish</button></div></div></section>`;
    return `<div class="page-head"><a class="back" href="#talks">‹ Talks</a><h1>${esc(N.title)}</h1>
      <p class="meta">${esc(ROOMS.A || "Room A")} · today ${when} · ${mmss(N.secs)} · recorded in this preview${N.sample ? " (sample talk)" : ""}</p></div>
      ${head}
      <section class="card"><h2>Summary</h2><p class="lead">Draft. ${N.sample ? "On the hub a local model writes it from the transcript." : "Here it is the first sentences of what you said; on the hub a local model writes it."}</p><p>${esc(N.summary)}</p></section>
      <section class="card" id="quotes"><h2>Quotes</h2><p class="lead">Every quote is checked word for word against the transcript by code, not by the AI. Only approved quotes are published.</p>
        ${N.quotes.length ? N.quotes.map((q) => `<div class="quote q-pending"><blockquote>“${esc(q.text)}”</blockquote><div class="by"><span>${esc(q.who)}</span>
          ${q.t !== null ? ts({ t: q.t }) : ""}${q.ok ? `<span class="badge has-icon tone-ok">${ICONS.check} Word-for-word</span>` : '<span class="badge tone-warn">Not exact</span>'}</div>
          <div class="btn-row">${q.ok ? `<button hx-post="/sessions/0/quotes/0/approve">${ICONS.check} Approve</button>` : ""}<button class="danger" hx-post="/sessions/0/quotes/0/reject">${ICONS.x} Reject</button></div></div>`).join("")
          : '<p class="muted small">No sentence was long enough to quote. Speak in full sentences for quotes.</p>'}</section>
      <section class="card"><div class="card-head"><h2>Transcript</h2><span class="small muted">private view</span></div>
        ${N.fixes.length ? `<p class="small muted">The glossary fixed ${N.fixes.length} word${N.fixes.length > 1 ? "s" : ""} automatically (highlighted).</p>` : ""}
        <div class="transcript">${N.segs.map((s) => `<p class="turn${s.who === "Audience" ? " aud" : ""}"><span class="who">${esc(s.who)}</span> ${ts(s)}<br>${s.html}</p>`).join("")}</div></section>`;
  }

  // the new talk also shows on Home and in Talks
  function decorate(name) {
    if (!NEW) return;
    const badge = NEW.status === "published" ? '<span class="badge tone-ok">Published</span>' : '<span class="badge tone-warn">Ready for review</span>';
    if (name === "home" && NEW.status === "review") {
      let list = view.querySelector(".card.tasks");
      if (!list) { const clear = view.querySelector(".all-clear"); list = document.createElement("div"); list.className = "card tasks"; clear?.replaceWith(list); }
      const n = view.querySelector(".section-title .count");
      if (n) n.textContent = String(+n.textContent + 1);
      list.insertAdjacentHTML("afterbegin", `<article class="task"><span class="lead-icon tone-warn">${ICONS.edit}</span><div class="main">
        <a class="t" href="#new-talk">${esc(NEW.title)}</a><span class="s">${esc(ROOMS.A || "Room A")} · today ${NEW.at.toTimeString().slice(0, 5)} · just recorded</span>
        <p class="what">Draft is ready: about 10 minutes to check and publish</p><ul class="left"><li>Check who is speaking</li><li>Read the summary</li>
        ${NEW.quotes.some((q) => q.ok) ? `<li>Approve or reject ${NEW.quotes.filter((q) => q.ok).length} quotes</li>` : ""}</ul></div>
        <div class="act"><a class="btn" href="#new-talk">Review</a></div></article>`);
    }
    if (name === "talks") {
      view.querySelector(".card.flush ul.list")?.insertAdjacentHTML("afterbegin", `<li><a class="row-link" href="#new-talk"><span class="main">
        <span class="t">${esc(NEW.title)}</span><span class="s">${esc(ROOMS.A || "Room A")} · today ${NEW.at.toTimeString().slice(0, 5)} · just recorded</span></span>${badge}</a></li>`);
    }
    if (name === "new-talk") {
      view.querySelector("#nt-approve")?.addEventListener("click", () => {
        NEW.status = "published"; addTalk(); show("new-talk"); toast("Published to Approved");
      });
    }
  }
  window.addEventListener("pagehide", () => { clearInterval(timer); cancelAnimationFrame(raf); });
  route();
}
"""


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "hub"))
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / ".demo" / "preview.html"
    print(build(target))
