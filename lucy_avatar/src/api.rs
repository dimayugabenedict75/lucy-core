use crate::guard;
use crate::model::{self, CustomInput, Mapping, ModelPackage};
use crate::state::{log, AppState, UserEvent, WindowCmd};
use axum::body::Bytes;
use axum::extract::ws::{Message, WebSocket, WebSocketUpgrade};
use axum::extract::{DefaultBodyLimit, Path, Query, State};
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{delete, get, post};
use axum::{Json, Router};
use futures_util::{SinkExt, StreamExt};
use rust_embed::RustEmbed;
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap};
use std::path::PathBuf;
use std::sync::atomic::Ordering;
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::broadcast::error::RecvError;

#[derive(RustEmbed)]
#[folder = "web/"]
struct Assets;

type St = State<Arc<AppState>>;

pub const GESTURES: &[&str] = &["nod", "shake", "tilt", "bounce", "jump", "think", "lookaway", "wave"];

// ---------- errors / helpers ----------

pub struct ApiError(StatusCode, String);

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        (self.0, Json(json!({"ok": false, "error": self.1}))).into_response()
    }
}

impl From<anyhow::Error> for ApiError {
    fn from(e: anyhow::Error) -> Self {
        ApiError(StatusCode::BAD_REQUEST, format!("{e:#}"))
    }
}

fn bad(m: impl Into<String>) -> ApiError {
    ApiError(StatusCode::BAD_REQUEST, m.into())
}

fn not_found(m: impl Into<String>) -> ApiError {
    ApiError(StatusCode::NOT_FOUND, m.into())
}

type R = Result<Json<Value>, ApiError>;

fn okj(v: Value) -> R {
    Ok(Json(v))
}

fn ok() -> R {
    okj(json!({"ok": true}))
}

fn need_pkg(st: &AppState) -> Result<Arc<ModelPackage>, ApiError> {
    st.pkg().ok_or_else(|| ApiError(StatusCode::CONFLICT, "no model loaded".into()))
}

fn d_one() -> f64 {
    1.0
}
fn d_fade() -> f64 {
    300.0
}
fn d_set() -> String {
    "set".into()
}
fn d_normal() -> String {
    "normal".into()
}
fn d_point() -> String {
    "point".into()
}

// ---------- server ----------

pub async fn serve(st: Arc<AppState>, l: std::net::TcpListener, vts: Option<std::net::TcpListener>) {
    let saver = st.clone();
    tokio::spawn(async move {
        loop {
            tokio::time::sleep(Duration::from_secs(2)).await;
            if saver.dirty.swap(false, Ordering::SeqCst) {
                saver.save_now();
            }
        }
    });
    if let Some(v) = vts {
        match tokio::net::TcpListener::from_std(v) {
            Ok(vl) => {
                let r = crate::vts::router(st.clone());
                tokio::spawn(async move {
                    if let Err(e) = axum::serve(vl, r).await {
                        log(&format!("VTS API stopped: {e}"));
                    }
                });
            }
            Err(e) => log(&format!("VTS API listener: {e}")),
        }
    }
    let listener = match tokio::net::TcpListener::from_std(l) {
        Ok(x) => x,
        Err(e) => {
            log(&format!("HTTP listener: {e}"));
            return;
        }
    };
    log(&format!("REST API on http://127.0.0.1:{}  (VTS API port: {})", st.port, st.vts_port));
    if let Err(e) = axum::serve(listener, router(st)).await {
        log(&format!("HTTP server stopped: {e}"));
    }
}

