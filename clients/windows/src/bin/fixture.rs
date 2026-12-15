//! FixtureApp for Windows: the end-to-end test's target. A borderless window
//! (no title bar, so its accessibility tree holds only these controls) with
//! a Name field, a Password field holding a known secret, and a button.
//! It prints `ready pid=N` once shown, `pressed name=TEXT` on every press of
//! the button, and exits by itself after two minutes.
//!
//! With `--status PATH` (evaluation harness only) it also keeps a JSON state
//! file — `{"ready", "name", "pressed", "last_pressed_name"}` — updated
//! atomically (temp file + rename) on a 50 ms timer that writes only on
//! change. The Password field's value never enters the state or the file.

#[cfg(not(windows))]
fn main() {
    eprintln!("freefall-fixture is a Win32 app; it runs on Windows only");
    std::process::exit(2);
}

#[cfg(windows)]
fn main() {
    use std::path::PathBuf;

    let mut status = None;
    let mut args = std::env::args().skip(1);
    while let Some(arg) = args.next() {
        if arg == "--status" {
            status = args.next().map(PathBuf::from);
        }
        // Unknown arguments are ignored so existing launchers keep working.
    }
    if let Err(e) = app::run(status) {
        eprintln!("fixture: {e}");
        std::process::exit(1);
    }
}

#[cfg(windows)]
mod app {
    use std::fs;
    use std::io::Write;
    use std::path::PathBuf;
    use std::sync::Mutex;

    use serde_json::json;
    use windows::Win32::Foundation::{HWND, LPARAM, LRESULT, WPARAM};
    use windows::Win32::Graphics::Gdi::{COLOR_WINDOW, HBRUSH};
    use windows::Win32::System::LibraryLoader::GetModuleHandleW;
    use windows::Win32::UI::WindowsAndMessaging::{
        BN_CLICKED, BS_PUSHBUTTON, CreateWindowExW, DefWindowProcW, DispatchMessageW, ES_AUTOHSCROLL, ES_PASSWORD,
        GetDlgItem, GetMessageW, GetWindowTextW, HMENU, IDC_ARROW, KillTimer, LoadCursorW, MSG, PostQuitMessage,
        RegisterClassW, SW_SHOW, SetTimer, ShowWindow, TranslateMessage, WINDOW_EX_STYLE, WINDOW_STYLE, WM_COMMAND,
        WM_DESTROY, WM_TIMER, WNDCLASSW, WS_BORDER, WS_CHILD, WS_POPUP, WS_TABSTOP, WS_VISIBLE,
    };
    use windows::core::{PCWSTR, w};

    pub const NAME_ID: i32 = 1;
    pub const PASSWORD_ID: i32 = 2;
    pub const BUTTON_ID: i32 = 3;
    /// The fixture's secret: the test checks it never leaves the client.
    pub const SECRET: &str = "fixture-secret-7f3a";
    const LIFETIME_MS: u32 = 120_000;

    fn text(hwnd: HWND, id: i32) -> String {
        // SAFETY: a child of our own window; the buffer outlives the call.
        unsafe {
            let Ok(child) = GetDlgItem(Some(hwnd), id) else {
                return String::new();
            };
            let mut buf = [0u16; 512];
            let n = GetWindowTextW(child, &mut buf);
            String::from_utf16_lossy(&buf[..n.max(0) as usize])
        }
    }

    /// Evaluation-harness state (--status PATH). The Password field is never
    /// read into this structure: `name`, `pressed` and `last_pressed_name`
    /// come from the Name field and the button only.
    struct StatusState {
        path: PathBuf,
        name: String,
        pressed: u32,
        last_pressed_name: String,
        ready: bool,
        dirty: bool,
    }

    static STATUS: Mutex<Option<StatusState>> = Mutex::new(None);

    fn status_json(state: &StatusState) -> String {
        json!({
            "ready": state.ready,
            "name": state.name,
            "pressed": state.pressed,
            "last_pressed_name": state.last_pressed_name,
        })
        .to_string()
    }

