//! Thin wrappers over the macOS system libraries: Keychain, CommonCrypto and SQLite.

use std::ffi::{CString, c_char, c_int, c_void};
use std::os::unix::ffi::OsStrExt;
use std::path::Path;
use std::ptr::{null, null_mut};

use crate::Result;

// ---------------------------------------------------------------- keychain

#[link(name = "Security", kind = "framework")]
unsafe extern "C" {
    fn SecKeychainFindGenericPassword(
        keychain: *const c_void,
        service_len: u32,
        service: *const u8,
        account_len: u32,
        account: *const u8,
        len: *mut u32,
        data: *mut *mut c_void,
        item: *mut c_void,
    ) -> c_int;
    fn SecKeychainItemFreeContent(attrs: *const c_void, data: *mut c_void) -> c_int;
}

/// Reads a browser's cookie secret. macOS asks the user first, naming FastChrome, and an
/// "Always Allow" covers this binary only (the `security` command would share it with everything).
pub fn keychain_secret(service: &str, account: &str) -> Result<Vec<u8>> {
    let (mut len, mut data) = (0u32, null_mut());
    let status = unsafe {
        SecKeychainFindGenericPassword(
            null(),
            service.len() as u32,
            service.as_ptr(),
            account.len() as u32,
            account.as_ptr(),
            &mut len,
            &mut data,
            null_mut(),
        )
    };
    match status {
        0 => {
            let secret = unsafe { std::slice::from_raw_parts(data.cast::<u8>(), len as usize) }.to_vec();
            unsafe { SecKeychainItemFreeContent(null(), data) };
            Ok(secret)
        }
        -25300 => Err(format!("the keychain has no \"{service}\" entry").into()),
        -128 | -25293 => {
            Err(format!("access to \"{service}\" was not allowed. Import again and choose Allow, or leave logins out")
                .into())
        }
        other => Err(format!("could not read \"{service}\" from the keychain (error {other})").into()),
    }
}

// ---------------------------------------------------------------- crypto

unsafe extern "C" {
    fn CCKeyDerivationPBKDF(
        algorithm: u32,
        password: *const u8,
        password_len: usize,
        salt: *const u8,
        salt_len: usize,
        prf: u32,
        rounds: u32,
        key: *mut u8,
        key_len: usize,
    ) -> c_int;
    fn CCCrypt(
        op: u32,
        algorithm: u32,
        options: u32,
        key: *const u8,
        key_len: usize,
        iv: *const u8,
        input: *const u8,
        input_len: usize,
        output: *mut u8,
        output_len: usize,
        written: *mut usize,
    ) -> c_int;
}

/// Chromium's os_crypt on macOS: PBKDF2-HMAC-SHA1, fixed salt, 1003 rounds, AES-128.
pub fn cookie_key(secret: &[u8]) -> Result<[u8; 16]> {
    const PBKDF2: u32 = 2;
    const HMAC_SHA1: u32 = 1;
    let salt = b"saltysalt";
    let mut key = [0u8; 16];
    let rc = unsafe {
        CCKeyDerivationPBKDF(
            PBKDF2,
            secret.as_ptr(),
            secret.len(),
            salt.as_ptr(),
            salt.len(),
            HMAC_SHA1,
            1003,
            key.as_mut_ptr(),
            key.len(),
        )
    };
    if rc == 0 { Ok(key) } else { Err(format!("key derivation failed ({rc})").into()) }
}

pub fn encrypt(key: &[u8; 16], plain: &[u8]) -> Option<Vec<u8>> {
    let pad = 16 - plain.len() % 16;
    let padded = [plain, &vec![pad as u8; pad]].concat();
    aes_cbc(ENCRYPT, key, &padded)
}

/// `None` if the padding is wrong, which means the wrong key. (CommonCrypto would strip bad
/// padding and report success, so check it here.)
pub fn decrypt(key: &[u8; 16], cipher: &[u8]) -> Option<Vec<u8>> {
    let mut plain = aes_cbc(DECRYPT, key, cipher)?;
    let pad = *plain.last()? as usize;
    let body = plain.len().checked_sub(pad)?;
    if pad == 0 || pad > 16 || plain[body..].iter().any(|b| *b as usize != pad) {
        return None;
    }
    plain.truncate(body);
    Some(plain)
}

