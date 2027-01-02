//! Lucy Core desktop app (plan V8 phase F). The window only shows Lucy's page;
//! the page gets no native commands. Stop / Restart in the page use HTTP, and this app reads the server's exit code
//! (0 = quit, 75 = restart).
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{channel, Receiver, RecvTimeoutError, Sender};
use std::sync::Mutex;
use std::thread::sleep;
use std::time::{Duration, Instant};

use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::webview::NewWindowResponse;
use tauri::{AppHandle, Manager, WebviewUrl, WebviewWindowBuilder};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind};

const RESTART_EXIT_CODE: i32 = 75; // must match api.py
const START_TIMEOUT: Duration = Duration::from_secs(180);
// Every window must pass the same ones: WebView2 refuses (0x8007139F) a second window with different settings.
const BROWSER_ARGS: &str = "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection --autoplay-policy=no-user-gesture-required --use-fake-ui-for-media-stream";

enum Cmd { Restart, Stop }
/// No window of its own accord: started with --hidden (the phone's "Turn on Lucy"), or restarted while only in the tray.
static QUIET: AtomicBool = AtomicBool::new(false);
struct Control(Mutex<Sender<Cmd>>);
/// The chat a clicked notification asked for (plan V9 P), until a window takes it.
static CHAT: Mutex<Option<String>> = Mutex::new(None);

/// Windows starts us with "lucy-chat:<id>" when a toast is clicked. Only plain ids go any further.
fn note_chat(args: impl IntoIterator<Item = String>) {
    for arg in args {
        let Some(id) = arg.strip_prefix("lucy-chat:") else { continue };
        let id = id.trim_end_matches('/');
        if !id.is_empty() && id.chars().all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_') {
            *CHAT.lock().unwrap() = Some(id.to_string());
        }
    }
}

fn port() -> u16 { std::env::var("LUCY_PORT").ok().and_then(|p| p.parse().ok()).unwrap_or(47820) }
fn base() -> String { format!("http://127.0.0.1:{}", port()) }
fn secs(n: u64) -> Duration { Duration::from_secs(n) }

/// LUCY_ROOT, else the first folder above the exe that holds src/lucy.
fn root() -> PathBuf {
    if let Some(r) = std::env::var_os("LUCY_ROOT") { return r.into(); }
    let exe = std::env::current_exe().unwrap_or_default();
    exe.ancestors().find(|a| a.join("src").join("lucy").is_dir()).map(PathBuf::from).unwrap_or_default()
}

/// One small request to Lucy; the status code, or None. The key goes in a header, never in the URL.
fn http(method: &str, path: &str) -> Option<u16> {
    let addr = SocketAddr::from(([127, 0, 0, 1], port()));
    let mut s = TcpStream::connect_timeout(&addr, secs(1)).ok()?;
    s.set_read_timeout(Some(secs(6))).ok()?;
    let key = std::env::var("DEV_API_KEY").unwrap_or_else(|_| "dev-harness".into());
    write!(s, "{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nX-API-Key: {key}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n", port()).ok()?;
    let mut head = [0u8; 12];
    s.read_exact(&mut head).ok()?;
    std::str::from_utf8(&head[9..12]).ok()?.parse().ok()
}
fn healthy() -> bool { http("GET", "/api/health") == Some(200) }
fn port_in_use() -> bool {
    TcpStream::connect_timeout(&SocketAddr::from(([127, 0, 0, 1], port())), Duration::from_millis(800)).is_ok()
}
fn wait_until(limit: Duration, mut done: impl FnMut() -> bool) -> bool {
    let t0 = Instant::now();
    while t0.elapsed() < limit {
        if done() { return true; }
        sleep(Duration::from_millis(400));
    }
    false
}

fn quiet(cmd: &mut Command) -> &mut Command {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    cmd
}

fn start_server() -> std::io::Result<Child> {
    let root = root();
    let logs = root.join("runtime").join("logs");
    std::fs::create_dir_all(&logs)?;
    let log_path = logs.join("desktop_server.log");
    if std::fs::metadata(&log_path).map(|m| m.len() > 5 * 1024 * 1024).unwrap_or(false) {
        let _ = std::fs::rename(&log_path, logs.join("desktop_server.log.old"));
    }
    let log = std::fs::OpenOptions::new().create(true).append(true).open(log_path)?;
    let (dir, exe) = if cfg!(windows) { ("Scripts", "python.exe") } else { ("bin", "python") };
    let home = PathBuf::from(std::env::var_os("USERPROFILE").or_else(|| std::env::var_os("HOME")).unwrap_or_default());
    let python = std::env::var_os("LUCY_PYTHON").map(PathBuf::from)
        .into_iter()
        .chain([root.join(".venv").join(dir).join(exe), home.join("venvs").join("agents-harness").join(dir).join(exe)])
        .find(|p| p.is_file())
        .unwrap_or_else(|| "python".into());
    quiet(Command::new(python).args(["-m", "lucy.server.server"]))
        .current_dir(&root)
        .env("PYTHONPATH", root.join("src"))
        .env("LUCY_ROOT", &root)
        .env("LUCY_SUPERVISED", "1")
        .env("PYTHONUNBUFFERED", "1")
        .env("PYTHONIOENCODING", "utf-8")
        .stdin(Stdio::null())
        .stdout(log.try_clone()?)
        .stderr(log)
        .spawn()
}