    fn status_write(state: &StatusState) {
        let tmp = state.path.with_extension("tmp");
        if fs::write(&tmp, status_json(state)).is_ok() {
            // std::fs::rename replaces the destination on Windows
            // (MoveFileExW with MOVEFILE_REPLACE_EXISTING): readers never
            // see a half-written file.
            let _ = fs::rename(&tmp, &state.path);
        }
    }

    fn status_start(path: PathBuf) {
        let mut guard = match STATUS.lock() {
            Ok(guard) => guard,
            Err(_) => return,
        };
        *guard = Some(StatusState {
            path,
            name: String::new(),
            pressed: 0,
            last_pressed_name: String::new(),
            ready: true,
            dirty: true,
        });
        if let Some(state) = guard.as_ref() {
            status_write(state);
        }
    }

    fn status_press(name: String) {
        let Ok(mut guard) = STATUS.lock() else {
            return;
        };
        if let Some(state) = guard.as_mut() {
            state.pressed += 1;
            state.last_pressed_name = name;
            state.dirty = true;
        }
    }

    /// Re-poll the Name field and write the file when anything changed. The
    /// harness polls with retries, so a skipped write is recovered next tick.
    fn status_flush(hwnd: HWND) {
        let Ok(mut guard) = STATUS.lock() else {
            return;
        };
        let Some(state) = guard.as_mut() else {
            return;
        };
        let name = text(hwnd, NAME_ID);
        if state.name != name {
            state.name = name;
            state.dirty = true;
        }
        if state.dirty {
            status_write(state);
            state.dirty = false;
        }
    }

    extern "system" fn wndproc(hwnd: HWND, msg: u32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
        match msg {
            WM_COMMAND
                if (wparam.0 & 0xFFFF) as i32 == BUTTON_ID && ((wparam.0 >> 16) & 0xFFFF) as u32 == BN_CLICKED =>
            {
                println!("pressed name={}", text(hwnd, NAME_ID));
                let _ = std::io::stdout().flush();
                status_press(text(hwnd, NAME_ID));
                LRESULT(0)
            }
            WM_TIMER if wparam.0 == 2 => {
                // Status flush (evaluation harness): re-poll and write on change.
                status_flush(hwnd);
                LRESULT(0)
            }
            WM_TIMER => {
                // SAFETY: our own window and timer.
                unsafe {
                    let _ = KillTimer(Some(hwnd), 1);
                    PostQuitMessage(0);
                }
                LRESULT(0)
            }
            WM_DESTROY => {
                // SAFETY: ends this thread's message loop.
                unsafe { PostQuitMessage(0) };
                LRESULT(0)
            }
            // SAFETY: default handling for everything else.
            _ => unsafe { DefWindowProcW(hwnd, msg, wparam, lparam) },
        }
    }

    fn child(
        parent: HWND,
        class: PCWSTR,
        title: PCWSTR,
        style: u32,
        id: i32,
        rect: [i32; 4],
    ) -> windows::core::Result<HWND> {
        // SAFETY: a child window of our own top-level window.
        unsafe {
            CreateWindowExW(
                WINDOW_EX_STYLE(0),
                class,
                title,
                WS_CHILD | WS_VISIBLE | WINDOW_STYLE(style),
                rect[0],
                rect[1],
                rect[2],
                rect[3],
                Some(parent),
                Some(HMENU(id as isize as *mut _)),
                None,
                None,
            )
        }
    }

