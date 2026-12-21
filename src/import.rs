//! Brings bookmarks, history, site data and logins over from another Chromium-family browser.
//!
//! Two steps, so the live profile is never touched while FastChrome runs: `stage` copies
//! everything into `<profile>/.staged-import`, and the next launch swaps it in (`apply_staged`),
//! moving what it replaced to `<profile>/Import Backup`. Backups are never deleted.
//!
//! "Profile" means two things here. FastChrome's is a whole user data directory. Inside it Chromium
//! can have several of its own, in folders called `Default`, `Profile 1` and so on.

use std::ffi::OsString;
use std::fs;
use std::io::ErrorKind;
use std::path::{Path, PathBuf};
use std::thread;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use serde_json::{Value, json};

use crate::{Result, launch, lock};

struct Source {
    id: &'static str,
    name: &'static str,
    /// User data directory, relative to $HOME.
    dir: &'static str,
    /// Keychain item with the cookie key: service, account.
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    keychain: (&'static str, &'static str),
}

const fn source(
    id: &'static str,
    name: &'static str,
    mac: &'static str,
    linux: &'static str,
    keychain: (&'static str, &'static str),
) -> Source {
    Source { id, name, dir: if cfg!(target_os = "macos") { mac } else { linux }, keychain }
}

const CHROME_KEY: (&str, &str) = ("Chrome Safe Storage", "Chrome");
const SOURCES: [Source; 7] = [
    source("chrome", "Google Chrome", "Library/Application Support/Google/Chrome", ".config/google-chrome", CHROME_KEY),
    source(
        "chrome-beta",
        "Google Chrome Beta",
        "Library/Application Support/Google/Chrome Beta",
        ".config/google-chrome-beta",
        CHROME_KEY,
    ),
    source(
        "chrome-canary",
        "Google Chrome Canary",
        "Library/Application Support/Google/Chrome Canary",
        ".config/google-chrome-unstable",
        CHROME_KEY,
    ),
    source(
        "brave",
        "Brave",
        "Library/Application Support/BraveSoftware/Brave-Browser",
        ".config/BraveSoftware/Brave-Browser",
        ("Brave Safe Storage", "Brave"),
    ),
    source("arc", "Arc", "Library/Application Support/Arc/User Data", ".config/arc", ("Arc Safe Storage", "Arc")),
    source(
        "edge",
        "Microsoft Edge",
        "Library/Application Support/Microsoft Edge",
        ".config/microsoft-edge",
        ("Microsoft Edge Safe Storage", "Microsoft Edge"),
    ),
    source(
        "vivaldi",
        "Vivaldi",
        "Library/Application Support/Vivaldi",
        ".config/vivaldi",
        ("Vivaldi Safe Storage", "Vivaldi"),
    ),
];

const DATABASES: [&str; 3] = ["History", "Favicons", "Top Sites"];
const FOLDERS: [&str; 2] = ["Local Storage", "IndexedDB"];
const COOKIES: &str = "Cookies";
/// SQLite keeps unfinished work next to the database under these suffixes.
const COMPANIONS: [&str; 3] = ["-wal", "-shm", "-journal"];

const STAGED: &str = ".staged-import";
/// Written into the staging folder last, when everything has been copied.
const READY: &str = "ready";
/// Names the Chromium profile the import is for.
const TARGET: &str = "target";
/// Names the backup folder of a swap that has begun, so that a swap cut short continues with it.
const BACKUP_NAME: &str = "backup";
/// Everything to be replaced has been moved to the backup.
const CLEARED: &str = "cleared";
const BACKUP: &str = "Import Backup";

// ---------------------------------------------------------------- finding profiles

/// Every profile of every supported browser, most used first.
pub fn scan(home: &Path) -> Vec<Value> {
    let mut found: Vec<(f64, Value)> = SOURCES.iter().flat_map(|s| scan_source(s, home)).collect();
    found.sort_by(|a, b| b.0.total_cmp(&a.0));
    found.into_iter().map(|(_, profile)| profile).collect()
}

