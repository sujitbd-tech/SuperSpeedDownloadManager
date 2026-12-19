// Super Speed Download Manager - browser side.
// 1) sniffs every video / audio / stream (HLS .m3u8, DASH .mpd, mp4, webm ...) the page loads
// 2) hands browser downloads and videos over to the desktop app (127.0.0.1)

const YTDLP_HOSTS = /(^|\.)(youtube\.com|youtu\.be|facebook\.com|fb\.watch|instagram\.com|tiktok\.com|twitter\.com|x\.com|vimeo\.com|dailymotion\.com|twitch\.tv|reddit\.com|bilibili\.com|streamable\.com|rumble\.com|ok\.ru|vk\.com|odysee\.com)$/i;
const MEDIA_CT = /^(video|audio)\//i;
const STREAM_CT = /(mpegurl|dash\+xml)/i;
const MEDIA_EXT = /\.(mp4|m4v|webm|mkv|mov|flv|avi|mp3|m4a|ogg|opus|wav|aac|m3u8|mpd)(\?|#|$)/i;
const FRAGMENT = /\.(ts|m4s|cmfv|cmfa)(\?|#|$)/i;
const SKIP_HOST = /(^|\.)googlevideo\.com$/i; // YouTube: the page URL works much better through yt-dlp

async function getPort() {
  const { port } = await chrome.storage.local.get("port");
  return port || 51730;
}

async function appFetch(path, opts) {
  const port = await getPort();
  return fetch(`http://127.0.0.1:${port}${path}`, opts);
}

async function ping() {
  try {
    const r = await appFetch("/ping");
    return r.ok;
  } catch (e) {
    return false;
  }
}

async function sendToApp(payload) {
  try {
    const r = await appFetch("/add", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-SSDM": "1" },
      body: JSON.stringify(payload),
    });
    return r.ok;
  } catch (e) {
    return false;
  }
}

async function cookieHeader(url) {
  try {
    const cs = await chrome.cookies.getAll({ url });
    return cs.map((c) => `${c.name}=${c.value}`).join("; ");
  } catch (e) {
    return "";
  }
}

async function buildPayload(url, tab, extra) {
  return Object.assign(
    {
      url,
      kind: "auto",
      referer: (tab && tab.url) || "",
      page_url: (tab && tab.url) || "",
      title: (tab && tab.title) || "",
      cookie: await cookieHeader(url),
      user_agent: navigator.userAgent,
    },
    extra || {}
  );
}

// ---------------------------------------------------------------- media sniffer
const cache = new Map(); // tabId -> array

async function loadTab(tabId) {
  if (cache.has(tabId)) return cache.get(tabId);
  const key = "media:" + tabId;
  const got = await chrome.storage.session.get(key);
  const arr = got[key] || [];
  cache.set(tabId, arr);
  return arr;
}

async function saveTab(tabId, arr) {
  cache.set(tabId, arr);
  await chrome.storage.session.set({ ["media:" + tabId]: arr });
  try {
    await chrome.action.setBadgeText({ tabId, text: arr.length ? String(arr.length) : "" });
    await chrome.action.setBadgeBackgroundColor({ tabId, color: "#2f8cff" });
  } catch (e) {}
}

function normalize(url) {
  try {
    const u = new URL(url);
    for (const k of ["range", "rn", "rbuf", "bytestart", "byteend", "start", "end"]) u.searchParams.delete(k);
    return u.toString();
  } catch (e) {
    return url;
  }
}

function headerMap(list) {
  const m = {};
  for (const h of list || []) m[h.name.toLowerCase()] = h.value || "";
  return m;
}

chrome.webRequest.onResponseStarted.addListener(
  async (d) => {
    if (d.tabId < 0) return;
    if (d.type === "main_frame") {
      await saveTab(d.tabId, []);
      return;
    }
    if (d.statusCode >= 400) return;
    let host = "";
    try {
      host = new URL(d.url).hostname;
    } catch (e) {
      return;
    }
    if (SKIP_HOST.test(host)) return;
    const h = headerMap(d.responseHeaders);
    const ct = (h["content-type"] || "").split(";")[0].trim();
    const path = d.url.split("?")[0];
    let type = null;
    if (STREAM_CT.test(ct) || /\.(m3u8|mpd)$/i.test(path)) type = "stream";
    else if (MEDIA_CT.test(ct) || (/octet-stream/.test(ct) && MEDIA_EXT.test(d.url))) type = "file";
    if (!type) return;
    if (FRAGMENT.test(d.url)) return;
    let size = 0;
    const cr = /\/(\d+)\s*$/.exec(h["content-range"] || "");
    if (cr) size = parseInt(cr[1], 10);
    else size = parseInt(h["content-length"] || "0", 10) || 0;
    if (type === "file" && size && size < 150 * 1024) return;
    const arr = await loadTab(d.tabId);
    const key = normalize(d.url);
    if (arr.some((x) => x.key === key)) return;
    arr.push({ key, url: d.url, type, size, ct, ts: Date.now() });
    if (arr.length > 40) arr.shift();
    await saveTab(d.tabId, arr);
  },
  { urls: ["<all_urls>"] },
  ["responseHeaders"]
);

chrome.tabs.onRemoved.addListener((tabId) => {
  cache.delete(tabId);
  chrome.storage.session.remove("media:" + tabId);
});

// ---------------------------------------------------------------- sending things
async function sendMedia(item, tab) {
  if (item.type === "stream") {
    return sendToApp(await buildPayload(item.url, tab, { kind: "video" }));
  }
  return sendToApp(await buildPayload(item.url, tab, { kind: "http" }));
}

function pickBest(list) {
  const files = list.filter((x) => x.type === "file").sort((a, b) => b.size - a.size);
  if (files.length && files[0].size >= 1024 * 1024) return files[0];
  const streams = list.filter((x) => x.type === "stream");
  const master = streams.find((x) => /master|index|playlist|manifest/i.test(x.url)) || streams[0];
  return master || files[0] || null;
}

async function grabPage(tab, hintSrc) {
  if (!tab || !tab.url) return false;
  let host = "";
  try {
    host = new URL(tab.url).hostname;
  } catch (e) {}
  if (YTDLP_HOSTS.test(host)) {
    return sendToApp(await buildPayload(tab.url, tab, { kind: "video" }));
  }
  const best = pickBest(await loadTab(tab.id));
  if (best) return sendMedia(best, tab);
  if (hintSrc && /^https?:/i.test(hintSrc) && MEDIA_EXT.test(hintSrc)) {
    return sendToApp(await buildPayload(hintSrc, tab, { kind: /\.(m3u8|mpd)/i.test(hintSrc) ? "video" : "http" }));
  }
  // nothing sniffed: let yt-dlp try to find the video on the page
  return sendToApp(await buildPayload(tab.url, tab, { kind: "video" }));
}

chrome.runtime.onMessage.addListener((msg, sender, respond) => {
  (async () => {
    const tab = sender.tab || (msg.tabId != null ? await chrome.tabs.get(msg.tabId) : null);
    if (msg.type === "grab-page") return respond({ ok: await grabPage(tab, msg.src) });
    if (msg.type === "download-item") return respond({ ok: await sendMedia(msg.item, tab) });
    if (msg.type === "download-url")
      return respond({ ok: await sendToApp(await buildPayload(msg.url, tab, { kind: msg.kind || "auto" })) });
    if (msg.type === "ping") return respond({ ok: await ping() });
    respond({ ok: false });
  })();
  return true; // async response
});

// ---------------------------------------------------------------- take over browser downloads
chrome.downloads.onCreated.addListener(async (item) => {
  const { intercept } = await chrome.storage.local.get("intercept");
  if (intercept === false) return;
  const url = item.finalUrl || item.url;
  if (!/^https?:/i.test(url) || item.byExtensionId) return;
  const name = (item.filename || "").split(/[\\/]/).pop();
  const payload = await buildPayload(url, null, {
    kind: "http",
    filename: name,
    referer: item.referrer || "",
    page_url: item.referrer || "",
  });
  if (await sendToApp(payload)) {
    chrome.downloads.cancel(item.id, () => chrome.downloads.erase({ id: item.id }));
  } // app not running -> browser keeps the download
});

// ---------------------------------------------------------------- right click menu
chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create({
    id: "ssdm",
    title: "Download with Super Speed DM",
    contexts: ["link", "video", "audio", "page"],
  });
});

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  if (info.menuItemId !== "ssdm") return;
  if (info.linkUrl) return sendToApp(await buildPayload(info.linkUrl, tab, { kind: "auto" }));
  if (info.srcUrl && /^https?:/i.test(info.srcUrl)) {
    return sendToApp(await buildPayload(info.srcUrl, tab, { kind: "auto" }));
  }
  return grabPage(tab);
});
