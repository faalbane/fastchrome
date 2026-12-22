// FastChrome Auto-Turbo Engine (MV3 service worker)
//
// Puts background tabs to sleep with chrome.tabs.discard(). Chromium applies NONE of its own
// safety checks to extension discards (DiscardReason::EXTERNAL is "always allow"), so every
// protection a user relies on (drafts, calls, picture-in-picture, PDFs) has to be enforced here.

const DEFAULT_CONFIG = {
  enabled: true,
  hotTabLimit: 2,
  graceSeconds: 20,
  idleDiscardSeconds: 60,
  ramBudgetMb: 1536,
  turboBlocker: true,
  updateCheck: true,
  skipPinned: true,
  skipAudible: true,
  protectUnsavedForms: true,
  whitelist: [],
  fastSleepHosts: [],
};

// Settings the user can change from the popup. Everything else always comes from config.json,
// which the launcher rewrites on every start, so CLI flags and profile changes take effect.
const USER_KEYS = [
  "whitelist",
  "fastSleepHosts",
  "turboBlocker",
  "updateCheck",
  "hotTabLimit",
  "graceSeconds",
  "idleDiscardSeconds",
  "ramBudgetMb",
];
const NATIVE_HOST = "dev.fastchrome.host";
const INSPECT_TIMEOUT_MS = 1500;
const INSPECT_AT_ONCE = 4;
const NO_ANSWER = "no answer";
const NEW_TAB_GRACE_MS = 8000;
// How long to believe a tab that said it has something to lose, before asking it again.
const RECHECK_MS = 5 * 60 * 1000;
// How often to compare memory use with the budget while there are tabs that could sleep.
const RAM_CHECK_MS = 3 * 60 * 1000;

// ---------------------------------------------------------------- config

let configPromise = null;
let sleptThisSession = 0;

function loadConfig() {
  configPromise ??= (async () => {
    let fileCfg = {};
    try {
      const resp = await fetch(chrome.runtime.getURL("config.json"));
      if (resp.ok) fileCfg = await resp.json();
    } catch (_) {}
    const { userConfig, fastchromeConfig: legacy } = await chrome.storage.local.get([
      "userConfig",
      "fastchromeConfig",
    ]);
    let user = userConfig;
    if (!user) {
      user = {};
      if (legacy) {
        // Up to v0.5 the whole config was frozen into storage on first run. Keep only real choices.
        if (legacy.whitelist?.length) user.whitelist = legacy.whitelist;
        if (legacy.turboBlocker === false) user.turboBlocker = false;
        await chrome.storage.local.remove(["fastchromeConfig", "totalDiscards"]);
      }
      await chrome.storage.local.set({ userConfig: user });
    }
    ({ sleptThisSession = 0 } = await chrome.storage.session.get("sleptThisSession"));
    return { ...DEFAULT_CONFIG, ...fileCfg, ...user };
  })();
  return configPromise;
}

async function updateUserConfig(changes) {
  const cfg = await loadConfig();
  const { userConfig = {} } = await chrome.storage.local.get("userConfig");
  for (const key of USER_KEYS) {
    if (key in changes) userConfig[key] = cfg[key] = changes[key];
  }
  await chrome.storage.local.set({ userConfig });
  return cfg;
}

async function applyBlockerState() {
  const { turboBlocker } = await loadConfig();
  const active = (await chrome.declarativeNetRequest.getEnabledRulesets()).includes("turbo_blocker");
  if (active === Boolean(turboBlocker)) return;
  await chrome.declarativeNetRequest.updateEnabledRulesets(
    turboBlocker ? { enableRulesetIds: ["turbo_blocker"] } : { disableRulesetIds: ["turbo_blocker"] }
  );
}

// ---------------------------------------------------------------- recency
//
// Tab.lastAccessed is when a tab was *activated*. Idle time has to run from when the user *left*
// it, so remember that too, in session storage because this worker is killed after 30 s idle.

let recencyPromise = null;

