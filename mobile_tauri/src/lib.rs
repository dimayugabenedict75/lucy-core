//! Lucy on Android (plan V8 P1): a window onto the Lucy running on your PC, over Tailscale. The remote page gets no
//! native commands. Notifications are P2.
#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .run(tauri::generate_context!())
        .expect("Lucy mobile failed to start");
}
