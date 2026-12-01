#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod api;
mod config;
mod guard;
mod model;
mod platform;
mod state;
mod vts;

use anyhow::{bail, Context, Result};
use serde_json::{json, Value};
use state::{log, AppState, UserEvent, WindowCmd, WindowInfo};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::{Duration, Instant};
use tao::dpi::{LogicalSize, PhysicalPosition, PhysicalSize};
use tao::event::{Event, StartCause, WindowEvent};
use tao::event_loop::{ControlFlow, EventLoopBuilder};
use tao::window::{Window, WindowBuilder};
use tray_icon::menu::{CheckMenuItem, Menu, MenuEvent, MenuItem, PredefinedMenuItem};
use tray_icon::{Icon, TrayIcon, TrayIconBuilder};
use wry::WebViewBuilder;

struct Args {
    config: Option<PathBuf>,
    model: Option<String>,
    embedded: bool,
}

fn parse_args() -> Args {
    let mut a = Args { config: None, model: None, embedded: false };
    let mut it = std::env::args().skip(1);
    while let Some(x) = it.next() {
        match x.as_str() {
            "--config" => a.config = it.next().map(PathBuf::from),
            "--model" => a.model = it.next(),
            "--embedded" => a.embedded = true,
            _ => {}
        }
    }
    a
}

fn main() {
    if let Err(e) = run() {
        log(&format!("fatal: {e:#}"));
        // embedded (inside Lucy Core): nobody is there to click a message box; Lucy reads the log and the exit code
        if !std::env::args().any(|a| a == "--embedded") {
            platform::error_box("Live2D Bridge", &format!("{e:#}"));
        }
        std::process::exit(1);
    }
}

struct Tray {
    _icon: TrayIcon,
    show: CheckMenuItem,
    top: CheckMenuItem,
    ct_smart: CheckMenuItem,
    ct_full: CheckMenuItem,
    reset: MenuItem,
    reload: MenuItem,
    devtools: MenuItem,
    quit: MenuItem,
}

fn fallback_icon() -> Icon {
    let (w, h) = (32u32, 32u32);
    let mut rgba: Vec<u8> = Vec::with_capacity((w * h * 4) as usize);
    for y in 0..h {
        for x in 0..w {
            let (dx, dy) = (x as f32 - 15.5, y as f32 - 15.5);
            let px: [u8; 4] = if dx * dx + dy * dy < 225.0 { [236, 112, 160, 255] } else { [0, 0, 0, 0] };
            rgba.extend_from_slice(&px);
        }
    }
    Icon::from_rgba(rgba, w, h).expect("icon")
}

fn model_icon(st: &AppState) -> Icon {
    let Some(p) = st.pkg() else { return fallback_icon() };
    let Some(file) = &p.icon else { return fallback_icon() };
    match image::open(p.dir.join(file)) {
        Ok(img) => {
            let img = img.resize(64, 64, image::imageops::FilterType::Triangle).into_rgba8();
            let (w, h) = img.dimensions();
            Icon::from_rgba(img.into_raw(), w, h).unwrap_or_else(|_| fallback_icon())
        }
        Err(_) => fallback_icon(),
    }
}

fn build_tray(st: &AppState, ct: &str, on_top: bool) -> Result<Tray> {
    let menu = Menu::new();
    let show = CheckMenuItem::new("Visible", true, true, None);
    let top = CheckMenuItem::new("Always on top", true, on_top, None);
    let ct_smart = CheckMenuItem::new("Click-through empty areas", true, ct == "smart", None);
    let ct_full = CheckMenuItem::new("Click-through everything", true, ct == "full", None);
    let reset = MenuItem::new("Reset position and size", true, None);
    let reload = MenuItem::new("Reload model", true, None);
    let devtools = MenuItem::new("Open devtools", true, None);
    let quit = MenuItem::new("Quit", true, None);
    menu.append(&show)?;
    menu.append(&top)?;
    menu.append(&PredefinedMenuItem::separator())?;
    menu.append(&ct_smart)?;
    menu.append(&ct_full)?;
    menu.append(&PredefinedMenuItem::separator())?;
    menu.append(&reset)?;
    menu.append(&reload)?;
    menu.append(&devtools)?;
    menu.append(&PredefinedMenuItem::separator())?;
    menu.append(&quit)?;
    let icon = TrayIconBuilder::new()
        .with_menu(Box::new(menu))
        .with_tooltip(format!("Live2D Bridge (port {})", st.port))
        .with_icon(model_icon(st))
        .build()?;
    Ok(Tray { _icon: icon, show, top, ct_smart, ct_full, reset, reload, devtools, quit })
}