pub fn router(st: Arc<AppState>) -> Router {
    Router::new()
        // renderer page and its files
        .route("/", get(index))
        .route("/renderer.js", get(renderer_js))
        .route("/boot.js", get(boot_js))
        .route("/vendor/*file", get(vendor))
        .route("/model/:gen/*path", get(model_file))
        .route("/audio/:id", get(audio_file))
        .route("/ws/renderer", get(ws_renderer))
        // API
        .route("/ws/events", get(ws_events))
        .route("/api/status", get(status))
        .route("/api/model", get(get_model))
        .route("/api/model/load", post(load_model))
        .route("/api/model/reload", post(reload_model))
        .route("/api/models", get(list_models))
        .route("/api/parameters", get(get_parameters).post(post_parameters))
        .route("/api/parameters/clear", post(clear_parameters))
        .route("/api/inputs", get(get_inputs).post(post_inputs))
        .route("/api/inputs/clear", post(clear_inputs))
        .route("/api/inputs/custom", post(add_custom_input))
        .route("/api/inputs/custom/:name", delete(del_custom_input))
        .route("/api/mappings", get(get_mappings).post(post_mapping))
        .route("/api/mappings/:output", delete(del_mapping))
        .route("/api/expressions", get(get_expressions))
        .route("/api/expressions/clear", post(clear_expressions))
        .route("/api/expressions/:name/:action", post(expression_action))
        .route("/api/hotkeys", get(get_hotkeys))
        .route("/api/hotkeys/:id/trigger", post(trigger_hotkey))
        .route("/api/emotions", get(get_emotions))
        .route("/api/emotion", post(post_emotion))
        .route("/api/emotion/clear", post(clear_emotion))
        .route("/api/motions", get(get_motions))
        .route("/api/motions/play", post(play_motion))
        .route("/api/motions/stop", post(stop_motion))
        .route("/api/look", post(post_look))
        .route("/api/head", post(post_head))
        .route("/api/head/clear", post(clear_head))
        .route("/api/gestures", get(get_gestures))
        .route("/api/gesture", post(post_gesture))
        .route("/api/blink", post(post_blink))
        .route("/api/idle", get(get_idle).post(post_idle))
        .route("/api/move", get(get_move).post(post_move))
        .route("/api/window", get(get_window).post(post_window))
        .route("/api/lipsync", post(lip_value))
        .route("/api/lipsync/audio", post(lip_audio))
        .route("/api/lipsync/visemes", post(lip_visemes))
        .route("/api/lipsync/stop", post(lip_stop))
        .route("/api/lipsync/mic", post(lip_mic))
        .route("/api/physics", get(get_physics).post(post_physics))
        .route("/api/tint", post(post_tint))
        .route("/api/artmeshes", get(get_artmeshes))
        .route("/api/reset", post(post_reset))
        .route("/api/quit", post(post_quit))
        .layer(DefaultBodyLimit::max(64 * 1024 * 1024))
        .layer(axum::middleware::from_fn_with_state(st.clone(), guard::guard))
        .with_state(st)
}

// ---------- renderer page ----------

fn asset(path: &str) -> Response {
    match Assets::get(path) {
        Some(f) => {
            let mime = mime_guess::from_path(path).first_or_octet_stream();
            (
                [(header::CONTENT_TYPE, mime.as_ref().to_string()), (header::CACHE_CONTROL, "no-cache".to_string())],
                f.data.into_owned(),
            )
                .into_response()
        }
        None => (StatusCode::NOT_FOUND, "missing file (run fetch_vendor.ps1, then rebuild)").into_response(),
    }
}

async fn index(State(st): St, Query(q): Query<HashMap<String, String>>) -> Response {
    let mut resp = asset("index.html");
    resp.headers_mut().insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    if q.get("r").map(|r| guard::ct_eq(r, &st.secret)).unwrap_or(false) {
        if let Ok(v) = HeaderValue::from_str(&format!("lb_r={}; Path=/; HttpOnly; SameSite=Strict", st.secret)) {
            resp.headers_mut().insert(header::SET_COOKIE, v);
        }
    }
    resp
}

async fn renderer_js() -> Response {
    asset("renderer.js")
}

async fn boot_js() -> Response {
    asset("boot.js")
}

async fn vendor(Path(file): Path<String>) -> Response {
    let file = file.trim_start_matches('/');
    if file.contains("..") || file.contains('\\') {
        return StatusCode::BAD_REQUEST.into_response();
    }
    asset(&format!("vendor/{file}"))
}

/// Joins a model-relative path. If a part is not found with the exact spelling, it is looked
/// up case-insensitively: models made on Windows often reference files with the wrong case,
/// which breaks on Linux file systems.
fn safe_join(dir: &std::path::Path, rel: &str) -> Option<PathBuf> {
    let mut out = dir.to_path_buf();
    for part in rel.replace('\\', "/").split('/') {
        if part.is_empty() || part == "." {
            continue;
        }
        if part == ".." || part.contains(':') {
            return None;
        }
        let exact = out.join(part);
        if exact.exists() {
            out = exact;
            continue;
        }
        let lower = part.to_lowercase();
        let found = std::fs::read_dir(&out)
            .ok()
            .and_then(|rd| rd.filter_map(|e| e.ok()).find(|e| e.file_name().to_string_lossy().to_lowercase() == lower))
            .map(|e| e.path());
        out = found.unwrap_or(exact);
    }
    Some(out)
}