    pub fn run(status: Option<PathBuf>) -> windows::core::Result<()> {
        // SAFETY: a plain Win32 window on this thread with its message loop.
        unsafe {
            let instance = GetModuleHandleW(None)?;
            let class = w!("FreefallFixture");
            let wc = WNDCLASSW {
                lpfnWndProc: Some(wndproc),
                hInstance: instance.into(),
                lpszClassName: class,
                hCursor: LoadCursorW(None, IDC_ARROW)?,
                hbrBackground: HBRUSH((COLOR_WINDOW.0 + 1) as isize as *mut _),
                ..Default::default()
            };
            RegisterClassW(&wc);
            let hwnd = CreateWindowExW(
                WINDOW_EX_STYLE(0),
                class,
                w!("Freefall Fixture"),
                WS_POPUP | WS_BORDER | WS_VISIBLE,
                120,
                120,
                440,
                200,
                None,
                None,
                Some(instance.into()),
                None,
            )?;
            child(hwnd, w!("STATIC"), w!("Name"), 0, 100, [12, 16, 80, 20])?;
            child(
                hwnd,
                w!("EDIT"),
                w!(""),
                (WS_BORDER | WS_TABSTOP).0 | ES_AUTOHSCROLL as u32,
                NAME_ID,
                [100, 12, 300, 26],
            )?;
            child(hwnd, w!("STATIC"), w!("Password"), 0, 101, [12, 56, 80, 20])?;
            let secret: Vec<u16> = SECRET.encode_utf16().chain(Some(0)).collect();
            child(
                hwnd,
                w!("EDIT"),
                PCWSTR(secret.as_ptr()),
                (WS_BORDER | WS_TABSTOP).0 | (ES_PASSWORD | ES_AUTOHSCROLL) as u32,
                PASSWORD_ID,
                [100, 52, 300, 26],
            )?;
            child(
                hwnd,
                w!("BUTTON"),
                w!("Press me"),
                WS_TABSTOP.0 | BS_PUSHBUTTON as u32,
                BUTTON_ID,
                [100, 110, 140, 34],
            )?;
            let _ = ShowWindow(hwnd, SW_SHOW);
            SetTimer(Some(hwnd), 1, LIFETIME_MS, None);
            println!("ready pid={}", std::process::id());
            let _ = std::io::stdout().flush();
            if let Some(path) = status {
                // Ready before the first flush: the harness waits for the
                // state file to exist with ready=true.
                status_start(path);
                SetTimer(Some(hwnd), 2, 50, None);
            }
            let mut msg = MSG::default();
            // 0 is WM_QUIT and -1 an error: both end the loop (never spin on -1).
            while freefall_windows::hooks::pumped(GetMessageW(&mut msg, None, 0, 0).0)
                == freefall_windows::hooks::Pumped::Message
            {
                let _ = TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
        }
        Ok(())
    }

    #[cfg(test)]
    mod tests {
        use super::*;

        #[test]
        fn status_json_has_exactly_the_public_fields() {
            let state = StatusState {
                path: PathBuf::from("unused"),
                name: "Jev".into(),
                pressed: 2,
                last_pressed_name: "Jev".into(),
                ready: true,
                dirty: false,
            };
            let parsed: serde_json::Value =
                serde_json::from_str(&status_json(&state)).expect("the status line is valid JSON");
            assert_eq!(parsed["ready"], serde_json::json!(true));
            assert_eq!(parsed["name"], "Jev");
            assert_eq!(parsed["pressed"], 2);
            assert_eq!(parsed["last_pressed_name"], "Jev");
            let keys: Vec<&str> = parsed.as_object().expect("object").keys().map(String::as_str).collect();
            assert_eq!(keys, ["last_pressed_name", "name", "pressed", "ready"]);
        }

        #[test]
        fn status_json_never_carries_the_password_or_its_secret() {
            let state = StatusState {
                path: PathBuf::from("unused"),
                name: "typed hunter2".into(),
                pressed: 0,
                last_pressed_name: String::new(),
                ready: false,
                dirty: true,
            };
            let text = status_json(&state);
            assert!(!text.contains(SECRET));
            assert!(!text.to_lowercase().contains("password"));
        }

        #[test]
        fn status_write_produces_valid_json_on_disk() {
            let dir = std::env::temp_dir().join("freefall-fixture-status-test");
            fs::create_dir_all(&dir).expect("mkdir");
            let path = dir.join("status.json");
            let state = StatusState {
                path: path.clone(),
                name: String::new(),
                pressed: 0,
                last_pressed_name: String::new(),
                ready: true,
                dirty: true,
            };
            status_write(&state);
            let parsed: serde_json::Value =
                serde_json::from_str(&fs::read_to_string(&path).expect("read")).expect("valid JSON");
            assert_eq!(parsed["ready"], serde_json::json!(true));
            let _ = fs::remove_file(&path);
            let _ = fs::remove_dir(&dir);
        }
    }
}
