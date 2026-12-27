const KEY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
const KEY_SALT = "FastChrome-Pro-v1-2026-Tavern";
const NEXTUP_SALT = "NextUp-Mac-v1-2026"; // the same for every NextUp Mac app
// Checks keys that server/keys signs after a payment. Only the server has the other half.
const LICENSE_PUBLIC_KEY = "9opbsTwvLVCX9nzgNAYkBgFBQVXsMyge0z0gfM/QrVw=";

let isPro = false;

function showToast(msg, ok = true) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.style.background = ok ? "#10b981" : "#f97316";
  el.style.color = ok ? "#052e16" : "#fff";
  el.style.display = "block";
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => { el.style.display = "none"; }, Math.max(2600, msg.length * 70));
}

async function computeKeyCheck(...parts) {
  const data = new TextEncoder().encode(parts.join(":"));
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
  let out = "";
  for (let i = 0; i < 4; i++) {
    out += KEY_ALPHABET[digest[i] % KEY_ALPHABET.length];
  }
  return out;
}

function decodeKey(text) {
  const bytes = [];
  let bits = 0;
  let value = 0;
  for (const c of text) {
    value = ((value << 5) | KEY_ALPHABET.indexOf(c)) & 0xfff;
    bits += 5;
    if (bits >= 8) {
      bits -= 8;
      bytes.push((value >>> bits) & 0xff);
    }
  }
  return new Uint8Array(bytes);
}

async function isSigned(plan, body, base64 = LICENSE_PUBLIC_KEY) {
  const [id, signature] = [decodeKey(body.slice(0, 16)), decodeKey(body.slice(16))];
  const publicKey = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
  const imported = await crypto.subtle.importKey("raw", publicKey, "Ed25519", false, ["verify"]);
  const message = new Uint8Array([...new TextEncoder().encode(`NextUp license 2:${plan}:`), ...id]);
  return crypto.subtle.verify("Ed25519", imported, signature, message);
}

/**
 * "signed": made by our server after a payment. "suite": an All-Access or Team key of the other NextUp
 * apps, which include FastChrome Pro. "old": a FastChrome key from before keys were signed. Else null.
 */
async function keyKind(raw) {
  // Notes and Mail turn hyphens into dashes and break long lines.
  const cleaned = String(raw || "").replace(/\s+/g, "").toUpperCase().replace(/[\u2010-\u2015\u2212]/g, "-");
  const signed = /^NEXTUP-(FAST|ALL|TEAM)-([A-HJ-NP-Z2-9]{119})$/.exec(cleaned);
  if (signed) return (await isSigned(signed[1], signed[2])) ? "signed" : null;
  const old = /^FCPRO-([A-Z2-9]{4})-([A-Z2-9]{4})-([A-Z2-9]{4})$/.exec(cleaned);
  if (old) return old[3] === (await computeKeyCheck(KEY_SALT, old[1], old[2])) ? "old" : null;
  const suite = /^NEXTUP-(ALL|TEAM)-([A-Z2-9]{4})-([A-Z2-9]{4})-([A-Z2-9]{4})$/.exec(cleaned);
  if (suite) return suite[4] === (await computeKeyCheck(NEXTUP_SALT, suite[1], suite[2], suite[3])) ? "suite" : null;
  return null;
}

/** Only "signed" keys can be activated. Whoever activated another one before 0.6.3 keeps Pro. */
async function isValidProKey(raw) {
  return Boolean(await keyKind(raw));
}

function requirePro() {
  if (isPro) return true;
  showToast("Activate a FastChrome Pro key ($19 lifetime) to use this feature", false);
  document.getElementById("licenseInput").focus();
  return false;
}

function formatMb(mb) {
  if (typeof mb !== "number") return "-";
  return mb >= 1024 ? `${(mb / 1024).toFixed(2)} GB` : `${Math.round(mb)} MB`;
}

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const child of children) node.append(child);
  return node;
}

// ---------------------------------------------------------------- crypto backup

async function deriveAesKey(passphrase, salt) {
  const base = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(passphrase),
    "PBKDF2",
    false,
    ["deriveKey"]
  );
  return crypto.subtle.deriveKey(
    { name: "PBKDF2", salt, iterations: 250000, hash: "SHA-256" },
    base,
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt", "decrypt"]
  );
}

function toB64(bytes) {
  return btoa(String.fromCharCode(...bytes));
}

function fromB64(str) {
  return Uint8Array.from(atob(str), (c) => c.charCodeAt(0));
}