async fn model_file(State(st): St, headers: HeaderMap, Path((_gen, path)): Path<(u64, String)>) -> Response {
    if !guard::cookie_ok(&st, &headers) {
        return StatusCode::FORBIDDEN.into_response();
    }
    let Some(pkg) = st.pkg() else { return StatusCode::NOT_FOUND.into_response() };
    let Some(p) = safe_join(&pkg.dir, &path) else { return StatusCode::BAD_REQUEST.into_response() };
    match tokio::fs::read(&p).await {
        Ok(bytes) => {
            let mime = mime_guess::from_path(&p).first_or_octet_stream();
            ([(header::CONTENT_TYPE, mime.as_ref().to_string())], bytes).into_response()
        }
        Err(_) => StatusCode::NOT_FOUND.into_response(),
    }
}

async fn audio_file(State(st): St, headers: HeaderMap, Path(id): Path<String>) -> Response {
    if !guard::cookie_ok(&st, &headers) {
        return StatusCode::FORBIDDEN.into_response();
    }
    match st.get_audio(&id) {
        Some((mime, bytes)) => ([(header::CONTENT_TYPE, mime)], bytes.as_ref().clone()).into_response(),
        None => StatusCode::NOT_FOUND.into_response(),
    }
}

async fn ws_renderer(State(st): St, headers: HeaderMap, ws: WebSocketUpgrade) -> Response {
    if !guard::cookie_ok(&st, &headers) {
        return StatusCode::FORBIDDEN.into_response();
    }
    ws.max_message_size(64 << 20).on_upgrade(move |sock| renderer_session(st, sock))
}

async fn renderer_session(st: Arc<AppState>, sock: WebSocket) {
    let (mut tx, mut rx) = sock.split();
    let mut sub = st.subscribe_renderer();
    st.renderer_count.fetch_add(1, Ordering::SeqCst);
    log("renderer connected");
    if let Some(m) = st.load_msg() {
        let _ = tx.send(Message::Text(m.to_string())).await;
        let _ = tx.send(Message::Text(st.sync_msg().to_string())).await;
    }
    loop {
        tokio::select! {
            r = sub.recv() => match r {
                Ok(s) => if tx.send(Message::Text(s)).await.is_err() { break },
                Err(RecvError::Lagged(n)) => log(&format!("renderer lagged, dropped {n} messages")),
                Err(_) => break,
            },
            m = rx.next() => match m {
                Some(Ok(Message::Text(t))) => st.on_renderer_msg(&t),
                Some(Ok(Message::Close(_))) | None | Some(Err(_)) => break,
                _ => {}
            },
        }
    }
    st.renderer_count.fetch_sub(1, Ordering::SeqCst);
    log("renderer disconnected");
}

async fn ws_events(State(st): St, ws: WebSocketUpgrade) -> Response {
    ws.on_upgrade(move |sock| async move {
        let (mut tx, mut rx) = sock.split();
        let mut sub = st.events_tx.subscribe();
        loop {
            tokio::select! {
                r = sub.recv() => match r {
                    Ok(s) => if tx.send(Message::Text(s)).await.is_err() { break },
                    Err(RecvError::Lagged(_)) => continue,
                    Err(_) => break,
                },
                m = rx.next() => match m {
                    Some(Ok(Message::Close(_))) | None | Some(Err(_)) => break,
                    _ => {}
                },
            }
        }
    })
}

// ---------- status / model ----------

async fn status(State(st): St) -> R {
    let pkg = st.pkg();
    let (emotion, idle) = {
        let live = st.live.lock().unwrap();
        (live.emotion.clone(), live.idle.clone())
    };
    okj(json!({
        "ok": true,
        "app": "live2d-bridge",
        "version": env!("CARGO_PKG_VERSION"),
        "model": pkg.as_ref().map(|p| json!({"name": p.name, "id": p.id})),
        "model_ready": st.model_info.read().unwrap().is_some(),
        "renderer_connected": st.renderer_connected(),
        "fps": *st.fps.lock().unwrap(),
        "uptime_s": st.started.elapsed().as_secs_f64(),
        "port": st.port,
        "vts_port": st.vts_port,
        "vts_clients": st.vts_clients.load(Ordering::SeqCst),
        "window": st.window_info.lock().unwrap().clone(),
        "emotion": emotion,
        "idle": idle,
    }))
}

async fn get_model(State(st): St) -> R {
    let pkg = need_pkg(&st)?;
    let info = st.model_info.read().unwrap().clone();
    okj(json!({
        "ok": true,
        "model": &*pkg,
        "folder": pkg.dir.to_string_lossy(),
        "ready": info.is_some(),
        "parameter_count": info.as_ref().and_then(|i| i["params"].as_array().map(|a| a.len())),
        "artmesh_count": info.as_ref().and_then(|i| i["drawables"].as_u64()),
        "canvas": info.as_ref().map(|i| i["canvas"].clone()),
    }))
}

#[derive(Deserialize)]
struct PathReq {
    path: String,
}

