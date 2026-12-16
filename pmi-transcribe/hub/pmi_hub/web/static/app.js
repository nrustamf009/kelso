// Small helpers for hub pages (no inline scripts: CSP-friendly). Works without a build step.
"use strict";

function player() { return document.getElementById("player"); }

/** Play the talk from `t` seconds (1 s earlier, so the first word is heard). */
function seekTo(t) {
  const p = player();
  if (!p) return;
  const go = () => { p.currentTime = Math.max(0, t - 1); p.play().catch(() => {}); };
  if (p.readyState >= 1) go();
  else { p.addEventListener("loadedmetadata", go, { once: true }); p.load(); }
}

document.addEventListener("click", (ev) => {
  const confirmEl = ev.target.closest("[data-confirm]");
  if (confirmEl && !window.confirm(confirmEl.dataset.confirm)) {
    ev.preventDefault();
    ev.stopImmediatePropagation();
    return;
  }
  const seek = ev.target.closest("a.seek, [data-seek]");
  if (seek && player()) {
    ev.preventDefault();
    seekTo(parseFloat(seek.dataset.t ?? seek.dataset.seek));
  }
  const share = ev.target.closest("[data-share]");
  if (share) {
    if (navigator.share) {
      navigator.share({ title: share.dataset.shareTitle || document.title, text: share.dataset.shareText || "",
                        url: share.dataset.share }).catch(() => {});
    } else {
      copyText(share.dataset.share, share);
    }
  }
  const copy = ev.target.closest("[data-copy]");
  if (copy) copyText(copy.dataset.copy, copy);
  // close the account menu when tapping elsewhere
  document.querySelectorAll("details.account[open]").forEach((d) => { if (!d.contains(ev.target)) d.open = false; });
}, true);

function copyText(text, btn) {
  const done = () => { const old = btn.textContent; btn.textContent = "Copied ✓"; setTimeout(() => { btn.textContent = old; }, 1500); };
  if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done, () => window.prompt("Copy this link:", text));
  else window.prompt("Copy this link:", text);
}

document.addEventListener("change", (ev) => {
  const sel = ev.target.closest("select[data-other]");
  if (sel) {
    const box = document.getElementById(sel.dataset.other);
    if (box) { box.hidden = sel.value !== "__other__"; if (!box.hidden) box.focus(); else box.value = ""; }
  }
  const auto = ev.target.closest("[data-autosubmit]");
  if (auto && auto.form) auto.form.submit();
});

document.addEventListener("htmx:responseError", (ev) => {
  let msg = ev.detail.xhr.responseText;
  try { msg = JSON.parse(msg).detail; } catch (_) { /* plain text */ }
  toast(typeof msg === "string" ? msg : JSON.stringify(msg), true);
});
document.addEventListener("htmx:sendError", () => toast("No connection to the hub. Try again.", true));

function toast(text, bad) {
  document.querySelectorAll(".toast").forEach((t) => t.remove());
  const t = document.createElement("div");
  t.className = `toast${bad ? " bad" : ""}`;
  t.setAttribute("role", "status");
  t.textContent = text;
  document.body.appendChild(t);
  setTimeout(() => t.remove(), 3500);
}

window.addEventListener("DOMContentLoaded", () => {
  // the "saved" toast came from ?done=…: drop it from the address so a reload doesn't show it again
  const url = new URL(window.location.href);
  if (url.searchParams.has("done")) {
    url.searchParams.delete("done");
    history.replaceState(null, "", url.pathname + (url.search || "") + url.hash);
  }
  // a processing talk: reload when its status changes
  const poll = document.querySelector("[data-poll]");
  if (poll) {
    const tick = async () => {
      try {
        const r = await fetch(poll.dataset.poll, { headers: { Accept: "application/json" } });
        if (r.ok && (await r.json()).status !== poll.dataset.status) { window.location.reload(); return; }
      } catch (_) { /* offline: try again */ }
      setTimeout(tick, 4000);
    };
    setTimeout(tick, 4000);
  }
});
