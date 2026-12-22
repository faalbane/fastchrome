const PRESETS = {
  max: { hotTabLimit: 2, graceSeconds: 20, idleDiscardSeconds: 60 },
  balanced: { hotTabLimit: 4, graceSeconds: 120, idleDiscardSeconds: 600 },
  relaxed: { hotTabLimit: 8, graceSeconds: 300, idleDiscardSeconds: 1800 },
};

function presetFor(cfg) {
  if (cfg.hotTabLimit <= 2) return "max";
  if (cfg.hotTabLimit <= 4) return "balanced";
  return "relaxed";
}

async function showRam() {
  const mb = await chrome.runtime.sendMessage({ type: "GET_RAM" });
  if (typeof mb !== "number") return;
  document.getElementById("ramVal").textContent = mb >= 1024 ? `${(mb / 1024).toFixed(1)}G` : `${mb}M`;
}

async function refresh() {
  const st = await chrome.runtime.sendMessage({ type: "GET_STATUS" });
  if (!st) return;
  document.getElementById("hotCount").textContent = st.activeTabs;
  document.getElementById("hibCount").textContent = st.hibernatedTabs;
  document.getElementById("blockerToggle").checked = Boolean(st.config.turboBlocker);
  document.getElementById("updateToggle").checked = Boolean(st.config.updateCheck);
  document.getElementById("sleepPreset").value = presetFor(st.config);
  const updateBtn = document.getElementById("updateBtn");
  updateBtn.hidden = !st.update;
  updateBtn.textContent = `Update to FastChrome ${st.update}`;
  document.getElementById("footerStats").textContent =
    `Tabs put to sleep this session: ${st.sleptThisSession}`;
  document.getElementById("statusPill").textContent = st.config.enabled ? "ON" : "PAUSED";
  const { proLicense } = await chrome.storage.local.get("proLicense");
  if (proLicense) {
    document.getElementById("proBtn").textContent = "🔥 Pro Workspaces & Inspector";
  }

  const wlBtn = document.getElementById("whitelistBtn");
  if (!st.currentHost) {
    wlBtn.style.display = "none";
  } else {
    wlBtn.style.display = "block";
    const listed = (st.config.whitelist || []).includes(st.currentHost);
    wlBtn.textContent = listed
      ? `Allow Sleeping ${st.currentHost}`
      : `Keep ${st.currentHost} Awake`;
    wlBtn.dataset.host = st.currentHost;
  }
}

document.getElementById("hibNow").addEventListener("click", async () => {
  await chrome.runtime.sendMessage({ type: "HIBERNATE_NOW" });
  await refresh();
});

document.getElementById("whitelistBtn").addEventListener("click", async (e) => {
  const host = e.currentTarget.dataset.host;
  if (!host) return;
  await chrome.runtime.sendMessage({ type: "TOGGLE_WHITELIST", host });
  await refresh();
});

document.getElementById("sleepPreset").addEventListener("change", async (e) => {
  const preset = PRESETS[e.target.value];
  if (!preset) return;
  await chrome.runtime.sendMessage({ type: "UPDATE_CONFIG", config: preset });
  await refresh();
});

document.getElementById("blockerToggle").addEventListener("change", async (e) => {
  await chrome.runtime.sendMessage({
    type: "UPDATE_CONFIG",
    config: { turboBlocker: e.target.checked },
  });
  await refresh();
});

document.getElementById("updateToggle").addEventListener("change", (e) =>
  chrome.runtime.sendMessage({ type: "UPDATE_CONFIG", config: { updateCheck: e.target.checked } })
);

document.getElementById("updateBtn").addEventListener("click", () =>
  chrome.tabs.create({ url: "https://github.com/faalbane/fastchrome/releases/latest" })
);

document.getElementById("proBtn").addEventListener("click", async () => {
  await chrome.tabs.create({ url: "pro.html" });
  window.close();
});

document.getElementById("settingsBtn").addEventListener("click", async () => {
  await chrome.tabs.create({ url: "welcome.html" });
  window.close();
});

refresh();
showRam();