async fn load_model(State(st): St, Json(r): Json<PathReq>) -> R {
    st.load_model(&r.path)?;
    let p = need_pkg(&st)?;
    okj(json!({"ok": true, "name": p.name, "id": p.id}))
}

async fn reload_model(State(st): St) -> R {
    st.reload_model()?;
    ok()
}

async fn list_models(State(st): St) -> R {
    let current = st.pkg().map(|p| p.dir.clone());
    let list: Vec<Value> = model::list_models(&st.cfg.models_dir)
        .into_iter()
        .map(|(name, path)| json!({"name": name, "path": path.to_string_lossy(), "loaded": Some(&path) == current.as_ref()}))
        .collect();
    okj(json!({"ok": true, "models_dir": st.cfg.models_dir, "models": list}))
}

// ---------- Live2D parameters ----------

async fn get_parameters(State(st): St) -> R {
    let pkg = need_pkg(&st)?;
    let snap = st.rpc("snapshot", json!({})).await?;
    let mut params = snap["params"].as_array().cloned().unwrap_or_default();
    for p in params.iter_mut() {
        let id = p["id"].as_str().unwrap_or("").to_string();
        if let Some(n) = pkg.display_names.get(&id) {
            p["name"] = json!(n);
        }
    }
    okj(json!({"ok": true, "parameters": params}))
}

#[derive(Deserialize)]
struct ParamReq {
    values: BTreeMap<String, f64>,
    #[serde(default = "d_one")]
    weight: f64,
    #[serde(default = "d_fade")]
    fade_ms: f64,
    #[serde(default)]
    duration_ms: f64,
    #[serde(default)]
    persist: bool,
}

async fn post_parameters(State(st): St, Json(r): Json<ParamReq>) -> R {
    need_pkg(&st)?;
    if r.values.is_empty() {
        return Err(bad("values is empty"));
    }
    if let Some(known) = st.known_params() {
        let unknown: Vec<&String> = r.values.keys().filter(|k| !known.contains(k)).collect();
        if !unknown.is_empty() {
            return Err(bad(format!("unknown Live2D parameter(s): {unknown:?}")));
        }
    }
    if r.persist {
        let all = {
            let mut live = st.live.lock().unwrap();
            live.model.persist_params.extend(r.values.clone());
            live.model.persist_params.clone()
        };
        st.send(json!({"t": "persist", "values": all}));
        st.mark_dirty();
    } else {
        st.send(json!({"t": "params", "values": r.values, "weight": r.weight.clamp(0.0, 1.0),
            "fade_ms": r.fade_ms.max(0.0), "duration_ms": r.duration_ms.max(0.0)}));
    }
    ok()
}

#[derive(Deserialize, Default)]
struct ClearReq {
    #[serde(default)]
    persisted: bool,
    #[serde(default = "d_fade")]
    fade_ms: f64,
}

async fn clear_parameters(State(st): St, body: Option<Json<ClearReq>>) -> R {
    let r = body.map(|b| b.0).unwrap_or(ClearReq { persisted: false, fade_ms: 300.0 });
    st.send(json!({"t": "params_clear", "fade_ms": r.fade_ms}));
    if r.persisted {
        st.live.lock().unwrap().model.persist_params.clear();
        st.send(json!({"t": "persist", "values": {}}));
        st.mark_dirty();
    }
    ok()
}

// ---------- input parameters (VTS style "tracking" inputs) ----------

async fn get_inputs(State(st): St) -> R {
    let defs = st.input_defs();
    let snap = st.rpc("snapshot", json!({})).await.ok();
    let list: Vec<Value> = defs
        .iter()
        .map(|d| {
            let live = snap
                .as_ref()
                .and_then(|s| s["inputs"].as_array())
                .and_then(|a| a.iter().find(|x| x["name"].as_str() == Some(d.name.as_str())).cloned());
            json!({
                "name": d.name, "min": d.min, "max": d.max, "custom": d.custom,
                "default": live.as_ref().map(|l| l["default"].clone()).unwrap_or(json!(d.default)),
                "value": live.as_ref().map(|l| l["value"].clone()).unwrap_or(json!(d.default)),
            })
        })
        .collect();
    okj(json!({"ok": true, "inputs": list}))
}

#[derive(Deserialize)]
struct InputReq {
    values: BTreeMap<String, f64>,
    #[serde(default = "d_set")]
    mode: String,
    #[serde(default = "d_one")]
    weight: f64,
    #[serde(default)]
    duration_ms: f64,
}

async fn post_inputs(State(st): St, Json(r): Json<InputReq>) -> R {
    need_pkg(&st)?;
    let items = r.values.into_iter().map(|(k, v)| (k, v, r.weight)).collect();
    st.inject_inputs(items, &r.mode, r.duration_ms.max(0.0), "api")?;
    ok()
}

