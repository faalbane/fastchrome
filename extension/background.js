// FastChrome Turbo Engine v0.3.0 (MV3 Service Worker)
// - O(1) infinite-tab native hibernation via chrome.tabs.discard()
// - Session-persisted tab activity timestamps (survives MV3 worker sleep)
// - Deferred cold-boot initialization (zero contention during tab #1 load)
// - Native C++ declarativeNetRequest tracker/ad-tech blocker toggle

const DEFAULT_CONFIG = {
  enabled: true,
  hotTabLimit: 5,
  idleDiscardSeconds: 90,
  turboBlocker: true,
  skipPinned: true,
  skipAudible: true,
  whitelist: [],
};

let totalDiscards = 0;
let cachedConfig = { ...DEFAULT_CONFIG };
let configLoaded = false;
let pendingSweepTimer = null;

async function getLastActiveMap() {
  try {
    const data = await chrome.storage.session.get("lastActiveMap");
    return data.lastActiveMap || {};
  } catch (_) {
    return {};
  }
}

async function setLastActive(tabId, ts) {
  try {
    const map = await getLastActiveMap();
    map[String(tabId)] = ts;
    await chrome.storage.session.set({ lastActiveMap: map });
  } catch (_) {}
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
      // Always refresh ephemeral localhost settingsUrl from current launch's config.json
      settingsUrl: fileCfg.settingsUrl || stored.fastchromeConfig.settingsUrl || "",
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
  const now = Date.now();
  const activeMap = await getLastActiveMap();
  let mapDirty = false;

  const liveIds = new Set();
  for (const tab of tabs) {
    const key = String(tab.id);
    liveIds.add(key);
    if (!(key in activeMap)) {
      activeMap[key] = tab.active ? now : now - 5000;
      mapDirty = true;
    } else if (tab.active) {
      activeMap[key] = now;
      mapDirty = true;
    }
  }
  for (const key of Object.keys(activeMap)) {
    if (!liveIds.has(key)) {
      delete activeMap[key];
      mapDirty = true;
    }
  }
  if (mapDirty) {
    chrome.storage.session.set({ lastActiveMap: activeMap }).catch(() => {});
  }

  const candidates = tabs
    .filter((t) => !isProtectedTab(t, cfg))
    .sort((a, b) => (activeMap[String(a.id)] || 0) - (activeMap[String(b.id)] || 0));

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
      const last = activeMap[String(t.id)] || 0;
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
  await updateBadge(tabs.filter((t) => t.discarded).length + discardedNow);
  return { discardedNow };
}

function scheduleSweep(delayMs = 1000) {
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
  // Defer heavy boot reads so initial tab #1 load experiences zero contention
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
  setLastActive(tabId, Date.now());
  scheduleSweep(400);
});

chrome.tabs.onCreated.addListener((tab) => {
  if (tab.id !== undefined) {
    setLastActive(tab.id, Date.now());
  }
  scheduleSweep(1500);
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (changeInfo.status === "complete") {
    setLastActive(tabId, tab.active ? Date.now() : Date.now() - 2000);
    scheduleSweep(900);
  }
});

chrome.tabs.onRemoved.addListener(() => {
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