fn scan_source(src: &Source, home: &Path) -> Vec<(f64, Value)> {
    let root = home.join(src.dir);
    let state = launch::read_json(&root.join("Local State")).unwrap_or_default();
    let last_used = state["profile"]["last_used"].as_str();
    let mut infos: Vec<(String, Value)> = state["profile"]["info_cache"]
        .as_object()
        .map(|cache| cache.iter().map(|(dir, info)| (dir.clone(), info.clone())).collect())
        .unwrap_or_default();
    if infos.is_empty() {
        infos.push(("Default".into(), json!({})));
    }
    infos
        .into_iter()
        .filter(|(dir, _)| root.join(dir).is_dir())
        .map(|(dir, info)| {
            let path = root.join(&dir);
            let history = fs::metadata(path.join("History")).ok();
            let history_mb = history.as_ref().map_or(0.0, |m| m.len() as f64 / 1048576.0);
            let modified = history.and_then(|m| m.modified().ok()).map_or(0.0, epoch);
            let active = info["active_time"].as_f64().unwrap_or(0.0).max(modified);
            // Recency decides; a long history or being the last profile used adds up to a few days.
            let score = active + history_mb.min(250.0) * 1800.0 + if last_used == Some(&dir) { 3600.0 } else { 0.0 };
            let profile = json!({
                "browser": src.id,
                "browserName": src.name,
                "profile": dir,
                "name": info["name"].as_str().unwrap_or(&dir),
                "user": info["user_name"].as_str().unwrap_or(""),
                "lastActive": active,
                "historyMb": (history_mb * 10.0).round() / 10.0,
                "hasBookmarks": path.join("Bookmarks").is_file(),
                "hasCookies": cookies_path(&path).is_some(),
            });
            (score, profile)
        })
        .collect()
}

fn epoch(t: SystemTime) -> f64 {
    t.duration_since(UNIX_EPOCH).map_or(0.0, |d| d.as_secs_f64())
}

/// Chromium has kept cookies in two places. The one in use is the one written last.
fn cookies_path(profile: &Path) -> Option<PathBuf> {
    [profile.join("Network/Cookies"), profile.join(COOKIES)]
        .into_iter()
        .filter(|p| p.is_file())
        .max_by_key(|p| fs::metadata(p).and_then(|m| m.modified()).unwrap_or(UNIX_EPOCH))
}

// ---------------------------------------------------------------- staging

/// Copies another browser's profile next to ours and returns what was found, for display. The next
/// launch puts it in `dest/<target>`.
pub fn stage(browser: &str, profile: &str, cookies: bool, dest: &Path, target: &str) -> Result<Vec<String>> {
    stage_from(&launch::home(), browser, profile, cookies, (dest, target), &read_keys)
}

type Keys = (Vec<u8>, Vec<u8>);

fn stage_from(
    home: &Path,
    browser: &str,
    profile: &str,
    cookies: bool,
    (dest, target): (&Path, &str),
    keys: &(dyn Fn(&Source) -> Result<Keys> + Sync),
) -> Result<Vec<String>> {
    let src = SOURCES.iter().find(|s| s.id == browser).ok_or_else(|| format!("unknown browser {browser:?}"))?;
    if profile.contains('/') || profile.starts_with('.') || profile.is_empty() {
        return Err(format!("bad profile name {profile:?}").into());
    }
    let from = home.join(src.dir).join(profile);
    if !from.is_dir() {
        return Err(format!("no {} profile called {profile:?}", src.name).into());
    }

    launch::create_private_dir(dest)?;
    let _lock = lock::try_lock(dest, lock::STAGING)?.ok_or("another import is already running")?;
    let staged = dest.join(STAGED);
    if staged.join(BACKUP_NAME).exists() {
        return Err("an earlier import is not finished. Restart FastChrome first".into());
    }
    let result = copy_profile(src, &from, cookies, &staged, keys).and_then(|items| {
        launch::write_file(&staged.join(TARGET), target.as_bytes())?;
        launch::write_file(&staged.join(READY), b"")?;
        Ok(items)
    });
    if result.is_err() {
        let _ = fs::remove_dir_all(&staged);
    }
    result
}