async fn clear_inputs(State(st): St) -> R {
    st.send(json!({"t": "inputs_clear"}));
    ok()
}

#[derive(Deserialize)]
struct CustomReq {
    name: String,
    #[serde(default)]
    min: f64,
    #[serde(default = "d_one")]
    max: f64,
    #[serde(default)]
    default: f64,
    #[serde(default)]
    explanation: String,
}

pub fn valid_input_name(n: &str) -> bool {
    (4..=32).contains(&n.len()) && n.chars().all(|c| c.is_ascii_alphanumeric())
}

async fn add_custom_input(State(st): St, Json(r): Json<CustomReq>) -> R {
    need_pkg(&st)?;
    if !valid_input_name(&r.name) {
        return Err(bad("name must be 4-32 letters/digits"));
    }
    if model::STANDARD_INPUTS.iter().any(|(n, ..)| *n == r.name) {
        return Err(bad("that name is a default input parameter"));
    }
    if r.min >= r.max {
        return Err(bad("min must be below max"));
    }
    st.live.lock().unwrap().model.custom_inputs.insert(
        r.name.clone(),
        CustomInput {
            name: r.name.clone(),
            min: r.min,
            max: r.max,
            default: r.default.clamp(r.min, r.max),
            explanation: r.explanation,
            added_by: "api".into(),
        },
    );
    st.mark_dirty();
    st.send_mappings();
    okj(json!({"ok": true, "name": r.name}))
}

async fn del_custom_input(State(st): St, Path(name): Path<String>) -> R {
    let removed = st.live.lock().unwrap().model.custom_inputs.remove(&name).is_some();
    if !removed {
        return Err(not_found(format!("no custom input '{name}'")));
    }
    st.mark_dirty();
    st.send_mappings();
    ok()
}

// ---------- mappings ----------

async fn get_mappings(State(st): St) -> R {
    need_pkg(&st)?;
    let custom = st.live.lock().unwrap().model.custom_mappings.clone();
    okj(json!({"ok": true, "mappings": st.effective_mappings(), "custom": custom}))
}

async fn post_mapping(State(st): St, Json(m): Json<Mapping>) -> R {
    need_pkg(&st)?;
    if m.input.is_empty() && !m.use_breathing {
        return Err(bad("input is required (or set use_breathing)"));
    }
    if let Some(known) = st.known_params() {
        if !known.contains(&m.output) {
            return Err(bad(format!("unknown Live2D parameter '{}'", m.output)));
        }
    }
    {
        let mut live = st.live.lock().unwrap();
        live.model.custom_mappings.retain(|c| c.output != m.output);
        live.model.custom_mappings.push(m);
    }
    st.mark_dirty();
    st.send_mappings();
    ok()
}

async fn del_mapping(State(st): St, Path(output): Path<String>) -> R {
    let n = {
        let mut live = st.live.lock().unwrap();
        let before = live.model.custom_mappings.len();
        live.model.custom_mappings.retain(|c| c.output != output);
        before - live.model.custom_mappings.len()
    };
    if n == 0 {
        return Err(not_found(format!("no custom mapping for '{output}'")));
    }
    st.mark_dirty();
    st.send_mappings();
    ok()
}

// ---------- expressions / hotkeys ----------

async fn get_expressions(State(st): St) -> R {
    let pkg = need_pkg(&st)?;
    let active = st.live.lock().unwrap().model.expressions.clone();
    let list: Vec<Value> = pkg
        .expressions
        .iter()
        .map(|e| json!({"name": e.name, "file": e.file, "active": active.contains(&e.file)}))
        .collect();
    okj(json!({"ok": true, "expressions": list}))
}

#[derive(Deserialize)]
struct FadeReq {
    #[serde(default = "d_fade")]
    fade_ms: f64,
}

async fn expression_action(State(st): St, Path((name, action)): Path<(String, String)>, body: Option<Json<FadeReq>>) -> R {
    let pkg = need_pkg(&st)?;
    let fade = body.map(|b| b.0.fade_ms).unwrap_or(250.0);
    let e = pkg.find_expression(&name).ok_or_else(|| not_found(format!("expression not found: {name}")))?;
    let want = match action.as_str() {
        "activate" | "on" => Some(true),
        "deactivate" | "off" => Some(false),
        "toggle" => None,
        _ => return Err(bad("action must be activate, deactivate or toggle")),
    };
    let active = st.set_expression(&e.file, want, fade);
    okj(json!({"ok": true, "file": e.file, "active": active}))
}

