use anyhow::{Context, Result};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

pub const EXAMPLE: &str = include_str!("../bridge.example.toml");

#[derive(Debug, Clone, Deserialize)]
#[serde(default)]
pub struct Config {
    pub model_path: String,
    pub models_dir: String,
    pub bind: String,
    pub port: u16,
    pub vts_port: u16,
    pub api_token: String,
    pub vts_auto_approve: bool,
    /// Lucy Core: no window, no tray, no WebView. Only the HTTP/WS server; Lucy's page is the renderer.
    pub embedded: bool,
    pub window: WindowCfg,
    pub idle: IdleCfg,
    pub lipsync: LipCfg,
    pub input_defaults: BTreeMap<String, f64>,
    pub emotions: BTreeMap<String, Emotion>,
}

impl Default for Config {
    fn default() -> Self {
        Self {
            model_path: String::new(),
            models_dir: String::new(),
            bind: "127.0.0.1".into(),
            port: 8092,
            vts_port: 8001,
            api_token: String::new(),
            vts_auto_approve: false,
            embedded: false,
            window: WindowCfg::default(),
            idle: IdleCfg::default(),
            lipsync: LipCfg::default(),
            input_defaults: BTreeMap::new(),
            emotions: BTreeMap::new(),
        }
    }
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(default)]
pub struct WindowCfg {
    pub width: u32,
    pub height: u32,
    pub always_on_top: bool,
    pub click_through: String,
    pub show_in_taskbar: bool,
    pub devtools: bool,
}

impl Default for WindowCfg {
    fn default() -> Self {
        Self {
            width: 450,
            height: 750,
            always_on_top: true,
            click_through: "smart".into(),
            show_in_taskbar: false,
            devtools: false,
        }
    }
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(default)]
pub struct IdleCfg {
    pub auto_blink: bool,
    pub breathing: bool,
    pub sway: f64,
    pub follow_cursor: bool,
    pub look_around: bool,
    pub play_idle_motion: bool,
}

impl Default for IdleCfg {
    fn default() -> Self {
        Self {
            auto_blink: true,
            breathing: true,
            sway: 0.3,
            follow_cursor: true,
            look_around: true,
            play_idle_motion: true,
        }
    }
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(default)]
pub struct LipCfg {
    pub inputs: Vec<(String, f64)>,
    pub gain: f64,
    pub gate: f64,
    pub attack: f64,
    pub release: f64,
    pub volume: f64,
}

impl Default for LipCfg {
    fn default() -> Self {
        Self {
            inputs: vec![("MouthOpen".into(), 1.0)],
            gain: 7.0,
            gate: 0.01,
            attack: 0.6,
            release: 0.25,
            volume: 1.0,
        }
    }
}

#[derive(Debug, Clone, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct Emotion {
    pub expressions: Vec<String>,
    pub inputs: BTreeMap<String, f64>,
    pub params: BTreeMap<String, f64>,
    pub gesture: Option<String>,
}

/// Windows: %APPDATA%\Live2DBridge. Linux: $XDG_CONFIG_HOME/live2d-bridge (usually ~/.config/live2d-bridge).
pub fn data_dir() -> PathBuf {
    // Lucy Core keeps lucy_avatar's state and log in its own runtime folder, apart from the standalone widget.
    if let Some(d) = std::env::var_os("LIVE2D_BRIDGE_DATA_DIR") {
        if !d.is_empty() {
            return PathBuf::from(d);
        }
    }
    #[cfg(windows)]
    {
        std::env::var_os("APPDATA")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("."))
            .join("Live2DBridge")
    }
    #[cfg(not(windows))]
    {
        std::env::var_os("XDG_CONFIG_HOME")
            .map(PathBuf::from)
            .or_else(|| std::env::var_os("HOME").map(|h| PathBuf::from(h).join(".config")))
            .unwrap_or_else(|| PathBuf::from("."))
            .join("live2d-bridge")
    }
}

/// `--config` path, else bridge.toml next to the exe, else %APPDATA%\Live2DBridge\bridge.toml
/// (created from the example on first run).
pub fn locate(explicit: Option<PathBuf>) -> Result<PathBuf> {
    if let Some(p) = explicit {
        return Ok(p);
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            let p = dir.join("bridge.toml");
            if p.exists() {
                return Ok(p);
            }
        }
    }
    let dir = data_dir();
    std::fs::create_dir_all(&dir).with_context(|| format!("create {}", dir.display()))?;
    let p = dir.join("bridge.toml");
    if !p.exists() {
        std::fs::write(&p, EXAMPLE).with_context(|| format!("write {}", p.display()))?;
    }
    Ok(p)
}

pub fn load(path: &Path) -> Result<Config> {
    let text = std::fs::read_to_string(path).with_context(|| format!("read {}", path.display()))?;
    toml::from_str(&text).with_context(|| format!("parse {}", path.display()))
}

fn emo(exprs: &[&str], inputs: &[(&str, f64)], params: &[(&str, f64)], gesture: Option<&str>) -> Emotion {
    Emotion {
        expressions: exprs.iter().map(|s| s.to_string()).collect(),
        inputs: inputs.iter().map(|(k, v)| (k.to_string(), *v)).collect(),
        params: params.iter().map(|(k, v)| (k.to_string(), *v)).collect(),
        gesture: gesture.map(String::from),
    }
}

/// Built-in emotions. Expression names are matched loosely against the model's
/// expression files; names a model does not have are skipped (and reported).
pub fn default_emotions() -> BTreeMap<String, Emotion> {
    let mut m = BTreeMap::new();
    m.insert("neutral".into(), Emotion::default());
    m.insert("happy".into(), emo(&[], &[("MouthSmile", 1.0)], &[], None));
    m.insert("joy".into(), emo(&[], &[("MouthSmile", 1.0)], &[], Some("bounce")));
    m.insert("laugh".into(), emo(&["XD Eyes"], &[("MouthSmile", 1.0), ("MouthOpen", 0.6)], &[], Some("bounce")));
    m.insert("sad".into(), emo(&[], &[("MouthSmile", 0.15), ("Brows", 0.3)], &[("ParamSadBrows", 1.0)], None));
    m.insert("cry".into(), emo(&["Crying"], &[], &[], None));
    m.insert("angry".into(), emo(&["Angry"], &[], &[], None));
    m.insert(
        "surprised".into(),
        emo(&["Surprised"], &[("EyeOpenLeft", 0.8), ("EyeOpenRight", 0.8), ("MouthOpen", 0.35)], &[], Some("jump")),
    );
    m.insert("shy".into(), emo(&["Blush"], &[("MouthSmile", 0.7)], &[], Some("lookaway")));
    m.insert("love".into(), emo(&["Heart Eyes"], &[("MouthSmile", 1.0)], &[], None));
    m.insert("dizzy".into(), emo(&["Dizzy Eyes"], &[], &[], Some("tilt")));
    m.insert("playful".into(), emo(&["Tongue Out"], &[("MouthSmile", 0.8)], &[], None));
    m.insert("pout".into(), emo(&["Cheek Puff"], &[], &[], None));
    m.insert("smug".into(), emo(&[], &[("MouthSmile", 0.85), ("EyeOpenLeft", 0.42), ("EyeOpenRight", 0.42)], &[], Some("tilt")));
    m.insert("thinking".into(), emo(&[], &[("MouthSmile", 0.4)], &[], Some("think")));
    m
}