fn copy_profile(
    src: &Source,
    from: &Path,
    cookies: bool,
    staged: &Path,
    keys: &(dyn Fn(&Source) -> Result<Keys> + Sync),
) -> Result<Vec<String>> {
    let _ = fs::remove_dir_all(staged);
    launch::create_private_dir(staged)?;

    let items = thread::scope(|scope| -> Result<Vec<String>> {
        // Ask for the keychain first: if the user says no, nothing else matters.
        let cookies = cookies.then(|| scope.spawn(|| copy_cookies(src, from, staged, keys)));
        let folders = FOLDERS
            .map(|name| scope.spawn(move || copy_tree(&from.join(name), &staged.join(name)).map(|n| (name, n > 0))));
        let databases = DATABASES
            .map(|name| scope.spawn(move || copy_database(&from.join(name), &staged.join(name)).map(|ok| (name, ok))));

        let mut items = vec![];
        if from.join("Bookmarks").is_file() {
            fs::copy(from.join("Bookmarks"), staged.join("Bookmarks"))?;
            items.push("Bookmarks".to_string());
        }
        for job in databases.into_iter().chain(folders) {
            let (name, copied) = job.join().map_err(|_| "copy failed")??;
            if copied {
                items.push(name.to_string());
            }
        }
        if let Some(job) = cookies {
            items.push(job.join().map_err(|_| "cookie copy failed")??);
        }
        Ok(items)
    })?;
    if items.is_empty() {
        return Err("that profile is empty".into());
    }
    Ok(items)
}

/// Copies a folder another browser may be writing to. Returns the number of files copied.
/// `fs::copy` makes copy-on-write clones on APFS, so this takes almost no time or space.
fn copy_tree(from: &Path, to: &Path) -> Result<usize> {
    if !from.is_dir() {
        return Ok(0);
    }
    fs::create_dir_all(to)?;
    let mut copied = copy_files(from, to)?;
    for entry in fs::read_dir(from)? {
        let entry = entry?;
        if entry.file_type()?.is_dir() {
            copied += copy_tree(&entry.path(), &to.join(entry.file_name()))?;
        }
    }
    Ok(copied)
}

/// These folders are LevelDB databases, whose index names every other file. When the browser tidies
/// one up during the copy the set no longer matches, so start that folder again.
fn copy_files(from: &Path, to: &Path) -> Result<usize> {
    let list = || -> Result<Vec<OsString>> {
        let mut names = vec![];
        for entry in fs::read_dir(from)? {
            let entry = entry?;
            if entry.file_type()?.is_file() && entry.file_name() != "LOCK" {
                names.push(entry.file_name());
            }
        }
        names.sort();
        Ok(names)
    };
    for _ in 0..20 {
        let names = list()?;
        let mut complete = true;
        for name in &names {
            match fs::copy(from.join(name), to.join(name)) {
                Ok(_) => {}
                Err(e) if e.kind() == ErrorKind::NotFound => complete = false,
                Err(e) => return Err(e.into()),
            }
        }
        if complete && list()? == names {
            return Ok(names.len());
        }
        for name in &names {
            let _ = fs::remove_file(to.join(name));
        }
        thread::sleep(Duration::from_millis(50));
    }
    Err(format!("{} is changing too fast to copy. Quit the other browser and try again", from.display()).into())
}

/// Copies a SQLite database the other browser may have open. It holds an exclusive lock, so
/// SQLite's own backup is not possible; instead retry until nothing changed during the copy.
fn copy_database(from: &Path, to: &Path) -> Result<bool> {
    if !from.is_file() {
        return Ok(false);
    }
    let stamp = || with_companions(from).map(|p| fs::metadata(p).ok().map(|m| (m.len(), m.modified().ok())));
    for _ in 0..20 {
        let before = stamp();
        for (src, dst) in with_companions(from).into_iter().zip(with_companions(to)) {
            let _ = fs::remove_file(&dst);
            // -shm is an index of -wal that SQLite rebuilds; a copied one can only be wrong.
            if src.is_file() && !src.to_string_lossy().ends_with("-shm") {
                fs::copy(&src, &dst)?;
            }
        }
        if stamp() == before && is_intact(to) {
            return Ok(true);
        }
        thread::sleep(Duration::from_millis(150));
    }
    Err(format!("{} is changing too fast to copy. Quit the other browser and try again", from.display()).into())
}