fn exited(child: &mut Child) -> Option<i32> {
    child.try_wait().ok().flatten().map(|s| s.code().unwrap_or(-1))
}
fn force_stop(child: &mut Child) {
    if cfg!(windows) {
        let _ = quiet(Command::new("taskkill").args(["/F", "/T", "/PID", &child.id().to_string()])).status();
        let _ = quiet(Command::new("taskkill").args(["/F", "/IM", "lucy_audio_server.exe"])).status();
    }
    let _ = child.kill();
    let _ = child.wait();
}
/// Ask the server to leave; kill the tree if it will not.
fn end_server(child: &mut Option<Child>, path: &str) {
    let asked = http("POST", path).is_some();
    match child.take() {
        Some(mut c) => {
            if !asked || !wait_until(secs(25), || exited(&mut c).is_some()) { force_stop(&mut c); }
        }
        None => { wait_until(secs(12), || !port_in_use()); } // attached: not our process
    }
}

/// runtime\logs\desktop_app.log: where the app got to (the release build has no console).
fn note(text: &str) {
    let dir = root().join("runtime").join("logs");
    let _ = std::fs::create_dir_all(&dir);
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(dir.join("desktop_app.log")) {
        let secs = std::time::UNIX_EPOCH.elapsed().map(|d| d.as_secs()).unwrap_or(0);
        let _ = writeln!(f, "{secs} {text}");
    }
}

// ---------------------------------------------------------------- windows
/// For event handlers (tray, second launch): on Windows, building a WebView2 window inside one deadlocks the app
/// (the Tauri docs warn about it), so it is done from another thread.
fn open_later(app: &AppHandle) {
    let app = app.clone();
    std::thread::spawn(move || open_window(&app));
}

fn open_window(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
        if let Some(id) = CHAT.lock().unwrap().take() {
            let _ = w.eval(&format!("window.lucyOpenChat && window.lucyOpenChat({id:?});"));
        }
        return;
    }
    let origin = base();
    let query = CHAT.lock().unwrap().take().map(|id| format!("?chat={id}")).unwrap_or_default();
    let url: tauri::Url = format!("{origin}/{query}").parse().expect("local url");
    let outside = |u: &tauri::Url| {
        if matches!(u.scheme(), "http" | "https" | "mailto") {
            let _ = tauri_plugin_opener::open_url(u.as_str(), None::<&str>);
        }
    };
    let builder = WebviewWindowBuilder::new(app, "main", WebviewUrl::External(url))
        .title("Lucy")
        .inner_size(1320.0, 880.0)
        .min_inner_size(420.0, 560.0)
        .zoom_hotkeys_enabled(true)
        .disable_drag_drop_handler() // the page does its own drag and drop (V7 C1)
        .additional_browser_args(BROWSER_ARGS)
        .on_navigation(move |u| {
            let local = u.as_str().starts_with(&format!("{origin}/")) || matches!(u.scheme(), "about" | "data" | "blob");
            if !local { outside(u); }
            local
        })
        .on_new_window(move |u, _| { outside(&u); NewWindowResponse::Deny });
    note("window: creating");
    match builder.build() {
        Ok(_) => note("window: created"),
        Err(e) => note(&format!("window: {e}")),
    }
}
/// The window after a start or restart, unless we are keeping to the tray.
fn show_after_start(app: &AppHandle) {
    if !QUIET.load(Ordering::SeqCst) { open_window(app); }
}
fn show_splash(app: &AppHandle, message: &str) {
    if QUIET.load(Ordering::SeqCst) { return; }
    if let Some(w) = app.get_webview_window("main") { let _ = w.destroy(); }
    let set = format!("window.lucyMsg = {message:?};");
    if let Some(w) = app.get_webview_window("splash") { // already up: only change the words
        let _ = w.eval(&format!("{set} document.getElementById('msg').textContent = window.lucyMsg;"));
        return;
    }
    let _ = WebviewWindowBuilder::new(app, "splash", WebviewUrl::App("splash.html".into()))
        .title("Lucy").additional_browser_args(BROWSER_ARGS).initialization_script(&set)
        .inner_size(360.0, 300.0).decorations(false).resizable(false).center().build();
}
fn close_splash(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("splash") { let _ = w.destroy(); }
}
fn ask(app: &AppHandle, message: &str, yes: &str) -> bool {
    app.dialog()
        .message(format!("{message}\n\nLog: runtime\\logs\\desktop_server.log"))
        .title("Lucy Core")
        .kind(MessageDialogKind::Error)
        .buttons(MessageDialogButtons::OkCancelCustom(yes.into(), "Exit".into()))
        .blocking_show()
}

