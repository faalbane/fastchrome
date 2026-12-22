//! Prepares a profile directory and hands the process over to Chromium.

use std::fs::{self, File};
use std::hash::{DefaultHasher, Hash, Hasher};
use std::io::Write;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt, PermissionsExt};
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::thread::sleep;
use std::time::{Duration, Instant};

use serde_json::{Value, json};

use crate::{Result, host, import, lock, memory};

/// How hard a profile works to save memory.
struct Level {
    name: &'static str,
    hot_tabs: u64,
    /// Tabs beyond `hot_tabs` sleep once they have been left for this long.
    grace_sec: u64,
    idle_sec: u64,
    /// Memory budget as a fraction of the machine's RAM.
    ram_share: u64,
}

const LEVELS: [Level; 3] = [
    Level { name: "max", hot_tabs: 2, grace_sec: 20, idle_sec: 60, ram_share: 16 },
    Level { name: "turbo", hot_tabs: 4, grace_sec: 120, idle_sec: 600, ram_share: 8 },
    Level { name: "ultra", hot_tabs: 1, grace_sec: 8, idle_sec: 30, ram_share: 16 },
];
const MIN_BUDGET_MB: u64 = 768;

/// These are privacy and first-run choices, not speed flags: none of the 30 "speed" flags earlier
/// versions passed made anything measurably faster, and some made new tabs slower. Add one only
/// with a win from benchmarks/ablate.py.
const FLAGS: [&str; 10] = [
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-background-networking",
    "--disable-component-update",
    "--disable-sync",
    "--disable-breakpad",
    "--disable-default-apps",
    "--metrics-recording-only",
    "--no-pings",
    // Only "Gemini in Chrome", which cannot work in this engine: its addresses are blanked out. It
    // started a 15 MB process on every launch.
    "--disable-component-extensions-with-background-pages",
];
/// OptimizationHints, MediaRouter: background traffic to Google and to the local network.
/// WebUIOmnibox*: draws the address bar's suggestions with a hidden web page (16 MB, always there)
/// instead of the built-in list.
const DISABLED_FEATURES: &str =
    "OptimizationHints,MediaRouter,WebUIOmniboxPopup,WebUIOmniboxAimPopup,WebUIOmniboxFullPopup";
/// Keep three pages per tab for the Back button instead of six. A page that was kept is back at once.
/// One costs between 6 MB, for an article, and 44 MB, for a heavy web app.
const ENABLED_FEATURES: &str = "BackForwardCacheSize:cache_size/3";

const ENGINE_FILES: &[(&str, &[u8])] = &[
    ("manifest.json", include_bytes!("../extension/manifest.json")),
    ("background.js", include_bytes!("../extension/background.js")),
    ("popup.html", include_bytes!("../extension/popup.html")),
    ("popup.js", include_bytes!("../extension/popup.js")),
    ("pro.html", include_bytes!("../extension/pro.html")),
    ("pro.js", include_bytes!("../extension/pro.js")),
    ("welcome.html", include_bytes!("../extension/welcome.html")),
    ("welcome.js", include_bytes!("../extension/welcome.js")),
    ("turbo_rules.json", include_bytes!("../extension/turbo_rules.json")),
    ("icons/icon16.png", include_bytes!("../extension/icons/icon16.png")),
    ("icons/icon32.png", include_bytes!("../extension/icons/icon32.png")),
    ("icons/icon48.png", include_bytes!("../extension/icons/icon48.png")),
    ("icons/icon128.png", include_bytes!("../extension/icons/icon128.png")),
];
/// The pictures are narrow tiles on purpose: Chromium keeps several decoded copies of the frame, and a
/// 1920 px wide one costs 18 MB of memory.
const THEME_FILES: &[(&str, &[u8])] = &[
    ("manifest.json", include_bytes!("../theme/manifest.json")),
    ("images/frame.png", include_bytes!("../theme/images/frame.png")),
    ("images/ntp.png", include_bytes!("../theme/images/ntp.png")),
];

/// Follows from the `key` in theme/manifest.json.
pub const THEME_ID: &str = "mdjkcnkoniemcopcoieigkbhachncnfk";
const NO_THEME_MARKER: &str = ".fastchrome_no_theme";
const THEME_APPLIED_MARKER: &str = ".fastchrome_theme_applied";
const WELCOMED_MARKER: &str = ".fastchrome_onboarded";
const PREFS_MARKER: &str = ".fastchrome_prefs_v2";
const PINNED_MARKER: &str = ".fastchrome_pinned_v1";

