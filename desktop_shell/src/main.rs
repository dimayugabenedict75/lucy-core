//! Lucy Core desktop shell PROTOTYPE (plan V7 C2). One window, the chat page from Lucy Core (http://127.0.0.1:47820,
//! LUCY_PORT overrides), WebView2 instead of Electron's bundled Chromium. Prototype scope (the user's choice, session
//! 9): prove the microphone and the voice playback work in WebView2 and measure start time and RAM. It does NOT start
//! or stop Lucy Core (start her as usual first), has no tray and no avatar window yet.
//!
//! WebView2 flags (the same as Lucy Avatar): --use-fake-ui-for-media-stream answers the microphone prompt with "allow"
//! (the window only ever shows Lucy's own page: other sites open in the normal browser), and
//! --autoplay-policy=no-user-gesture-required lets her voice play without a click first.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::time::Instant;

use tao::dpi::LogicalSize;
use tao::event::{Event, WindowEvent};
use tao::event_loop::{ControlFlow, EventLoop};
use tao::window::WindowBuilder;
use wry::WebViewBuilder;

fn open_outside(url: &str) {
    #[cfg(windows)]
    {
        let _ = std::process::Command::new("explorer").arg(url).spawn();
    }
}

fn log_line(text: &str) {
    // runtime\logs\shell_probe.log next to the other logs (the release build has no console)
    let dir = std::env::current_exe().ok().and_then(|p| {
        p.ancestors().find(|a| a.join("runtime").is_dir()).map(|a| a.join("runtime").join("logs"))
    });
    if let Some(d) = dir {
        let _ = std::fs::create_dir_all(&d);
        use std::io::Write;
        if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(d.join("shell_probe.log")) {
            let _ = writeln!(f, "{text}");
        }
    }
    println!("{text}");
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let t0 = Instant::now();
    let port = std::env::var("LUCY_PORT").unwrap_or_else(|_| "47820".to_string());
    let base = format!("http://127.0.0.1:{port}");
    let event_loop = EventLoop::new();
    let window = WindowBuilder::new()
        .with_title("Lucy Core (WebView2 shell prototype)")
        .with_inner_size(LogicalSize::new(1280.0, 860.0))
        .build(&event_loop)?;
    let nav_base = base.clone();
    let new_base = base.clone();
    let builder = WebViewBuilder::new()
        .with_url(format!("{base}/").as_str())
        .with_devtools(true)
        .with_navigation_handler(move |url: String| {
            if url.starts_with(&nav_base) || url.starts_with("about:") || url.starts_with("data:") {
                true
            } else {
                open_outside(&url);                // links to other sites: the normal browser
                false
            }
        })
        .with_new_window_req_handler(move |url: String| {
            if !url.starts_with(&new_base) {
                open_outside(&url);
            }
            false
        })
        .with_on_page_load_handler(move |ev, url| {
            if let wry::PageLoadEvent::Finished = ev {
                log_line(&format!("page loaded {} ms after start: {url}", t0.elapsed().as_millis()));
            }
        });
    #[cfg(windows)]
    let builder = {
        use wry::WebViewBuilderExtWindows;
        builder.with_additional_browser_args(
            "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection --autoplay-policy=no-user-gesture-required --use-fake-ui-for-media-stream",
        )
    };
    let _webview = builder.build(&window)?;
    log_line(&format!("window + webview ready {} ms after start", t0.elapsed().as_millis()));

    event_loop.run(move |event, _, control_flow| {
        *control_flow = ControlFlow::Wait;
        if let Event::WindowEvent { event: WindowEvent::CloseRequested, .. } = event {
            *control_flow = ControlFlow::Exit;
        }
    });
}
