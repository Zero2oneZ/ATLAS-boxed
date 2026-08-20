// yabs_scanner — WASM driver for controlling + scanning http://localhost:7000/yabs
//
// Exports:
//   init()               → called once after wasm load
//   on_event(ptr, len)   → called for every event JSON from host
//   get_report() → ptr   → returns scan report JSON (caller must free)
//
// Imports from host (env):
//   host_log(ptr, len)
//   host_navigate(url_ptr, url_len)
//   host_click(x, y, button)
//   host_type(text_ptr, text_len)
//   host_get_dom() → ptr
//   host_screenshot() → ptr
//   host_eval(js_ptr, js_len)
//   malloc(size) → ptr
//   free(ptr)

#[no_mangle]
pub extern "C" fn init() {
    log("[yabs_scanner] init — target: http://localhost:7000/yabs");
    // Immediately request navigation
    navigate("http://localhost:7000/yabs");
}

#[no_mangle]
pub extern "C" fn on_event(ptr: *const u8, len: usize) {
    let json = unsafe { core::str::from_utf8_unchecked(core::slice::from_raw_parts(ptr, len)) };

    // Simple event routing without stdlib JSON parser
    if json.contains("\"t\":\"page.loaded\"") {
        log("[yabs_scanner] page loaded — requesting DOM scan");
        // Trigger DOM capture via host
        let _dom = get_dom();
        // In a real driver we'd parse the DOM here; for now we log receipt
        log("[yabs_scanner] DOM captured (check host logs)");
    }

    if json.contains("\"t\":\"mouse") {
        // Track mouse for interactive elements
        if let Some((x, y)) = extract_xy(json) {
            log_xy(x, y);
        }
    }

    if json.contains("\"t\":\"click\"") {
        log("[yabs_scanner] click event received");
    }
}

#[no_mangle]
pub extern "C" fn get_report() -> *mut u8 {
    let report = r#"{"status":"scanning","target":"http://localhost:7000/yabs","findings":[]}"#;
    copy_to_host(report)
}

// ── host imports ───────────────────────────────────────────────────────────

extern "C" {
    fn host_log(ptr: *const u8, len: usize);
    fn host_navigate(ptr: *const u8, len: usize);
    fn host_click(x: i32, y: i32, button: i32);
    fn host_type(ptr: *const u8, len: usize);
    fn host_get_dom() -> *mut u8;
    fn host_screenshot() -> *mut u8;
    fn host_eval(ptr: *const u8, len: usize);
    fn malloc(size: usize) -> *mut u8;
    fn free(ptr: *mut u8);
}

// ── helpers ────────────────────────────────────────────────────────────────

fn log(msg: &str) {
    unsafe { host_log(msg.as_ptr(), msg.len()) };
}

fn navigate(url: &str) {
    unsafe { host_navigate(url.as_ptr(), url.len()) };
}

fn get_dom() -> *mut u8 {
    unsafe { host_get_dom() }
}

fn copy_to_host(s: &str) -> *mut u8 {
    let len = s.len();
    let ptr = unsafe { malloc(len + 1) };
    if ptr.is_null() {
        return core::ptr::null_mut();
    }
    unsafe {
        core::ptr::copy_nonoverlapping(s.as_ptr(), ptr, len);
        ptr.add(len).write(0);
    }
    ptr
}

fn extract_xy(json: &str) -> Option<(i32, i32)> {
    let x = extract_num_after(json, "\"x\"")?;
    let y = extract_num_after(json, "\"y\"")?;
    Some((x, y))
}

fn log_xy(x: i32, y: i32) {
    // Minimal no-alloc logging using static buffer trick
    // Not implemented to avoid complexity; just log presence
    log("[yabs_scanner] mouse event with coordinates");
}

fn extract_num_after(haystack: &str, needle: &str) -> Option<i32> {
    let bytes = haystack.as_bytes();
    let needle_bytes = needle.as_bytes();
    if needle_bytes.is_empty() || bytes.len() < needle_bytes.len() {
        return None;
    }
    'outer: for i in 0..=bytes.len() - needle_bytes.len() {
        for j in 0..needle_bytes.len() {
            if bytes[i + j] != needle_bytes[j] {
                continue 'outer;
            }
        }
        // Found needle at i
        let mut pos = i + needle.len();
        // Skip whitespace, colon, comma
        while pos < bytes.len() {
            let c = bytes[pos] as char;
            if c == ' ' || c == ':' || c == ',' || c == '\t' || c == '\n' || c == '\r' {
                pos += 1;
                continue;
            }
            break;
        }
        // Parse optional minus + digits
        let mut neg = false;
        if pos < bytes.len() && bytes[pos] == b'-' {
            neg = true;
            pos += 1;
        }
        let mut num: i32 = 0;
        let mut has_digit = false;
        while pos < bytes.len() && bytes[pos] >= b'0' && bytes[pos] <= b'9' {
            has_digit = true;
            num = num * 10 + (bytes[pos] - b'0') as i32;
            pos += 1;
        }
        if !has_digit {
            return None;
        }
        return Some(if neg { -num } else { num });
    }
    None
}
