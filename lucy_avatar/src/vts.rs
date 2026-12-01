//! A subset of the VTube Studio Public API (https://github.com/DenchiSoft/VTubeStudio),
//! so existing VTS plugins and libraries (pyvts, vtubestudio-js, VBridger...) can drive the widget.

use crate::api::valid_input_name;
use crate::guard;
use crate::model::{self, CustomInput};
use crate::platform;
use crate::state::{log, now_ms, AppState, VtsToken};
use axum::extract::ws::{Message, WebSocket, WebSocketUpgrade};
use axum::extract::{Request, State};
use axum::http::StatusCode;
use axum::middleware::Next;
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use axum::Router;
use futures_util::{SinkExt, StreamExt};
use serde_json::{json, Value};
use std::sync::atomic::Ordering;
use std::sync::Arc;
use std::time::{Duration, Instant};

const API: &str = "VTubeStudioPublicAPI";
const VTS_VERSION: &str = "1.28.15";

pub fn router(st: Arc<AppState>) -> Router {
    Router::new()
        .route("/", get(upgrade))
        .fallback(upgrade)
        .layer(axum::middleware::from_fn_with_state(st.clone(), vts_guard))
        .with_state(st)
}

async fn vts_guard(State(st): State<Arc<AppState>>, req: Request, next: Next) -> Response {
    if st.loopback && !guard::host_ok(req.headers(), st.vts_port) {
        return (StatusCode::FORBIDDEN, "host not allowed").into_response();
    }
    next.run(req).await
}

async fn upgrade(State(st): State<Arc<AppState>>, ws: WebSocketUpgrade) -> Response {
    ws.max_message_size(16 << 20).on_upgrade(move |s| session(st, s))
}

struct Sess {
    auth: bool,
    plugin: String,
    developer: String,
}

async fn session(st: Arc<AppState>, sock: WebSocket) {
    let (mut tx, mut rx) = sock.split();
    let mut sess = Sess { auth: false, plugin: String::new(), developer: String::new() };
    st.vts_clients.fetch_add(1, Ordering::SeqCst);
    while let Some(Ok(msg)) = rx.next().await {
        let text = match msg {
            Message::Text(t) => t,
            Message::Close(_) => break,
            _ => continue,
        };
        let reply = handle(&st, &mut sess, &text).await;
        if tx.send(Message::Text(reply.to_string())).await.is_err() {
            break;
        }
    }
    st.vts_clients.fetch_sub(1, Ordering::SeqCst);
    if sess.auth {
        log(&format!("VTS plugin disconnected: {} by {}", sess.plugin, sess.developer));
    }
}

fn resp(id: &str, ty: &str, data: Value) -> Value {
    json!({"apiName": API, "apiVersion": "1.0", "timestamp": now_ms(), "messageType": ty, "requestID": id, "data": data})
}

fn err(id: &str, code: i64, msg: &str) -> Value {
    resp(id, "APIError", json!({"errorID": code, "message": msg}))
}

type VR = Result<Value, (i64, String)>;

fn e<T>(code: i64, msg: impl Into<String>) -> Result<T, (i64, String)> {
    Err((code, msg.into()))
}

async fn handle(st: &Arc<AppState>, s: &mut Sess, text: &str) -> Value {
    let req: Value = match serde_json::from_str(text) {
        Ok(v) => v,
        Err(_) => return err("", 0, "invalid JSON"),
    };
    let id = req["requestID"].as_str().unwrap_or("").to_string();
    if req["apiName"].as_str() != Some(API) {
        return err(&id, 1, "apiName must be VTubeStudioPublicAPI");
    }
    let ty = req["messageType"].as_str().unwrap_or("").to_string();
    if ty.is_empty() {
        return err(&id, 4, "messageType is missing");
    }
    let data = req.get("data").cloned().unwrap_or_else(|| json!({}));
    let open = matches!(ty.as_str(), "APIStateRequest" | "AuthenticationTokenRequest" | "AuthenticationRequest");
    if !open && !s.auth {
        return err(&id, 8, "this request requires authentication");
    }
    match dispatch(st, s, &ty, &data).await {
        Ok(d) => resp(&id, &ty.replacen("Request", "Response", 1), d),
        Err((code, m)) => err(&id, code, &m),
    }
}