struct Options {
    level: &'static Level,
    profile_dir: Option<PathBuf>,
    binary: Option<PathBuf>,
    hot_tabs: Option<u64>,
    idle_sec: Option<u64>,
    ram_limit: Option<u64>,
    blocker: bool,
    engine: bool,
    theme: bool,
    onboarding: bool,
    consolidate_sites: bool,
    print_command: bool,
    /// URLs and Chromium's own flags, in order.
    passthrough: Vec<String>,
    /// What came after "--": never a flag, whatever it looks like.
    urls: Vec<String>,
    /// Everything except URLs: what a relaunch has to repeat.
    flags: Vec<String>,
}

fn parse(args: &[String]) -> Result<Options> {
    let mut o = Options {
        level: &LEVELS[0],
        profile_dir: None,
        binary: None,
        hot_tabs: None,
        idle_sec: None,
        ram_limit: None,
        blocker: true,
        engine: true,
        theme: true,
        onboarding: true,
        consolidate_sites: false,
        print_command: false,
        passthrough: vec![],
        urls: vec![],
        flags: vec![],
    };
    let mut level_given = false;
    let mut it = args.iter();
    while let Some(arg) = it.next() {
        if arg == "--" {
            o.urls = it.cloned().collect();
            break;
        }
        // LaunchServices may add a process serial number. Our own flags come back when Chromium
        // restarts itself, for example from chrome://flags, with the command line we gave it.
        if arg.starts_with("-psn_") || FLAGS.contains(&arg.as_str()) {
            continue;
        }
        if let Some(dir) = arg.strip_prefix("--user-data-dir=") {
            let dir = std::path::absolute(expand_home(dir))?;
            o.flags.extend(["--profile-dir".into(), dir.display().to_string()]);
            o.profile_dir = Some(dir);
            continue;
        }
        if arg.starts_with('-') {
            o.flags.push(arg.clone());
        }
        let mut value = || -> Result<String> {
            let mut v = it.next().ok_or_else(|| format!("{arg} needs a value"))?.clone();
            // Absolute, because a relaunch starts in another folder.
            if ["--profile-dir", "--binary"].contains(&arg.as_str()) {
                v = std::path::absolute(expand_home(&v))?.display().to_string();
            }
            o.flags.push(v.clone());
            Ok(v)
        };
        let number = |v: String| v.parse::<u64>().map_err(|_| format!("{arg} needs a whole number, got {v:?}"));
        match arg.as_str() {
            "--profile" => {
                let name = value()?;
                o.level = LEVELS.iter().find(|l| l.name == name).ok_or("--profile must be max, turbo or ultra")?;
                level_given = true;
            }
            "--profile-dir" => o.profile_dir = Some(value()?.into()),
            "--binary" => o.binary = Some(value()?.into()),
            "--hot-tabs" => o.hot_tabs = Some(number(value()?)?),
            "--idle-sec" => o.idle_sec = Some(number(value()?)?),
            "--ram-limit" => o.ram_limit = Some(number(value()?)?),
            "--no-blocker" => o.blocker = false,
            "--no-extension" => o.engine = false,
            "--no-theme" => o.theme = false,
            "--no-onboarding" => o.onboarding = false,
            "--consolidate-sites" => o.consolidate_sites = true,
            "--print-command" => o.print_command = true,
            _ => o.passthrough.push(arg.clone()),
        }
    }
    if !level_given {
        let by_dir = |l: &&Level| o.profile_dir.as_ref() == Some(&default_profile_dir(l.name));
        o.level = LEVELS.iter().find(by_dir).unwrap_or(o.level);
    }
    Ok(o)
}

pub fn home() -> PathBuf {
    std::env::var_os("HOME").map(PathBuf::from).unwrap_or_else(|| "/".into())
}

fn expand_home(path: &str) -> PathBuf {
    path.strip_prefix("~/").map(|rest| home().join(rest)).unwrap_or_else(|| path.into())
}

pub fn default_profile_dir(level: &str) -> PathBuf {
    home().join(".fastchrome/profiles").join(level)
}

pub fn run(args: &[String]) -> Result<()> {
    let opts = parse(args)?;
    let engine = find_engine(opts.binary.as_deref())?;
    let dir = opts.profile_dir.clone().unwrap_or_else(|| default_profile_dir(opts.level.name));

    // If this profile is already open, Chromium passes our URLs to the running window and exits.
    // Its files are in use, so leave them alone.
    let lock = if opts.print_command { None } else { claim(&dir)? };
    if lock.is_some() {
        prepare(&dir, &opts)?;
    }
    let argv = chromium_args(&dir, &opts);
    if opts.print_command {
        let full: Vec<String> = std::iter::once(engine.display().to_string()).chain(argv).collect();
        println!("{}", json!(full));
        return Ok(());
    }
    if let Some(lock) = &lock {
        if opts.theme {
            write_file(&dir.join(THEME_APPLIED_MARKER), b"")?;
        }
        lock::keep_across_exec(lock)?;
    }
    let err = Command::new(&engine)
        .args(argv)
        .env(host::ENV_PROFILE_DIR, &dir)
        .env(host::ENV_FLAGS, json!(opts.flags).to_string())
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .exec();
    Err(format!("could not start {}: {err}", engine.display()).into())
}