fn apply_click_through(window: &Window, mode: &str, hover: bool, ignoring: &mut bool) {
    let want = match mode {
        "full" => true,
        "smart" => !hover && platform::cursor_pos().is_some(),
        _ => false,
    };
    if want != *ignoring && window.set_ignore_cursor_events(want).is_ok() {
        *ignoring = want;
    }
}

fn reset_window(window: &Window, w: u32, h: u32) {
    let size = LogicalSize::new(w as f64, h as f64);
    window.set_inner_size(size);
    if let Some(m) = window.current_monitor() {
        let sf = m.scale_factor();
        let (pw, ph) = ((w as f64 * sf) as i32, (h as f64 * sf) as i32);
        let (mp, ms) = (m.position(), m.size());
        window.set_outer_position(PhysicalPosition::new(
            mp.x + ms.width as i32 - pw - (40.0 * sf) as i32,
            mp.y + ms.height as i32 - ph - (60.0 * sf) as i32,
        ));
    }
}

fn update_window_info(st: &AppState, window: &Window, ct: &str, on_top: bool) {
    let pos = window.outer_position().unwrap_or(PhysicalPosition::new(0, 0));
    let size = window.inner_size();
    *st.window_info.lock().unwrap() = WindowInfo {
        x: pos.x,
        y: pos.y,
        width: size.width,
        height: size.height,
        always_on_top: on_top,
        visible: window.is_visible(),
        click_through: ct.to_string(),
        scale: window.scale_factor(),
    };
    st.saved.lock().unwrap().window = Some([pos.x, pos.y, size.width as i32, size.height as i32]);
    st.mark_dirty();
}