function loadRecency() {
  recencyPromise ??= chrome.storage.session
    .get("recency")
    .then((d) => ({ lastSeen: {}, activeByWindow: {}, keepUntil: {}, ...d.recency }));
  return recencyPromise;
}

async function touch(tabId, windowId = null) {
  const r = await loadRecency();
  const now = Date.now();
  if (windowId !== null) {
    const previous = r.activeByWindow[windowId];
    if (previous !== undefined) r.lastSeen[previous] = now;
    r.activeByWindow[windowId] = tabId;
  }
  r.lastSeen[tabId] = now;
  await chrome.storage.session.set({ recency: r });
}

function lastUse(tab, recency) {
  return Math.max(recency.lastSeen[tab.id] || 0, tab.lastAccessed || 0);
}

// ---------------------------------------------------------------- protection

// Runs inside the page, once, only when that tab is about to be discarded. Returns why the tab
// must stay awake, or null.
async function findReasonToStayAwake() {
  if (document.contentType === "application/pdf") return "pdf";
  if (document.pictureInPictureElement || window.documentPictureInPicture?.window) return "pip";

  const granted = async (name) => {
    try {
      return (await navigator.permissions.query({ name })).state === "granted";
    } catch (_) {
      return false;
    }
  };
  // Extensions cannot see capture state, but capturing needs these grants. A muted or quiet call
  // is not `audible`, so without this check it would be dropped.
  if ((await granted("microphone")) || (await granted("camera"))) return "capture";
  if (window.Notification?.permission === "granted") return "notifications";
  // Listening to a call or watching a shared screen needs no grant, and may be silent for a while.
  for (const media of document.querySelectorAll("video, audio")) {
    if (media.srcObject?.active) return "stream";
  }

  // Would the page ask "Leave site?" if the user closed it? Then it knows of something unsaved.
  const leaving = document.createEvent("BeforeUnloadEvent");
  leaving.initEvent("beforeunload", false, true);
  window.dispatchEvent(leaving);
  if (leaving.defaultPrevented || leaving.returnValue) return "unsaved";

  // Code editors keep their text where the scan below cannot see it, and dropped files are nowhere
  // in the page at all, so for those go by what the user did.
  const happened = (type) => performance.eventCounts.get(type) > 0;
  if (happened("drop")) return "drop";
  if (
    (happened("input") || happened("keydown")) &&
    (document.designMode === "on" || document.querySelector(".monaco-editor, .ace_editor, .CodeMirror"))
  ) {
    return "editor";
  }

  const anyOpen = async (api) => {
    try {
      return (await api.getDevices()).some((d) => d.opened);
    } catch (_) {
      return false;
    }
  };
  if ((navigator.usb && (await anyOpen(navigator.usb))) || (navigator.hid && (await anyOpen(navigator.hid)))) {
    return "device";
  }

  const NOT_TEXT = new Set(["hidden", "submit", "button", "reset", "image", "range", "color"]);
  const edited = (el, focused) => {
    if (el.isContentEditable) return el.innerText.trim().length > 0;
    if (el.localName === "select") {
      return el.matches(":user-valid, :user-invalid");
    }
    if (el.type === "checkbox" || el.type === "radio") return el.checked !== el.defaultChecked;
    if (el.type === "file") return el.files.length > 0;
    if (NOT_TEXT.has(el.type) || !el.value || el.matches(":autofill")) return false;
    // React and friends mirror value into defaultValue, so also ask the browser whether the user
    // touched the field (:user-valid / :user-invalid) or is still in it.
    return el.value !== el.defaultValue || el.matches(":user-valid, :user-invalid") || el === focused;
  };
  const scan = (root) => {
    const focused = root.activeElement;
    for (const el of root.querySelectorAll("*")) {
      if (el.shadowRoot && scan(el.shadowRoot)) return true;
      if (
        (el.localName === "input" || el.localName === "textarea" || el.localName === "select" ||
          (el.hasAttribute("contenteditable") && el.isContentEditable)) &&
        edited(el, focused)
      ) {
        return true;
      }
    }
    return false;
  };
  return scan(document) ? "draft" : null;
}