fn model_header(st: &AppState) -> Value {
    match st.pkg() {
        Some(p) => json!({"modelLoaded": true, "modelName": p.name, "modelID": p.id}),
        None => json!({"modelLoaded": false, "modelName": "", "modelID": ""}),
    }
}

fn merge(mut a: Value, b: Value) -> Value {
    if let (Some(ao), Some(bo)) = (a.as_object_mut(), b.as_object()) {
        for (k, v) in bo {
            ao.insert(k.clone(), v.clone());
        }
    }
    a
}

async fn snapshot(st: &AppState) -> Value {
    st.rpc("snapshot", json!({})).await.unwrap_or_else(|_| json!({}))
}

async fn dispatch(st: &Arc<AppState>, s: &mut Sess, ty: &str, d: &Value) -> VR {
    match ty {
        "APIStateRequest" => Ok(json!({"active": true, "vTubeStudioVersion": VTS_VERSION, "currentSessionAuthenticated": s.auth})),

        "AuthenticationTokenRequest" => {
            let plugin = d["pluginName"].as_str().unwrap_or("").trim().to_string();
            let dev = d["pluginDeveloper"].as_str().unwrap_or("").trim().to_string();
            if !(3..=32).contains(&plugin.chars().count()) {
                return e(52, "pluginName must be 3-32 characters");
            }
            if !(3..=32).contains(&dev.chars().count()) {
                return e(53, "pluginDeveloper must be 3-32 characters");
            }
            let approved = if st.cfg.vts_auto_approve {
                true
            } else {
                if st.token_prompt_open.swap(true, Ordering::SeqCst) {
                    return e(51, "another token request is waiting for the user");
                }
                let text = format!(
                    "The plugin \"{plugin}\" by \"{dev}\" wants to control your Live2D widget (VTube Studio API).\n\nAllow it?"
                );
                let r = tokio::task::spawn_blocking(move || platform::ask_yes_no("Live2D Bridge", &text)).await.unwrap_or(false);
                st.token_prompt_open.store(false, Ordering::SeqCst);
                r
            };
            if !approved {
                return e(50, "the user denied API access");
            }
            let token: String = (0..32).map(|_| format!("{:02x}", rand::random::<u8>())).collect();
            {
                let mut saved = st.saved.lock().unwrap();
                saved.vts_tokens.retain(|t| !(t.plugin == plugin && t.developer == dev));
                saved.vts_tokens.push(VtsToken { token: token.clone(), plugin: plugin.clone(), developer: dev.clone() });
            }
            st.mark_dirty();
            log(&format!("VTS token granted to {plugin} by {dev}"));
            Ok(json!({"authenticationToken": token}))
        }

        "AuthenticationRequest" => {
            let plugin = d["pluginName"].as_str().unwrap_or("");
            let dev = d["pluginDeveloper"].as_str().unwrap_or("");
            let token = d["authenticationToken"].as_str().unwrap_or("");
            if token.is_empty() {
                return e(100, "authenticationToken is missing");
            }
            let okay = st
                .saved
                .lock()
                .unwrap()
                .vts_tokens
                .iter()
                .any(|t| t.plugin == plugin && t.developer == dev && guard::ct_eq(&t.token, token));
            if okay {
                s.auth = true;
                s.plugin = plugin.to_string();
                s.developer = dev.to_string();
                log(&format!("VTS plugin connected: {plugin} by {dev}"));
            }
            Ok(json!({"authenticated": okay, "reason": if okay { "Token valid. Request authenticated." } else { "Token invalid." }}))
        }

        "StatisticsRequest" => {
            let w = st.window_info.lock().unwrap().clone();
            Ok(json!({
                "uptime": st.started.elapsed().as_millis() as u64,
                "framerate": *st.fps.lock().unwrap() as i64,
                "vTubeStudioVersion": VTS_VERSION,
                "allowedPlugins": st.saved.lock().unwrap().vts_tokens.len(),
                "connectedPlugins": st.vts_clients.load(Ordering::SeqCst),
                "startedWithSteam": false,
                "windowWidth": w.width,
                "windowHeight": w.height,
                "windowIsFullscreen": false
            }))
        }

        "VTSFolderInfoRequest" => Ok(json!({
            "models": st.cfg.models_dir, "backgrounds": "", "items": "", "config": st.cfg_path.to_string_lossy(), "logs": "", "backup": ""
        })),

        "CurrentModelRequest" => {
            let Some(p) = st.pkg() else { return Ok(model_header(st)) };
            let info = st.model_info.read().unwrap().clone().unwrap_or_else(|| json!({}));
            let t = st.live.lock().unwrap().model.transform.clone();
            Ok(json!({
                "modelLoaded": true, "modelName": p.name, "modelID": p.id,
                "vtsModelName": p.vtube_json.clone().unwrap_or_default(),
                "vtsModelIconName": p.icon.clone().unwrap_or_default(),
                "live2DModelName": p.model3,
                "modelLoadTime": 0, "timeSinceModelLoaded": 0,
                "numberOfLive2DParameters": info["params"].as_array().map(|a| a.len()).unwrap_or(0),
                "numberOfLive2DArtmeshes": info["drawables"].as_u64().unwrap_or(0),
                "hasPhysicsFile": p.has_physics,
                "numberOfTextures": p.texture_count,
                "textureResolution": 0,
                "modelPosition": {"positionX": t.x, "positionY": t.y, "rotation": t.rotation, "size": t.size}
            }))
        }

        "AvailableModelsRequest" => {
            let cur = st.pkg();
            let mut list: Vec<Value> = model::list_models(&st.cfg.models_dir)
                .into_iter()
                .map(|(name, path)| {
                    let loaded = cur.as_ref().map(|c| c.dir == path).unwrap_or(false);
                    json!({"modelLoaded": loaded, "modelName": name, "modelID": path.to_string_lossy(), "vtsModelName": "", "vtsModelIconName": ""})
                })
                .collect();
            if let Some(c) = &cur {
                if !list.iter().any(|m| m["modelLoaded"].as_bool() == Some(true)) {
                    list.push(json!({"modelLoaded": true, "modelName": c.name, "modelID": c.id, "vtsModelName": c.vtube_json, "vtsModelIconName": c.icon}));
                }
            }
            Ok(json!({"numberOfModels": list.len(), "availableModels": list}))
        }

        "ModelLoadRequest" => {
            let mid = d["modelID"].as_str().unwrap_or("");
            if mid.is_empty() {
                return e(150, "modelID is missing");
            }
            if st.pkg().map(|p| p.id == mid).unwrap_or(false) {
                return Ok(json!({"modelID": mid}));
            }
            // modelID from AvailableModelsRequest is the folder path
            if let Err(x) = st.load_model(mid) {
                return e(152, format!("{x:#}"));
            }
            Ok(json!({"modelID": st.pkg().map(|p| p.id.clone()).unwrap_or_default()}))
        }

        "MoveModelRequest" => {
            let f = |k: &str| d[k].as_f64();
            let time = d["timeInSeconds"].as_f64().unwrap_or(0.0).clamp(0.0, 2.0) * 1000.0;
            let rel = d["valuesAreRelativeToModel"].as_bool().unwrap_or(false);
            st.set_transform(f("positionX"), f("positionY"), f("rotation"), f("size"), rel, time);
            Ok(json!({}))
        }

        "HotkeysInCurrentModelRequest" => {
            let Some(p) = st.pkg() else { return Ok(merge(model_header(st), json!({"availableHotkeys": []}))) };
            let list: Vec<Value> = p
                .hotkeys
                .iter()
                .map(|h| json!({"name": h.name, "type": h.action, "description": h.action, "file": h.file,
                    "hotkeyID": h.id, "keyCombination": [], "onScreenButtonID": -1}))
                .collect();
            Ok(merge(model_header(st), json!({"availableHotkeys": list})))
        }

        "HotkeyTriggerRequest" => {
            let hid = d["hotkeyID"].as_str().unwrap_or("");
            if st.pkg().is_none() {
                return e(201, "no model loaded");
            }
            match st.trigger_hotkey(hid) {
                Ok(_) => Ok(json!({"hotkeyID": hid})),
                Err(x) => e(202, format!("{x:#}")),
            }
        }

        "ExpressionStateRequest" => {
            let Some(p) = st.pkg() else { return Ok(merge(model_header(st), json!({"expressions": []}))) };
            let filter = d["expressionFile"].as_str().unwrap_or("");
            let active = st.live.lock().unwrap().model.expressions.clone();
            let list: Vec<Value> = p
                .expressions
                .iter()
                .filter(|x| filter.is_empty() || x.file.ends_with(filter))
                .map(|x| {
                    let used: Vec<Value> = p
                        .hotkeys
                        .iter()
                        .filter(|h| !h.file.is_empty() && x.file.ends_with(&h.file))
                        .map(|h| json!({"name": h.name, "id": h.id}))
                        .collect();
                    json!({"name": x.name, "file": x.file, "active": active.contains(&x.file),
                        "deactivateWhenKeyIsLetGo": false, "autoDeactivateAfterSeconds": false,
                        "secondsRemaining": 0, "usedInHotkeys": used, "parameters": []})
                })
                .collect();
            Ok(merge(model_header(st), json!({"expressions": list})))
        }

        "ExpressionActivationRequest" => {
            let Some(p) = st.pkg() else { return e(600, "no model loaded") };
            let file = d["expressionFile"].as_str().unwrap_or("");
            let Some(i) = model::ModelPackage::match_file(&p.expressions, file) else {
                return e(601, format!("expression not found: {file}"));
            };
            let fade = d["fadeTime"].as_f64().unwrap_or(0.25).clamp(0.0, 2.0) * 1000.0;
            let active = d["active"].as_bool().unwrap_or(true);
            st.set_expression(&p.expressions[i].file, Some(active), fade);
            Ok(json!({}))
        }

        "InputParameterListRequest" => {
            let defs = st.input_defs();
            let snap = snapshot(st).await;
            let value_of = |n: &str, dflt: f64| -> (f64, f64) {
                snap["inputs"]
                    .as_array()
                    .and_then(|a| a.iter().find(|x| x["name"].as_str() == Some(n)))
                    .map(|x| (x["value"].as_f64().unwrap_or(dflt), x["default"].as_f64().unwrap_or(dflt)))
                    .unwrap_or((dflt, dflt))
            };
            let custom_map = st.live.lock().unwrap().model.custom_inputs.clone();
            let mut custom = Vec::new();
            let mut default = Vec::new();
            for x in &defs {
                let (v, dv) = value_of(&x.name, x.default);
                let added_by = custom_map.get(&x.name).map(|c| c.added_by.clone()).unwrap_or_else(|| "VTube Studio".into());
                let item = json!({"name": x.name, "addedBy": added_by, "value": v, "min": x.min, "max": x.max, "defaultValue": dv});
                if x.custom { custom.push(item) } else { default.push(item) }
            }
            Ok(merge(model_header(st), json!({"customParameters": custom, "defaultParameters": default})))
        }

        "ParameterValueRequest" => {
            let name = d["name"].as_str().unwrap_or("");
            let defs = st.input_defs();
            let Some(x) = defs.iter().find(|x| x.name == name) else { return e(500, format!("parameter not found: {name}")) };
            let snap = snapshot(st).await;
            let cur = snap["inputs"].as_array().and_then(|a| a.iter().find(|i| i["name"].as_str() == Some(name))).cloned();
            Ok(json!({
                "name": x.name,
                "addedBy": if x.custom { "plugin" } else { "VTube Studio" },
                "value": cur.as_ref().and_then(|c| c["value"].as_f64()).unwrap_or(x.default),
                "min": x.min, "max": x.max,
                "defaultValue": cur.as_ref().and_then(|c| c["default"].as_f64()).unwrap_or(x.default)
            }))
        }

        "Live2DParameterListRequest" => {
            let snap = snapshot(st).await;
            let list: Vec<Value> = snap["params"]
                .as_array()
                .map(|a| {
                    a.iter()
                        .map(|p| json!({"name": p["id"], "value": p["value"], "min": p["min"], "max": p["max"], "defaultValue": p["default"]}))
                        .collect()
                })
                .unwrap_or_default();
            Ok(merge(model_header(st), json!({"parameters": list})))
        }

        "ParameterCreationRequest" => {
            let name = d["parameterName"].as_str().unwrap_or("").to_string();
            if !valid_input_name(&name) {
                return e(352, "parameterName must be 4-32 letters/digits");
            }
            if model::STANDARD_INPUTS.iter().any(|(n, ..)| *n == name) {
                return e(353, "that name is a default parameter");
            }
            let min = d["min"].as_f64().unwrap_or(0.0);
            let max = d["max"].as_f64().unwrap_or(1.0);
            if min >= max {
                return e(354, "min must be below max");
            }
            let def = d["defaultValue"].as_f64().unwrap_or(min).clamp(min, max);
            {
                let mut live = st.live.lock().unwrap();
                if let Some(c) = live.model.custom_inputs.get(&name) {
                    if c.added_by != s.plugin {
                        return e(355, "parameter was created by another plugin");
                    }
                }
                live.model.custom_inputs.insert(
                    name.clone(),
                    CustomInput {
                        name: name.clone(),
                        min,
                        max,
                        default: def,
                        explanation: d["explanation"].as_str().unwrap_or("").to_string(),
                        added_by: s.plugin.clone(),
                    },
                );
            }
            st.mark_dirty();
            st.send_mappings();
            Ok(json!({"parameterName": name}))
        }

        "ParameterDeletionRequest" => {
            let name = d["parameterName"].as_str().unwrap_or("").to_string();
            {
                let mut live = st.live.lock().unwrap();
                match live.model.custom_inputs.get(&name) {
                    None => return e(400, format!("no custom parameter '{name}'")),
                    Some(c) if c.added_by != s.plugin => return e(401, "parameter was created by another plugin"),
                    _ => {}
                }
                live.model.custom_inputs.remove(&name);
            }
            st.mark_dirty();
            st.send_mappings();
            Ok(json!({"parameterName": name}))
        }

        "InjectParameterDataRequest" => {
            let mode = d["mode"].as_str().unwrap_or("set").to_string();
            let Some(arr) = d["parameterValues"].as_array() else { return e(450, "parameterValues is missing") };
            let mut items = Vec::with_capacity(arr.len());
            for p in arr {
                let id = p["id"].as_str().unwrap_or("").to_string();
                let Some(v) = p["value"].as_f64() else { return e(451, format!("value missing for {id}")) };
                if v.abs() > 1_000_000.0 {
                    return e(451, format!("value out of bounds for {id}"));
                }
                let w = p["weight"].as_f64().unwrap_or(1.0);
                if !(0.0..=1.0).contains(&w) {
                    return e(452, format!("weight out of bounds for {id}"));
                }
                items.push((id, v, w));
            }
            if d["faceFound"].as_bool().unwrap_or(false) {
                *st.face_found_until.lock().unwrap() = Some(Instant::now() + Duration::from_secs(1));
            }
            let source = s.plugin.clone();
            if let Err(x) = st.inject_inputs(items, &mode, 1000.0, &source) {
                return e(453, format!("{x:#}"));
            }
            Ok(json!({}))
        }

        "FaceFoundRequest" => {
            let found = st.face_found_until.lock().unwrap().map(|t| t > Instant::now()).unwrap_or(false);
            Ok(json!({"found": found}))
        }

        "ArtMeshListRequest" => {
            let r = st.rpc("artmeshes", json!({})).await.unwrap_or_else(|_| json!({"ids": []}));
            let names = r["ids"].as_array().cloned().unwrap_or_default();
            Ok(merge(
                json!({"modelLoaded": st.pkg().is_some()}),
                json!({"numberOfArtMeshNames": names.len(), "numberOfArtMeshTags": 0, "artMeshNames": names, "artMeshTags": []}),
            ))
        }

        "ColorTintRequest" => {
            let tint = &d["colorTint"];
            let matcher = &d["artMeshMatcher"];
            let all = matcher["tintAll"].as_bool().unwrap_or(false);
            let c = |k: &str| (tint[k].as_f64().unwrap_or(255.0) / 255.0).clamp(0.0, 1.0);
            let rgba = [c("colorR"), c("colorG"), c("colorB"), c("colorA")];
            let reset = rgba.iter().all(|v| (*v - 1.0).abs() < 1e-6);
            let val = if reset { None } else { Some(rgba) };
            if !all {
                let list = |k: &str| matcher[k].as_array().cloned().unwrap_or_default();
                let (exact, contains, numbers) = (list("nameExact"), list("nameContains"), list("artMeshNumber"));
                if exact.is_empty() && contains.is_empty() && numbers.is_empty() {
                    return e(300, "artMeshMatcher has no criteria (tag matching is not supported)");
                }
                let r = st
                    .rpc("tint_meshes", json!({"exact": exact, "contains": contains, "indices": numbers, "rgba": val}))
                    .await
                    .map_err(|x| (0, format!("{x:#}")))?;
                return Ok(json!({"matchedArtMeshes": r["matched"]}));
            }
            st.live.lock().unwrap().tint = val;
            st.send(json!({"t": "tint", "rgba": val}));
            let n = st.model_info.read().unwrap().as_ref().and_then(|i| i["drawables"].as_u64()).unwrap_or(0);
            Ok(json!({"matchedArtMeshes": n}))
        }

        "GetCurrentModelPhysicsRequest" => {
            let has = st.pkg().map(|p| p.has_physics).unwrap_or(false);
            let ph = st.live.lock().unwrap().physics.clone();
            Ok(merge(
                model_header(st),
                json!({
                    "modelHasPhysics": has, "physicsSwitchedOn": ph.enabled, "usingLegacyPhysics": false,
                    "physicsFPSSetting": -1, "baseStrength": 50, "baseWind": (ph.wind * 100.0).round() as i64,
                    "apiPhysicsOverrideActive": false, "apiPhysicsOverridePluginName": "", "physicsGroups": []
                }),
            ))
        }

        "SetCurrentModelPhysicsRequest" => {
            let wind = d["windOverrides"].as_array().and_then(|a| a.first()).and_then(|w| w["value"].as_f64());
            if let Some(w) = wind {
                let ph = {
                    let mut live = st.live.lock().unwrap();
                    live.physics.wind = (w / 100.0).clamp(-5.0, 5.0);
                    live.physics.clone()
                };
                st.send(json!({"t": "physics", "physics": ph}));
            }
            Ok(json!({}))
        }

        _ => e(5, format!("{ty} is not supported by Live2D Bridge")),
    }
}