/// Takes the profile for this process, or returns `None` if a browser has it open. In between, while
/// another launch or an import is preparing it or a browser is still quitting, waits.
fn claim(dir: &Path) -> Result<Option<File>> {
    create_private_dir(dir)?;
    let deadline = Instant::now() + Duration::from_secs(60);
    loop {
        if browser_is_open(dir) {
            return Ok(None);
        }
        if let Some(lock) = lock::try_lock(dir, lock::PROFILE)? {
            return Ok(Some(lock));
        }
        if Instant::now() > deadline {
            return Err(format!("another program is still using {}", dir.display()).into());
        }
        sleep(Duration::from_millis(30));
    }
}

fn chromium_args(dir: &Path, opts: &Options) -> Vec<String> {
    let mut argv = vec![format!("--user-data-dir={}", dir.display())];
    argv.extend(FLAGS.map(String::from));
    if opts.consolidate_sites {
        argv.push("--process-per-site".into());
    }
    let mut extensions = vec![];
    if opts.engine {
        extensions.push(engine_dir(dir));
    }
    if opts.theme && theme_wanted(dir) {
        extensions.push(theme_dir(dir));
    }
    let mut extensions: Vec<String> = extensions.iter().map(|p| p.display().to_string()).collect();

    // Chromium honours only the last of each of these lists, so merge the user's into ours.
    let mut enabled = vec![ENABLED_FEATURES.to_string()];
    let mut disabled: Vec<String> = DISABLED_FEATURES.split(',').map(String::from).collect();
    let mut rest = vec![];
    let ours = [engine_dir(dir), theme_dir(dir)].map(|p| p.display().to_string());
    let merge = |list: &mut Vec<String>, more: &str| {
        for item in more.split(',').filter(|i| !i.is_empty()) {
            if !list.iter().any(|have| have == item) {
                list.push(item.to_string());
            }
        }
    };
    let name = |feature: &str| feature.split([':', '<']).next().unwrap_or_default().to_string();
    for arg in &opts.passthrough {
        if let Some(f) = arg.strip_prefix("--enable-features=") {
            for list in [&mut enabled, &mut disabled] {
                list.retain(|ours| !f.split(',').any(|theirs| name(theirs) == name(ours))); // the user knows better
            }
            merge(&mut enabled, f);
        } else if let Some(f) = arg.strip_prefix("--disable-features=") {
            merge(&mut disabled, f);
        } else if let Some(f) = arg.strip_prefix("--load-extension=") {
            // Whether ours load was decided above; Chromium repeats them when it restarts itself.
            let theirs: Vec<&str> = f.split(',').filter(|p| !ours.iter().any(|o| o == p)).collect();
            merge(&mut extensions, &theirs.join(","));
        } else {
            rest.push(arg.clone());
        }
    }
    for (flag, list) in
        [("--load-extension", extensions), ("--enable-features", enabled), ("--disable-features", disabled)]
    {
        if !list.is_empty() {
            argv.push(format!("{flag}={}", list.join(",")));
        }
    }
    argv.extend(rest);
    if !opts.urls.is_empty() {
        argv.push("--".into());
        argv.extend(opts.urls.iter().cloned());
    }
    argv
}

/// Explicit path, then the Chromium inside our own app bundle, then a system install.
fn find_engine(explicit: Option<&Path>) -> Result<PathBuf> {
    if let Some(path) =
        explicit.map(Path::to_path_buf).or_else(|| std::env::var_os("FASTCHROME_CHROMIUM_BIN").map(Into::into))
    {
        return if path.is_file() { Ok(path) } else { Err(format!("no Chromium at {}", path.display()).into()) };
    }
    let mut candidates = vec![];
    if cfg!(target_os = "macos") {
        candidates.push(own_exe()?.with_file_name("Chromium"));
        candidates.push("/Applications/Chromium.app/Contents/MacOS/Chromium".into());
        candidates.push(home().join("Applications/Chromium.app/Contents/MacOS/Chromium"));
    } else if let Some(path) = std::env::var_os("PATH") {
        for name in ["ungoogled-chromium", "chromium", "chromium-browser"] {
            candidates.extend(std::env::split_paths(&path).map(|d| d.join(name)));
        }
    }
    candidates.into_iter().find(|p| p.is_file()).ok_or_else(|| {
        let hint = if cfg!(target_os = "macos") {
            "brew install --cask ungoogled-chromium"
        } else {
            "install the chromium package"
        };
        format!("Chromium was not found. Try: {hint}").into()
    })
}