// Returns why this tab has to stay awake, or null.
async function reasonToStayAwake(tabId) {
  let timer;
  const timeout = new Promise((resolve) => {
    timer = setTimeout(() => resolve(NO_ANSWER), INSPECT_TIMEOUT_MS);
  });
  try {
    const inspection = chrome.scripting
      .executeScript({ target: { tabId, allFrames: true }, func: findReasonToStayAwake })
      .then((frames) => frames.map((f) => f.result).find(Boolean) || null);
    return await Promise.race([inspection, timeout]);
  } catch (err) {
    // Network error pages and the Web Store cannot be scripted and hold nothing worth keeping.
    // Anything else we failed to look at stays awake: never guess with someone's draft.
    return /error page|gallery cannot be scripted/i.test(String(err)) ? null : NO_ANSWER;
  } finally {
    clearTimeout(timer);
  }
}

function isProtectedTab(tab, cfg, visibleSplits) {
  if (tab.id === undefined || tab.active || tab.discarded) return true;
  if (tab.autoDiscardable === false) return true;
  // The other half of a side-by-side split view is on screen but not `active`.
  if (tab.splitViewId !== undefined && visibleSplits.has(tab.splitViewId)) return true;
  if (cfg.skipPinned && tab.pinned) return true;
  if (cfg.skipAudible && tab.audible) return true;
  let url;
  try {
    url = new URL(tab.url);
  } catch (_) {
    return true;
  }
  if (url.protocol !== "http:" && url.protocol !== "https:" && url.protocol !== "file:") return true;
  return cfg.whitelist.some((w) => url.hostname === w || url.hostname.endsWith("." + w));
}

// ---------------------------------------------------------------- sweeping

// Starts FastChrome's native helper for a few milliseconds; nothing stays running in between.
async function queryLiveStats() {
  try {
    return (await chrome.runtime.sendNativeMessage(NATIVE_HOST, { cmd: "stats" })) || null;
  } catch (_) {
    return null; // plain Chromium with only the extension loaded
  }
}

async function queryLiveRamMb() {
  return (await queryLiveStats())?.physMb ?? null;
}

function hostOf(url) {
  try {
    return url && URL.canParse(url) ? new URL(url).hostname : "";
  } catch (_) {
    return "";
  }
}

// Returns the tabs to put to sleep now, and when the next one is due.
function pickCandidates(tabs, canSleep, cfg, recency, now, ramOverBudget, forceAllInactive) {
  const waiting = canSleep.filter((t) => !forceAllInactive && recency.keepUntil[t.id] > now);
  const idle = canSleep
    .filter((t) => !waiting.includes(t))
    .sort((a, b) => lastUse(a, recency) - lastUse(b, recency));
  if (forceAllInactive) return { candidates: idle, nextDue: now + RAM_CHECK_MS };

  const hotCap = ramOverBudget ? 1 : Math.max(1, cfg.hotTabLimit);
  // Tabs that may never sleep (pinned, playing, holding a draft) don't use up the limit.
  const excess = idle.length + tabs.filter((t) => t.active).length - hotCap;
  const idleMs = Math.max(5, cfg.idleDiscardSeconds) * 1000;
  // Someone going back and forth between a few tabs should not have to wait for any of them.
  const graceMs = Math.min(idleMs, ramOverBudget ? NEW_TAB_GRACE_MS : cfg.graceSeconds * 1000);
  const fastHosts = cfg.fastSleepHosts || [];
  const isFastHost = (t) => {
    if (!fastHosts.length) return false;
    const h = hostOf(t.url);
    return fastHosts.some((d) => h === d || h.endsWith(`.${d}`));
  };
  const dueAt = (t, i) => {
    if (isFastHost(t)) return lastUse(t, recency) + 10_000;
    if (i < excess - 2 * hotCap) return 0; // three times the limit is enough, however recent they are
    return lastUse(t, recency) + (i < excess ? graceMs : idleMs);
  };
  const due = idle.map(dueAt);
  return {
    candidates: idle.filter((_, i) => due[i] <= now),
    nextDue: Math.min(
      now + RAM_CHECK_MS,
      ...due.filter((at) => at > now),
      ...waiting.map((t) => recency.keepUntil[t.id]),
    ),
  };
}

