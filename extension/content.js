// Adds a floating "Download" button on top of any playing / loaded video (like IDM).
(() => {
  if (window.__ssdmLoaded) return;
  window.__ssdmLoaded = true;

  const host = document.createElement("div");
  host.style.cssText = "all:initial;position:fixed;z-index:2147483647;top:0;left:0;width:0;height:0;";
  const root = host.attachShadow({ mode: "closed" });
  root.innerHTML = `
    <style>
      button{all:initial;position:fixed;display:none;cursor:pointer;font:600 13px system-ui,Segoe UI,sans-serif;
        color:#fff;padding:8px 14px;border-radius:999px;background:linear-gradient(135deg,#1f6bff,#19d3ff);
        box-shadow:0 4px 18px rgba(0,0,0,.45);user-select:none;white-space:nowrap}
      button:hover{filter:brightness(1.12)}
    </style>
    <button id="b">⚡ Download video</button>`;
  const btn = root.getElementById("b");
  let current = null;
  let hideTimer = null;
  let lastMove = 0;

  function mount() {
    if (!host.isConnected) (document.documentElement || document.body).appendChild(host);
  }

  function hide() {
    btn.style.display = "none";
    current = null;
  }

  function videoUnder(x, y) {
    for (const v of document.querySelectorAll("video")) {
      const r = v.getBoundingClientRect();
      if (r.width < 200 || r.height < 110) continue;
      if (x >= r.left && x <= r.right && y >= r.top && y <= r.bottom) return { v, r };
    }
    return null;
  }

  document.addEventListener(
    "mousemove",
    (e) => {
      const now = Date.now();
      if (now - lastMove < 120) return;
      lastMove = now;
      const hit = videoUnder(e.clientX, e.clientY);
      if (!hit) {
        if (current && !hideTimer) hideTimer = setTimeout(() => ((hideTimer = null), hide()), 1200);
        return;
      }
      clearTimeout(hideTimer);
      hideTimer = null;
      mount();
      current = hit.v;
      btn.textContent = "⚡ Download video";
      btn.style.display = "block";
      const w = btn.offsetWidth || 150;
      btn.style.top = Math.max(hit.r.top, 0) + 10 + "px";
      btn.style.left = Math.max(Math.min(hit.r.right, window.innerWidth) - w - 10, 0) + "px";
    },
    true
  );

  btn.addEventListener("click", (e) => {
    e.preventDefault();
    e.stopPropagation();
    const src = current ? current.currentSrc || current.src || "" : "";
    btn.textContent = "Sending...";
    chrome.runtime.sendMessage({ type: "grab-page", src }, (res) => {
      if (chrome.runtime.lastError || !res) btn.textContent = "⚠ Extension error";
      else btn.textContent = res.ok ? "✔ Sent to Super Speed DM" : "⚠ Start Super Speed DM first";
      setTimeout(hide, 2500);
    });
  });
})();