fn run() -> Result<()> {
    let args = parse_args();
    let cfg_path = config::locate(args.config)?;
    let mut cfg = config::load(&cfg_path)?;
    if args.embedded {
        cfg.embedded = true;
    }
    // Lucy Core passes the API token in the environment (never written to a file).
    if let Ok(t) = std::env::var("LIVE2D_BRIDGE_TOKEN") {
        if !t.trim().is_empty() {
            cfg.api_token = t.trim().to_string();
        }
    }
    let model_path = args.model.clone().unwrap_or_else(|| cfg.model_path.clone());
    if model_path.trim().is_empty() {
        bail!(
            "No model set.\n\nPut the model folder path into model_path in:\n{}\n\nor start with:  live2d-bridge.exe --model \"C:\\path\\to\\model folder\"",
            cfg_path.display()
        );
    }
    let loopback = matches!(cfg.bind.as_str(), "127.0.0.1" | "localhost" | "::1");
    if !loopback && cfg.api_token.len() < 24 {
        bail!("bind = \"{}\" is reachable from other machines: set api_token (24+ characters) first.", cfg.bind);
    }
    let bind_host = if cfg.bind == "localhost" { "127.0.0.1".to_string() } else { cfg.bind.clone() };
    let listener = std::net::TcpListener::bind((bind_host.as_str(), cfg.port))
        .with_context(|| format!("port {} is busy (is the widget already running?)", cfg.port))?;
    listener.set_nonblocking(true)?;
    let vts_listener = if cfg.vts_port != 0 {
        match std::net::TcpListener::bind((bind_host.as_str(), cfg.vts_port)) {
            Ok(l) => {
                l.set_nonblocking(true)?;
                Some(l)
            }
            Err(e) => {
                log(&format!("VTS-compatible API off: port {} busy ({e}). Is VTube Studio running?", cfg.vts_port));
                None
            }
        }
    } else {
        None
    };
    let vts_port = if vts_listener.is_some() { cfg.vts_port } else { 0 };

    let event_loop = EventLoopBuilder::<UserEvent>::with_user_event().build();
    let proxy = event_loop.create_proxy();
    let st = Arc::new(AppState::new(cfg.clone(), cfg_path, vts_port, proxy.clone()));
    if let Err(e) = st.load_model(&model_path) {
        log(&format!("model load failed: {e:#}"));
        if !cfg.embedded {
            platform::error_box(
            "Live2D Bridge",
            &format!("Could not load the model:\n{e:#}\n\nThe widget starts empty. Load a model with POST /api/model/load."),
            );
        }
    }

    {
        let st = st.clone();
        std::thread::spawn(move || {
            let rt = tokio::runtime::Builder::new_multi_thread().worker_threads(2).enable_all().build().expect("tokio runtime");
            rt.block_on(api::serve(st, listener, vts_listener));
        });
    }

    if cfg.embedded {
        return run_embedded(event_loop, st);
    }

    // ----- window -----
    let saved_win = st.saved.lock().unwrap().window;
    let mut wb = WindowBuilder::new()
        .with_title("Live2D Bridge")
        .with_transparent(true)
        .with_decorations(false)
        .with_resizable(true)
        .with_always_on_top(cfg.window.always_on_top);
    match saved_win {
        Some([x, y, w, h]) if w > 50 && h > 50 => {
            wb = wb.with_position(PhysicalPosition::new(x, y)).with_inner_size(PhysicalSize::new(w as u32, h as u32));
        }
        _ => {
            wb = wb.with_inner_size(LogicalSize::new(cfg.window.width as f64, cfg.window.height as f64));
            if let Some(m) = event_loop.primary_monitor() {
                let sf = m.scale_factor();
                let (pw, ph) = ((cfg.window.width as f64 * sf) as i32, (cfg.window.height as f64 * sf) as i32);
                let (mp, ms) = (m.position(), m.size());
                wb = wb.with_position(PhysicalPosition::new(
                    mp.x + ms.width as i32 - pw - (40.0 * sf) as i32,
                    mp.y + ms.height as i32 - ph - (60.0 * sf) as i32,
                ));
            }
        }
    }
    #[cfg(windows)]
    {
        use tao::platform::windows::WindowBuilderExtWindows;
        wb = wb.with_skip_taskbar(!cfg.window.show_in_taskbar).with_undecorated_shadow(false);
    }
    #[cfg(target_os = "linux")]
    {
        use tao::platform::unix::WindowBuilderExtUnix;
        wb = wb.with_skip_taskbar(!cfg.window.show_in_taskbar);
    }
    let window = wb.build(&event_loop)?;

    // ----- webview -----
    let url = format!("http://127.0.0.1:{}/?r={}", cfg.port, st.secret);
    let ipc_proxy = proxy.clone();
    let builder = WebViewBuilder::new()
        .with_url(url.as_str())
        .with_transparent(true)
        .with_background_color((0, 0, 0, 0))
        .with_devtools(cfg.window.devtools || cfg!(debug_assertions))
        .with_ipc_handler(move |req: wry::http::Request<String>| {
            let _ = ipc_proxy.send_event(UserEvent::Ipc(req.into_body()));
        });
    #[cfg(windows)]
    let builder = {
        use wry::WebViewBuilderExtWindows;
        builder.with_additional_browser_args(
            "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection --autoplay-policy=no-user-gesture-required --use-fake-ui-for-media-stream",
        )
    };
    // Linux: WebKitGTK must be packed into the window's GTK box (works on X11 and Wayland).
    #[cfg(target_os = "linux")]
    let webview = {
        use tao::platform::unix::WindowExtUnix;
        use wry::WebViewBuilderExtUnix;
        let vbox = window.default_vbox().context("the window has no GTK container")?;
        builder.build_gtk(vbox)?
    };
    #[cfg(not(target_os = "linux"))]
    let webview = builder.build(&window)?;

    // ----- event loop -----
    let mut tray: Option<Tray> = None;
    let mut ct_mode = cfg.window.click_through.clone();
    // "smart" needs the global cursor position to wake the window up again, which Linux
    // (Wayland, and this build on X11) does not give us. Fall back to normal clicks there.
    if platform::cursor_pos().is_none() && ct_mode == "smart" {
        log("click_through = \"smart\" needs the global cursor position (Windows only); using \"off\"");
        ct_mode = "off".to_string();
    }
    let mut on_top = cfg.window.always_on_top;
    let mut ignoring = false;
    let mut hover = false;
    let mut last_cursor = (i32::MIN, i32::MIN);
    let (def_w, def_h) = (cfg.window.width, cfg.window.height);
    update_window_info(&st, &window, &ct_mode, on_top);

    event_loop.run(move |event, _target, control_flow| {
        *control_flow = ControlFlow::WaitUntil(Instant::now() + Duration::from_millis(33));
        let mut quit = false;
        let mut window_changed = false;

        match event {
            Event::NewEvents(StartCause::Init) => {
                match build_tray(&st, &ct_mode, on_top) {
                    Ok(t) => tray = Some(t),
                    Err(e) => log(&format!("tray icon failed: {e:#}")),
                }
                apply_click_through(&window, &ct_mode, hover, &mut ignoring);
            }
            Event::UserEvent(ev) => match ev {
                UserEvent::Ipc(text) => {
                    if let Ok(v) = serde_json::from_str::<Value>(&text) {
                        match v["t"].as_str() {
                            Some("drag") => {
                                let _ = window.drag_window();
                            }
                            Some("log") => log(&format!("page: {}", v["msg"].as_str().unwrap_or(""))),
                            Some("hover") => {
                                hover = v["v"].as_bool().unwrap_or(false);
                                apply_click_through(&window, &ct_mode, hover, &mut ignoring);
                            }
                            _ => {}
                        }
                    }
                }
                UserEvent::Window(cmd) => {
                    apply_window_cmd(&window, &cmd, &mut ct_mode, &mut on_top, def_w, def_h);
                    window_changed = true;
                }
                UserEvent::Devtools => webview.open_devtools(),
                UserEvent::Quit => quit = true,
            },
            Event::WindowEvent { event: WindowEvent::CloseRequested, .. } => quit = true,
            Event::WindowEvent { event: WindowEvent::Moved(_), .. }
            | Event::WindowEvent { event: WindowEvent::Resized(_), .. } => {
                update_window_info(&st, &window, &ct_mode, on_top);
            }
            _ => {}
        }

        while let Ok(ev) = MenuEvent::receiver().try_recv() {
            let Some(t) = &tray else { continue };
            if ev.id == *t.show.id() {
                window.set_visible(t.show.is_checked());
                window_changed = true;
            } else if ev.id == *t.top.id() {
                on_top = t.top.is_checked();
                window.set_always_on_top(on_top);
                window_changed = true;
            } else if ev.id == *t.ct_smart.id() {
                ct_mode = if t.ct_smart.is_checked() { "smart" } else { "off" }.to_string();
                window_changed = true;
            } else if ev.id == *t.ct_full.id() {
                ct_mode = if t.ct_full.is_checked() { "full" } else { "off" }.to_string();
                window_changed = true;
            } else if ev.id == *t.reset.id() {
                reset_window(&window, def_w, def_h);
                window.set_visible(true);
                st.set_transform(Some(0.0), Some(0.0), Some(0.0), Some(0.0), false, 300.0);
                window_changed = true;
            } else if ev.id == *t.reload.id() {
                if let Err(e) = st.reload_model() {
                    log(&format!("reload failed: {e:#}"));
                }
            } else if ev.id == *t.devtools.id() {
                webview.open_devtools();
            } else if ev.id == *t.quit.id() {
                quit = true;
            }
        }

        if window_changed {
            apply_click_through(&window, &ct_mode, hover, &mut ignoring);
            if let Some(t) = &tray {
                t.show.set_checked(window.is_visible());
                t.top.set_checked(on_top);
                t.ct_smart.set_checked(ct_mode == "smart");
                t.ct_full.set_checked(ct_mode == "full");
            }
            update_window_info(&st, &window, &ct_mode, on_top);
        }

        // Global cursor feed: gaze follow + smart click-through hit testing in the page.
        if let Some((cx, cy)) = platform::cursor_pos() {
            if (cx, cy) != last_cursor {
                last_cursor = (cx, cy);
                if let Ok(p) = window.inner_position() {
                    st.send(json!({"t": "cursor", "x": cx - p.x, "y": cy - p.y}));
                }
            }
        }

        if quit {
            st.save_now();
            tray = None;
            *control_flow = ControlFlow::Exit;
        }
    });
}

