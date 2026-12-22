//! Native messaging host for the engine extension, and the relaunch it can ask for.
//!
//! Only the extension named in `ORIGIN` can talk to it. There is no port to connect to, so web
//! pages and other programs have nothing to reach.

use std::io::{Read, Write, stdin, stdout};
use std::os::unix::process::{CommandExt, parent_id};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::thread::sleep;
use std::time::{Duration, Instant};

use serde_json::{Value, json};

use crate::{Result, import, launch, memory};

pub const NAME: &str = "dev.fastchrome.host";
/// Follows from the `key` in extension/manifest.json.
pub const ENGINE_ID: &str = "oedomjkkbomffeiibpkncbdoajcjijpg";
pub const ORIGIN: &str = "chrome-extension://oedomjkkbomffeiibpkncbdoajcjijpg/";
/// Set by the launcher, inherited by Chromium, read back here.
pub const ENV_PROFILE_DIR: &str = "FASTCHROME_PROFILE_DIR";
pub const ENV_FLAGS: &str = "FASTCHROME_FLAGS";
/// Hidden subcommand: `fastchrome relaunch-after-exit <browser pid>`.
pub const RELAUNCH: &str = "relaunch-after-exit";

const MAX_MESSAGE: usize = 64 * 1024;

/// Answers messages (a 4-byte length, then JSON) until Chromium closes the pipe.
pub fn serve() -> Result<()> {
    let dir = PathBuf::from(std::env::var_os(ENV_PROFILE_DIR).ok_or("not started by FastChrome")?);
    let mut len = [0u8; 4];
    while stdin().read_exact(&mut len).is_ok() {
        let len = u32::from_ne_bytes(len) as usize;
        if len > MAX_MESSAGE {
            return Err("message too long".into());
        }
        let mut body = vec![0u8; len];
        stdin().read_exact(&mut body)?;
        let (reply, relaunch) = match handle(&serde_json::from_slice(&body)?, &dir) {
            Ok(answer) => answer,
            Err(err) => (json!({"error": err.to_string()}), false),
        };
        let bytes = reply.to_string().into_bytes();
        let mut out = stdout().lock();
        out.write_all(&(bytes.len() as u32).to_ne_bytes())?;
        out.write_all(&bytes)?;
        out.flush()?;
        if relaunch {
            // Its own process group, because Chromium ends this process as it shuts down.
            Command::new(launch::own_exe()?)
                .args([RELAUNCH, &parent_id().to_string()])
                .process_group(0)
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .spawn()?;
        }
    }
    Ok(())
}

/// Returns the reply and whether the browser has to restart to apply it.
fn handle(msg: &Value, dir: &Path) -> Result<(Value, bool)> {
    let text = |key: &str| msg[key].as_str().ok_or_else(|| format!("missing {key}"));
    match msg["cmd"].as_str().unwrap_or_default() {
        "stats" => {
            let root = parent_id();
            let tree = memory::tree(root);
            let breakdown: Vec<Value> = tree
                .per_pid
                .iter()
                .take(12)
                .map(|&(pid, bytes)| {
                    json!({
                        "pid": pid,
                        "role": if pid == root { "browser" } else { "process" },
                        "mb": bytes / (1024 * 1024),
                    })
                })
                .collect();
            Ok((
                json!({
                    "physMb": tree.bytes / (1024 * 1024),
                    "processes": tree.processes,
                    "breakdown": breakdown,
                }),
                false,
            ))
        }
        "profiles" => {
            Ok((json!({"profiles": import::scan(&launch::home()), "flamesTheme": launch::theme_wanted(dir)}), false))
        }
        "import" => {
            let cookies = msg["cookies"].as_bool().unwrap_or(false);
            let target = calling_profile(dir, text("nonce")?)?;
            let items = import::stage(text("browser")?, text("profile")?, cookies, dir, &target)?;
            Ok((json!({"imported": items}), true))
        }
        "theme" => {
            launch::set_theme_wanted(dir, msg["on"].as_bool().ok_or("missing on")?)?;
            Ok((json!({}), true))
        }
        other => Err(format!("unknown command {other:?}").into()),
    }
}

