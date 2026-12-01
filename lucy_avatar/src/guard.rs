use crate::state::AppState;
use axum::extract::{Request, State};
use axum::http::{header, HeaderMap, StatusCode};
use axum::middleware::Next;
use axum::response::{IntoResponse, Response};
use axum::Json;
use serde_json::json;
use std::sync::Arc;

pub fn ct_eq(a: &str, b: &str) -> bool {
    let (a, b) = (a.as_bytes(), b.as_bytes());
    if a.len() != b.len() {
        return false;
    }
    a.iter().zip(b).fold(0u8, |acc, (x, y)| acc | (x ^ y)) == 0
}

/// Blocks DNS-rebinding: only loopback host names are accepted.
pub fn host_ok(h: &HeaderMap, port: u16) -> bool {
    let Some(host) = h.get(header::HOST).and_then(|v| v.to_str().ok()) else { return false };
    let host = host.to_ascii_lowercase();
    ["127.0.0.1", "localhost", "[::1]"].iter().any(|a| host == *a || host == format!("{a}:{port}"))
}

/// Blocks web pages (cross-origin fetch, form posts, websockets) from driving the widget.
pub fn origin_ok(origin: &str, port: u16) -> bool {
    ["http://127.0.0.1", "http://localhost"].iter().any(|a| origin == format!("{a}:{port}"))
}

pub fn token_ok(st: &AppState, h: &HeaderMap) -> bool {
    let tok = &st.cfg.api_token;
    if tok.is_empty() {
        return true;
    }
    if let Some(v) = h.get("x-api-key").and_then(|v| v.to_str().ok()) {
        if ct_eq(v.trim(), tok) {
            return true;
        }
    }
    if let Some(v) = h.get(header::AUTHORIZATION).and_then(|v| v.to_str().ok()) {
        if let Some(b) = v.strip_prefix("Bearer ") {
            return ct_eq(b.trim(), tok);
        }
    }
    false
}

/// The renderer page gets a per-launch cookie; model files, audio and the renderer socket need it.
pub fn cookie_ok(st: &AppState, h: &HeaderMap) -> bool {
    h.get_all(header::COOKIE)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|s| s.split(';'))
        .any(|c| c.trim().strip_prefix("lb_r=").map(|v| ct_eq(v, &st.secret)).unwrap_or(false))
}

fn deny(code: StatusCode, msg: &str) -> Response {
    (code, Json(json!({"ok": false, "error": msg}))).into_response()
}

pub async fn guard(State(st): State<Arc<AppState>>, req: Request, next: Next) -> Response {
    let h = req.headers();
    if st.loopback && !host_ok(h, st.port) {
        return deny(StatusCode::FORBIDDEN, "host not allowed");
    }
    if let Some(o) = h.get(header::ORIGIN) {
        if !origin_ok(o.to_str().unwrap_or(""), st.port) {
            return deny(StatusCode::FORBIDDEN, "origin not allowed");
        }
    }
    let path = req.uri().path();
    if (path.starts_with("/api/") || path == "/ws/events") && !token_ok(&st, h) {
        return deny(StatusCode::UNAUTHORIZED, "missing or wrong API token");
    }
    next.run(req).await
}
