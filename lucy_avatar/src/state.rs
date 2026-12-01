use crate::config::{self, Config, Emotion, IdleCfg};
use crate::model::{self, CustomInput, InputDef, Mapping, ModelPackage};
use anyhow::{anyhow, bail, Result};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex, RwLock};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tao::event_loop::EventLoopProxy;
use tokio::sync::{broadcast, oneshot};

pub fn now_ms() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_millis() as u64).unwrap_or(0)
}

pub fn log(msg: &str) {
    eprintln!("{msg}");
    let dir = config::data_dir();
    let _ = std::fs::create_dir_all(&dir);
    let path = dir.join("bridge.log");
    if std::fs::metadata(&path).map(|m| m.len() > 1_000_000).unwrap_or(false) {
        let _ = std::fs::rename(&path, dir.join("bridge.old.log"));
    }
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(path) {
        use std::io::Write;
        let _ = writeln!(f, "[{}] {msg}", now_ms() / 1000);
    }
}

fn random_hex(bytes: usize) -> String {
    (0..bytes).map(|_| format!("{:02x}", rand::random::<u8>())).collect()
}

#[derive(Debug)]
pub enum UserEvent {
    Ipc(String),
    Window(WindowCmd),
    Devtools,
    Quit,
}

#[derive(Debug, Clone, Default, Deserialize)]
pub struct WindowCmd {
    pub x: Option<i32>,
    pub y: Option<i32>,
    pub width: Option<u32>,
    pub height: Option<u32>,
    pub always_on_top: Option<bool>,
    pub visible: Option<bool>,
    pub click_through: Option<String>,
    #[serde(default)]
    pub reset: bool,
}