/// Chromium does not say which of its profiles a message comes from. The extension saves a fresh
/// random value just before asking, so the profile whose files contain it is the one.
fn calling_profile(dir: &Path, nonce: &str) -> Result<String> {
    if nonce.len() < 32 {
        return Err("bad nonce".into());
    }
    for profile in std::fs::read_dir(dir)?.flatten() {
        let settings = profile.path().join("Local Extension Settings").join(ENGINE_ID);
        for file in std::fs::read_dir(settings).into_iter().flatten().flatten() {
            let bytes = std::fs::read(file.path()).unwrap_or_default();
            if bytes.windows(nonce.len()).any(|w| w == nonce.as_bytes()) {
                return profile.file_name().into_string().map_err(|_| "unreadable profile name".into());
            }
        }
    }
    Err("could not tell which profile this window belongs to. Please try again".into())
}

/// Quits the browser, waits until its files are closed, and starts it again. The next launch
/// applies whatever import is staged and reopens the same tabs.
pub fn relaunch(args: &[String]) -> Result<()> {
    let pid: u32 = args.first().ok_or("missing pid")?.parse()?;
    let flags: Vec<String> = serde_json::from_str(&std::env::var(ENV_FLAGS)?)?;
    // A browser without windows accepts the request but never acts on it.
    let headless = flags.iter().any(|f| f.starts_with("--headless"));
    if headless || !ask_to_quit(pid) {
        // Chromium writes its list of open tabs 2.5 s after a change and skips that when it is
        // killed, so doing it sooner would lose recently opened tabs.
        sleep(Duration::from_secs(3));
        unsafe { kill(pid as i32, SIGTERM) };
    }
    // Give up after a while: if the user chose to stay, quitting hours later must not reopen it.
    let deadline = Instant::now() + Duration::from_secs(60);
    while is_alive(pid) {
        if Instant::now() > deadline {
            return Err("the browser did not quit; the change applies the next time it starts".into());
        }
        sleep(Duration::from_millis(50));
    }

    let exe = launch::own_exe()?;
    let extra = "--restore-last-session".to_string();
    let args = flags.into_iter().filter(|f| *f != extra).chain([extra.clone()]);
    let app = exe.ancestors().find(|p| p.extension().is_some_and(|e| e == "app"));
    let err = match app {
        // Through LaunchServices, so the Dock and links from other apps find the new process.
        Some(app) => Command::new("/usr/bin/open").args(["-n", "-a"]).arg(app).arg("--args").args(args).exec(),
        None => Command::new(&exe).args(args).exec(),
    };
    Err(err.into())
}

/// Quits like the menu does, so pages can still ask about unsaved changes and running downloads.
fn ask_to_quit(pid: u32) -> bool {
    #[cfg(target_os = "macos")]
    return crate::mac::ask_to_quit(pid);
    #[cfg(not(target_os = "macos"))]
    {
        let _ = pid;
        false
    }
}

pub fn is_alive(pid: u32) -> bool {
    unsafe { kill(pid as i32, 0) == 0 }
}

const SIGTERM: i32 = 15;
unsafe extern "C" {
    fn kill(pid: i32, signal: i32) -> i32;
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn refuses_what_it_does_not_know() {
        for bad in [
            json!({"cmd": "run"}),
            json!({"cmd": "import"}),
            json!({"cmd": "import", "nonce": ""}),
            json!({"cmd": "theme"}),
            json!(null),
        ] {
            assert!(handle(&bad, Path::new("/nonexistent")).is_err(), "{bad}");
        }
    }

    #[test]
    fn extension_ids_match_the_manifests() {
        // An id is the start of the SHA-256 of the manifest's key, spelled with a-p.
        let engine = ORIGIN.trim_start_matches("chrome-extension://").trim_end_matches('/');
        for (folder, id) in [("extension", engine), ("theme", launch::THEME_ID)] {
            let manifest =
                std::fs::read_to_string(format!("{}/{folder}/manifest.json", env!("CARGO_MANIFEST_DIR"))).unwrap();
            let key = serde_json::from_str::<Value>(&manifest).unwrap()["key"].as_str().unwrap().to_string();
            let out = Command::new("sh")
                .args(["-c", &format!("echo {key} | openssl base64 -d -A | openssl dgst -sha256")])
                .output()
                .unwrap();
            let hex = String::from_utf8(out.stdout).unwrap();
            let hex = hex.trim().rsplit(' ').next().unwrap();
            let expect: String = hex[..32].chars().map(|c| (b'a' + c.to_digit(16).unwrap() as u8) as char).collect();
            assert_eq!(id, expect);
        }
    }
}