/// Our real path, with symlinks such as Homebrew's /opt/homebrew/bin/fastchrome resolved.
pub fn own_exe() -> Result<PathBuf> {
    Ok(std::env::current_exe()?.canonicalize()?)
}

/// Whether anything is using this profile, including one that is still starting or quitting.
pub fn is_running(dir: &Path) -> bool {
    dir.is_dir() && (browser_is_open(dir) || !matches!(lock::try_lock(dir, lock::PROFILE), Ok(Some(_))))
}

/// Whether a browser is ready to take URLs for this profile. Chromium keeps a `SingletonLock` symlink
/// pointing at "<hostname>-<pid>" while it runs.
pub fn browser_is_open(dir: &Path) -> bool {
    fs::read_link(dir.join("SingletonLock"))
        .ok()
        .and_then(|target| target.to_str()?.rsplit_once('-')?.1.parse().ok())
        .is_some_and(host::is_alive)
}

// ---------------------------------------------------------------- profile files

fn engine_dir(dir: &Path) -> PathBuf {
    dir.join("FastChromeEngine")
}

fn theme_dir(dir: &Path) -> PathBuf {
    dir.join("FastChromeTheme")
}

/// Loading the theme makes it the current one, so stop as soon as the user has picked another.
pub fn theme_wanted(dir: &Path) -> bool {
    if dir.join(NO_THEME_MARKER).exists() {
        return false;
    }
    let current = read_json(&dir.join("Default/Preferences"));
    let current = current.as_ref().and_then(|p| p.pointer("/extensions/theme/id")).and_then(Value::as_str);
    let applied = fs::metadata(dir.join(THEME_APPLIED_MARKER)).and_then(|m| m.modified());
    match (applied, current) {
        (Err(_), _) => true, // not loaded yet, or just switched back on
        (_, Some(id)) => id == THEME_ID,
        // Chromium takes up to ten seconds to write down that it has a new theme.
        (Ok(when), None) => when.elapsed().is_ok_and(|age| age < Duration::from_secs(20)),
    }
}

pub fn set_theme_wanted(dir: &Path, on: bool) -> Result<()> {
    let _ = fs::remove_file(dir.join(THEME_APPLIED_MARKER));
    let _ = fs::remove_file(dir.join(NO_THEME_MARKER));
    if on { Ok(()) } else { write_file(&dir.join(NO_THEME_MARKER), b"") }
}

/// Chromium keeps running the background script it has already seen, whatever the file says now,
/// unless both its name and the extension's version are new. So both follow from its contents.
fn install_engine(dir: &Path) -> Result<()> {
    const WORKER: &str = "background.js";
    let file = |wanted: &str| ENGINE_FILES.iter().find(|(name, _)| *name == wanted).expect("embedded above").1;
    let mut hasher = DefaultHasher::new();
    file(WORKER).hash(&mut hasher);
    let hash = hasher.finish();
    let worker = format!("background-{hash:016x}.js");

    let mut manifest: Value = serde_json::from_slice(file("manifest.json"))?;
    let version = manifest["version"].as_str().unwrap_or_default().to_string();
    manifest["version"] = json!(format!("{version}.{}", hash % 65536)); // the largest Chromium takes
    manifest["version_name"] = json!(version);
    manifest["background"]["service_worker"] = json!(worker);

    for (name, bytes) in ENGINE_FILES {
        match *name {
            "manifest.json" => write_file(&dir.join(name), serde_json::to_string_pretty(&manifest)?.as_bytes())?,
            WORKER => write_file(&dir.join(&worker), bytes)?,
            _ => write_file(&dir.join(name), bytes)?,
        }
    }
    for entry in fs::read_dir(dir)?.flatten() {
        let name = entry.file_name();
        let name = name.to_string_lossy();
        if name.starts_with("background") && name != worker {
            fs::remove_file(entry.path())?;
        }
    }
    Ok(())
}

