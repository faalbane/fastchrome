// FastChrome Turbo Engine (MV3 Service Worker)
// 1. O(1) Infinite-Tab Native Hibernator via chrome.tabs.discard()
// 2. Native C++ declarativeNetRequest tracker/ad-tech blocker toggle

const DEFAULT_CONFIG = {
  enabled: true,
  hotTabLimit: 5,
  idleDiscardSeconds: 90,
  turboBlocker: true,
  skipPinned: true,
  skipAudible: true,
  whitelist: [],
};

const lastActiveMap = new Map();
let totalDiscards = 0;
let cachedConfig = { ...DEFAULT_CONFIG };
let pendingSweepTimer = null;

async function applyBlockerState(enabled) {
  try {
    await chrome.declarativeNetRequest.updateEnabledRulesets(
      enabled
        ? { enableRulesetIds: ["turbo_blocker"] }
        : { disableRulesetIds: ["turbo_blocker"] }
    );
  } catch (_) {}
}

async function loadBootstrapConfig() {
  try {
    const resp = await fetch(chrome.runtime.getURL("config.json"));
    if (resp.ok) {
      const fileCfg = await resp.json();
      cachedConfig = { ...DEFAULT_CONFIG, ...fileCfg };
    }
  } catch (_) {}
  const stored = await chrome.storage.local.get(["fastchromeConfig", "totalDiscards"]);
  if (stored.fastchromeConfig) {
    cachedConfig = { ...cachedConfig, ...stored.fastchromeConfig };
  }
  if (typeof stored.totalDiscards === "number") {
    totalDiscards = stored.totalDiscards;
  }
  await chrome.storage.local.set({ fastchromeConfig: cachedConfig });
  await applyBlockerState(Boolean(cachedConfig.turboBlocker));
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
  const cfg = cachedConfig;
  if (!cfg.enabled && !forceAllInactive) return { discardedNow: 0 };

  const tabs = await chrome.tabs.query({});
  const now = Date.now();

  for (const tab of tabs) {
    if (!lastActiveMap.has(tab.id)) {
      lastActiveMap.set(tab.id, tab.active ? now : now - 5000);
    } else if (tab.active) {
      lastActiveMap.set(tab.id, now);
    }
  }

  const candidates = tabs
    .filter((t) => !isProtectedTab(t, cfg))
    .sort((a, b) => (lastActiveMap.get(a.id) || 0) - (lastActiveMap.get(b.id) || 0));

  const liveCount = tabs.filter((t) => !t.discarded).length;
  const excess = Math.max(0, liveCount - Math.max(1, cfg.hotTabLimit));
  const toDiscard = new Set();

  if (forceAllInactive) {
    for (const t of candidates) toDiscard.add(t.id);
  } else {
    for (let i = 0; i < Math.min(excess, candidates.length); i++) {
      toDiscard.add(candidates[i].id);
    }
    const idleMs = Math.max(5, cfg.idleDiscardSeconds) * 1000;
    for (const t of candidates) {
      const last = lastActiveMap.get(t.id) || 0;
      if (now - last >= idleMs) {
        toDiscard.add(t.id);
      }
    }
  }

  let discardedNow = 0;
  for (const tabId of toDiscard) {
    try {
      await chrome.tabs.discard(tabId);
      discardedNow += 1;
      totalDiscards += 1;
    } catch (_) {}
  }

  if (discardedNow > 0) {
    await chrome.storage.local.set({ totalDiscards });
  }
  await updateBadge();
  return { discardedNow };
}

function scheduleSweep(delayMs = 1000) {
  if (pendingSweepTimer) clearTimeout(pendingSweepTimer);
  pendingSweepTimer = setTimeout(() => {
    pendingSweepTimer = null;
    sweepTabs(false);
  }, delayMs);
}

async function updateBadge() {
  try {
    const tabs = await chrome.tabs.query({});
    const hibernated = tabs.filter((t) => t.discarded).length;
    await chrome.action.setBadgeText({ text: hibernated > 0 ? String(hibernated) : "" });
    await chrome.action.setBadgeBackgroundColor({ color: "#10b981" });
  } catch (_) {}
}

chrome.runtime.onInstalled.addListener(async () => {
  await loadBootstrapConfig();
  chrome.alarms.create("fastchrome-sweep", { periodInMinutes: 0.5 });
  await updateBadge();
});

chrome.runtime.onStartup.addListener(async () => {
  await loadBootstrapConfig();
  chrome.alarms.create("fastchrome-sweep", { periodInMinutes: 0.5 });
  await updateBadge();
});

chrome.tabs.onActivated.addListener(({ tabId }) => {
  lastActiveMap.set(tabId, Date.now());
  scheduleSweep(400);
});

chrome.tabs.onCreated.addListener((tab) => {
  if (tab.id !== undefined) {
    lastActiveMap.set(tab.id, Date.now());
  }
  scheduleSweep(1500);
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (changeInfo.status === "complete") {
    if (!lastActiveMap.has(tabId)) {
      lastActiveMap.set(tabId, tab.active ? Date.now() : Date.now() - 2000);
    }
    scheduleSweep(900);
  }
});

chrome.tabs.onRemoved.addListener((tabId) => {
  lastActiveMap.delete(tabId);
  updateBadge();
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "fastchrome-sweep") {
    sweepTabs(false);
  }
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  (async () => {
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
        config: cachedConfig,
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
      cachedConfig = { ...cachedConfig, ...msg.config };
      await chrome.storage.local.set({ fastchromeConfig: cachedConfig });
      if ("turboBlocker" in msg.config) {
        await applyBlockerState(Boolean(cachedConfig.turboBlocker));
      }
      await sweepTabs(false);
      sendResponse({ ok: true, config: cachedConfig });
    } else if (msg.type === "TOGGLE_WHITELIST" && msg.host) {
      const list = new Set(cachedConfig.whitelist || []);
      if (list.has(msg.host)) list.delete(msg.host);
      else list.add(msg.host);
      cachedConfig = { ...cachedConfig, whitelist: Array.from(list) };
      await chrome.storage.local.set({ fastchromeConfig: cachedConfig });
      sendResponse({ ok: true, whitelist: cachedConfig.whitelist });
    }
  })();
  return true;
});

loadBootstrapConfig().then(() => {
  chrome.alarms.create("fastchrome-sweep", { periodInMinutes: 0.5 });
  updateBadge();
});
