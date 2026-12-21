async function refresh() {
  const st = await chrome.runtime.sendMessage({ type: "GET_STATUS" });
  if (!st) return;
  document.getElementById("hotCount").textContent = st.activeTabs;
  document.getElementById("hibCount").textContent = st.hibernatedTabs;
  document.getElementById("blockerToggle").checked = Boolean(st.config.turboBlocker);
  document.getElementById("footerStats").textContent =
    `Tabs put to sleep this session: ${st.totalDiscards}`;
  document.getElementById("statusPill").textContent = st.config.enabled ? "AUTO TURBO" : "PAUSED";

  if (st.config.statsUrl) {
    fetch(st.config.statsUrl)
      .then((r) => r.json())
      .then((d) => {
        if (d && typeof d.phys_mb === "number") {
          document.getElementById("ramVal").textContent =
            d.phys_mb >= 1024 ? `${(d.phys_mb / 1024).toFixed(1)}G` : `${Math.round(d.phys_mb)}M`;
        }
      })
      .catch(() => {});
  }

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

document.getElementById("blockerToggle").addEventListener("change", async (e) => {
  await chrome.runtime.sendMessage({
    type: "UPDATE_CONFIG",
    config: { turboBlocker: e.target.checked },
  });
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
