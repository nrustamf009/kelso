// Small helpers for hub pages (no inline scripts: CSP-friendly).
document.addEventListener("click", (ev) => {
  const confirmEl = ev.target.closest("[data-confirm]");
  if (confirmEl && !window.confirm(confirmEl.dataset.confirm)) {
    ev.preventDefault();
    ev.stopImmediatePropagation();
    return;
  }
  const seek = ev.target.closest("a.seek");
  const player = document.getElementById("player");
  if (seek && player) {
    ev.preventDefault();
    player.currentTime = Math.max(0, parseFloat(seek.dataset.t) - 1);
    player.play();
  }
  const share = ev.target.closest("[data-share]");
  if (share) {
    if (navigator.share) {
      navigator.share({ title: share.dataset.shareTitle || document.title, url: share.dataset.share }).catch(() => {});
    } else {
      copyText(share.dataset.share, share);
    }
  }
  const copy = ev.target.closest("[data-copy]");
  if (copy) copyText(copy.dataset.copy, copy);
}, true);

function copyText(text, btn) {
  const done = () => { const old = btn.textContent; btn.textContent = "Copied"; setTimeout(() => { btn.textContent = old; }, 1500); };
  if (navigator.clipboard) navigator.clipboard.writeText(text).then(done, () => window.prompt("Copy this link:", text));
  else window.prompt("Copy this link:", text);
}
document.addEventListener("htmx:responseError", (ev) => {
  let msg = ev.detail.xhr.responseText;
  try { msg = JSON.parse(msg).detail; } catch (_) { /* plain text */ }
  window.alert(typeof msg === "string" ? msg : JSON.stringify(msg));
});