fn with_companions(db: &Path) -> [PathBuf; 4] {
    ["", COMPANIONS[0], COMPANIONS[1], COMPANIONS[2]].map(|suffix| {
        let mut name = db.as_os_str().to_owned();
        name.push(suffix);
        name.into()
    })
}

#[cfg(target_os = "macos")]
fn is_intact(db: &Path) -> bool {
    crate::mac::Database::open(db).and_then(|db| db.settle()).is_ok()
}

#[cfg(not(target_os = "macos"))]
fn is_intact(_: &Path) -> bool {
    true
}

fn copy_cookies(
    src: &Source,
    from: &Path,
    staged: &Path,
    keys: &(dyn Fn(&Source) -> Result<Keys> + Sync),
) -> Result<String> {
    let db = cookies_path(from).ok_or("that profile has no saved logins")?;
    let to = staged.join(COOKIES);
    let (old_key, new_key) = keys(src)?;
    copy_database(&db, &to)?;
    reencrypt(&to, &old_key, &new_key)
}

/// Each browser encrypts cookies with its own key, so swap the other browser's for ours.
#[cfg(target_os = "macos")]
fn reencrypt(db: &Path, old_key: &[u8], new_key: &[u8]) -> Result<String> {
    use crate::mac;
    let (old_key, new_key) = (mac::cookie_key(old_key)?, mac::cookie_key(new_key)?);
    let db = mac::Database::open(db)?;
    let (mut moved, mut failed) = (0, 0);
    db.exec("BEGIN")?;
    db.rewrite_cookies(|blob| {
        let fresh =
            blob.strip_prefix(b"v10").and_then(|c| mac::decrypt(&old_key, c)).and_then(|p| mac::encrypt(&new_key, &p));
        match fresh {
            Some(cipher) => {
                moved += 1;
                Some([b"v10", &cipher[..]].concat())
            }
            None => {
                failed += 1;
                None
            }
        }
    })?;
    db.exec("COMMIT")?;
    Ok(if failed == 0 {
        format!("{moved} logins and cookies")
    } else {
        format!("{moved} logins and cookies ({failed} could not be read)")
    })
}

#[cfg(not(target_os = "macos"))]
fn reencrypt(_: &Path, _: &[u8], _: &[u8]) -> Result<String> {
    // Without a keyring every Chromium on Linux shares one key, so a plain copy works.
    Ok("logins and cookies (only readable if your other browser does not use a keyring)".into())
}

fn read_keys(src: &Source) -> Result<Keys> {
    #[cfg(target_os = "macos")]
    return Ok((
        crate::mac::keychain_secret(src.keychain.0, src.keychain.1)?,
        crate::mac::keychain_secret("Chromium Safe Storage", "Chromium")?,
    ));
    #[cfg(not(target_os = "macos"))]
    {
        let _ = src;
        Ok((vec![], vec![]))
    }
}

// ---------------------------------------------------------------- applying