fn apply_window_cmd(window: &Window, cmd: &WindowCmd, ct: &mut String, on_top: &mut bool, def_w: u32, def_h: u32) {
    if cmd.reset {
        reset_window(window, def_w, def_h);
    }
    if cmd.width.is_some() || cmd.height.is_some() {
        let cur = window.inner_size();
        window.set_inner_size(PhysicalSize::new(cmd.width.unwrap_or(cur.width).max(80), cmd.height.unwrap_or(cur.height).max(80)));
    }
    if cmd.x.is_some() || cmd.y.is_some() {
        let cur = window.outer_position().unwrap_or(PhysicalPosition::new(0, 0));
        window.set_outer_position(PhysicalPosition::new(cmd.x.unwrap_or(cur.x), cmd.y.unwrap_or(cur.y)));
    }
    if let Some(b) = cmd.always_on_top {
        *on_top = b;
        window.set_always_on_top(b);
    }
    if let Some(b) = cmd.visible {
        window.set_visible(b);
    }
    if let Some(m) = &cmd.click_through {
        if ["off", "smart", "full"].contains(&m.as_str()) {
            *ct = m.clone();
        }
    }
}

/// Lucy Core mode: the HTTP/WS server runs on its own thread; this loop only keeps the process alive and ends it on
/// POST /api/quit. Window commands (/api/window, the tray, drag, devtools) have nothing to act on and are ignored.
fn run_embedded(event_loop: tao::event_loop::EventLoop<UserEvent>, st: Arc<AppState>) -> Result<()> {
    log("embedded mode: no window, the renderer is Lucy's page");
    event_loop.run(move |event, _target, control_flow| {
        *control_flow = ControlFlow::Wait;
        let _keep = &st;
        if let Event::UserEvent(UserEvent::Quit) = event {
            log("quit");
            *control_flow = ControlFlow::Exit;
        }
    })
}