async fn clear_expressions(State(st): St, body: Option<Json<FadeReq>>) -> R {
    st.clear_expressions(body.map(|b| b.0.fade_ms).unwrap_or(250.0));
    ok()
}

async fn get_hotkeys(State(st): St) -> R {
    let pkg = need_pkg(&st)?;
    okj(json!({"ok": true, "hotkeys": pkg.hotkeys}))
}

async fn trigger_hotkey(State(st): St, Path(id): Path<String>) -> R {
    let r = st.trigger_hotkey(&id)?;
    okj(json!({"ok": true, "result": r}))
}

// ---------- emotions ----------

async fn get_emotions(State(st): St) -> R {
    let current = st.live.lock().unwrap().emotion.clone();
    okj(json!({"ok": true, "current": current, "emotions": st.emotions}))
}

#[derive(Deserialize)]
struct EmotionReq {
    name: String,
    #[serde(default = "d_one")]
    intensity: f64,
    #[serde(default)]
    duration_ms: f64,
    #[serde(default = "d_fade")]
    fade_ms: f64,
}

async fn post_emotion(State(st): St, Json(r): Json<EmotionReq>) -> R {
    let v = st.apply_emotion(&r.name, r.intensity, r.duration_ms, r.fade_ms)?;
    okj(json!({"ok": true, "result": v}))
}

async fn clear_emotion(State(st): St, body: Option<Json<FadeReq>>) -> R {
    st.clear_emotion(body.map(|b| b.0.fade_ms).unwrap_or(300.0));
    ok()
}

// ---------- motions ----------

async fn get_motions(State(st): St) -> R {
    let pkg = need_pkg(&st)?;
    let list: Vec<Value> = pkg
        .motions
        .iter()
        .map(|m| json!({"name": m.name, "file": m.file, "idle": pkg.idle_motion.as_deref() == Some(m.file.as_str())}))
        .collect();
    okj(json!({"ok": true, "motions": list}))
}

#[derive(Deserialize)]
struct MotionReq {
    name: String,
    #[serde(default = "d_normal")]
    priority: String,
    #[serde(default, rename = "loop")]
    looped: bool,
}

async fn play_motion(State(st): St, Json(r): Json<MotionReq>) -> R {
    let pkg = need_pkg(&st)?;
    let (i, m) = pkg.find_motion(&r.name).ok_or_else(|| not_found(format!("motion not found: {}", r.name)))?;
    if !["idle", "normal", "force"].contains(&r.priority.as_str()) {
        return Err(bad("priority must be idle, normal or force"));
    }
    st.play_motion(i, &m.file, &r.priority, r.looped);
    okj(json!({"ok": true, "file": m.file}))
}

async fn stop_motion(State(st): St) -> R {
    st.send(json!({"t": "motion_stop"}));
    ok()
}

// ---------- gaze / head / gestures / blink / idle ----------

#[derive(Deserialize)]
struct LookReq {
    #[serde(default = "d_point")]
    mode: String,
    #[serde(default)]
    x: f64,
    #[serde(default)]
    y: f64,
}

async fn post_look(State(st): St, Json(r): Json<LookReq>) -> R {
    if !["cursor", "point", "center", "off"].contains(&r.mode.as_str()) {
        return Err(bad("mode must be cursor, point, center or off"));
    }
    let look = json!({"mode": r.mode, "x": r.x.clamp(-1.0, 1.0), "y": r.y.clamp(-1.0, 1.0)});
    st.live.lock().unwrap().look = look.clone();
    st.send(json!({"t": "look", "look": look}));
    ok()
}

#[derive(Deserialize)]
struct HeadReq {
    #[serde(default)]
    x: f64,
    #[serde(default)]
    y: f64,
    #[serde(default)]
    z: f64,
    #[serde(default)]
    duration_ms: f64,
    #[serde(default = "d_fade")]
    fade_ms: f64,
}

async fn post_head(State(st): St, Json(r): Json<HeadReq>) -> R {
    st.send(json!({"t": "head", "x": r.x.clamp(-30.0, 30.0), "y": r.y.clamp(-30.0, 30.0), "z": r.z.clamp(-30.0, 30.0),
        "duration_ms": r.duration_ms.max(0.0), "fade_ms": r.fade_ms.max(0.0)}));
    ok()
}

async fn clear_head(State(st): St) -> R {
    st.send(json!({"t": "head", "clear": true, "fade_ms": 400}));
    ok()
}

async fn get_gestures() -> R {
    okj(json!({"ok": true, "gestures": GESTURES}))
}

#[derive(Deserialize)]
struct GestureReq {
    name: String,
    #[serde(default = "d_one")]
    intensity: f64,
    #[serde(default)]
    duration_ms: f64,
}