async function exportEncryptedBackup() {
  if (!requirePro()) return;
  const pass = prompt("Enter a passphrase to encrypt your FastChrome Pro backup (AES-256-GCM):");
  if (!pass || pass.length < 4) {
    showToast("Passphrase must be at least 4 characters", false);
    return;
  }
  const { proWorkspaces = [], userConfig = {} } = await chrome.storage.local.get(["proWorkspaces", "userConfig"]);
  const payload = JSON.stringify({ version: 1, exportedAt: Date.now(), proWorkspaces, userConfig });
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const key = await deriveAesKey(pass, salt);
  const cipher = new Uint8Array(
    await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, new TextEncoder().encode(payload))
  );
  const envelope = JSON.stringify({
    format: "fastchrome-pro-backup-v1",
    kdf: "PBKDF2-SHA256-250000",
    cipher: "AES-256-GCM",
    salt: toB64(salt),
    iv: toB64(iv),
    data: toB64(cipher),
  }, null, 2);
  const blob = new Blob([envelope], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `fastchrome-workspaces-${new Date().toISOString().slice(0, 10)}.fcpro`;
  a.click();
  URL.revokeObjectURL(url);
  showToast("Encrypted .fcpro backup downloaded");
}

async function importEncryptedBackup(file) {
  if (!requirePro() || !file) return;
  const pass = prompt("Enter the passphrase for this .fcpro backup:");
  if (!pass) return;
  try {
    const env = JSON.parse(await file.text());
    const key = await deriveAesKey(pass, fromB64(env.salt));
    const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv: fromB64(env.iv) }, key, fromB64(env.data));
    const parsed = JSON.parse(new TextDecoder().decode(plain));
    const { proWorkspaces = [] } = await chrome.storage.local.get("proWorkspaces");
    const byId = new Map(proWorkspaces.map((w) => [w.id, w]));
    for (const w of parsed.proWorkspaces || []) byId.set(w.id, w);
    await chrome.storage.local.set({ proWorkspaces: [...byId.values()] });
    if (parsed.userConfig) {
      await chrome.runtime.sendMessage({ type: "UPDATE_CONFIG", config: parsed.userConfig });
    }
    showToast(`Imported ${(parsed.proWorkspaces || []).length} workspace(s)`);
    await refreshAll();
  } catch (_) {
    showToast("Wrong passphrase or invalid .fcpro file", false);
  }
}

// ---------------------------------------------------------------- workspaces