const ENCRYPT: u32 = 0;
const DECRYPT: u32 = 1;

fn aes_cbc(op: u32, key: &[u8; 16], input: &[u8]) -> Option<Vec<u8>> {
    const AES: u32 = 0;
    const NO_PADDING: u32 = 0;
    let iv = [b' '; 16];
    let mut out = vec![0u8; input.len()];
    let mut written = 0;
    let rc = unsafe {
        CCCrypt(
            op,
            AES,
            NO_PADDING,
            key.as_ptr(),
            key.len(),
            iv.as_ptr(),
            input.as_ptr(),
            input.len(),
            out.as_mut_ptr(),
            out.len(),
            &mut written,
        )
    };
    (rc == 0 && written == input.len()).then_some(out)
}

// ---------------------------------------------------------------- sqlite

#[link(name = "sqlite3")]
unsafe extern "C" {
    fn sqlite3_open(path: *const c_char, db: *mut *mut c_void) -> c_int;
    fn sqlite3_close(db: *mut c_void) -> c_int;
    fn sqlite3_errmsg(db: *mut c_void) -> *const c_char;
    fn sqlite3_exec(
        db: *mut c_void,
        sql: *const c_char,
        cb: *const c_void,
        arg: *mut c_void,
        err: *mut *mut c_char,
    ) -> c_int;
    fn sqlite3_prepare_v2(
        db: *mut c_void,
        sql: *const c_char,
        len: c_int,
        stmt: *mut *mut c_void,
        tail: *mut *const c_char,
    ) -> c_int;
    fn sqlite3_step(stmt: *mut c_void) -> c_int;
    fn sqlite3_reset(stmt: *mut c_void) -> c_int;
    fn sqlite3_finalize(stmt: *mut c_void) -> c_int;
    fn sqlite3_column_int64(stmt: *mut c_void, col: c_int) -> i64;
    fn sqlite3_column_blob(stmt: *mut c_void, col: c_int) -> *const u8;
    fn sqlite3_column_bytes(stmt: *mut c_void, col: c_int) -> c_int;
    fn sqlite3_bind_int64(stmt: *mut c_void, idx: c_int, value: i64) -> c_int;
    fn sqlite3_bind_blob(stmt: *mut c_void, idx: c_int, data: *const u8, len: c_int, free: isize) -> c_int;
}

const ROW: c_int = 100;
const DONE: c_int = 101;
const COPY_THE_DATA: isize = -1; // SQLITE_TRANSIENT

pub struct Database(*mut c_void);

impl Drop for Database {
    fn drop(&mut self) {
        unsafe { sqlite3_close(self.0) };
    }
}

impl Database {
    pub fn open(path: &Path) -> Result<Self> {
        let path = CString::new(path.as_os_str().as_bytes())?;
        let mut db = null_mut();
        let rc = unsafe { sqlite3_open(path.as_ptr(), &mut db) };
        let db = Database(db); // even a failed open has to be closed
        if rc == 0 { Ok(db) } else { Err(db.error()) }
    }

    fn error(&self) -> Box<dyn std::error::Error + Send + Sync> {
        let msg = unsafe { std::ffi::CStr::from_ptr(sqlite3_errmsg(self.0)) };
        format!("sqlite: {}", msg.to_string_lossy()).into()
    }

    pub fn exec(&self, sql: &str) -> Result<()> {
        let sql = CString::new(sql)?;
        let rc = unsafe { sqlite3_exec(self.0, sql.as_ptr(), null(), null_mut(), null_mut()) };
        if rc == 0 { Ok(()) } else { Err(self.error()) }
    }

    /// Runs `sql` and hands every row's first two columns (integer, blob) to `row`.
    fn query(&self, sql: &str, mut row: impl FnMut(i64, &[u8])) -> Result<()> {
        let sql = CString::new(sql)?;
        let mut stmt = null_mut();
        if unsafe { sqlite3_prepare_v2(self.0, sql.as_ptr(), -1, &mut stmt, null_mut()) } != 0 {
            return Err(self.error());
        }
        let last = loop {
            match unsafe { sqlite3_step(stmt) } {
                ROW => unsafe {
                    let len = sqlite3_column_bytes(stmt, 1) as usize;
                    let data = sqlite3_column_blob(stmt, 1);
                    row(
                        sqlite3_column_int64(stmt, 0),
                        if data.is_null() { &[] } else { std::slice::from_raw_parts(data, len) },
                    );
                },
                other => break other,
            }
        };
        unsafe { sqlite3_finalize(stmt) };
        if last == DONE { Ok(()) } else { Err(self.error()) }
    }

