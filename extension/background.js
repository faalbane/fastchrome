// FastChrome Turbo Engine v0.3.2 (MV3 Service Worker)
// - Zero-jitter in-memory tab timestamp cache with debounced session persistence
// - Zero-delay New Tab (Cmd+T) path (never runs heavy work during new tab open)
// - O(1) infinite-tab native hibernation via chrome.tabs.discard()
// - 80-rule native C++ declarativeNetRequest tracker/ad-tech blocker

const DEFAULT_CONFIG = {
  enabled: true,
  hotTabLimit: 4,
  idleDiscardSeconds: 30,
  turboBlocker: true,
  skipPinned: true,
  skipAudible: true,
  whitelist: [],
};

let totalDiscards = 0;
let cachedConfig = { ...DEFAULT_CONFIG };
let configLoaded = false;
let memActiveMap = null;
let flushTimer = null;
let pendingSweepTimer = null;

async function ensureActiveMap() {
  if (memActiveMap !== null) return memActiveMap;
  try {
    const data = await chrome.storage.session.get("lastActiveMap");
    memActiveMap = data.lastActiveMap || {};
  } catch (_) {
    memActiveMap = {};
  }
  return memActiveMap;
}

function recordActiveFast(tabId, ts) {
  if (memActiveMap === null) {
    memActiveMap = {};
  }
  memActiveMap[String(tabId)] = ts;
  if (!flushTimer) {
    flushTimer = setTimeout(() => {
      flushTimer = null;
      if (memActiveMap) {
        chrome.storage.session.set({ lastActiveMap: memActiveMap }).catch(() => {});
      }
    }, 2000);
  }
}

async function applyBlockerState(enabled) {
  try {
    await chrome.declarativeNetRequest.updateEnabledRulesets(
      enabled
        ? { enableRulesetIds: ["turbo_blocker"] }
        : { disableRulesetIds: ["turbo_blocker"] }
    );
  } catch (_) {}
}

async function ensureConfigLoaded() {
  if (configLoaded) return cachedConfig;
  let fileCfg = {};
  try {
    const resp = await fetch(chrome.runtime.getURL("config.json"));
    if (resp.ok) {
      fileCfg = await resp.json();
    }
  } catch (_) {}

  const stored = await chrome.storage.local.get(["fastchromeConfig", "totalDiscards"]);
  if (stored.fastchromeConfig) {
    cachedConfig = {
      ...DEFAULT_CONFIG,
      ...stored.fastchromeConfig,
      settingsUrl: fileCfg.settingsUrl || stored.fastchromeConfig.settingsUrl || "",
      statsUrl: fileCfg.statsUrl || stored.fastchromeConfig.statsUrl || "",
    };
  } else {
    cachedConfig = { ...DEFAULT_CONFIG, ...fileCfg };
    await chrome.storage.local.set({ fastchromeConfig: cachedConfig });
  }
  if (typeof stored.totalDiscards === "number") {
    totalDiscards = stored.totalDiscards;
  }
  configLoaded = true;
  return cachedConfig;
}

function isProtectedTab(tab, cfg) {
  if (!tab || tab.id === undefined) return true;
  if (tab.active || tab.discarded) return true;
  if (cfg.skipPinned && tab.pinned) return true;
  if (cfg.skipAudible && tab.audible) return true;
  const url = tab.url || "";
  if (
    !url ||
    url.startsWith("chrome://") ||
    url.startsWith("chrome-extension://") ||
    url.startsWith("devtools://") ||
    url === "about:blank"
  ) {
    return true;
  }
  try {
    const host = new URL(url).hostname;
    if (cfg.whitelist.some((w) => host === w || host.endsWith("." + w))) {
      return true;
    }
  } catch (_) {
    return true;
  }
  return false;
}

async function sweepTabs(forceAllInactive = false) {
  const cfg = await ensureConfigLoaded();
  if (!cfg.enabled && !forceAllInactive) return { discardedNow: 0 };

  const tabs = await chrome.tabs.query({});
  const liveCount = tabs.filter((t) => !t.discarded).length;
  // Adaptive Auto-Turbo cap: scales down as total tabs climb so RAM stays O(1)
  const adaptiveHotCap =
    tabs.length >= 40
      ? Math.min(2, cfg.hotTabLimit)
      : tabs.length >= 15
        ? Math.min(3, cfg.hotTabLimit)
        : Math.max(1, cfg.hotTabLimit);

  // Only short-circuit if there is literally <= 1 live tab (nothing idle to hibernate)
  if (!forceAllInactive && liveCount <= 1) {
    return { discardedNow: 0 };
  }

  const now = Date.now();
  const activeMap = await ensureActiveMap();
  const liveIds = new Set();
  for (const tab of tabs) {
    const key = String(tab.id);
    liveIds.add(key);
    if (!(key in activeMap)) {
      activeMap[key] = tab.active ? now : now - 5000;
    } else if (tab.active) {
      activeMap[key] = now;
    }
  }
  for (const key of Object.keys(activeMap)) {
    if (!liveIds.has(key)) delete activeMap[key];
  }

  const candidates = tabs
    .filter((t) => !isProtectedTab(t, cfg))
    .sort((a, b) => (activeMap[String(a.id)] || 0) - (activeMap[String(b.id)] || 0));

  const excess = Math.max(0, liveCount - adaptiveHotCap);
  const toDiscard = new Set();

  if (forceAllInactive) {
    for (const t of candidates) toDiscard.add(t.id);
  } else {
    for (let i = 0; i < Math.min(excess, candidates.length); i++) {
      toDiscard.add(candidates[i].id);
    }
    const idleMs = Math.max(5, cfg.idleDiscardSeconds) * 1000;
    for (const t of candidates) {
      const last = activeMap[String(t.id)] || 0;
      if (now - last >= idleMs) {
        toDiscard.add(t.id);
      }
    }
  }

  let discardedNow = 0;
  if (toDiscard.size > 0) {
    const results = await Promise.allSettled(
      Array.from(toDiscard).map((tabId) => chrome.tabs.discard(tabId))
    );
    discardedNow = results.filter((r) => r.status === "fulfilled").length;
    totalDiscards += discardedNow;
  }

  if (discardedNow > 0) {
    chrome.storage.local.set({ totalDiscards }).catch(() => {});
  }
  await updateBadge(tabs.filter((t) => t.discarded).length + discardedNow);
  return { discardedNow };
}

