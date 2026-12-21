//! Keeps two programs from changing one profile at the same time.
//!
//! These are `flock` locks: the kernel releases them when the holder exits or crashes, so unlike a
//! lock file or a stored process id they can never be left behind.

use std::fs::{File, OpenOptions, TryLockError};
use std::os::fd::AsRawFd;
use std::os::unix::fs::OpenOptionsExt;
use std::path::Path;
use std::thread::sleep;
use std::time::Duration;

use crate::Result;

/// Held by whoever may change the profile: the launcher while it prepares one, then the browser it
/// turns into, for as long as that runs. `fastchrome import` takes it too.
pub const PROFILE: &str = ".in-use";
/// Held while another browser's data is being copied into the staging folder.
pub const STAGING: &str = ".importing";

/// `None` if someone else has it. Released when the returned file is closed.
pub fn try_lock(dir: &Path, name: &str) -> Result<Option<File>> {
    let file = OpenOptions::new().write(true).create(true).truncate(false).mode(0o600).open(dir.join(name))?;
    // More than one try, because a process being started shares its parent's locks for an instant.
    for _ in 0..5 {
        match file.try_lock() {
            Ok(()) => return Ok(Some(file)),
            Err(TryLockError::WouldBlock) => sleep(Duration::from_millis(10)),
            Err(TryLockError::Error(e)) => return Err(e.into()),
        }
    }
    Ok(None)
}

/// Lets the program we `exec` into keep the lock. Chromium does not pass it on to its children.
pub fn keep_across_exec(lock: &File) -> Result<()> {
    if unsafe { fcntl(lock.as_raw_fd(), F_SETFD, 0) } == -1 {
        return Err(std::io::Error::last_os_error().into());
    }
    Ok(())
}

const F_SETFD: i32 = 2;
unsafe extern "C" {
    fn fcntl(fd: i32, cmd: i32, ...) -> i32;
}