    /// Folds a copied journal into the database file and checks the result for damage.
    pub fn settle(&self) -> Result<()> {
        self.exec("PRAGMA journal_mode=DELETE")?;
        let mut intact = false;
        self.query("SELECT 0, quick_check FROM pragma_quick_check", |_, text| intact = text == b"ok")?;
        if intact { Ok(()) } else { Err("damaged database".into()) }
    }

    /// Replaces each encrypted cookie value with what `change` returns; `None` keeps it.
    pub fn rewrite_cookies(&self, mut change: impl FnMut(&[u8]) -> Option<Vec<u8>>) -> Result<()> {
        let mut updates = vec![];
        self.query("SELECT rowid, encrypted_value FROM cookies WHERE length(encrypted_value) > 0", |id, blob| {
            if let Some(new) = change(blob) {
                updates.push((id, new));
            }
        })?;
        let mut stmt = null_mut();
        let sql = c"UPDATE cookies SET encrypted_value = ?1 WHERE rowid = ?2";
        if unsafe { sqlite3_prepare_v2(self.0, sql.as_ptr(), -1, &mut stmt, null_mut()) } != 0 {
            return Err(self.error());
        }
        let ok = updates.iter().all(|(id, blob)| unsafe {
            sqlite3_bind_blob(stmt, 1, blob.as_ptr(), blob.len() as c_int, COPY_THE_DATA) == 0
                && sqlite3_bind_int64(stmt, 2, *id) == 0
                && sqlite3_step(stmt) == DONE
                && sqlite3_reset(stmt) == 0
        });
        unsafe { sqlite3_finalize(stmt) };
        if ok { Ok(()) } else { Err(self.error()) }
    }
}

// ---------------------------------------------------------------- quitting

/// The same as choosing Quit from the menu. False if macOS does not know this process as an app.
pub fn ask_to_quit(pid: u32) -> bool {
    // AppKit is loaded here and not linked, because it would slow down every launch.
    unsafe {
        if dlopen(c"/System/Library/Frameworks/AppKit.framework/AppKit".as_ptr(), RTLD_LAZY).is_null() {
            return false;
        }
        // objc_msgSend has to be called with the exact signature of the method.
        let send = objc_msgSend as *const ();
        let find: unsafe extern "C" fn(Ptr, Ptr, i32) -> Ptr = std::mem::transmute(send);
        let terminate: unsafe extern "C" fn(Ptr, Ptr) -> bool = std::mem::transmute(send);
        let class = objc_getClass(c"NSRunningApplication".as_ptr());
        let app = find(class, sel_registerName(c"runningApplicationWithProcessIdentifier:".as_ptr()), pid as i32);
        !app.is_null() && terminate(app, sel_registerName(c"terminate".as_ptr()))
    }
}

type Ptr = *const std::ffi::c_void;
const RTLD_LAZY: i32 = 1;

#[link(name = "objc")]
unsafe extern "C" {
    fn objc_getClass(name: *const std::ffi::c_char) -> Ptr;
    fn sel_registerName(name: *const std::ffi::c_char) -> Ptr;
    fn objc_msgSend();
    fn dlopen(path: *const std::ffi::c_char, mode: i32) -> Ptr;
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn matches_an_independent_implementation() {
        // Vectors from Python's hashlib.pbkdf2_hmac and AES-128-CBC with an IV of 16 spaces.
        let key = cookie_key(b"secret").unwrap();
        assert_eq!(u128::from_be_bytes(key), 0x1a7404704ee35b4506624ed49171a534);
        let cipher = encrypt(&key, b"hello").unwrap();
        assert_eq!(u128::from_be_bytes(cipher[..].try_into().unwrap()), 0x1772261beb48aa9403768595deec0b41);
        assert_eq!(decrypt(&key, &cipher).unwrap(), b"hello");
        assert_eq!(decrypt(&cookie_key(b"other").unwrap(), &cipher), None);
        assert_eq!(decrypt(&key, b"not a multiple of 16"), None);
    }
}