// Comes back when the next tab is due, or never if none is left that could sleep. Chromium keeps
// this worker's process (15 MB) for 30 seconds after every event, so waking for nothing is not free.
async function planNextSweep(waitMs) {
  if (waitMs === null) {
    await chrome.alarms.clear("fastchrome-sweep");
    return;
  }
  // Alarms need 30 seconds. For less there is a timer, with the alarm behind it in case Chromium
  // stops this worker first.
  if (waitMs < 30_000) scheduleSweep(Math.max(1000, waitMs));
  await chrome.alarms.create("fastchrome-sweep", { when: Date.now() + Math.max(30_000, waitMs) });
}

async function runSweep(forceAllInactive, now) {
  const cfg = await loadConfig();
  if (!cfg.enabled && !forceAllInactive) {
    await planNextSweep(null);
    return { discardedNow: 0 };
  }

  const tabs = await chrome.tabs.query({});
  const recency = await loadRecency();
  const open = new Set(tabs.map((t) => String(t.id)));
  for (const map of [recency.lastSeen, recency.keepUntil]) {
    for (const id of Object.keys(map)) if (!open.has(id)) delete map[id];
  }

  const visibleSplits = new Set(tabs.filter((t) => t.active && t.splitViewId >= 0).map((t) => t.splitViewId));
  const canSleep = tabs.filter((t) => !isProtectedTab(t, cfg, visibleSplits));
  if (canSleep.length === 0) {
    await planNextSweep(null);
    return { discardedNow: 0 };
  }
  // In case Chromium stops this worker before the sweep is over.
  await chrome.alarms.create("fastchrome-sweep", { when: Date.now() + RAM_CHECK_MS });
  const ramMb = forceAllInactive ? null : await queryLiveRamMb();
  const ramOverBudget = ramMb !== null && ramMb > cfg.ramBudgetMb;
  const { candidates, nextDue } = pickCandidates(tabs, canSleep, cfg, recency, now, ramOverBudget, forceAllInactive);

  const sleepOne = async ({ id }) => {
    try {
      const reason = cfg.protectUnsavedForms ? await reasonToStayAwake(id) : null;
      if (reason) {
        if (reason !== NO_ANSWER) recency.keepUntil[id] = now + RECHECK_MS;
        return false;
      }
      // The user may have switched to this tab while it was being inspected.
      if ((await chrome.tabs.get(id)).active) return false;
      await chrome.tabs.discard(id);
      return true;
    } catch (_) {
      return false; // closed mid-sweep
    }
  };
  // A few at a time: asking dozens of pages at once makes them all too slow to answer.
  const results = [];
  for (let i = 0; i < candidates.length; i += INSPECT_AT_ONCE) {
    results.push(...(await Promise.all(candidates.slice(i, i + INSPECT_AT_ONCE).map(sleepOne))));
  }
  await chrome.storage.session.set({ recency });
  const discardedNow = results.filter(Boolean).length;
  await planNextSweep(discardedNow < canSleep.length ? nextDue - now : null);
  if (discardedNow > 0) {
    sleptThisSession += discardedNow;
    await chrome.storage.session.set({ sleptThisSession });
    await updateBadge();
  }
  return { discardedNow };
}

// Alarms, tab switches and the popup can all ask at once; overlapping sweeps would double-inspect.
let sweepQueue = Promise.resolve();

function sweepTabs(forceAllInactive = false, now = undefined) {
  const run = sweepQueue.then(() => runSweep(forceAllInactive, now ?? Date.now()));
  sweepQueue = run.catch(() => {});
  return run;
}

let pendingSweep = null;