function scheduleSweep(delayMs = 1200) {
  if (pendingSweepTimer) clearTimeout(pendingSweepTimer);
  pendingSweepTimer = setTimeout(() => {
    pendingSweepTimer = null;
    sweepTabs(false);
  }, delayMs);
}

async function updateBadge(knownHibernated = null) {
  try {
    let hibernated = knownHibernated;
    if (hibernated === null) {
      const tabs = await chrome.tabs.query({});
      hibernated = tabs.filter((t) => t.discarded).length;
    }
    await chrome.action.setBadgeText({ text: hibernated > 0 ? String(hibernated) : "" });
    await chrome.action.setBadgeBackgroundColor({ color: "#10b981" });
  } catch (_) {}
}

chrome.runtime.onInstalled.addListener(() => {
  chrome.alarms.create("fastchrome-sweep", { periodInMinutes: 0.5 });
  setTimeout(async () => {
    const cfg = await ensureConfigLoaded();
    await applyBlockerState(Boolean(cfg.turboBlocker));
    await updateBadge();
  }, 1500);
});

chrome.runtime.onStartup.addListener(() => {
  chrome.alarms.create("fastchrome-sweep", { periodInMinutes: 0.5 });
  setTimeout(async () => {
    await ensureConfigLoaded();
    await updateBadge();
  }, 1500);
});

chrome.tabs.onActivated.addListener(({ tabId }) => {
  // Pure synchronous RAM update — zero storage IPC on tab switch!
  recordActiveFast(tabId, Date.now());
  scheduleSweep(800);
});

chrome.tabs.onCreated.addListener((tab) => {
  if (tab.id !== undefined) {
    recordActiveFast(tab.id, Date.now());
  }
  // Never disturb Cmd+T new tab paint — sweep runs after page finishes loading
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (changeInfo.status === "complete") {
    const url = tab.url || "";
    if (url.startsWith("http://") || url.startsWith("https://")) {
      recordActiveFast(tabId, tab.active ? Date.now() : Date.now() - 2000);
      scheduleSweep(1000);
    }
  }
});

chrome.tabs.onRemoved.addListener((tabId) => {
  if (memActiveMap) delete memActiveMap[String(tabId)];
  updateBadge();
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "fastchrome-sweep") {
    sweepTabs(false);
  }
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  (async () => {
    const cfg = await ensureConfigLoaded();
    if (msg.type === "GET_STATUS") {
      const tabs = await chrome.tabs.query({});
      const activeTabs = tabs.filter((t) => !t.discarded).length;
      const hibernatedTabs = tabs.filter((t) => t.discarded).length;
      const [current] = await chrome.tabs.query({ active: true, currentWindow: true });
      let currentHost = "";
      try {
        currentHost = current && current.url ? new URL(current.url).hostname : "";
      } catch (_) {}
      sendResponse({
        config: cfg,
        activeTabs,
        hibernatedTabs,
        totalTabs: tabs.length,
        totalDiscards,
        currentHost,
      });
    } else if (msg.type === "HIBERNATE_NOW") {
      const res = await sweepTabs(true);
      sendResponse(res);
    } else if (msg.type === "UPDATE_CONFIG") {
      cachedConfig = { ...cfg, ...msg.config };
      await chrome.storage.local.set({ fastchromeConfig: cachedConfig });
      if ("turboBlocker" in msg.config) {
        await applyBlockerState(Boolean(cachedConfig.turboBlocker));
      }
      await sweepTabs(false);
      sendResponse({ ok: true, config: cachedConfig });
    } else if (msg.type === "TOGGLE_WHITELIST" && msg.host) {
      const list = new Set(cfg.whitelist || []);
      if (list.has(msg.host)) list.delete(msg.host);
      else list.add(msg.host);
      cachedConfig = { ...cfg, whitelist: Array.from(list) };
      await chrome.storage.local.set({ fastchromeConfig: cachedConfig });
      sendResponse({ ok: true, whitelist: cachedConfig.whitelist });
    }
  })();
  return true;
});