fn prepare(dir: &Path, opts: &Options) -> Result<()> {
    import::apply_staged(dir)?;
    seed_preferences(dir)?;
    pin_engine_once(dir)?;

    install_engine(&engine_dir(dir))?;
    // Chromium writes a cache next to the theme's manifest, so it cannot live in the signed app.
    for (name, bytes) in THEME_FILES {
        write_file(&theme_dir(dir).join(name), bytes)?;
    }
    let welcomed = dir.join(WELCOMED_MARKER);
    let budget = (memory::physical_ram_mb() / opts.level.ram_share).max(MIN_BUDGET_MB);
    let config = json!({
        "hotTabLimit": opts.hot_tabs.unwrap_or(opts.level.hot_tabs),
        "graceSeconds": opts.level.grace_sec,
        "idleDiscardSeconds": opts.idle_sec.unwrap_or(opts.level.idle_sec),
        "ramBudgetMb": opts.ram_limit.unwrap_or(budget),
        "turboBlocker": opts.blocker,
        "showWelcome": opts.onboarding && !welcomed.exists(),
    });
    write_file(&engine_dir(dir).join("config.json"), serde_json::to_string_pretty(&config)?.as_bytes())?;
    if opts.onboarding {
        write_file(&welcomed, b"")?;
    }

    // Rewritten on every launch because the app may have been moved since the last one.
    let manifest = json!({
        "name": host::NAME,
        "description": "FastChrome memory readings and profile import",
        "path": own_exe()?,
        "type": "stdio",
        "allowed_origins": [host::ORIGIN],
    });
    let path = dir.join("NativeMessagingHosts").join(format!("{}.json", host::NAME));
    write_file(&path, serde_json::to_string_pretty(&manifest)?.as_bytes())
}

/// Only the owner can look inside: a browser profile holds logins and history.
pub fn create_private_dir(dir: &Path) -> Result<()> {
    fs::DirBuilder::new().recursive(true).mode(0o700).create(dir)?;
    // Versions up to 0.5 created these world-readable.
    let ours = home().join(".fastchrome");
    for d in dir.ancestors().filter(|d| *d == dir || d.starts_with(&ours)) {
        fs::set_permissions(d, fs::Permissions::from_mode(0o700))?;
    }
    Ok(())
}

/// Atomically replaces `path`, unless it already has this content.
pub fn write_file(path: &Path, bytes: &[u8]) -> Result<()> {
    if fs::read(path).is_ok_and(|old| old == bytes) {
        return Ok(());
    }
    if let Some(parent) = path.parent() {
        fs::DirBuilder::new().recursive(true).mode(0o700).create(parent)?;
    }
    let mut tmp = path.as_os_str().to_owned();
    tmp.push(".new");
    fs::OpenOptions::new().write(true).create(true).truncate(true).mode(0o600).open(&tmp)?.write_all(bytes)?;
    fs::rename(&tmp, path)?;
    Ok(())
}

pub fn read_json(path: &Path) -> Option<Value> {
    serde_json::from_slice(&fs::read(path).ok()?).ok()
}

/// Pin FastChrome's live RAM toolbar pill once per profile so users see live memory savings immediately.
/// Users can still unpin it anytime; the marker ensures we never re-pin over their choice.
fn pin_engine_once(dir: &Path) -> Result<()> {
    let marker = dir.join(PINNED_MARKER);
    if marker.exists() {
        return Ok(());
    }
    let prefs_path = dir.join("Default/Preferences");
    let mut prefs = match read_json(&prefs_path) {
        Some(old) => old,
        None if prefs_path.exists() => return Ok(()),
        None => json!({}),
    };
    let mut pinned = prefs
        .pointer("/extensions/pinned_extensions")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();
    if !pinned.iter().any(|v| v.as_str() == Some(host::ENGINE_ID)) {
        pinned.insert(0, json!(host::ENGINE_ID));
    }
    set_path(&mut prefs, &["extensions", "pinned_extensions"], Value::Array(pinned));
    write_file(&prefs_path, serde_json::to_string(&prefs)?.as_bytes())?;
    write_file(&marker, b"")
}

fn set_path(root: &mut Value, path: &[&str], value: Value) {
    let mut cur = root;
    for &key in &path[..path.len() - 1] {
        if !cur.is_object() {
            *cur = json!({});
        }
        cur = cur.as_object_mut().expect("object").entry(key).or_insert_with(|| json!({}));
    }
    if let Some(obj) = cur.as_object_mut() {
        obj.insert((*path.last().expect("non-empty")).to_string(), value);
    }
}