// Only ever brings the next sweep forward: a page that keeps reloading must not put it off forever.
function scheduleSweep(delayMs) {
  const at = Date.now() + delayMs;
  if (pendingSweep && pendingSweep.at <= at) return;
  clearTimeout(pendingSweep?.timer);
  const timer = setTimeout(() => {
    pendingSweep = null;
    sweepTabs(false);
  }, delayMs);
  pendingSweep = { at, timer };
}

async function updateBadge() {
  if (await availableUpdate()) {
    await chrome.action.setBadgeBackgroundColor({ color: "#f97316" });
    await chrome.action.setBadgeText({ text: "↑" });
    await chrome.action.setTitle({ title: "FastChrome — Update available" });
    return;
  }
  const sleeping = (await chrome.tabs.query({ discarded: true })).length;
  await chrome.action.setBadgeBackgroundColor({ color: "#10b981" });
  await chrome.action.setBadgeText({ text: sleeping > 0 ? String(sleeping) : "" });
  await chrome.action.setTitle({
    title: sleeping > 0 ? `FastChrome — ${sleeping} tab${sleeping === 1 ? "" : "s"} sleeping` : "FastChrome",
  });
}

// ---------------------------------------------------------------- updates
//
// Chromium fixes security holes every week or two and FastChrome does not update itself, so ask
// GitHub once a day whether there is a newer release. The request carries nothing about the user.

function isNewer(candidate, current) {
  const a = candidate.split(".").map(Number);
  const b = current.split(".").map(Number);
  const i = a.findIndex((n, j) => n !== (b[j] ?? 0));
  return i >= 0 && a[i] > (b[i] ?? 0);
}

// The launcher adds a fourth part to `version`; see install_engine in src/launch.rs.
function ownVersion() {
  const { version, version_name } = chrome.runtime.getManifest();
  return version_name ?? version;
}

async function availableUpdate() {
  const { latestVersion } = await chrome.storage.local.get("latestVersion");
  return latestVersion && isNewer(latestVersion, ownVersion()) ? latestVersion : null;
}

async function checkForUpdate() {
  if (!(await loadConfig()).updateCheck) return;
  try {
    const resp = await fetch("https://api.github.com/repos/faalbane/fastchrome/releases/latest");
    const { tag_name: tag } = resp.ok ? await resp.json() : {};
    if (/^v\d+(\.\d+)*$/.test(tag)) await chrome.storage.local.set({ latestVersion: tag.slice(1) });
    await updateBadge();
  } catch (_) {} // offline; tomorrow is soon enough
}

// ---------------------------------------------------------------- events

async function onLaunch() {
  await chrome.alarms.clear("fastchrome-ram-badge");
  await chrome.alarms.create("fastchrome-update", { delayInMinutes: 5, periodInMinutes: 24 * 60 });
  await chrome.action.setBadgeBackgroundColor({ color: "#10b981" });
  await Promise.all([applyBlockerState(), updateBadge()]);
  scheduleSweep(NEW_TAB_GRACE_MS);

  const cfg = await loadConfig();
  const { welcomed } = await chrome.storage.session.get("welcomed");
  if (cfg.showWelcome && !welcomed) {
    await chrome.storage.session.set({ welcomed: true });
    await chrome.tabs.create({ url: "welcome.html" });
  }
}

// An unpacked extension gets onInstalled, onStartup or both depending on the launch.
let launchPromise = null;
const launchOnce = () => (launchPromise ??= onLaunch());
chrome.runtime.onInstalled.addListener(launchOnce);
chrome.runtime.onStartup.addListener(launchOnce);

chrome.tabs.onActivated.addListener(async ({ tabId, windowId }) => {
  await touch(tabId, windowId);
  scheduleSweep(1000);
});

