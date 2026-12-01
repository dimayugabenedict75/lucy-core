use anyhow::{bail, Context, Result};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

fn one() -> f64 {
    1.0
}

/// VTube Studio style parameter mapping: input parameter -> Live2D parameter.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Mapping {
    #[serde(default)]
    pub name: String,
    /// Input parameter name (FaceAngleX, MouthOpen, a custom one...). Empty + use_breathing = breathing.
    #[serde(default)]
    pub input: String,
    /// Live2D parameter id.
    pub output: String,
    #[serde(default)]
    pub in_min: f64,
    #[serde(default = "one")]
    pub in_max: f64,
    #[serde(default)]
    pub out_min: f64,
    #[serde(default = "one")]
    pub out_max: f64,
    #[serde(default)]
    pub clamp_input: bool,
    #[serde(default)]
    pub clamp_output: bool,
    #[serde(default)]
    pub use_blinking: bool,
    #[serde(default)]
    pub use_breathing: bool,
    /// 0..100 like VTube Studio.
    #[serde(default)]
    pub smoothing: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CustomInput {
    pub name: String,
    pub min: f64,
    pub max: f64,
    pub default: f64,
    #[serde(default)]
    pub explanation: String,
    #[serde(default)]
    pub added_by: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct FileEntry {
    pub name: String,
    pub file: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct Hotkey {
    pub id: String,
    pub name: String,
    pub action: String,
    pub file: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct InputDef {
    pub name: String,
    pub min: f64,
    pub max: f64,
    pub default: f64,
    pub custom: bool,
}

#[derive(Debug, Clone, Serialize)]
pub struct ModelPackage {
    #[serde(skip)]
    pub dir: PathBuf,
    pub id: String,
    pub name: String,
    pub model3: String,
    pub vtube_json: Option<String>,
    pub icon: Option<String>,
    pub expressions: Vec<FileEntry>,
    pub motions: Vec<FileEntry>,
    pub idle_motion: Option<String>,
    pub hotkeys: Vec<Hotkey>,
    pub base_mappings: Vec<Mapping>,
    #[serde(skip)]
    pub display_names: BTreeMap<String, String>,
    pub has_physics: bool,
    pub texture_count: usize,
    pub lip_sync_ids: Vec<String>,
    pub eye_blink_ids: Vec<String>,
}

/// VTube Studio's default input parameters: (name, min, max, default).
pub const STANDARD_INPUTS: &[(&str, f64, f64, f64)] = &[
    ("FacePositionX", -15.0, 15.0, 0.0),
    ("FacePositionY", -15.0, 15.0, 0.0),
    ("FacePositionZ", -10.0, 10.0, 0.0),
    ("FaceAngleX", -30.0, 30.0, 0.0),
    ("FaceAngleY", -30.0, 30.0, 0.0),
    ("FaceAngleZ", -90.0, 90.0, 0.0),
    ("MouthSmile", 0.0, 1.0, 0.5),
    ("MouthOpen", 0.0, 1.0, 0.0),
    ("Brows", 0.0, 1.0, 0.5),
    ("TongueOut", 0.0, 1.0, 0.0),
    ("EyeOpenLeft", 0.0, 1.0, 1.0),
    ("EyeOpenRight", 0.0, 1.0, 1.0),
    ("EyeLeftX", -1.0, 1.0, 0.0),
    ("EyeLeftY", -1.0, 1.0, 0.0),
    ("EyeRightX", -1.0, 1.0, 0.0),
    ("EyeRightY", -1.0, 1.0, 0.0),
    ("CheekPuff", 0.0, 1.0, 0.0),
    ("FaceAngry", 0.0, 1.0, 0.0),
    ("BrowLeftY", 0.0, 1.0, 0.5),
    ("BrowRightY", 0.0, 1.0, 0.5),
    ("BrowInnerUp", 0.0, 1.0, 0.0),
    ("MouthX", -1.0, 1.0, 0.0),
    ("MouthFunnel", 0.0, 1.0, 0.0),
    ("MouthPucker", -1.0, 1.0, 0.0),
    ("MouthPressLipOpen", -1.0, 1.0, 0.0),
    ("MouthRollLower", 0.0, 1.0, 0.0),
    ("MouthRollUpper", 0.0, 1.0, 0.0),
    ("MouthShrug", 0.0, 1.0, 0.0),
    ("JawOpen", 0.0, 1.0, 0.0),
    ("VoiceVolume", 0.0, 1.0, 0.0),
    ("VoiceFrequency", 0.0, 1.0, 0.0),
    ("VoiceVolumePlusMouthOpen", 0.0, 1.0, 0.0),
    ("VoiceFrequencyPlusMouthSmile", 0.0, 1.0, 0.0),
    ("MousePositionX", -1.0, 1.0, 0.0),
    ("MousePositionY", -1.0, 1.0, 0.0),
];

fn mk(input: &str, output: &str, a: f64, b: f64, c: f64, d: f64, smoothing: f64) -> Mapping {
    Mapping {
        name: format!("{input} -> {output}"),
        input: input.into(),
        output: output.into(),
        in_min: a,
        in_max: b,
        out_min: c,
        out_max: d,
        clamp_input: false,
        clamp_output: false,
        use_blinking: false,
        use_breathing: false,
        smoothing,
    }
}

/// Used when there is no .vtube.json. Mappings whose output the model lacks are ignored by the renderer.
pub fn default_mappings() -> Vec<Mapping> {
    let mut v = vec![
        mk("FaceAngleX", "ParamAngleX", -30.0, 30.0, -30.0, 30.0, 15.0),
        mk("FaceAngleY", "ParamAngleY", -30.0, 30.0, -30.0, 30.0, 15.0),
        mk("FaceAngleZ", "ParamAngleZ", -30.0, 30.0, -30.0, 30.0, 30.0),
        mk("FaceAngleX", "ParamBodyAngleX", -30.0, 30.0, -10.0, 10.0, 20.0),
        mk("FaceAngleY", "ParamBodyAngleY", -30.0, 30.0, -10.0, 10.0, 20.0),
        mk("FaceAngleZ", "ParamBodyAngleZ", -30.0, 30.0, -10.0, 10.0, 20.0),
        mk("EyeOpenLeft", "ParamEyeLOpen", 0.0, 1.0, 0.0, 1.0, 2.0),
        mk("EyeOpenRight", "ParamEyeROpen", 0.0, 1.0, 0.0, 1.0, 2.0),
        mk("EyeRightX", "ParamEyeBallX", -1.0, 1.0, -1.0, 1.0, 10.0),
        mk("EyeRightY", "ParamEyeBallY", -1.0, 1.0, -1.0, 1.0, 8.0),
        mk("MouthOpen", "ParamMouthOpenY", 0.0, 1.0, 0.0, 1.0, 1.0),
        mk("MouthSmile", "ParamMouthForm", 0.0, 1.0, -1.0, 1.0, 1.0),
        mk("Brows", "ParamBrowLY", 0.0, 1.0, -1.0, 1.0, 2.0),
        mk("Brows", "ParamBrowRY", 0.0, 1.0, -1.0, 1.0, 2.0),
        mk("CheekPuff", "ParamCheek", 0.0, 1.0, 0.0, 1.0, 2.0),
    ];
    let mut breath = mk("", "ParamBreath", 0.0, 1.0, 0.0, 1.0, 0.0);
    breath.use_breathing = true;
    breath.name = "Breathing".into();
    v.push(breath);
    v
}

pub fn input_defs(mappings: &[Mapping], custom: &BTreeMap<String, CustomInput>) -> Vec<InputDef> {
    let mut out: Vec<InputDef> = STANDARD_INPUTS
        .iter()
        .map(|(n, a, b, d)| InputDef { name: n.to_string(), min: *a, max: *b, default: *d, custom: false })
        .collect();
    for m in mappings {
        if m.input.is_empty() || out.iter().any(|d| d.name == m.input) || custom.contains_key(&m.input) {
            continue;
        }
        out.push(InputDef {
            name: m.input.clone(),
            min: m.in_min.min(m.in_max),
            max: m.in_min.max(m.in_max),
            default: m.in_min.min(m.in_max),
            custom: false,
        });
    }
    for c in custom.values() {
        out.retain(|d| d.name != c.name);
        out.push(InputDef { name: c.name.clone(), min: c.min, max: c.max, default: c.default, custom: true });
    }
    out
}

fn read_json(p: &Path) -> Result<Value> {
    let bytes = std::fs::read(p).with_context(|| format!("read {}", p.display()))?;
    let text = String::from_utf8_lossy(&bytes);
    let text = text.trim_start_matches('\u{feff}');
    serde_json::from_str(text).with_context(|| format!("parse {}", p.display()))
}

fn file_name(p: &Path) -> String {
    p.file_name().map(|s| s.to_string_lossy().to_string()).unwrap_or_default()
}

pub fn find_file(dir: &Path, suffix: &str) -> Option<String> {
    let mut names: Vec<String> = std::fs::read_dir(dir)
        .ok()?
        .filter_map(|e| e.ok())
        .filter(|e| e.path().is_file())
        .map(|e| e.file_name().to_string_lossy().to_string())
        .filter(|n| n.to_lowercase().ends_with(suffix))
        .collect();
    names.sort();
    names.into_iter().next()
}

fn scan(root: &Path, dir: &Path, depth: u32, exps: &mut Vec<String>, mots: &mut Vec<String>) {
    let Ok(rd) = std::fs::read_dir(dir) else { return };
    for e in rd.filter_map(|e| e.ok()) {
        let p = e.path();
        if p.is_dir() {
            if depth < 3 {
                scan(root, &p, depth + 1, exps, mots);
            }
            continue;
        }
        let lower = file_name(&p).to_lowercase();
        let rel = match p.strip_prefix(root) {
            Ok(r) => r.to_string_lossy().replace('\\', "/"),
            Err(_) => continue,
        };
        if lower.ends_with(".exp3.json") {
            exps.push(rel);
        } else if lower.ends_with(".motion3.json") {
            mots.push(rel);
        }
    }
}

fn stem(file: &str, suffix: &str) -> String {
    let base = file.rsplit('/').next().unwrap_or(file);
    if base.to_lowercase().ends_with(suffix) {
        base[..base.len() - suffix.len()].to_string()
    } else {
        base.to_string()
    }
}

fn s(v: &Value, k: &str) -> String {
    v[k].as_str().unwrap_or("").to_string()
}
fn f(v: &Value, k: &str, d: f64) -> f64 {
    v[k].as_f64().unwrap_or(d)
}
fn b(v: &Value, k: &str) -> bool {
    v[k].as_bool().unwrap_or(false)
}

fn fnv(text: &str) -> u64 {
    let mut h: u64 = 0xcbf29ce484222325;
    for byte in text.bytes() {
        h ^= byte as u64;
        h = h.wrapping_mul(0x100000001b3);
    }
    h
}

/// Loose name for matching: lower case, no extension, no folder, no "toggle" prefix, letters/digits only.
pub fn norm(text: &str) -> String {
    let l = text.to_lowercase();
    let l = l.trim_end_matches(".exp3.json").trim_end_matches(".motion3.json");
    let l = l.rsplit('/').next().unwrap_or(l);
    let l = l.strip_prefix("toggle").unwrap_or(l);
    l.chars().filter(|c| c.is_alphanumeric()).collect()
}

fn find_entry<'a>(list: &'a [FileEntry], q: &str) -> Option<&'a FileEntry> {
    let ql = q.to_lowercase();
    if let Some(e) = list.iter().find(|e| e.file.to_lowercase() == ql || e.name.to_lowercase() == ql) {
        return Some(e);
    }
    let qn = norm(q);
    if qn.is_empty() {
        return None;
    }
    if let Some(e) = list.iter().find(|e| norm(&e.name) == qn || norm(&e.file) == qn) {
        return Some(e);
    }
    if qn.len() >= 3 {
        return list.iter().find(|e| norm(&e.name).contains(&qn));
    }
    None
}

impl ModelPackage {
    pub fn find_expression(&self, q: &str) -> Option<&FileEntry> {
        find_entry(&self.expressions, q)
    }

    pub fn find_motion(&self, q: &str) -> Option<(usize, &FileEntry)> {
        let e = find_entry(&self.motions, q)?;
        let i = self.motions.iter().position(|m| m.file == e.file)?;
        Some((i, e))
    }

    pub fn find_hotkey(&self, q: &str) -> Option<&Hotkey> {
        let ql = q.to_lowercase();
        if let Some(h) = self.hotkeys.iter().find(|h| h.id == q || h.name.to_lowercase() == ql) {
            return Some(h);
        }
        let qn = norm(q);
        if qn.is_empty() {
            return None;
        }
        self.hotkeys
            .iter()
            .find(|h| norm(&h.name) == qn)
            .or_else(|| if qn.len() >= 3 { self.hotkeys.iter().find(|h| norm(&h.name).contains(&qn)) } else { None })
    }

    /// Expression or motion file as listed by this package, for a bare VTS file name.
    pub fn match_file(list: &[FileEntry], file: &str) -> Option<usize> {
        let f = file.replace('\\', "/");
        list.iter().position(|e| e.file == f || e.file.ends_with(&format!("/{f}")) || e.file.eq_ignore_ascii_case(&f))
    }
}

pub fn resolve(path: &str) -> Result<ModelPackage> {
    let p = PathBuf::from(path.trim().trim_matches('"'));
    if !p.exists() {
        bail!("path not found: {}", p.display());
    }
    let (dir, vtube, model3_hint) = if p.is_dir() {
        (p.clone(), find_file(&p, ".vtube.json"), None)
    } else {
        let name = file_name(&p);
        let lower = name.to_lowercase();
        let dir = p.parent().map(Path::to_path_buf).unwrap_or_else(|| PathBuf::from("."));
        if lower.ends_with(".vtube.json") {
            (dir, Some(name), None)
        } else if lower.ends_with(".model3.json") {
            let vt = find_file(&dir, ".vtube.json");
            (dir, vt, Some(name))
        } else {
            bail!("expected a model folder, a .model3.json or a .vtube.json file");
        }
    };

    let vt: Option<Value> = match &vtube {
        Some(file) => Some(read_json(&dir.join(file))?),
        None => None,
    };
    let model3 = model3_hint
        .or_else(|| vt.as_ref().and_then(|v| v["FileReferences"]["Model"].as_str()).map(String::from))
        .or_else(|| find_file(&dir, ".model3.json"))
        .context("no .model3.json found in the model folder")?;
    let m3 = read_json(&dir.join(&model3))?;
    let refs = &m3["FileReferences"];

    let texture_count = refs["Textures"].as_array().map(|a| a.len()).unwrap_or(0);
    let has_physics = refs["Physics"].as_str().map(|x| !x.is_empty()).unwrap_or(false);

    let mut display_names = BTreeMap::new();
    if let Some(cdi) = refs["DisplayInfo"].as_str() {
        if let Ok(c) = read_json(&dir.join(cdi)) {
            if let Some(arr) = c["Parameters"].as_array() {
                for p in arr {
                    if let (Some(i), Some(n)) = (p["Id"].as_str(), p["Name"].as_str()) {
                        display_names.insert(i.to_string(), n.to_string());
                    }
                }
            }
        }
    }

    let group_ids = |name: &str| -> Vec<String> {
        m3["Groups"]
            .as_array()
            .into_iter()
            .flatten()
            .filter(|g| g["Name"].as_str() == Some(name))
            .flat_map(|g| g["Ids"].as_array().cloned().unwrap_or_default())
            .filter_map(|v| v.as_str().map(String::from))
            .collect()
    };
    let lip_sync_ids = group_ids("LipSync");
    let eye_blink_ids = group_ids("EyeBlink");

    let mut exp_files = Vec::new();
    let mut mot_files = Vec::new();
    scan(&dir, &dir, 0, &mut exp_files, &mut mot_files);
    exp_files.sort();
    mot_files.sort();

    let mut m3_exp_names = BTreeMap::new();
    if let Some(arr) = refs["Expressions"].as_array() {
        for e in arr {
            if let (Some(n), Some(file)) = (e["Name"].as_str(), e["File"].as_str()) {
                m3_exp_names.insert(file.replace('\\', "/"), n.to_string());
            }
        }
    }
    let expressions: Vec<FileEntry> = exp_files
        .iter()
        .map(|file| FileEntry {
            name: m3_exp_names.get(file).cloned().unwrap_or_else(|| stem(file, ".exp3.json")),
            file: file.clone(),
        })
        .collect();
    let motions: Vec<FileEntry> =
        mot_files.iter().map(|file| FileEntry { name: stem(file, ".motion3.json"), file: file.clone() }).collect();

    let idle_motion = vt
        .as_ref()
        .and_then(|v| v["FileReferences"]["IdleAnimation"].as_str())
        .filter(|x| !x.is_empty())
        .map(|x| x.replace('\\', "/"))
        .or_else(|| {
            refs["Motions"]["Idle"]
                .as_array()
                .and_then(|a| a.first())
                .and_then(|m| m["File"].as_str())
                .map(|x| x.replace('\\', "/"))
        })
        .or_else(|| motions.iter().find(|m| m.name.to_lowercase().contains("idle")).map(|m| m.file.clone()))
        .map(|i| ModelPackage::match_file(&motions, &i).map(|k| motions[k].file.clone()).unwrap_or(i));

    let mut base_mappings = Vec::new();
    if let Some(arr) = vt.as_ref().and_then(|v| v["ParameterSettings"].as_array()) {
        for p in arr {
            let output = s(p, "OutputLive2D");
            if output.is_empty() {
                continue;
            }
            base_mappings.push(Mapping {
                name: s(p, "Name"),
                input: s(p, "Input"),
                output,
                in_min: f(p, "InputRangeLower", 0.0),
                in_max: f(p, "InputRangeUpper", 1.0),
                out_min: f(p, "OutputRangeLower", 0.0),
                out_max: f(p, "OutputRangeUpper", 1.0),
                clamp_input: b(p, "ClampInput"),
                clamp_output: b(p, "ClampOutput"),
                use_blinking: b(p, "UseBlinking"),
                use_breathing: b(p, "UseBreathing"),
                smoothing: f(p, "Smoothing", 0.0),
            });
        }
    }
    if base_mappings.is_empty() {
        base_mappings = default_mappings();
    }

    let mut hotkeys = Vec::new();
    if let Some(arr) = vt.as_ref().and_then(|v| v["Hotkeys"].as_array()) {
        for h in arr {
            hotkeys.push(Hotkey {
                id: s(h, "HotkeyID"),
                name: s(h, "Name"),
                action: s(h, "Action"),
                file: s(h, "File").replace('\\', "/"),
            });
        }
    }
    if hotkeys.is_empty() {
        for e in &expressions {
            hotkeys.push(Hotkey {
                id: format!("exp:{}", e.file),
                name: e.name.clone(),
                action: "ToggleExpression".into(),
                file: e.file.clone(),
            });
        }
        for m in &motions {
            hotkeys.push(Hotkey {
                id: format!("mot:{}", m.file),
                name: m.name.clone(),
                action: "TriggerAnimation".into(),
                file: m.file.clone(),
            });
        }
    }

    let name = vt
        .as_ref()
        .and_then(|v| v["Name"].as_str())
        .filter(|x| !x.is_empty())
        .map(String::from)
        .unwrap_or_else(|| stem(&model3, ".model3.json"));
    let id = vt
        .as_ref()
        .and_then(|v| v["ModelID"].as_str())
        .filter(|x| !x.is_empty())
        .map(String::from)
        .unwrap_or_else(|| format!("{:016x}", fnv(&dir.to_string_lossy())));
    let icon = vt
        .as_ref()
        .and_then(|v| v["FileReferences"]["Icon"].as_str())
        .filter(|x| !x.is_empty())
        .map(String::from);

    Ok(ModelPackage {
        dir,
        id,
        name,
        model3,
        vtube_json: vtube,
        icon,
        expressions,
        motions,
        idle_motion,
        hotkeys,
        base_mappings,
        display_names,
        has_physics,
        texture_count,
        lip_sync_ids,
        eye_blink_ids,
    })
}

/// Sub-folders of `models_dir` that contain a model.
pub fn list_models(models_dir: &str) -> Vec<(String, PathBuf)> {
    let mut out = Vec::new();
    if models_dir.trim().is_empty() {
        return out;
    }
    let Ok(rd) = std::fs::read_dir(models_dir.trim()) else { return out };
    for e in rd.filter_map(|e| e.ok()) {
        let p = e.path();
        if p.is_dir() && find_file(&p, ".model3.json").is_some() {
            out.push((file_name(&p), p));
        }
    }
    out.sort();
    out
}