async fn post_gesture(State(st): St, Json(r): Json<GestureReq>) -> R {
    let name = r.name.to_lowercase();
    if !GESTURES.contains(&name.as_str()) {
        return Err(bad(format!("unknown gesture. Known: {}", GESTURES.join(", "))));
    }
    st.send(json!({"t": "gesture", "name": name, "intensity": r.intensity.clamp(0.0, 2.0), "duration_ms": r.duration_ms.max(0.0)}));
    st.event("gesture", json!({"name": name}));
    ok()
}

async fn post_blink(State(st): St) -> R {
    st.send(json!({"t": "blink"}));
    ok()
}

async fn get_idle(State(st): St) -> R {
    let idle = st.live.lock().unwrap().idle.clone();
    okj(json!({"ok": true, "idle": idle}))
}

async fn post_idle(State(st): St, Json(v): Json<Value>) -> R {
    let idle = {
        let mut live = st.live.lock().unwrap();
        let mut cur = serde_json::to_value(&live.idle).map_err(|e| bad(e.to_string()))?;
        if let (Some(o), Some(n)) = (cur.as_object_mut(), v.as_object()) {
            for (k, val) in n {
                if o.contains_key(k) {
                    o.insert(k.clone(), val.clone());
                }
            }
        }
        live.idle = serde_json::from_value(cur).map_err(|e| bad(e.to_string()))?;
        live.idle.clone()
    };
    st.send(json!({"t": "idle", "idle": idle}));
    okj(json!({"ok": true, "idle": idle}))
}

// ---------- model position / window ----------

async fn get_move(State(st): St) -> R {
    let t = st.live.lock().unwrap().model.transform.clone();
    okj(json!({"ok": true, "transform": t}))
}

#[derive(Deserialize)]
struct MoveReq {
    x: Option<f64>,
    y: Option<f64>,
    rotation: Option<f64>,
    size: Option<f64>,
    #[serde(default)]
    time_ms: f64,
    #[serde(default)]
    relative: bool,
}

async fn post_move(State(st): St, Json(r): Json<MoveReq>) -> R {
    let t = st.set_transform(r.x, r.y, r.rotation, r.size, r.relative, r.time_ms);
    okj(json!({"ok": true, "transform": t}))
}

async fn get_window(State(st): St) -> R {
    let w = st.window_info.lock().unwrap().clone();
    okj(json!({"ok": true, "window": w}))
}

async fn post_window(State(st): St, Json(cmd): Json<WindowCmd>) -> R {
    if let Some(m) = &cmd.click_through {
        if !["off", "smart", "full"].contains(&m.as_str()) {
            return Err(bad("click_through must be off, smart or full"));
        }
    }
    st.post(UserEvent::Window(cmd));
    ok()
}

// ---------- lip sync ----------

#[derive(Deserialize)]
struct LipReq {
    value: f64,
    #[serde(default)]
    duration_ms: f64,
}

async fn lip_value(State(st): St, Json(r): Json<LipReq>) -> R {
    st.send(json!({"t": "lip_value", "value": r.value.clamp(0.0, 1.0), "duration_ms": r.duration_ms.max(0.0)}));
    ok()
}

const AUDIO_EXT: &[&str] = &["wav", "mp3", "ogg", "oga", "opus", "flac", "m4a", "aac", "webm"];

/// Raw audio bytes in the body (any Content-Type except JSON), or JSON {"path": "C:\\file.wav", "volume": 1}.
async fn lip_audio(State(st): St, headers: HeaderMap, Query(q): Query<HashMap<String, String>>, body: Bytes) -> R {
    need_pkg(&st)?;
    let ct = headers.get(header::CONTENT_TYPE).and_then(|v| v.to_str().ok()).unwrap_or("").to_lowercase();
    let mut volume = q.get("volume").and_then(|v| v.parse::<f64>().ok()).unwrap_or(st.cfg.lipsync.volume);
    let (bytes, mime) = if ct.starts_with("application/json") {
        let v: Value = serde_json::from_slice(&body).map_err(|e| bad(format!("bad JSON: {e}")))?;
        if let Some(x) = v["volume"].as_f64() {
            volume = x;
        }
        let path = v["path"].as_str().ok_or_else(|| bad("send raw audio bytes, or JSON {\"path\": ...}"))?;
        let ext = std::path::Path::new(path).extension().and_then(|e| e.to_str()).unwrap_or("").to_lowercase();
        if !AUDIO_EXT.contains(&ext.as_str()) {
            return Err(bad(format!("not an audio file extension: .{ext}")));
        }
        let b = tokio::fs::read(path).await.map_err(|e| bad(format!("read {path}: {e}")))?;
        (b, mime_guess::from_path(path).first_or_octet_stream().to_string())
    } else {
        if body.is_empty() {
            return Err(bad("empty body"));
        }
        (body.to_vec(), if ct.is_empty() { "application/octet-stream".to_string() } else { ct })
    };
    let id = st.store_audio(bytes, mime);
    let r = st
        .rpc("lip_audio", json!({"url": format!("/audio/{id}"), "volume": volume.clamp(0.0, 2.0), "id": id}))
        .await?;
    okj(json!({"ok": true, "id": id, "duration": r["duration"]}))
}