chrome.tabs.onUpdated.addListener(async (tabId, changeInfo, tab) => {
  if (changeInfo.audible === false) {
    await touch(tabId); // the sound just stopped, so its idle clock starts now
    scheduleSweep(1000);
  } else if (changeInfo.pinned === false || changeInfo.autoDiscardable) {
    scheduleSweep(1000);
  } else if (changeInfo.status === "complete" && !tab.active && !tab.discarded) {
    // Opened in the background and now loaded. Pages that refresh a frame report this again and
    // again, which must neither restart their clock nor cause a sweep each time.
    const isNew = !(await loadRecency()).lastSeen[tabId];
    if (isNew) await touch(tabId);
    if (isNew || !(await chrome.alarms.get("fastchrome-sweep"))) scheduleSweep(NEW_TAB_GRACE_MS);
  }
});

chrome.tabs.onRemoved.addListener(updateBadge);

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "fastchrome-sweep") sweepTabs(false);
  if (alarm.name === "fastchrome-update") checkForUpdate();
});

async function handleMessage(msg) {
  const cfg = await loadConfig();
  switch (msg.type) {
    case "GET_STATUS": {
      const tabs = await chrome.tabs.query({});
      const [current] = await chrome.tabs.query({ active: true, currentWindow: true });
      const url = current?.url && URL.canParse(current.url) ? new URL(current.url) : null;
      const sleeping = tabs.filter((t) => t.discarded).length;
      return {
        config: cfg,
        activeTabs: tabs.length - sleeping,
        hibernatedTabs: sleeping,
        sleptThisSession,
        update: await availableUpdate(),
        currentHost: url && /^https?:$/.test(url.protocol) ? url.hostname : "",
      };
    }
    case "GET_RAM":
      return queryLiveRamMb();
    case "GET_STATS":
      return queryLiveStats();
    case "SLEEP_DOMAIN": {
      const target = String(msg.host || "").toLowerCase();
      if (!target) return { discarded: 0 };
      const tabs = await chrome.tabs.query({});
      let discarded = 0;
      for (const t of tabs) {
        if (t.active || t.discarded || t.pinned || t.audible) continue;
        if (hostOf(t.url).toLowerCase() !== target) continue;
        try {
          if (cfg.protectUnsavedForms && (await reasonToStayAwake(t.id))) continue;
          await chrome.tabs.discard(t.id);
          discarded += 1;
        } catch (_) {}
      }
      if (discarded > 0) {
        sleptThisSession += discarded;
        await chrome.storage.session.set({ sleptThisSession });
        await updateBadge();
      }
      return { discarded };
    }
    case "DEDUPE_TABS": {
      const tabs = await chrome.tabs.query({});
      const keep = new Map();
      const toClose = [];
      for (const t of tabs) {
        if (!t.url || !/^https?:/.test(t.url)) continue;
        const prev = keep.get(t.url);
        if (!prev) {
          keep.set(t.url, t);
          continue;
        }
        // Prefer active, pinned, or more recently accessed tab
        const prevScore = (prev.active ? 4 : 0) + (prev.pinned ? 2 : 0);
        const curScore = (t.active ? 4 : 0) + (t.pinned ? 2 : 0);
        if (curScore > prevScore || (curScore === prevScore && (t.lastAccessed || 0) > (prev.lastAccessed || 0))) {
          if (!prev.pinned) toClose.push(prev.id);
          keep.set(t.url, t);
        } else if (!t.pinned) {
          toClose.push(t.id);
        }
      }
      if (toClose.length) await chrome.tabs.remove(toClose).catch(() => {});
      await updateBadge();
      return { closed: toClose.length };
    }
    case "HIBERNATE_NOW":
      return sweepTabs(true);
    case "UPDATE_CONFIG":
      await updateUserConfig(msg.config);
      await applyBlockerState();
      scheduleSweep(1000);
      return { ok: true };
    case "TOGGLE_WHITELIST": {
      const list = new Set(cfg.whitelist);
      if (!list.delete(msg.host)) list.add(msg.host);
      await updateUserConfig({ whitelist: [...list] });
      scheduleSweep(1000);
      return { ok: true };
    }
  }
  return null;
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  handleMessage(msg).then(sendResponse, () => sendResponse(null));
  return true;
});
