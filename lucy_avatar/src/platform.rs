#[cfg(windows)]
mod imp {
    use windows_sys::Win32::Foundation::POINT;
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetCursorPos, MessageBoxW, IDYES, MB_ICONERROR, MB_ICONQUESTION, MB_OK, MB_SETFOREGROUND, MB_TOPMOST, MB_YESNO,
    };

    fn wide(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(std::iter::once(0)).collect()
    }

    /// Cursor position in physical screen pixels.
    pub fn cursor_pos() -> Option<(i32, i32)> {
        let mut p = POINT { x: 0, y: 0 };
        let ok = unsafe { GetCursorPos(&mut p) };
        if ok != 0 {
            Some((p.x, p.y))
        } else {
            None
        }
    }

    pub fn error_box(title: &str, text: &str) {
        let (t, m) = (wide(title), wide(text));
        unsafe {
            MessageBoxW(std::ptr::null_mut(), m.as_ptr(), t.as_ptr(), MB_OK | MB_ICONERROR | MB_TOPMOST);
        }
    }

    pub fn ask_yes_no(title: &str, text: &str) -> bool {
        let (t, m) = (wide(title), wide(text));
        let r = unsafe {
            MessageBoxW(
                std::ptr::null_mut(),
                m.as_ptr(),
                t.as_ptr(),
                MB_YESNO | MB_ICONQUESTION | MB_TOPMOST | MB_SETFOREGROUND,
            )
        };
        r == IDYES
    }
}

#[cfg(not(windows))]
mod imp {
    use std::process::Command;

    /// No global cursor on Linux (Wayland forbids it). The page falls back to the mouse
    /// position inside the widget window.
    pub fn cursor_pos() -> Option<(i32, i32)> {
        None
    }

    /// zenity (GNOME/most desktops) or kdialog (KDE); stderr if neither is installed.
    pub fn error_box(title: &str, text: &str) {
        eprintln!("{title}: {text}");
        let ok = Command::new("zenity")
            .args(["--error", "--no-wrap", "--title", title, "--text", text])
            .status()
            .map(|s| s.code().is_some())
            .unwrap_or(false);
        if !ok {
            let _ = Command::new("kdialog").args(["--title", title, "--error", text]).status();
        }
    }

    /// Yes/No dialog via zenity or kdialog. Without either, the answer is No
    /// (set vts_auto_approve = true in bridge.toml instead).
    pub fn ask_yes_no(title: &str, text: &str) -> bool {
        if let Ok(s) = Command::new("zenity").args(["--question", "--no-wrap", "--title", title, "--text", text]).status() {
            return s.success();
        }
        if let Ok(s) = Command::new("kdialog").args(["--title", title, "--yesno", text]).status() {
            return s.success();
        }
        eprintln!("{title}: {text}\n(no zenity/kdialog found: request denied; set vts_auto_approve = true to allow)");
        false
    }
}

pub use imp::*;