#[derive(Deserialize)]
struct VisemeReq {
    frames: Vec<Value>,
    audio_id: Option<String>,
    #[serde(default = "d_one")]
    volume: f64,
}

async fn lip_visemes(State(st): St, Json(r): Json<VisemeReq>) -> R {
    need_pkg(&st)?;
    if r.frames.is_empty() {
        return Err(bad("frames is empty"));
    }
    let url = match &r.audio_id {
        Some(id) if st.get_audio(id).is_some() => Some(format!("/audio/{id}")),
        Some(id) => return Err(not_found(format!("unknown audio_id {id}"))),
        None => None,
    };
    let res = st
        .rpc("visemes", json!({"frames": r.frames, "url": url, "volume": r.volume.clamp(0.0, 2.0), "id": r.audio_id}))
        .await?;
    okj(json!({"ok": true, "duration": res["duration"]}))
}

async fn lip_stop(State(st): St) -> R {
    st.send(json!({"t": "lip_stop"}));
    ok()
}

#[derive(Deserialize)]
struct MicReq {
    enabled: bool,
}

async fn lip_mic(State(st): St, Json(r): Json<MicReq>) -> R {
    st.rpc("mic", json!({"enabled": r.enabled})).await?;
    okj(json!({"ok": true, "enabled": r.enabled}))
}

// ---------- physics / tint / art meshes ----------

async fn get_physics(State(st): St) -> R {
    let has = st.pkg().map(|p| p.has_physics).unwrap_or(false);
    let p = st.live.lock().unwrap().physics.clone();
    okj(json!({"ok": true, "has_physics": has, "enabled": p.enabled, "wind": p.wind}))
}

#[derive(Deserialize)]
struct PhysicsReq {
    enabled: Option<bool>,
    wind: Option<f64>,
}

async fn post_physics(State(st): St, Json(r): Json<PhysicsReq>) -> R {
    let p = {
        let mut live = st.live.lock().unwrap();
        if let Some(e) = r.enabled {
            live.physics.enabled = e;
        }
        if let Some(w) = r.wind {
            live.physics.wind = w.clamp(-5.0, 5.0);
        }
        live.physics.clone()
    };
    st.send(json!({"t": "physics", "physics": p}));
    okj(json!({"ok": true, "physics": p}))
}

#[derive(Deserialize)]
struct TintReq {
    #[serde(default = "d_one")]
    r: f64,
    #[serde(default = "d_one")]
    g: f64,
    #[serde(default = "d_one")]
    b: f64,
    #[serde(default = "d_one")]
    a: f64,
    #[serde(default)]
    reset: bool,
    /// Only these art meshes (exact ids) ...
    #[serde(default)]
    meshes: Vec<String>,
    /// ... and/or every art mesh whose id contains one of these (case-insensitive).
    #[serde(default)]
    contains: Vec<String>,
}

async fn post_tint(State(st): St, Json(t): Json<TintReq>) -> R {
    let rgba = if t.reset {
        None
    } else {
        let scale = if [t.r, t.g, t.b, t.a].iter().any(|v| *v > 1.0) { 255.0 } else { 1.0 };
        Some([t.r / scale, t.g / scale, t.b / scale, t.a / scale].map(|v| v.clamp(0.0, 1.0)))
    };
    if !t.meshes.is_empty() || !t.contains.is_empty() {
        let r = st.rpc("tint_meshes", json!({"exact": t.meshes, "contains": t.contains, "rgba": rgba})).await?;
        return okj(json!({"ok": true, "matched": r["matched"]}));
    }
    st.live.lock().unwrap().tint = rgba;
    st.send(json!({"t": "tint", "rgba": rgba}));
    ok()
}

async fn get_artmeshes(State(st): St) -> R {
    let r = st.rpc("artmeshes", json!({})).await?;
    okj(json!({"ok": true, "artmeshes": r["ids"]}))
}

async fn post_reset(State(st): St) -> R {
    st.live.lock().unwrap().emotion = None;
    st.send(json!({"t": "reset"}));
    ok()
}

async fn post_quit(State(st): St) -> R {
    st.post(UserEvent::Quit);
    ok()
}
