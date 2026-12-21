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
  document.getElementById("statusPill").textContent = st.config.enabled ? "TURBO ON" : "PAUSED";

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
  const val = Math.max(1, parseInt(e.target.value, 10) || 5);
  await chrome.runtime.sendMessage({ type: "UPDATE_CONFIG", config: { hotTabLimit: val } });
  await refresh();
});

document.getElementById("idleSec").addEventListener("change", async (e) => {
  const val = Math.max(10, parseInt(e.target.value, 10) || 60);
  await chrome.runtime.sendMessage({ type: "UPDATE_CONFIG", config: { idleDiscardSeconds: val } });
  await refresh();
});

refresh();