/// Swaps a finished import into the profile. Only call this while holding `lock::PROFILE`.
///
/// It may be cut short anywhere, by a crash or a full disk, and then runs again on the next launch.
/// Every step is a rename, and the notes in the staging folder say how far it got.
pub fn apply_staged(dir: &Path) -> Result<()> {
    let staged = dir.join(STAGED);
    if !staged.exists() {
        return Ok(());
    }
    let Some(_lock) = lock::try_lock(dir, lock::STAGING)? else {
        return Ok(()); // still copying; the launch after this one will pick it up
    };
    if !staged.join(READY).is_file() {
        let _ = fs::remove_dir_all(&staged); // an import that never finished
        return Ok(());
    }
    let live = dir.join(fs::read_to_string(staged.join(TARGET))?);
    fs::create_dir_all(&live)?;
    let backup = match fs::read_to_string(staged.join(BACKUP_NAME)) {
        Ok(name) => dir.join(name),
        Err(_) => {
            let names = std::iter::once(BACKUP.to_string()).chain((2..).map(|n| format!("{BACKUP} {n}")));
            let name = names.into_iter().find(|n| !dir.join(n).exists()).unwrap_or_default();
            launch::write_file(&staged.join(BACKUP_NAME), name.as_bytes())?;
            dir.join(name)
        }
    };
    launch::create_private_dir(&backup)?;

    let names = ["Bookmarks", COOKIES].into_iter().chain(DATABASES).chain(FOLDERS);
    let move_all = |name: &str, from: &Path, to: &Path| -> Result<()> {
        for (old, new) in with_companions(&from.join(name)).into_iter().zip(with_companions(&to.join(name))) {
            if old.exists() {
                fs::rename(old, new)?;
            }
        }
        Ok(())
    };
    // Finish moving everything out before moving anything in, or a second run could not tell old
    // files from new ones.
    if !staged.join(CLEARED).exists() {
        for name in names.clone().filter(|name| staged.join(name).exists()) {
            move_all(name, &live, &backup)?;
        }
        launch::write_file(&staged.join(CLEARED), b"")?;
    }
    for name in names {
        move_all(name, &staged, &live)?;
    }
    fs::remove_file(staged.join(READY))?; // from here on the folder is only rubbish
    fs::remove_dir_all(&staged)?;
    let _ = fs::remove_dir(&backup); // only succeeds when there was nothing to keep
    Ok(())
}

// ---------------------------------------------------------------- command line