/// Starting values for a new profile. Written once: after that the settings belong to the user.
fn seed_preferences(dir: &Path) -> Result<()> {
    let marker = dir.join(PREFS_MARKER);
    if marker.exists() {
        return Ok(());
    }
    let prefs_path = dir.join("Default/Preferences");
    let mut prefs = match read_json(&prefs_path) {
        Some(old) => old,
        // Never overwrite something we failed to understand.
        None if prefs_path.exists() => return Ok(()),
        None => json!({}),
    };
    // Versions up to 0.5 forced these back on every launch, so nobody can have chosen them.
    if let Some(browser) = prefs.get_mut("browser").and_then(Value::as_object_mut) {
        browser.remove("enable_spellchecking");
    }
    if let Some(defaults) = prefs.pointer_mut("/profile/default_content_setting_values").and_then(Value::as_object_mut)
    {
        defaults.remove("notifications");
    }
    // ungoogled-chromium ships with DNS preconnect and search suggestions off and no search engine.
    set_default(&mut prefs, &["net", "network_prediction_options"], json!(0));
    set_default(&mut prefs, &["search", "suggest_enabled"], json!(true));
    set_default(
        &mut prefs,
        &["default_search_provider_data", "template_url_data"],
        json!({
            "short_name": "Google",
            "keyword": "google.com",
            "url": SEARCH_URL,
            "suggestions_url": SUGGEST_URL,
            "favicon_url": "https://www.google.com/favicon.ico",
            "safe_for_autoreplace": true,
            "prepopulate_id": 1,
            "is_active": 1,
        }),
    );
    write_file(&prefs_path, serde_json::to_string(&prefs)?.as_bytes())?;

    let state_path = dir.join("Local State");
    if !state_path.exists() {
        let state = json!({
            "background_mode": {"enabled": false},
            "user_experience_metrics": {"reporting_enabled": false},
        });
        write_file(&state_path, state.to_string().as_bytes())?;
    }

    // Older importers left a second copy of the login cookies here. Chromium reads Default/Cookies.
    if dir.join("Default/Cookies").exists() {
        for suffix in ["", "-wal", "-shm", "-journal"] {
            let _ = fs::remove_file(dir.join(format!("Default/Network/Cookies{suffix}")));
        }
    }
    recommend_search_engine();
    write_file(&marker, b"")
}

const SEARCH_URL: &str = "https://www.google.com/search?q={searchTerms}";
const SUGGEST_URL: &str = "https://www.google.com/complete/search?client=chrome&q={searchTerms}";

/// ungoogled-chromium resets the default search engine to "No Search" unless a policy names one.
/// These user defaults count as a recommended policy, so chrome://settings/search still wins.
fn recommend_search_engine() {
    if !cfg!(target_os = "macos") {
        return;
    }
    const DOMAIN: &str = "dev.fastchrome.browser";
    let run = |args: &[&str]| {
        Command::new("/usr/bin/defaults").args(args).stdout(Stdio::null()).stderr(Stdio::null()).status()
    };
    if run(&["read", DOMAIN, "DefaultSearchProviderSearchURL"]).is_ok_and(|s| s.success()) {
        return;
    }
    for (key, kind, value) in [
        ("DefaultSearchProviderEnabled", "-bool", "true"),
        ("DefaultSearchProviderName", "-string", "Google"),
        ("DefaultSearchProviderKeyword", "-string", "google.com"),
        ("DefaultSearchProviderSuggestURL", "-string", SUGGEST_URL),
        ("DefaultSearchProviderSearchURL", "-string", SEARCH_URL),
    ] {
        let _ = run(&["write", DOMAIN, key, kind, value]);
    }
}

fn set_default(root: &mut Value, path: &[&str], value: Value) {
    let mut node = root;
    for key in path {
        if !node.is_object() {
            *node = json!({});
        }
        node = node.as_object_mut().unwrap().entry(*key).or_insert(Value::Null);
    }
    if node.is_null() {
        *node = value;
    }
}

// ---------------------------------------------------------------- doctor

