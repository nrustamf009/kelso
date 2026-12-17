"""Build a one-file interactive preview of the hub from the DEMO data: `make preview` (writes .demo/preview.html).

The page needs no hub, no sign-in and no network: every screen of the DEMO hub (Home, Talks, each talk, Admin,
the published documents and the room-phone recorder) is rendered by the real templates, then packed into one HTML
file with hash navigation. Buttons work on the page only: nothing is stored, and the recorder simulates a recording
(no microphone). Sample talks are synthetic (DEMO); the audio is the bundled synthetic talk.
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
        audio_b64 = mp3_of(fixture, tmp)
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

    shell = shell.replace("</nav>", f'<a href="#recorder">{icon("mic")}<span>Recorder</span></a></nav>', 1)
    rec_main = re.search(r'<main class="rec-ui"[^>]*>(.*)</main>', recorder, re.S).group(1)
    rec_main = re.sub(r'<video id="keepawake".*?</video>', "", rec_main, flags=re.S)
    rec_head = ('<div class="page-head"><h1>Room phone</h1><p class="meta">What the phone in each room shows. '
                'In this preview the recording is simulated: no microphone is used.</p></div>'
                '<div class="phone-frame"><div class="rec-ui">' + rec_main + "</div></div>")
    site.views["recorder"] = ("page narrow", rec_head)
    site.titles["recorder"] = "Room phone · PMI Transcribe"

    templates = "\n".join(
        f'<template id="v-{n}" data-class="{html.escape(cls)}" data-title="{html.escape(site.titles[n])}">{body}</template>'
        for n, (cls, body) in site.views.items())
    pair_card = site.rewrite(pair)
    page = PAGE.format(
        css=css, shell=shell, templates=templates, audio=audio_b64, event=html.escape(event),
        pair=json.dumps(pair_card), schedule=json.dumps(schedule), rooms=json.dumps(rooms), js=JS,
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page)
    return out


def mp3_of(src: Path, tmp: Path) -> str:
    """The synthetic talk as a small MP3 (every DEMO talk uses it), embedded so Play works without a hub."""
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
</style>
</head>
<body>
{shell}
<div class="preview-bar" role="note"><span class="badge tone-info">Preview</span>
  <span>Sample data. Tap around freely: nothing is saved, and the recorder only pretends to record.</span></div>
<main class="page" id="view"></main>
<audio id="pv-player" preload="none" src="data:audio/mpeg;base64,{audio}"></audio>
{templates}
<script>
const PAIR = {pair};
const SCHEDULE = {schedule};
const ROOMS = {rooms};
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
    const top = name.startsWith("talk") && !name.startsWith("talk-edit") && name !== "talk-new" ? "talks"
      : ["rooms", "schedule", "people", "hub", "audit", "talk-new"].includes(name) || name.startsWith("talk-edit") ? "admin"
      : name.startsWith("talks") ? "talks" : name;
    document.querySelectorAll(".tabs a").forEach((a) => {
      if (a.getAttribute("href") === "#" + top) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
    if (name === "recorder") recorder();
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

  // ---- the room phone, simulated ----
  let timer = null, t0 = 0;
  function recorder() {
    const r = (id) => document.getElementById(id);
    r("pair-card").hidden = true; r("rec-card").hidden = false; r("file-card").hidden = false;
    r("room-name").textContent = ROOMS.A || "Room A";
    const sel = r("talk");
    sel.innerHTML = SCHEDULE.filter((e) => e.room === "A").map((e) => `<option>${e.label.replace(/[<>&]/g, "")}</option>`).join("") +
      '<option value="">Not in the schedule (no consent on file)</option>';
    const n = { rec: 0, up: 0 };
    const counts = () => { r("n-rec").textContent = n.rec; r("n-up").textContent = n.up; r("n-wait").textContent = n.rec - n.up; };
    counts();
    r("start").onclick = () => {
      t0 = Date.now(); r("start").hidden = true; r("start-hint").hidden = true; r("stop").hidden = false;
      r("clock").hidden = false; r("rec-state").hidden = false; r("awake").hidden = false;
      r("awake").className = "awake ok"; r("awake").textContent = "The screen stays on while recording.";
      sel.disabled = true; document.body.classList.add("is-recording");
      clearInterval(timer);
      timer = setInterval(() => {
        const s = Math.floor((Date.now() - t0) / 1000);
        r("clock").textContent = new Date(s * 1000).toISOString().slice(11, 19);
        r("level").style.width = (35 + Math.random() * 45) + "%";
        if (s && s % 3 === 0) { n.rec = Math.floor(s / 3); n.up = Math.max(0, n.rec - (Math.random() < .3 ? 1 : 0)); counts(); }
      }, 500);
    };
    r("stop").onclick = () => { r("stop-sheet").hidden = false; r("stop").hidden = true; };
    r("stop-cancel").onclick = () => { r("stop-sheet").hidden = true; r("stop").hidden = false; };
    r("stop-confirm").onclick = () => {
      clearInterval(timer); r("stop-sheet").hidden = true; r("start").hidden = false; r("start-hint").hidden = false;
      r("clock").hidden = true; r("rec-state").hidden = true; r("awake").hidden = true; r("level").style.width = "0";
      sel.disabled = false; document.body.classList.remove("is-recording"); n.up = n.rec; counts();
      toast("Uploaded. The hub transcribes it and the talk appears under Talks.");
    };
    r("unpair").onclick = () => toast("On a real phone this unpairs it from the room.");
    r("send-file").onclick = () => toast("Uploaded in parts (preview)");
    r("file").onchange = () => { r("send-file").disabled = !r("file").files.length; };
  }
  window.addEventListener("pagehide", () => clearInterval(timer));
  route();
}
"""


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "hub"))
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / ".demo" / "preview.html"
    print(build(target))
