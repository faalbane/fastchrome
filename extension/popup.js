const PRESETS = {
  max: { hotTabLimit: 4, idleDiscardSeconds: 30, label: "MAX SPEED" },
  ultra: { hotTabLimit: 2, idleDiscardSeconds: 15, label: "ULTRA RAM" },
  multitask: { hotTabLimit: 8, idleDiscardSeconds: 180, label: "MULTITASK" },
};

function detectPreset(cfg) {
  if (cfg.hotTabLimit <= 2) return "ultra";
  if (cfg.hotTabLimit >= 7) return "multitask";
  return "max";
}

async function refresh() {
  const st = await chrome.runtime.sendMessage({ type: "GET_STATUS" });
  if (!st) return;
  document.getElementById("hotCount").textContent = st.activeTabs;
  document.getElementById("hibCount").textContent = st.hibernatedTabs;
  document.getElementById("hotLimit").value = st.config.hotTabLimit;
  document.getElementById("idleSec").value = st.config.idleDiscardSeconds;
  document.getElementById("blockerToggle").checked = Boolean(st.config.turboBlocker);
  document.getElementById("footerStats").textContent =
    `Total hibernations this session: ${st.totalDiscards}`;

  const activePreset = detectPreset(st.config);
  document.getElementById("statusPill").textContent = st.config.enabled
    ? PRESETS[activePreset].label
    : "PAUSED";
  document.querySelectorAll(".mode-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.preset === activePreset);
  });

  const settingsBtn = document.getElementById("settingsBtn");
  if (st.config.settingsUrl) {
    settingsBtn.style.display = "block";
    settingsBtn.dataset.url = st.config.settingsUrl;
  } else {
    settingsBtn.style.display = "none";
  }

  const wlBtn = document.getElementById("whitelistBtn");
  if (!st.currentHost) {
    wlBtn.style.display = "none";
  } else {
    wlBtn.style.display = "block";
    const listed = (st.config.whitelist || []).includes(st.currentHost);
    wlBtn.textContent = listed
      ? `Allow Hibernating ${st.currentHost}`
      : `Keep ${st.currentHost} Awake`;
    wlBtn.dataset.host = st.currentHost;
  }
}

document.querySelectorAll(".mode-btn").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const p = PRESETS[btn.dataset.preset];
    if (!p) return;
    await chrome.runtime.sendMessage({
      type: "UPDATE_CONFIG",
      config: { hotTabLimit: p.hotTabLimit, idleDiscardSeconds: p.idleDiscardSeconds, enabled: true },
    });
    await refresh();
  });
});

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

document.getElementById("blockerToggle").addEventListener("change", async (e) => {
  await chrome.runtime.sendMessage({
    type: "UPDATE_CONFIG",
    config: { turboBlocker: e.target.checked },
  });
  await refresh();
});

document.getElementById("hotLimit").addEventListener("change", async (e) => {
  const val = Math.max(1, parseInt(e.target.value, 10) || 4);
  await chrome.runtime.sendMessage({ type: "UPDATE_CONFIG", config: { hotTabLimit: val } });
  await refresh();
});

document.getElementById("idleSec").addEventListener("change", async (e) => {
  const val = Math.max(10, parseInt(e.target.value, 10) || 30);
  await chrome.runtime.sendMessage({ type: "UPDATE_CONFIG", config: { idleDiscardSeconds: val } });
  await refresh();
});

document.getElementById("settingsBtn").addEventListener("click", async (e) => {
  const url = e.currentTarget.dataset.url;
  if (url) {
    await chrome.tabs.create({ url });
    window.close();
  }
});

refresh();