pub fn doctor() -> Result<()> {
    println!("FastChrome {}", env!("CARGO_PKG_VERSION"));
    match find_engine(None) {
        Ok(path) => {
            let out = Command::new(&path).arg("--version").output()?;
            println!("  engine    {} ({})", String::from_utf8_lossy(&out.stdout).trim(), path.display());
        }
        Err(err) => println!("  engine    MISSING: {err}"),
    }
    for level in &LEVELS {
        let dir = default_profile_dir(level.name);
        if dir.is_dir() {
            println!("  profile   {} ({})", dir.display(), if is_running(&dir) { "running" } else { "not running" });
        }
    }
    println!("  memory    {} MB installed", memory::physical_ram_mb());
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn strings(args: &[&str]) -> Vec<String> {
        args.iter().map(|s| s.to_string()).collect()
    }

    fn command(args: &[&str]) -> Vec<String> {
        chromium_args(Path::new("/p"), &parse(&strings(args)).unwrap())
    }

    pub fn temp_dir(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("fastchrome-test-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn never_opens_a_debugging_port() {
        // Any local process can read every cookie through one.
        assert!(!command(&[]).iter().any(|f| f.contains("remote-debugging")));
    }

    #[test]
    fn leaves_risky_or_useless_flags_out() {
        let all = command(&[]).join(" ");
        // Canvas2DHibernation: upstream keeps it off because it blanks PDFs and corrupts canvases
        // on Apple silicon. disable-hang-monitor: removes the "page unresponsive" dialog.
        for bad in ["Canvas2DHibernation", "disable-hang-monitor", "process-per-site", "aggressive-cache-discard"] {
            assert!(!all.contains(bad), "{bad} is back");
        }
    }

    #[test]
    fn what_follows_two_dashes_is_never_a_flag() {
        let all = command(&["--incognito", "--", "--renderer-cmd-prefix=evil", "https://a.com"]);
        assert_eq!(all[all.len() - 3..], ["--", "--renderer-cmd-prefix=evil", "https://a.com"]);
        assert!(all.contains(&"--incognito".to_string()));
    }

    #[test]
    fn understands_chromium_restarting_itself() {
        // chrome://flags restarts the app with the complete command line Chromium was started with.
        let dir = default_profile_dir("turbo");
        let first = chromium_args(&dir, &parse(&strings(&["--profile", "turbo", "--load-extension=/mine"])).unwrap());
        let again = parse(&first).unwrap();
        assert_eq!(again.profile_dir.as_deref(), Some(dir.as_path()));
        assert_eq!(again.level.name, "turbo");
        assert_eq!(chromium_args(&dir, &again), first);
    }

    #[test]
    fn a_relaunch_does_not_depend_on_the_current_folder() {
        let o = parse(&strings(&["--profile-dir", "here", "--binary", "bin/chromium", "https://a.com"])).unwrap();
        let cwd = std::env::current_dir().unwrap();
        let path = |p: &str| cwd.join(p).display().to_string();
        assert_eq!(o.flags, ["--profile-dir", &path("here"), "--binary", &path("bin/chromium")]);
    }

    #[test]
    fn a_profile_has_one_owner() {
        let dir = temp_dir("owner");
        assert!(!is_running(&dir));
        let lock = claim(&dir).unwrap().unwrap();
        assert!(is_running(&dir) && !browser_is_open(&dir));
        let waiting = std::thread::spawn({
            let dir = dir.clone();
            move || claim(&dir).unwrap().is_some()
        });
        sleep(Duration::from_millis(100));
        assert!(!waiting.is_finished(), "a second launch must wait for the first");
        drop(lock);
        assert!(waiting.join().unwrap());
    }

    #[test]
    fn merges_feature_lists_with_the_users() {
        let argv = command(&["--enable-features=A,B", "--disable-features=C", "--incognito", "https://example.com"]);
        let one = |p: &str| {
            let hits: Vec<_> = argv.iter().filter(|a| a.starts_with(p)).collect();
            assert_eq!(hits.len(), 1, "Chromium only reads the last {p}");
            hits[0].clone()
        };
        assert!(one("--enable-features=").ends_with(",A,B"));
        assert!(one("--disable-features=").ends_with(",C"));
        assert_eq!(argv[argv.len() - 2..], strings(&["--incognito", "https://example.com"]));
        // Turning on something we turn off by default works.
        let argv = command(&["--enable-features=MediaRouter:a/b"]);
        assert!(!argv.iter().any(|a| a.starts_with("--disable-features=") && a.contains("MediaRouter")));
        // So does another value for something we turn on. Chromium takes the first one it sees.
        let argv = command(&["--enable-features=BackForwardCacheSize:cache_size/6"]);
        assert!(argv.contains(&"--enable-features=BackForwardCacheSize:cache_size/6".to_string()));
    }

    #[test]
    fn a_relaunch_repeats_flags_but_not_urls() {
        let o = parse(&strings(&["-psn_0_1", "--profile", "ultra", "--no-theme", "https://example.com"])).unwrap();
        assert_eq!(o.flags, strings(&["--profile", "ultra", "--no-theme"]));
        assert_eq!(o.passthrough, strings(&["https://example.com"]));
    }

    #[test]
    fn rejects_bad_values() {
        for bad in [&["--profile", "fast"][..], &["--hot-tabs", "many"], &["--idle-sec"]] {
            assert!(parse(&strings(bad)).is_err(), "{bad:?}");
        }
    }

    #[test]
    fn profile_is_private_and_keeps_user_settings() {
        let dir = temp_dir("private").join("profile");
        let opts = parse(&[]).unwrap();
        prepare(&dir, &opts).unwrap();
        let mode = |p: &Path| fs::metadata(p).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode(&dir), 0o700);
        assert_eq!(mode(&engine_dir(&dir).join("config.json")), 0o600);

        let prefs = dir.join("Default/Preferences");
        assert_eq!(read_json(&prefs).unwrap()["net"]["network_prediction_options"], 0);
        fs::write(&prefs, r#"{"net":{"network_prediction_options":2},"browser":{"enable_spellchecking":true}}"#)
            .unwrap();
        prepare(&dir, &opts).unwrap();
        let after = read_json(&prefs).unwrap();
        assert_eq!(after["net"]["network_prediction_options"], 2);
        assert_eq!(after["browser"]["enable_spellchecking"], true);
    }

    #[test]
    fn welcome_page_shows_once() {
        let dir = temp_dir("welcome");
        let opts = parse(&[]).unwrap();
        let shown = || read_json(&engine_dir(&dir).join("config.json")).unwrap()["showWelcome"].clone();
        prepare(&dir, &opts).unwrap();
        assert_eq!(shown(), true);
        prepare(&dir, &opts).unwrap();
        assert_eq!(shown(), false);
    }

    #[test]
    fn upgrade_drops_settings_old_versions_forced() {
        let dir = temp_dir("upgrade");
        fs::create_dir_all(dir.join("Default/Network")).unwrap();
        fs::write(dir.join("Default/Cookies"), "live").unwrap();
        fs::write(dir.join("Default/Network/Cookies"), "stale copy").unwrap();
        fs::write(
            dir.join("Default/Preferences"),
            r#"{"browser":{"enable_spellchecking":false},"profile":{"default_content_setting_values":{"notifications":2,"popups":1}}}"#,
        )
        .unwrap();
        prepare(&dir, &parse(&[]).unwrap()).unwrap();
        let prefs = read_json(&dir.join("Default/Preferences")).unwrap();
        assert!(prefs["browser"].get("enable_spellchecking").is_none());
        assert_eq!(prefs["profile"]["default_content_setting_values"], json!({"popups": 1}));
        assert!(dir.join("Default/Cookies").exists());
        assert!(!dir.join("Default/Network/Cookies").exists());
    }

    #[test]
    fn unreadable_preferences_are_left_alone() {
        let dir = temp_dir("corrupt");
        fs::create_dir_all(dir.join("Default")).unwrap();
        fs::write(dir.join("Default/Preferences"), "{ not json").unwrap();
        prepare(&dir, &parse(&[]).unwrap()).unwrap();
        assert_eq!(fs::read_to_string(dir.join("Default/Preferences")).unwrap(), "{ not json");
    }

    #[test]
    fn embeds_every_extension_and_theme_file() {
        fn walk(dir: &Path, root: &Path, out: &mut Vec<String>) {
            for entry in fs::read_dir(dir).unwrap() {
                let path = entry.unwrap().path();
                let name = path.strip_prefix(root).unwrap().to_string_lossy().into_owned();
                if path.is_dir() {
                    walk(&path, root, out);
                } else if !name.starts_with('.') && name != "Cached Theme.pak" {
                    out.push(name);
                }
            }
        }
        for (folder, embedded) in [("extension", ENGINE_FILES), ("theme", THEME_FILES)] {
            let root = Path::new(env!("CARGO_MANIFEST_DIR")).join(folder);
            let mut on_disk = vec![];
            walk(&root, &root, &mut on_disk);
            on_disk.sort();
            let mut names: Vec<_> = embedded.iter().map(|(n, _)| n.to_string()).collect();
            names.sort();
            assert_eq!(on_disk, names);
        }
    }

    #[test]
    fn theme_gives_way_to_the_users_choice() {
        let dir = temp_dir("theme");
        fs::create_dir_all(dir.join("Default")).unwrap();
        let choose = |id: &str| {
            fs::write(dir.join("Default/Preferences"), json!({"extensions": {"theme": {"id": id}}}).to_string())
                .unwrap()
        };
        assert!(theme_wanted(&dir), "first launch");
        fs::write(dir.join(THEME_APPLIED_MARKER), "").unwrap();
        choose(THEME_ID);
        assert!(theme_wanted(&dir), "still using it");
        choose("someotherthemeidsomeotherthemeid");
        assert!(!theme_wanted(&dir), "user installed another theme");
        set_theme_wanted(&dir, true).unwrap();
        assert!(theme_wanted(&dir), "switched back on");
        set_theme_wanted(&dir, false).unwrap();
        assert!(!theme_wanted(&dir), "switched off");
    }

    #[test]
    fn notices_a_running_browser() {
        let dir = temp_dir("lock");
        assert!(!is_running(&dir));
        std::os::unix::fs::symlink(format!("my-host.local-{}", std::process::id()), dir.join("SingletonLock")).unwrap();
        assert!(is_running(&dir));
        fs::remove_file(dir.join("SingletonLock")).unwrap();
        std::os::unix::fs::symlink("my-host.local-999999", dir.join("SingletonLock")).unwrap();
        assert!(!is_running(&dir));
    }
}