async function saveCurrentWorkspace() {
  if (!requirePro()) return;
  const nameInput = document.getElementById("wsName");
  const name = nameInput.value.trim() || `Workspace ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
  const closeAfter = document.getElementById("wsHibernate").checked;
  const tabs = await chrome.tabs.query({ currentWindow: true });
  const saveable = tabs.filter((t) => t.url && /^https?:/.test(t.url));
  if (!saveable.length) {
    showToast("No web tabs in this window to save", false);
    return;
  }
  const ws = {
    id: crypto.randomUUID(),
    name,
    createdAt: Date.now(),
    tabs: saveable.map((t) => ({ url: t.url, title: t.title || t.url, pinned: Boolean(t.pinned) })),
  };
  const { proWorkspaces = [] } = await chrome.storage.local.get("proWorkspaces");
  proWorkspaces.unshift(ws);
  await chrome.storage.local.set({ proWorkspaces });
  nameInput.value = "";
  if (closeAfter) {
    const ids = saveable.map((t) => t.id);
    await chrome.tabs.remove(ids).catch(() => {});
  }
  showToast(`Saved "${name}" (${saveable.length} tabs)`);
  await refreshAll();
}

async function restoreWorkspace(ws, asleep) {
  if (!requirePro()) return;
  const created = [];
  for (const t of ws.tabs) {
    try {
      const tab = await chrome.tabs.create({ url: t.url, active: false, pinned: Boolean(t.pinned) });
      created.push(tab.id);
    } catch (_) {}
  }
  if (asleep && created.length) {
    // Discard once Chromium commits the tab URL so restoring 40 tabs uses ~0 MB RAM
    setTimeout(async () => {
      for (const id of created) {
        try {
          const tab = await chrome.tabs.get(id);
          if (!tab.active && !tab.discarded) await chrome.tabs.discard(id);
        } catch (_) {}
      }
      refreshAll();
    }, 1500);
  }
  showToast(`Restored "${ws.name}" (${created.length} tabs${asleep ? ", sleeping" : ""})`);
  await refreshAll();
}

async function deleteWorkspace(id) {
  if (!requirePro()) return;
  const { proWorkspaces = [] } = await chrome.storage.local.get("proWorkspaces");
  await chrome.storage.local.set({ proWorkspaces: proWorkspaces.filter((w) => w.id !== id) });
  showToast("Workspace deleted");
  await refreshAll();
}

// ---------------------------------------------------------------- rendering

async function refreshLicenseUi() {
  const { proLicense } = await chrome.storage.local.get("proLicense");
  isPro = Boolean(proLicense && (await isValidProKey(proLicense)));
  const badge = document.getElementById("proBadge");
  const banner = document.getElementById("unlockBanner");
  if (isPro) {
    badge.textContent = "Pro Active";
    badge.classList.add("active");
    banner.style.display = "none";
  } else {
    badge.textContent = "Free Preview";
    badge.classList.remove("active");
    banner.style.display = "flex";
  }
}

async function refreshAll() {
  await refreshLicenseUi();
  const [st, stats, tabs, stored] = await Promise.all([
    chrome.runtime.sendMessage({ type: "GET_STATUS" }),
    chrome.runtime.sendMessage({ type: "GET_STATS" }),
    chrome.tabs.query({}),
    chrome.storage.local.get("proWorkspaces"),
  ]);

  document.getElementById("statRam").textContent = formatMb(stats?.physMb);
  document.getElementById("statProcs").textContent = stats?.processes ?? "-";
  document.getElementById("statAwake").textContent = st?.activeTabs ?? "-";
  document.getElementById("statSleeping").textContent = st?.hibernatedTabs ?? "-";

  // Process memory breakdown
  const procList = document.getElementById("procList");
  procList.textContent = "";
  const breakdown = stats?.breakdown || [];
  const maxMb = Math.max(1, ...breakdown.map((p) => p.mb || 0));
  if (!breakdown.length) {
    procList.append(el("div", { class: "muted-empty", text: "Live kernel stats available when launched via FastChrome.app." }));
  } else {
    for (const p of breakdown.slice(0, 8)) {
      const pct = Math.max(4, Math.round((p.mb / maxMb) * 100));
      procList.append(
        el("div", { class: "bar-row" }, [
          el("span", { text: `${p.role === "browser" ? "Browser" : "PID " + p.pid}` }),
          el("div", { class: "bar-track" }, [el("div", { class: "bar-fill", style: `width:${pct}%` })]),
          el("span", { style: "text-align:right;font-weight:700;", text: `${p.mb} MB` }),
        ])
      );
    }
  }

  // Workspaces
  const wsList = document.getElementById("wsList");
  wsList.textContent = "";
  const workspaces = stored.proWorkspaces || [];
  if (!workspaces.length) {
    wsList.append(el("div", { class: "muted-empty", text: "No saved workspaces yet. Save your current window above to free RAM immediately." }));
  } else {
    for (const ws of workspaces) {
      wsList.append(
        el("div", { class: "item" }, [
          el("div", {}, [
            el("div", { class: "item-title", text: ws.name }),
            el("div", { class: "item-meta", text: `${ws.tabs.length} tabs · Saved ${new Date(ws.createdAt).toLocaleDateString()}` }),
          ]),
          el("div", { class: "actions" }, [
            el("button", { class: "btn btn-fire btn-sm", text: "Restore Asleep", onclick: () => restoreWorkspace(ws, true) }),
            el("button", { class: "btn btn-sm", text: "Awake", onclick: () => restoreWorkspace(ws, false) }),
            el("button", { class: "btn btn-sm", text: "Delete", onclick: () => deleteWorkspace(ws.id) }),
          ]),
        ])
      );
    }
  }

  // Domains
  const domains = new Map();
  let dupes = 0;
  const seenUrls = new Set();
  for (const t of tabs) {
    if (!t.url || !/^https?:/.test(t.url)) continue;
    if (seenUrls.has(t.url)) dupes += 1;
    else seenUrls.add(t.url);
    const host = new URL(t.url).hostname;
    const entry = domains.get(host) || { host, awake: 0, sleeping: 0 };
    if (t.discarded) entry.sleeping += 1;
    else entry.awake += 1;
    domains.set(host, entry);
  }
  document.getElementById("dedupeBtn").textContent = dupes > 0 ? `Clean ${dupes} Duplicate${dupes === 1 ? "" : "s"}` : "No Duplicates";
  const domainList = document.getElementById("domainList");
  domainList.textContent = "";
  const sortedDomains = [...domains.values()].sort((a, b) => b.awake - a.awake || b.sleeping - a.sleeping);
  if (!sortedDomains.length) {
    domainList.append(el("div", { class: "muted-empty", text: "No web tabs currently open." }));
  } else {
    for (const d of sortedDomains.slice(0, 12)) {
      domainList.append(
        el("div", { class: "item" }, [
          el("div", {}, [
            el("div", { class: "item-title", text: d.host }),
            el("div", { class: "item-meta", text: `${d.awake} awake · ${d.sleeping} sleeping` }),
          ]),
          el("div", { class: "actions" }, [
            d.awake > 0
              ? el("button", {
                  class: "btn btn-sm",
                  text: "Sleep Domain",
                  onclick: async () => {
                    if (!requirePro()) return;
                    const res = await chrome.runtime.sendMessage({ type: "SLEEP_DOMAIN", host: d.host });
                    showToast(`Slept ${res?.discarded || 0} tab(s) on ${d.host}`);
                    await refreshAll();
                  },
                })
              : el("span", { class: "tag", text: "All asleep" }),
          ]),
        ])
      );
    }
  }

  // Fast-sleep hosts
  const fastList = document.getElementById("fastHostList");
  fastList.textContent = "";
  const fastHosts = st?.config?.fastSleepHosts || [];
  if (!fastHosts.length) {
    fastList.append(el("div", { class: "muted-empty", text: "No custom fast-sleep domains yet." }));
  } else {
    for (const h of fastHosts) {
      fastList.append(
        el("div", { class: "item" }, [
          el("span", { class: "item-title", text: h }),
          el("button", {
            class: "btn btn-sm",
            text: "Remove",
            onclick: async () => {
              if (!requirePro()) return;
              const next = fastHosts.filter((x) => x !== h);
              await chrome.runtime.sendMessage({ type: "UPDATE_CONFIG", config: { fastSleepHosts: next } });
              showToast(`Removed ${h}`);
              await refreshAll();
            },
          }),
        ])
      );
    }
  }

  // Custom tuning inputs
  if (st?.config) {
    document.getElementById("tHot").value = st.config.hotTabLimit;
    document.getElementById("tGrace").value = st.config.graceSeconds;
    document.getElementById("tIdle").value = st.config.idleDiscardSeconds;
    document.getElementById("tBudget").value = st.config.ramBudgetMb;
  }
}

// ---------------------------------------------------------------- handlers

document.getElementById("activateBtn").addEventListener("click", async () => {
  const raw = document.getElementById("licenseInput").value.replace(/\s+/g, "").toUpperCase();
  const kind = await keyKind(raw);
  if (kind && kind !== "signed") {
    showToast("Our keys have changed. Your new one is free: open faalbane.github.io/fastchrome/pro.html and look for \"Already paid?\"", false);
  } else if (kind) {
    await chrome.storage.local.set({ proLicense: raw });
    showToast("FastChrome Pro activated! Thank you for supporting FastChrome.");
    await refreshAll();
  } else {
    showToast("That key does not work. Check that you copied all of it.", false);
  }
});

document.getElementById("saveWsBtn").addEventListener("click", saveCurrentWorkspace);
document.getElementById("refreshBtn").addEventListener("click", refreshAll);

document.getElementById("dedupeBtn").addEventListener("click", async () => {
  if (!requirePro()) return;
  const res = await chrome.runtime.sendMessage({ type: "DEDUPE_TABS" });
  showToast(res?.closed ? `Closed ${res.closed} duplicate tab(s)` : "No duplicate tabs found");
  await refreshAll();
});

document.getElementById("addFastHostBtn").addEventListener("click", async () => {
  if (!requirePro()) return;
  const input = document.getElementById("fastHostInput");
  const host = input.value.trim().toLowerCase().replace(/^https?:\/\//, "").split("/")[0];
  if (!host || !host.includes(".")) {
    showToast("Enter a valid domain like x.com", false);
    return;
  }
  const st = await chrome.runtime.sendMessage({ type: "GET_STATUS" });
  const list = [...new Set([...(st?.config?.fastSleepHosts || []), host])];
  await chrome.runtime.sendMessage({ type: "UPDATE_CONFIG", config: { fastSleepHosts: list } });
  input.value = "";
  showToast(`Added ${host} to 10s fast-sleep list`);
  await refreshAll();
});

document.getElementById("saveTuningBtn").addEventListener("click", async () => {
  if (!requirePro()) return;
  const hotTabLimit = Math.max(1, Math.min(20, Number(document.getElementById("tHot").value) || 2));
  const graceSeconds = Math.max(5, Math.min(600, Number(document.getElementById("tGrace").value) || 20));
  const idleDiscardSeconds = Math.max(15, Math.min(3600, Number(document.getElementById("tIdle").value) || 60));
  const ramBudgetMb = Math.max(512, Math.min(8192, Number(document.getElementById("tBudget").value) || 1536));
  await chrome.runtime.sendMessage({
    type: "UPDATE_CONFIG",
    config: { hotTabLimit, graceSeconds, idleDiscardSeconds, ramBudgetMb },
  });
  showToast("Custom sleep limits applied");
  await refreshAll();
});

document.getElementById("exportBtn").addEventListener("click", exportEncryptedBackup);
document.getElementById("importBtn").addEventListener("click", () => {
  if (!requirePro()) return;
  document.getElementById("importFile").click();
});
document.getElementById("importFile").addEventListener("change", (e) => {
  importEncryptedBackup(e.target.files?.[0]);
  e.target.value = "";
});

refreshAll();
