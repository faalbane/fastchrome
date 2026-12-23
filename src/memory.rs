//! Physical memory of a process and all its descendants, straight from the kernel.

#[derive(Default)]
pub struct Tree {
    pub bytes: u64,
    pub processes: usize,
    pub per_pid: Vec<(u32, u64)>,
}

/// Sums `root` and its descendants, leaving out this process (Chromium is our parent when we are
/// asked for a reading).
pub fn tree(root: u32) -> Tree {
    let me = std::process::id();
    let mut total = Tree::default();
    let mut stack = vec![root];
    while let Some(pid) = stack.pop() {
        if pid == me {
            continue;
        }
        stack.extend(sys::children(pid));
        if let Some(bytes) = sys::footprint(pid) {
            total.bytes += bytes;
            total.processes += 1;
            total.per_pid.push((pid, bytes));
        }
    }
    total.per_pid.sort_by_key(|p| std::cmp::Reverse(p.1));
    total
}

pub fn physical_ram_mb() -> u64 {
    sys::physical_ram() / (1024 * 1024)
}

#[cfg(target_os = "macos")]
mod sys {
    use std::ffi::{c_char, c_int, c_void};

    unsafe extern "C" {
        fn proc_listchildpids(ppid: c_int, buffer: *mut c_void, size: c_int) -> c_int;
        fn proc_pid_rusage(pid: c_int, flavor: c_int, buffer: *mut c_void) -> c_int;
        fn sysctlbyname(name: *const c_char, old: *mut c_void, len: *mut usize, new: *mut c_void, n: usize) -> c_int;
    }

    pub fn children(pid: u32) -> Vec<u32> {
        let mut buf = vec![0u32; 4096];
        // Returns the number of pids, not the number of bytes.
        let n = unsafe { proc_listchildpids(pid as c_int, buf.as_mut_ptr().cast(), size_of_val(&buf[..]) as c_int) };
        buf.truncate(n.max(0) as usize);
        buf
    }

    /// `ri_phys_footprint`, the number Activity Monitor calls "Memory".
    pub fn footprint(pid: u32) -> Option<u64> {
        const RUSAGE_INFO_V4: c_int = 4;
        const PHYS_FOOTPRINT: usize = 9; // u64 index in rusage_info_v4: a 16-byte uuid, then 7 counters
        let mut info = [0u64; 64]; // the struct is 296 bytes
        let rc = unsafe { proc_pid_rusage(pid as c_int, RUSAGE_INFO_V4, info.as_mut_ptr().cast()) };
        (rc == 0).then_some(info[PHYS_FOOTPRINT])
    }

    pub fn physical_ram() -> u64 {
        let mut ram = 0u64;
        let mut len = size_of::<u64>();
        unsafe { sysctlbyname(c"hw.memsize".as_ptr(), (&raw mut ram).cast(), &mut len, std::ptr::null_mut(), 0) };
        ram
    }
}

#[cfg(not(target_os = "macos"))]
mod sys {
    use std::fs;

    pub fn children(pid: u32) -> Vec<u32> {
        let Ok(proc) = fs::read_dir("/proc") else { return vec![] };
        proc.filter_map(|e| e.ok()?.file_name().to_str()?.parse::<u32>().ok())
            .filter(|p| parent(*p) == Some(pid))
            .collect()
    }

    fn parent(pid: u32) -> Option<u32> {
        let stat = fs::read_to_string(format!("/proc/{pid}/stat")).ok()?;
        // "pid (comm) state ppid ...": comm may itself contain spaces and parentheses.
        stat.rsplit_once(')')?.1.split_whitespace().nth(1)?.parse().ok()
    }

    /// Proportional set size: shared pages are divided between the processes sharing them.
    pub fn footprint(pid: u32) -> Option<u64> {
        kb_field(&format!("/proc/{pid}/smaps_rollup"), "Pss:")
    }

    pub fn physical_ram() -> u64 {
        kb_field("/proc/meminfo", "MemTotal:").unwrap_or(0)
    }

    fn kb_field(file: &str, name: &str) -> Option<u64> {
        let text = fs::read_to_string(file).ok()?;
        let line = text.lines().find(|l| l.starts_with(name))?;
        Some(line.split_whitespace().nth(1)?.parse::<u64>().ok()? * 1024)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::process::Command;

    #[test]
    fn counts_every_child_process() {
        let mut kids: Vec<_> = (0..12).map(|_| Command::new("sleep").arg("5").spawn().unwrap()).collect();
        let seen = sys::children(std::process::id());
        for kid in &kids {
            assert!(seen.contains(&kid.id()), "child {} is missing from {seen:?}", kid.id());
        }
        assert!(tree(kids[0].id()).bytes > 0);
        for kid in &mut kids {
            kid.kill().unwrap();
            kid.wait().unwrap();
        }
    }

    #[test]
    fn knows_how_much_ram_the_machine_has() {
        assert!(physical_ram_mb() > 256);
    }
}
