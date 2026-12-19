const $ = (id) => document.getElementById(id);

function human(n) {
  if (!n) return "size unknown";
  const u = ["B", "KB", "MB", "GB"];
  let i = 0;
  while (n >= 1024 && i < 3) {
    n /= 1024;
    i++;
  }
  return n.toFixed(i ? 1 : 0) + " " + u[i];
}

function nameOf(item) {
  try {
    const p = new URL(item.url).pathname.split("/").filter(Boolean);
    return decodeURIComponent(p[p.length - 1] || new URL(item.url).hostname);
  } catch (e) {
    return item.url.slice(0, 60);
  }
}

function say(t) {
  $("msg").textContent = t;
}

async function send(message) {
  const res = await chrome.runtime.sendMessage(message);
  say(res && res.ok ? "✔ Sent to Super Speed Download Manager" : "⚠ Could not reach the app. Is Super Speed Download Manager running?");
}

async function init() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  const ping = await chrome.runtime.sendMessage({ type: "ping" });
  $("dot").classList.toggle("on", !!(ping && ping.ok));
  $("state").textContent = ping && ping.ok ? "connected" : "app not running";

  const st = await chrome.storage.local.get(["intercept", "port"]);
  $("intercept").checked = st.intercept !== false;
  $("port").value = st.port || 51730;
  $("intercept").onchange = () => chrome.storage.local.set({ intercept: $("intercept").checked });
  $("port").onchange = () => chrome.storage.local.set({ port: parseInt($("port").value, 10) || 51730 });

  $("grab").onclick = () => send({ type: "grab-page", tabId: tab.id });

  const key = "media:" + tab.id;
  const got = await chrome.storage.session.get(key);
  const list = (got[key] || []).slice().reverse();
  const box = $("list");
  if (!list.length) {
    box.innerHTML = '<div class="empty">Nothing yet. Press play on the video, then open this window again - every stream the page loads shows up here.</div>';
    return;
  }
  for (const item of list) {
    const div = document.createElement("div");
    div.className = "item";
    div.innerHTML = '<div class="t"><div class="n"></div><div class="m"></div></div><button>Download</button>';
    div.querySelector(".n").textContent = nameOf(item);
    div.querySelector(".n").title = item.url;
    div.querySelector(".m").textContent = (item.type === "stream" ? "Stream (HLS/DASH)" : "Video file") + " · " + human(item.size);
    div.querySelector("button").onclick = () => send({ type: "download-item", item, tabId: tab.id });
    box.appendChild(div);
  }
}
init();