pub fn run_cli(args: &[String]) -> Result<()> {
    let (mut browser, mut from, mut level, mut dir) = ("chrome", "Default", "max", None);
    let (mut list, mut cookies) = (false, false);
    let mut it = args.iter();
    while let Some(arg) = it.next() {
        let mut value = || it.next().map(String::as_str).ok_or_else(|| format!("{arg} needs a value"));
        match arg.as_str() {
            "--list" => list = true,
            "--cookies" => cookies = true,
            "--browser" => browser = value()?,
            "--from-profile" => from = value()?,
            "--profile" => level = value()?,
            "--profile-dir" => dir = Some(std::path::absolute(value()?)?),
            _ => return Err(format!("unknown option {arg}").into()),
        }
    }
    if list {
        for p in scan(&launch::home()) {
            let field = |k: &str| p[k].as_str().unwrap_or_default().to_string();
            println!(
                "--browser {:<13} --from-profile {:<14} {} {}",
                field("browser"),
                format!("{:?}", field("profile")),
                field("name"),
                field("user")
            );
        }
        return Ok(());
    }
    let dir = dir.unwrap_or_else(|| launch::default_profile_dir(level));
    launch::create_private_dir(&dir)?;
    let lock = lock::try_lock(&dir, lock::PROFILE)?.filter(|_| !launch::browser_is_open(&dir));
    if lock.is_none() {
        return Err("quit FastChrome first, or import from its Settings page".into());
    }
    let items = stage(browser, from, cookies, &dir, "Default")?;
    apply_staged(&dir)?;
    println!("Imported {} into {}", items.join(", "), dir.display());
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("fastchrome-import-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn write(path: PathBuf, text: &str) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, text).unwrap();
    }

    fn no_keys(_: &Source) -> Result<Keys> {
        Err("keychain must not be touched".into())
    }

    #[test]
    fn ranks_the_most_recent_profile_first() {
        let home = temp_dir("rank");
        let root = home.join(SOURCES[0].dir);
        fs::create_dir_all(root.join("Default")).unwrap();
        fs::create_dir_all(root.join("Profile 1")).unwrap();
        let state = json!({"profile": {"last_used": "Profile 1", "info_cache": {
            "Default": {"name": "Old", "active_time": 1000.0},
            "Profile 1": {"name": "Daily", "active_time": 1790000000.0},
            "Deleted": {"name": "Gone"},
        }}});
        write(root.join("Local State"), &state.to_string());
        let found = scan(&home);
        let names: Vec<_> = found.iter().map(|p| p["name"].as_str().unwrap()).collect();
        assert_eq!(names, ["Daily", "Old"]);
    }

    #[test]
    fn refuses_paths_outside_the_browser() {
        let home = temp_dir("escape");
        fs::create_dir_all(home.join(SOURCES[0].dir).join("Default")).unwrap();
        for bad in ["../../../../etc", "..", "", "a/b", "/etc"] {
            assert!(
                stage_from(&home, "chrome", bad, false, (&home.join("fc"), "Default"), &no_keys).is_err(),
                "{bad:?}"
            );
        }
        assert!(stage_from(&home, "netscape", "Default", false, (&home.join("fc"), "Default"), &no_keys).is_err());
    }

    #[test]
    fn import_replaces_and_backs_up() {
        let home = temp_dir("swap");
        let from = home.join(SOURCES[0].dir).join("Default");
        write(from.join("Bookmarks"), "theirs");
        write(from.join("IndexedDB/site/000001.log"), "data");
        write(from.join("IndexedDB/site/LOCK"), "");
        let fc = home.join("fc");
        write(fc.join("Default/Bookmarks"), "mine");
        write(fc.join("Default/History"), "my history");

        let items = stage_from(&home, "chrome", "Default", false, (&fc, "Default"), &no_keys).unwrap();
        assert_eq!(items, ["Bookmarks", "IndexedDB"]);
        assert_eq!(fs::read_to_string(fc.join("Default/Bookmarks")).unwrap(), "mine", "live until the swap");

        apply_staged(&fc).unwrap();
        assert_eq!(fs::read_to_string(fc.join("Default/Bookmarks")).unwrap(), "theirs");
        assert_eq!(fs::read_to_string(fc.join("Import Backup/Bookmarks")).unwrap(), "mine");
        assert_eq!(fs::read_to_string(fc.join("Default/History")).unwrap(), "my history", "nothing to replace it with");
        assert!(fc.join("Default/IndexedDB/site/000001.log").exists());
        assert!(!fc.join("Default/IndexedDB/site/LOCK").exists());
        assert!(!fc.join(STAGED).exists());
    }

    #[test]
    fn an_unfinished_import_is_dropped() {
        let fc = temp_dir("unfinished");
        write(fc.join("Default/Bookmarks"), "mine");
        write(fc.join(STAGED).join("Bookmarks"), "half");
        apply_staged(&fc).unwrap();
        assert_eq!(fs::read_to_string(fc.join("Default/Bookmarks")).unwrap(), "mine");
        assert!(!fc.join(STAGED).exists());
    }

    #[test]
    fn nothing_touches_an_import_that_is_still_copying() {
        let home = temp_dir("lock");
        write(home.join(SOURCES[0].dir).join("Default/Bookmarks"), "x");
        let fc = home.join("fc");
        write(fc.join(STAGED).join("Bookmarks"), "half");
        let copying = lock::try_lock(&fc, lock::STAGING).unwrap().unwrap();
        assert!(stage_from(&home, "chrome", "Default", false, (&fc, "Default"), &no_keys).is_err());
        apply_staged(&fc).unwrap();
        assert!(fc.join(STAGED).join("Bookmarks").exists());
        drop(copying);
        assert!(stage_from(&home, "chrome", "Default", false, (&fc, "Default"), &no_keys).is_ok());
    }

    #[test]
    fn every_import_keeps_its_own_backup() {
        let home = temp_dir("backups");
        let theirs = home.join(SOURCES[0].dir).join("Default/Bookmarks");
        let fc = home.join("fc");
        write(fc.join("Default/Bookmarks"), "mine");
        for text in ["first", "second"] {
            write(theirs.clone(), text);
            stage_from(&home, "chrome", "Default", false, (&fc, "Default"), &no_keys).unwrap();
            apply_staged(&fc).unwrap();
        }
        assert_eq!(fs::read_to_string(fc.join("Default/Bookmarks")).unwrap(), "second");
        assert_eq!(fs::read_to_string(fc.join("Import Backup/Bookmarks")).unwrap(), "mine");
        assert_eq!(fs::read_to_string(fc.join("Import Backup 2/Bookmarks")).unwrap(), "first");
    }

    #[test]
    fn lands_in_the_profile_that_asked() {
        let home = temp_dir("target");
        write(home.join(SOURCES[0].dir).join("Default/Bookmarks"), "theirs");
        let fc = home.join("fc");
        write(fc.join("Default/Bookmarks"), "first profile");
        write(fc.join("Profile 1/Bookmarks"), "second profile");
        stage_from(&home, "chrome", "Default", false, (&fc, "Profile 1"), &no_keys).unwrap();
        apply_staged(&fc).unwrap();
        assert_eq!(fs::read_to_string(fc.join("Default/Bookmarks")).unwrap(), "first profile");
        assert_eq!(fs::read_to_string(fc.join("Profile 1/Bookmarks")).unwrap(), "theirs");
    }

    /// Stops the swap after every possible number of renames, then runs it again.
    #[test]
    fn a_swap_can_be_cut_short_anywhere() {
        const FILES: [&str; 4] = ["Bookmarks", "History", "History-wal", "IndexedDB/a"];
        let lay_out = |fc: &Path| {
            for file in FILES {
                write(fc.join("Default").join(file), "mine");
                write(fc.join(STAGED).join(file), "theirs");
            }
            write(fc.join(STAGED).join(TARGET), "Default");
            write(fc.join(STAGED).join(READY), "");
        };
        for steps in 0..=8 {
            let fc = temp_dir(&format!("cut-{steps}"));
            lay_out(&fc);
            // The same order as apply_staged: four renames out, then four in.
            let (staged, live, backup) = (fc.join(STAGED), fc.join("Default"), fc.join(BACKUP));
            write(staged.join(BACKUP_NAME), BACKUP);
            fs::create_dir_all(&backup).unwrap();
            let top = ["Bookmarks", "History", "History-wal", "IndexedDB"];
            for name in top.iter().take(steps) {
                fs::rename(live.join(name), backup.join(name)).unwrap();
            }
            if steps >= 4 {
                write(staged.join(CLEARED), "");
                for name in top.iter().take(steps - 4) {
                    fs::rename(staged.join(name), live.join(name)).unwrap();
                }
            }
            apply_staged(&fc).unwrap();
            for file in FILES {
                assert_eq!(fs::read_to_string(live.join(file)).unwrap(), "theirs", "{file} after {steps}");
                assert_eq!(fs::read_to_string(backup.join(file)).unwrap(), "mine", "{file} backup after {steps}");
            }
            assert!(!staged.exists());
        }
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn cookies_are_reencrypted_even_while_the_source_is_open() {
        use crate::mac::{Database, cookie_key, decrypt, encrypt};
        let home = temp_dir("cookies");
        let from = home.join(SOURCES[0].dir).join("Default");
        fs::create_dir_all(&from).unwrap();
        let theirs = cookie_key(b"their secret").unwrap();
        let ours = cookie_key(b"our secret").unwrap();
        let blob = |text: &[u8]| -> String {
            [b"v10", &encrypt(&theirs, text).unwrap()[..]].concat().iter().map(|b| format!("{b:02x}")).collect()
        };

        // Stays open in WAL mode, like a running browser: the row only exists in the -wal file.
        let live = Database::open(&from.join(COOKIES)).unwrap();
        live.exec("PRAGMA journal_mode=WAL").unwrap();
        live.exec("CREATE TABLE cookies (host_key TEXT, encrypted_value BLOB)").unwrap();
        live.exec(&format!(
            "INSERT INTO cookies VALUES ('a.com', x'{}'), ('b.com', x'763130ffff')",
            blob(b"session=1")
        ))
        .unwrap();

        let fc = home.join("fc");
        let keys = |_: &Source| -> Result<Keys> { Ok((b"their secret".to_vec(), b"our secret".to_vec())) };
        let items = stage_from(&home, "chrome", "Default", true, (&fc, "Default"), &keys).unwrap();
        assert_eq!(items, ["1 logins and cookies (1 could not be read)"]);
        apply_staged(&fc).unwrap();

        let mut seen = vec![];
        let db = Database::open(&fc.join("Default").join(COOKIES)).unwrap();
        db.rewrite_cookies(|b| {
            seen.push(b.to_vec());
            None
        })
        .unwrap();
        assert_eq!(decrypt(&ours, &seen[0][3..]).unwrap(), b"session=1");
        assert_ne!(decrypt(&theirs, &seen[0][3..]).as_deref(), Some(&b"session=1"[..]));
    }
}
