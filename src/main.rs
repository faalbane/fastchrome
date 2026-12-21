//! FastChrome's native side. One small binary with three jobs:
//!
//! * `fastchrome [flags] [urls]` prepares the profile, then `exec`s Chromium in place. Nothing of
//!   ours stays running next to the browser.
//! * Chromium starts it on demand as the engine extension's native messaging host (RAM readings,
//!   importing from another browser, switching the theme) and it exits after answering.
//! * `fastchrome import` and `fastchrome doctor` for the terminal.

mod host;
mod import;
mod launch;
mod lock;
#[cfg(target_os = "macos")]
mod mac;
mod memory;

use std::io::IsTerminal;
use std::process::ExitCode;

pub type Result<T> = std::result::Result<T, Box<dyn std::error::Error + Send + Sync>>;

const HELP: &str = "\
FastChrome: Chromium with memory-saving defaults

USAGE
  fastchrome [launch] [options] [chromium flags] [urls]
  fastchrome import [--list] [--browser ID] [--from-profile DIR] [--cookies]
  fastchrome doctor

LAUNCH OPTIONS
  --profile max|turbo|ultra  How hard to save memory (default: max)
  --profile-dir PATH         Keep browser data here instead of ~/.fastchrome/profiles/<profile>
  --binary PATH              Chromium binary to run
  --hot-tabs N               Tabs kept awake
  --idle-sec N               Put an unused tab to sleep after N seconds
  --ram-limit MB             Above this, keep only the visible tabs awake
  --no-blocker               Start with the tracker blocker off
  --no-extension             Do not load the FastChrome engine (no tab sleeping, no blocker)
  --no-theme                 Do not load the flames theme
  --no-onboarding            Do not open the welcome page on first run
  --consolidate-sites        One process per site. Saves memory, weakens isolation between tabs
  --print-command            Print the Chromium command as JSON instead of running it

Anything else starting with -- is passed to Chromium unchanged. After a lone -- everything is a URL.
";

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args_os().skip(1).map(|a| a.to_string_lossy().into_owned()).collect();
    let rest = args.get(1..).unwrap_or_default();
    let result = match args.first().map(String::as_str) {
        // Chromium passes the calling extension's origin as the first argument.
        Some(origin) if origin.starts_with("chrome-extension://") => host::serve(),
        Some(host::RELAUNCH) => host::relaunch(rest),
        Some("import") => import::run_cli(rest),
        Some("doctor") => launch::doctor(),
        Some("help" | "--help" | "-h") => {
            print!("{HELP}");
            Ok(())
        }
        Some("--version" | "-V") => {
            println!("FastChrome {}", env!("CARGO_PKG_VERSION"));
            Ok(())
        }
        Some("launch") => launch::run(rest),
        _ => launch::run(&args),
    };
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(err) => {
            eprintln!("fastchrome: {err}");
            show_alert(&err.to_string());
            ExitCode::FAILURE
        }
    }
}

/// Opened from the Dock there is no terminal to read, and nothing happening at all looks like a hang.
fn show_alert(message: &str) {
    let in_app = launch::own_exe().is_ok_and(|exe| exe.to_string_lossy().contains(".app/Contents/MacOS/"));
    if cfg!(target_os = "macos") && in_app && !std::io::stderr().is_terminal() {
        let script = "on run argv\ndisplay alert \"FastChrome could not start\" message (item 1 of argv)\nend run";
        let _ = std::process::Command::new("/usr/bin/osascript").args(["-e", script, message]).status();
    }
}