// ---------------------------------------------------------------- the controller thread
/// Attach to a running Lucy, or start one. None = the user chose Exit. Some(None) = attached.
fn launch(app: &AppHandle, waiting: &str) -> Option<Option<Child>> {
    loop {
        note(&format!("launch: checking port {}", port()));
        if healthy() { note("launch: attaching"); show_after_start(app); close_splash(app); return Some(None); }
        show_splash(app, waiting);
        let problem = if port_in_use() {
            if wait_until(secs(90), healthy) { continue; }
            format!("Port {} is in use by something that does not answer as Lucy Core.", port())
        } else {
            note("launch: starting Lucy Core");
            match start_server() {
                Err(e) => format!("Could not start Lucy Core: {e}"),
                Ok(mut child) => {
                    let mut code = None;
                    wait_until(START_TIMEOUT, || { code = exited(&mut child); code.is_some() || healthy() });
                    if code.is_none() && healthy() { show_after_start(app); close_splash(app); return Some(Some(child)); }
                    match code {
                        Some(c) => format!("Lucy Core exited during startup (exit code {c})."),
                        None => { force_stop(&mut child); "Lucy Core did not answer within 3 minutes.".into() }
                    }
                }
            }
        };
        note(&problem);
        let again = ask(app, &problem, "Try again");
        close_splash(app);
        if !again { return None; }
    }
}

fn control(app: AppHandle, rx: Receiver<Cmd>) {
    let Some(mut child) = launch(&app, "Starting Lucy…") else { return app.exit(0) };
    let mut silent = 0;
    loop {
        let mut restart = false;
        if app.get_webview_window("splash").is_none() {
            QUIET.store(app.get_webview_window("main").is_none(), Ordering::SeqCst);
        }
        match rx.recv_timeout(secs(1)) {
            Ok(Cmd::Stop) => { show_splash(&app, "Stopping Lucy…"); end_server(&mut child, "/api/server/stop"); break; }
            Ok(Cmd::Restart) => {
                show_splash(&app, "Restarting Lucy…");
                end_server(&mut child, "/api/server/restart");
                restart = true;
            }
            Err(RecvTimeoutError::Disconnected) => break,
            Err(RecvTimeoutError::Timeout) => match child.as_mut() {
                Some(c) => match exited(c) {
                    Some(0) => break,
                    Some(RESTART_EXIT_CODE) => restart = true,
                    Some(code) => {
                        if !ask(&app, &format!("Lucy Core stopped unexpectedly (exit code {code})."), "Restart Lucy Core") { break; }
                        restart = true;
                    }
                    None => {}
                },
                None => { // attached: follow it; gone for about 40 s = stopped from elsewhere
                    silent = if port_in_use() { 0 } else { silent + 1 };
                    if silent >= 10 {
                        if !wait_until(secs(30), healthy) { break; }
                        silent = 0;
                        if let Some(w) = app.get_webview_window("main") { let _ = w.reload(); }
                    }
                }
            },
        }
        if restart {
            show_splash(&app, "Restarting Lucy…");
            wait_until(secs(15), || !port_in_use());
            match launch(&app, "Restarting Lucy…") { Some(c) => child = c, None => break }
            silent = 0;
        }
    }
    app.exit(0);
}

fn send(app: &AppHandle, cmd: Cmd) {
    let _ = app.state::<Control>().0.lock().unwrap().send(cmd);
}

fn main() {
    QUIET.store(std::env::args().any(|a| a == "--hidden"), Ordering::SeqCst);
    note_chat(std::env::args());
    let (tx, rx) = channel();
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, args, _| {
            note_chat(args.clone());
            if !args.iter().any(|a| a == "--hidden") { open_later(app) }
        })) // must be first
        .plugin(tauri_plugin_window_state::Builder::new().with_denylist(&["splash"]).build())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .manage(Control(Mutex::new(tx)))
        .setup(|app| {
            let item = |id: &str, text: &str| MenuItem::with_id(app, id, text, true, None::<&str>);
            let menu = Menu::with_items(app, &[
                &item("open", "Open Lucy")?,
                &item("browser", "Open in browser")?,
                &item("reload", "Reload page")?,
                &PredefinedMenuItem::separator(app)?,
                &item("restart", "Restart Lucy Core")?,
                &item("stop", "Stop Lucy Core (exit)")?,
            ])?;
            TrayIconBuilder::new()
                .icon(app.default_window_icon().expect("bundled icon").clone())
                .tooltip("Lucy Core")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, e| match e.id.as_ref() {
                    "open" => open_later(app),
                    "browser" => { let _ = tauri_plugin_opener::open_url(base(), None::<&str>); }
                    "reload" => if let Some(w) = app.get_webview_window("main") { let _ = w.reload(); },
                    "restart" => send(app, Cmd::Restart),
                    "stop" => send(app, Cmd::Stop),
                    _ => {}
                })
                .on_tray_icon_event(|tray, e| {
                    if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = e {
                        open_later(tray.app_handle());
                    }
                })
                .build(app)?;
            let handle = app.handle().clone();
            std::thread::spawn(move || control(handle, rx));
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("Lucy desktop failed to start")
        .run(|_, event| {
            // closing the last window keeps Lucy in the tray; only app.exit() (which carries a code) leaves
            if let tauri::RunEvent::ExitRequested { api, code: None, .. } = event { api.prevent_exit(); }
        });
}