#[derive(Debug, Clone, Default, Serialize)]
pub struct WindowInfo {
    pub x: i32,
    pub y: i32,
    pub width: u32,
    pub height: u32,
    pub always_on_top: bool,
    pub visible: bool,
    pub click_through: String,
    pub scale: f64,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Transform {
    pub x: f64,
    pub y: f64,
    pub rotation: f64,
    pub size: f64,
}

/// Per-model state that survives restarts.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct ModelSaved {
    pub expressions: Vec<String>,
    pub transform: Transform,
    pub persist_params: BTreeMap<String, f64>,
    pub custom_mappings: Vec<Mapping>,
    pub custom_inputs: BTreeMap<String, CustomInput>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VtsToken {
    pub token: String,
    pub plugin: String,
    pub developer: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct Saved {
    pub window: Option<[i32; 4]>,
    pub models: BTreeMap<String, ModelSaved>,
    pub vts_tokens: Vec<VtsToken>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Physics {
    pub enabled: bool,
    pub wind: f64,
}

pub struct Live {
    pub idle: IdleCfg,
    pub physics: Physics,
    pub tint: Option<[f64; 4]>,
    pub emotion: Option<String>,
    pub look: Value,
    pub model: ModelSaved,
}

pub struct AppState {
    pub cfg: Config,
    pub cfg_path: PathBuf,
    pub port: u16,
    pub vts_port: u16,
    pub loopback: bool,
    pub secret: String,
    pub started: Instant,
    pub emotions: BTreeMap<String, Emotion>,
    pkg: RwLock<Option<Arc<ModelPackage>>>,
    generation: AtomicU64,
    pub live: Mutex<Live>,
    pub saved: Mutex<Saved>,
    renderer_tx: broadcast::Sender<String>,
    pub events_tx: broadcast::Sender<String>,
    pending: Mutex<HashMap<u64, oneshot::Sender<Value>>>,
    next_id: AtomicU64,
    pub renderer_count: AtomicUsize,
    pub vts_clients: AtomicUsize,
    pub model_info: RwLock<Option<Value>>,
    pub audio: Mutex<Vec<(String, String, Arc<Vec<u8>>)>>,
    pub proxy: Mutex<EventLoopProxy<UserEvent>>,
    pub window_info: Mutex<WindowInfo>,
    pub fps: Mutex<f64>,
    pub face_found_until: Mutex<Option<Instant>>,
    pub dirty: AtomicBool,
    pub token_prompt_open: AtomicBool,
}

impl AppState {
    pub fn new(cfg: Config, cfg_path: PathBuf, vts_port: u16, proxy: EventLoopProxy<UserEvent>) -> Self {
        let saved: Saved = std::fs::read_to_string(config::data_dir().join("state.json"))
            .ok()
            .and_then(|t| serde_json::from_str(&t).ok())
            .unwrap_or_default();
        let mut emotions = config::default_emotions();
        for (k, v) in &cfg.emotions {
            emotions.insert(k.to_lowercase(), v.clone());
        }
        let loopback = matches!(cfg.bind.as_str(), "127.0.0.1" | "localhost" | "::1");
        let (renderer_tx, _) = broadcast::channel(1024);
        let (events_tx, _) = broadcast::channel(256);
        Self {
            port: cfg.port,
            vts_port,
            loopback,
            // Lucy Core passes the renderer secret (its proxy sends the lb_r cookie for the page it shows).
            secret: std::env::var("LIVE2D_BRIDGE_SECRET")
                .ok()
                .filter(|s| s.len() >= 16 && s.chars().all(|c| c.is_ascii_alphanumeric()))
                .unwrap_or_else(|| random_hex(32)),
            started: Instant::now(),
            emotions,
            pkg: RwLock::new(None),
            generation: AtomicU64::new(1),
            live: Mutex::new(Live {
                idle: cfg.idle.clone(),
                physics: Physics { enabled: true, wind: 0.0 },
                tint: None,
                emotion: None,
                look: json!({"mode": "cursor"}),
                model: ModelSaved::default(),
            }),
            saved: Mutex::new(saved),
            renderer_tx,
            events_tx,
            pending: Mutex::new(HashMap::new()),
            next_id: AtomicU64::new(1),
            renderer_count: AtomicUsize::new(0),
            vts_clients: AtomicUsize::new(0),
            model_info: RwLock::new(None),
            audio: Mutex::new(Vec::new()),
            proxy: Mutex::new(proxy),
            window_info: Mutex::new(WindowInfo::default()),
            fps: Mutex::new(0.0),
            face_found_until: Mutex::new(None),
            dirty: AtomicBool::new(false),
            token_prompt_open: AtomicBool::new(false),
            cfg,
            cfg_path,
        }
    }

    // ---------- plumbing ----------

    pub fn pkg(&self) -> Option<Arc<ModelPackage>> {
        self.pkg.read().unwrap().clone()
    }

    pub fn renderer_connected(&self) -> bool {
        self.renderer_count.load(Ordering::SeqCst) > 0
    }

    /// Fire-and-forget command to the renderer page.
    pub fn send(&self, v: Value) {
        let _ = self.renderer_tx.send(v.to_string());
    }

    pub fn subscribe_renderer(&self) -> broadcast::Receiver<String> {
        self.renderer_tx.subscribe()
    }

    pub fn event(&self, name: &str, data: Value) {
        let _ = self.events_tx.send(json!({"event": name, "data": data, "ts": now_ms()}).to_string());
    }

    pub fn post(&self, ev: UserEvent) {
        let _ = self.proxy.lock().unwrap().send_event(ev);
    }

    pub fn mark_dirty(&self) {
        self.dirty.store(true, Ordering::SeqCst);
    }

    /// Ask the renderer something and wait for its answer.
    pub async fn rpc(&self, cmd: &str, args: Value) -> Result<Value> {
        if !self.renderer_connected() {
            bail!("renderer is not connected yet");
        }
        let id = self.next_id.fetch_add(1, Ordering::SeqCst);
        let (tx, rx) = oneshot::channel();
        self.pending.lock().unwrap().insert(id, tx);
        self.send(json!({"t": "rpc", "id": id, "cmd": cmd, "args": args}));
        match tokio::time::timeout(Duration::from_secs(15), rx).await {
            Ok(Ok(v)) => {
                if let Some(e) = v.get("error").and_then(|e| e.as_str()) {
                    bail!("renderer: {e}");
                }
                Ok(v)
            }
            _ => {
                self.pending.lock().unwrap().remove(&id);
                bail!("renderer did not answer in time")
            }
        }
    }

    pub fn on_renderer_msg(&self, text: &str) {
        let Ok(v) = serde_json::from_str::<Value>(text) else { return };
        match v["t"].as_str().unwrap_or("") {
            "reply" => {
                if let Some(id) = v["id"].as_u64() {
                    if let Some(tx) = self.pending.lock().unwrap().remove(&id) {
                        let _ = tx.send(v["data"].clone());
                    }
                }
            }
            "loaded" => {
                *self.model_info.write().unwrap() = Some(v["info"].clone());
                let name = self.pkg().map(|p| p.name.clone()).unwrap_or_default();
                log(&format!("model ready: {name}"));
                self.event("model_loaded", json!({"name": name}));
            }
            "load_error" => {
                let e = v["error"].as_str().unwrap_or("?").to_string();
                log(&format!("renderer failed to load model: {e}"));
                self.event("model_load_error", json!({"error": e}));
            }
            "transform" => {
                if let Ok(t) = serde_json::from_value::<Transform>(v["transform"].clone()) {
                    self.live.lock().unwrap().model.transform = t;
                    self.mark_dirty();
                }
            }
            "fps" => *self.fps.lock().unwrap() = v["fps"].as_f64().unwrap_or(0.0),
            "log" => log(&format!("renderer: {}", v["msg"].as_str().unwrap_or(""))),
            "event" => {
                let name = v["event"].as_str().unwrap_or("").to_string();
                if name == "emotion_end" {
                    let mut live = self.live.lock().unwrap();
                    if live.emotion.as_deref() == v["data"]["name"].as_str() {
                        live.emotion = None;
                    }
                }
                self.event(&name, v["data"].clone());
            }
            _ => {}
        }
    }

    pub fn save_now(&self) {
        let text = {
            let live = self.live.lock().unwrap();
            let mut saved = self.saved.lock().unwrap();
            if let Some(p) = self.pkg() {
                saved.models.insert(p.name.clone(), live.model.clone());
            }
            serde_json::to_string_pretty(&*saved).unwrap_or_default()
        };
        let dir = config::data_dir();
        let _ = std::fs::create_dir_all(&dir);
        let tmp = dir.join("state.json.tmp");
        if std::fs::write(&tmp, text).is_ok() {
            let _ = std::fs::rename(&tmp, dir.join("state.json"));
        }
    }

    pub fn store_audio(&self, bytes: Vec<u8>, mime: String) -> String {
        let id = random_hex(8);
        let mut a = self.audio.lock().unwrap();
        a.push((id.clone(), mime, Arc::new(bytes)));
        while a.len() > 8 {
            a.remove(0);
        }
        id
    }

    pub fn get_audio(&self, id: &str) -> Option<(String, Arc<Vec<u8>>)> {
        self.audio.lock().unwrap().iter().find(|(i, _, _)| i == id).map(|(_, m, b)| (m.clone(), b.clone()))
    }

    // ---------- model ----------

    pub fn load_model(&self, path: &str) -> Result<()> {
        let p = Arc::new(model::resolve(path)?);
        if self.pkg().is_some() {
            self.save_now();
        }
        let ms = self.saved.lock().unwrap().models.get(&p.name).cloned().unwrap_or_default();
        {
            let mut live = self.live.lock().unwrap();
            live.model = ms;
            live.emotion = None;
        }
        *self.pkg.write().unwrap() = Some(p.clone());
        self.generation.fetch_add(1, Ordering::SeqCst);
        *self.model_info.write().unwrap() = None;
        log(&format!(
            "model: {} ({} expressions, {} motions, {} mappings) from {}",
            p.name,
            p.expressions.len(),
            p.motions.len(),
            p.base_mappings.len(),
            p.dir.display()
        ));
        if let Some(m) = self.load_msg() {
            self.send(m);
            self.send(self.sync_msg());
        }
        self.event("model_loading", json!({"name": p.name, "id": p.id}));
        Ok(())
    }

    pub fn reload_model(&self) -> Result<()> {
        let p = self.pkg().ok_or_else(|| anyhow!("no model loaded"))?;
        self.load_model(&p.dir.join(&p.model3).to_string_lossy())
    }

    pub fn effective_mappings(&self) -> Vec<Mapping> {
        let Some(p) = self.pkg() else { return vec![] };
        let custom = self.live.lock().unwrap().model.custom_mappings.clone();
        let mut out: Vec<Mapping> =
            p.base_mappings.iter().filter(|m| !custom.iter().any(|c| c.output == m.output)).cloned().collect();
        out.extend(custom);
        out
    }

    pub fn input_defs(&self) -> Vec<InputDef> {
        let maps = self.effective_mappings();
        let custom = self.live.lock().unwrap().model.custom_inputs.clone();
        model::input_defs(&maps, &custom)
    }

    pub fn load_msg(&self) -> Option<Value> {
        let p = self.pkg()?;
        let gen = self.generation.load(Ordering::SeqCst);
        Some(json!({"t": "load", "pkg": {
            "base_url": format!("/model/{gen}/"),
            "name": p.name,
            "id": p.id,
            "model3": p.model3,
            "expressions": p.expressions,
            "motions": p.motions,
            "idle_motion": p.idle_motion,
            "lip_sync_ids": p.lip_sync_ids,
            "eye_blink_ids": p.eye_blink_ids,
            "mappings": self.effective_mappings(),
            "inputs": self.input_defs(),
            "input_defaults": self.cfg.input_defaults,
            "lipsync": self.cfg.lipsync,
        }}))
    }

    pub fn sync_msg(&self) -> Value {
        let live = self.live.lock().unwrap();
        json!({"t": "sync", "state": {
            "expressions": live.model.expressions,
            "transform": live.model.transform,
            "persist_params": live.model.persist_params,
            "idle": live.idle,
            "physics": live.physics,
            "tint": live.tint,
            "look": live.look,
        }})
    }

    pub fn send_mappings(&self) {
        self.send(json!({"t": "mappings", "list": self.effective_mappings(), "inputs": self.input_defs()}));
    }

    // ---------- actions shared by REST and the VTS API ----------

    pub fn set_expression(&self, file: &str, active: Option<bool>, fade_ms: f64) -> bool {
        let now_active = {
            let mut live = self.live.lock().unwrap();
            let list = &mut live.model.expressions;
            let is = list.iter().any(|f| f == file);
            let want = active.unwrap_or(!is);
            if want && !is {
                list.push(file.to_string());
            }
            if !want {
                list.retain(|f| f != file);
            }
            want
        };
        self.send(json!({"t": "expr", "file": file, "active": now_active, "fade_ms": fade_ms}));
        self.mark_dirty();
        self.event("expression", json!({"file": file, "active": now_active}));
        now_active
    }

    pub fn clear_expressions(&self, fade_ms: f64) {
        self.live.lock().unwrap().model.expressions.clear();
        self.send(json!({"t": "expr_clear", "fade_ms": fade_ms}));
        self.mark_dirty();
        self.event("expressions_cleared", json!({}));
    }

    pub fn play_motion(&self, index: usize, file: &str, priority: &str, looped: bool) {
        self.send(json!({"t": "motion", "index": index, "file": file, "priority": priority, "loop": looped}));
    }

    pub fn trigger_hotkey(&self, q: &str) -> Result<Value> {
        let pkg = self.pkg().ok_or_else(|| anyhow!("no model loaded"))?;
        let hk = pkg.find_hotkey(q).ok_or_else(|| anyhow!("hotkey not found: {q}"))?.clone();
        self.event("hotkey", json!({"id": hk.id, "name": hk.name}));
        match hk.action.as_str() {
            "ToggleExpression" => {
                let file = ModelPackage::match_file(&pkg.expressions, &hk.file)
                    .map(|i| pkg.expressions[i].file.clone())
                    .ok_or_else(|| anyhow!("expression file missing: {}", hk.file))?;
                let active = self.set_expression(&file, None, 250.0);
                Ok(json!({"hotkey": hk.id, "expression": file, "active": active}))
            }
            "TriggerAnimation" => {
                let i = ModelPackage::match_file(&pkg.motions, &hk.file)
                    .ok_or_else(|| anyhow!("motion file missing: {}", hk.file))?;
                self.play_motion(i, &pkg.motions[i].file, "force", false);
                Ok(json!({"hotkey": hk.id, "motion": pkg.motions[i].file}))
            }
            "RemoveAllExpressions" => {
                self.clear_expressions(250.0);
                Ok(json!({"hotkey": hk.id}))
            }
            "ReloadModel" => {
                self.reload_model()?;
                Ok(json!({"hotkey": hk.id}))
            }
            "ArtMeshColorPreset" => Ok(json!({"hotkey": hk.id, "note": "colour presets are not supported, ignored"})),
            other => bail!("hotkey action '{other}' is not supported by Live2D Bridge"),
        }
    }

    pub fn apply_emotion(&self, name: &str, intensity: f64, duration_ms: f64, fade_ms: f64) -> Result<Value> {
        let key = name.trim().to_lowercase();
        if key == "neutral" || key == "none" {
            self.clear_emotion(fade_ms);
            return Ok(json!({"emotion": "neutral"}));
        }
        let e = self.emotions.get(&key).cloned().ok_or_else(|| {
            anyhow!("unknown emotion '{name}'. Known: {}", self.emotions.keys().cloned().collect::<Vec<_>>().join(", "))
        })?;
        let pkg = self.pkg().ok_or_else(|| anyhow!("no model loaded"))?;
        let mut files = Vec::new();
        let mut missing = Vec::new();
        for x in &e.expressions {
            match pkg.find_expression(x) {
                Some(f) => files.push(f.file.clone()),
                None => missing.push(x.clone()),
            }
        }
        let intensity = intensity.clamp(0.0, 1.0);
        self.send(json!({
            "t": "emotion", "name": key, "expressions": files, "inputs": e.inputs, "params": e.params,
            "intensity": intensity, "duration_ms": duration_ms.max(0.0), "fade_ms": fade_ms.max(0.0)
        }));
        if let Some(g) = &e.gesture {
            self.send(json!({"t": "gesture", "name": g, "intensity": intensity}));
        }
        self.live.lock().unwrap().emotion = Some(key.clone());
        self.event("emotion", json!({"name": key, "intensity": intensity}));
        Ok(json!({"emotion": key, "expressions": files, "missing_expressions": missing, "gesture": e.gesture}))
    }

    pub fn clear_emotion(&self, fade_ms: f64) {
        self.live.lock().unwrap().emotion = None;
        self.send(json!({"t": "emotion_clear", "fade_ms": fade_ms}));
    }

    /// Validates and sends input parameter values ("tracking" data).
    pub fn inject_inputs(&self, items: Vec<(String, f64, f64)>, mode: &str, duration_ms: f64, source: &str) -> Result<()> {
        if mode != "set" && mode != "add" {
            bail!("mode must be 'set' or 'add'");
        }
        let defs = self.input_defs();
        let unknown: Vec<&str> =
            items.iter().filter(|(n, _, _)| !defs.iter().any(|d| &d.name == n)).map(|(n, _, _)| n.as_str()).collect();
        if !unknown.is_empty() {
            bail!("unknown input parameter(s): {}", unknown.join(", "));
        }
        let list: Vec<Value> = items
            .iter()
            .map(|(n, v, w)| json!({"name": n, "value": v, "weight": w.clamp(0.0, 1.0)}))
            .collect();
        self.send(json!({"t": "inputs", "items": list, "mode": mode, "duration_ms": duration_ms, "source": source}));
        Ok(())
    }

    pub fn known_params(&self) -> Option<Vec<String>> {
        let info = self.model_info.read().unwrap();
        let info = info.as_ref()?;
        Some(
            info["params"]
                .as_array()
                .map(|a| a.iter().filter_map(|p| p["id"].as_str().map(String::from)).collect())
                .unwrap_or_default(),
        )
    }

    pub fn set_transform(&self, x: Option<f64>, y: Option<f64>, rot: Option<f64>, size: Option<f64>, relative: bool, time_ms: f64) -> Transform {
        let t = {
            let mut live = self.live.lock().unwrap();
            let tr = &mut live.model.transform;
            let upd = |cur: &mut f64, v: Option<f64>| {
                if let Some(v) = v {
                    if relative {
                        *cur += v
                    } else {
                        *cur = v
                    }
                }
            };
            upd(&mut tr.x, x);
            upd(&mut tr.y, y);
            upd(&mut tr.rotation, rot);
            upd(&mut tr.size, size);
            tr.x = tr.x.clamp(-5.0, 5.0);
            tr.y = tr.y.clamp(-5.0, 5.0);
            tr.size = tr.size.clamp(-100.0, 100.0);
            tr.rotation = ((tr.rotation + 180.0).rem_euclid(360.0)) - 180.0;
            tr.clone()
        };
        self.send(json!({"t": "move", "transform": t, "time_ms": time_ms.max(0.0)}));
        self.mark_dirty();
        t
    }
}
