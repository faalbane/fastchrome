const $ = (id) => document.getElementById(id);

async function ask(message) {
  const reply = await chrome.runtime.sendNativeMessage("dev.fastchrome.host", message);
  if (reply.error) throw new Error(reply.error);
  return reply;
}

function show(text, isError = false) {
  $("status").textContent = text;
  $("status").classList.toggle("error", isError);
}

function setBusy(busy) {
  for (const el of document.querySelectorAll("button, input")) el.disabled = busy;
}

// Runs a change that ends in a restart. The page goes away on success, so stay busy.
async function change(message, working, done) {
  setBusy(true);
  show(working);
  try {
    show(done(await ask(message)));
  } catch (err) {
    show(err.message, true);
    setBusy(false);
    return false;
  }
  return true;
}

function lastActive(seconds) {
  if (!seconds) return "";
  const days = Math.round((seconds - Date.now() / 1000) / 86400);
  return `last used ${new Intl.RelativeTimeFormat("en", { numeric: "auto" }).format(days, "day")}`;
}

// Profile names come from another browser's files: only ever insert them as text.
function profileRow(p) {
  const row = document.createElement("div");
  row.className = "profile";
  const info = document.createElement("div");
  const title = document.createElement("strong");
  title.textContent = `${p.browserName}: ${p.name}`;
  const details = document.createElement("span");
  details.textContent = [p.user, lastActive(p.lastActive)].filter(Boolean).join(" · ");
  info.append(title, details);

  const button = document.createElement("button");
  button.textContent = "Import and restart";
  button.addEventListener("click", async () => {
    // The helper finds this window's profile by looking for the value in its files.
    const nonce = crypto.randomUUID();
    await chrome.storage.local.set({ importNonce: nonce });
    const cookies = $("cookies").checked && p.hasCookies;
    change(
      { cmd: "import", browser: p.browser, profile: p.profile, cookies, nonce },
      cookies ? "Copying… Choose Allow when macOS asks for your keychain." : "Copying…",
      ({ imported }) => `Copied ${imported.join(", ")}. Restarting…`
    );
  });
  row.append(info, button);
  return row;
}

$("theme").addEventListener("change", async (e) => {
  const on = e.target.checked;
  if (!(await change({ cmd: "theme", on }, "Switching theme…", () => "Restarting…"))) e.target.checked = !on;
});

(async () => {
  try {
    const { profiles, flamesTheme } = await ask({ cmd: "profiles" });
    $("theme").checked = flamesTheme;
    if (profiles.length) $("profiles").replaceChildren(...profiles.map(profileRow));
    else $("profiles").textContent = "No other Chromium-based browser found on this computer.";
  } catch (err) {
    $("profiles").textContent = "";
    show(`Could not reach FastChrome's helper: ${err.message}`, true);
  }
})();
