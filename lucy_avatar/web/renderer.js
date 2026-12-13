'use strict';
// Live2D Bridge renderer. Receives commands from the Rust host over /ws/renderer and
// runs a VTube Studio style pipeline every frame:
//   persisted params -> input params (idle, gaze, head, gestures, emotion, blink, lip sync, injected)
//   -> mappings (input -> Live2D param, with smoothing) -> expressions -> direct overrides -> physics.
(function () {
  const statusEl = document.getElementById('status');
  function setStatus(msg) { statusEl.textContent = msg || ''; statusEl.style.display = msg ? 'block' : 'none'; }
  function ipc(o) { try { if (window.ipc) window.ipc.postMessage(JSON.stringify(o)); } catch (e) { /* not in the widget */ } }

  if (!window.L2DEngine || !window.Live2DCubismCore) {
    setStatus('Renderer libraries are missing. Run fetch_vendor.ps1, then rebuild the exe.');
    return;
  }

  // Lucy Core shows this page behind its proxy at /avatar/ (lucy_avatar): every absolute URL the host hands us
  // (/ws/renderer, /model/..., /audio/...) gets that prefix, and https pages use wss. Standalone: BASE is ''.
  const BASE = location.pathname.replace(/\/[^/]*$/, '');
  const withBase = (u) => (typeof u === 'string' && u.startsWith('/') && !u.startsWith(BASE + '/') ? BASE + u : u);

  const view = document.getElementById('stage');
  const engine = window.L2DEngine.create(view, {
    onFrame: () => layout(),
    beforeMotion: () => beforeMotion(),
    afterMotion: () => {
      try { afterMotion(); } catch (e) { if (!S.pipeErr) { S.pipeErr = true; log('pipeline: ' + (e && e.stack || e)); } }
    },
    onMotionFinished: (group, index) => onMotionFinish(group, index),
    onError: (where, e) => log(where + ': ' + (e && e.stack || e)),
  });
  const screenSize = () => engine.size();

  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const lerp = (a, b, t) => a + (b - a) * t;
  const now = () => performance.now();
  const encPath = (p) => p.split('/').map(encodeURIComponent).join('/');
  const num = (v, d) => (typeof v === 'number' && isFinite(v) ? v : d);
  // V6 A1: Lucy opens the page with ?tex=2048 on phones; then the model's big textures come from the down-scaled
  // copies in <model>/.tex2048/ (made by Lucy, listed in its manifest). Anything not listed keeps the original.
  const TEX_SET = (() => { try { return new URLSearchParams(location.search).get('tex') || ''; } catch (e) { return ''; } })();
  // V6 D0: when each step happened (epoch ms, so the chat page can line its own steps up with these)
  const TIMELINE = {};
  function mark(name) { if (!(name in TIMELINE)) TIMELINE[name] = Math.round(performance.timeOrigin + performance.now()); }
  mark('renderer_boot');
  // V6 D1: Lucy opens the page with ?look=1 when she has a default look; the page then hands it over with
  // lucyAvatar.preload(look) and the model is not shown before it is on (no "base model, then part by part").
  const AWAIT_LOOK = (() => { try { return new URLSearchParams(location.search).get('look') === '1'; } catch (e) { return false; } })();
  const LOOK_WAIT_MS = 3000;
  let PRELOAD = null, lookApplied = !AWAIT_LOOK, lookWaiters = [];
  // V6 D1 fix (session 8 video, ~22 s): for two frames she went back to the base model right after appearing. The
  // bridge's stored values were still empty (the start route filters the look against a model that is not loaded
  // yet) and a sync / persist from it replaced the preloaded ones. The preload is a FLOOR until the bridge sends a
  // real (non-empty) look: then the bridge is in charge again, so later look changes still clear properly.
  let lookFloor = null;
  function withFloor(values) {
    const v = values || {};
    if (!lookFloor) return v;
    if (Object.keys(v).length) { lookFloor = null; return v; }   // Lucy stored a look: the bridge leads from now on
    mark('empty_values_after_look');                             // what would have shown the base model
    return Object.assign({}, lookFloor);
  }

  // A weight that eases toward a target at 1/fade_ms per ms.
  function fader(target, ms) { return { w: 0, target, speed: ms > 0 ? 1000 / ms : Infinity }; }
  function retarget(f, target, ms) { f.target = target; f.speed = ms > 0 ? 1000 / ms : Infinity; }
  function stepFader(f, dt) {
    if (f.w === f.target) return;
    const s = f.speed * dt;
    if (!isFinite(s)) f.w = f.target;
    else f.w = f.w < f.target ? Math.min(f.target, f.w + s) : Math.max(f.target, f.w - s);
  }

  const VTS_NEUTRAL = { MouthSmile: 0.3, Brows: 0.5, BrowLeftY: 0.5, BrowRightY: 0.5 };
  const VTS_INPUTS = new Set(['FacePositionX', 'FacePositionY', 'FacePositionZ', 'FaceAngleX', 'FaceAngleY', 'FaceAngleZ',
    'MouthSmile', 'MouthOpen', 'Brows', 'TongueOut', 'EyeOpenLeft', 'EyeOpenRight', 'EyeLeftX', 'EyeLeftY', 'EyeRightX',
    'EyeRightY', 'CheekPuff', 'FaceAngry', 'BrowLeftY', 'BrowRightY', 'BrowInnerUp', 'MouthX', 'MouthFunnel', 'MouthPucker',
    'MouthPressLipOpen', 'MouthRollLower', 'MouthRollUpper', 'MouthShrug', 'JawOpen', 'VoiceVolume', 'VoiceFrequency',
    'VoiceVolumePlusMouthOpen', 'VoiceFrequencyPlusMouthSmile', 'MousePositionX', 'MousePositionY']);
  const GESTURE_MS = { nod: 900, shake: 1000, tilt: 1600, bounce: 900, jump: 550, think: 2600, lookaway: 1800, wave: 2600 };

  let ws = null;
  let M = null; // current model: {raw, params, pkg, baseW, baseH, cx, cy, scale, motionCache}
  let queue = Promise.resolve();

  const S = {
    idle: { auto_blink: true, breathing: true, sway: 0.3, follow_cursor: true, look_around: true, play_idle_motion: true },
    lipCfg: { inputs: [['MouthOpen', 1]], gain: 7, gate: 0.01, attack: 0.6, release: 0.25, volume: 1 },
    inputs: new Map(), inputDefaults: {}, mappings: [], mappedInputs: new Set(), sign: { ax: 1, ay: 1, az: 1, ex: 1, ey: 1 },
    lastInputs: {},
    inject: new Map(),
    exprDefs: new Map(), exprs: new Map(),
    emotions: [],
    overrides: new Map(), persist: {}, managed: new Set(),
    motionParams: new Set(), apiMotion: null,
    look: { mode: 'cursor', x: 0, y: 0 }, gaze: { x: 0, y: 0 }, around: { x: 0, y: 0, next: 0 }, gazeBias: { x: 0, y: 0 },
    cursor: { x: 0, y: 0, has: false, lastMove: 0 },
    head: { x: 0, y: 0, z: 0, f: fader(0, 0), until: 0, fadeMs: 300 },
    gestures: [], bounceY: 0,
    blink: { next: now() + 2000, start: 0, forced: false, double: false },
    lip: { manual: 0, manualUntil: 0, level: 0, play: null, visemes: null, smile: null, mic: null },
    transform: { x: 0, y: 0, rotation: 0, size: 0 }, tween: null,
    physics: { enabled: true, wind: 0 }, tint: null, hover: null,
    lastT: now(),
  };

  // ---------------------------------------------------------------- socket

  function connect() {
    ws = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + BASE + '/ws/renderer');
    ws.onopen = () => { mark('socket_open'); send({ t: 'hello' }); if (!M) setStatus('Connected. Waiting for the model...'); };
    ws.onmessage = (ev) => {
      let m; try { m = JSON.parse(ev.data); } catch (e) { return; }
      if (m.t === 'cursor') { onCursor(m); return; } // hot path, no queue
      queue = queue.then(() => handle(m)).catch((err) => log('error in ' + m.t + ': ' + (err && err.stack || err)));
    };
    ws.onclose = () => setTimeout(connect, 1000);
  }
  function send(o) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(o)); }
  function emit(event, data) {
    send({ t: 'event', event, data: data || {} });
    // Lucy Core: the chat page reacts to clicks itself (window.lucyAvatar.onClick, set by chat.js)
    if (event === 'click' && window.lucyAvatar && typeof window.lucyAvatar.onClick === 'function') {
      try { window.lucyAvatar.onClick(data || {}); } catch (e) { /* the page's problem, not the renderer's */ }
    }
  }
  function log(msg) { console.log(msg); send({ t: 'log', msg: String(msg).slice(0, 2000) }); }

  async function handle(m) {
    if (m.t === 'load') return loadModel(m.pkg);
    if (m.t === 'rpc') return answer(m);
    if (!M) return;
    switch (m.t) {
      case 'sync': applySync(m.state); break;
      case 'mappings': setInputs(m.inputs); setMappings(m.list); break;
      case 'inputs': {
        const until = m.duration_ms > 0 ? now() + m.duration_ms : 0;
        for (const it of m.items || []) S.inject.set(it.name, { value: num(it.value, 0), weight: num(it.weight, 1), mode: m.mode || 'set', until });
        break;
      }
      case 'inputs_clear': S.inject.clear(); break;
      case 'params': {
        const fade = num(m.fade_ms, 300), w = clamp(num(m.weight, 1), 0, 1);
        for (const id in m.values) {
          S.managed.add(id);
          const o = S.overrides.get(id) || { value: 0, f: fader(0, fade), until: 0, fadeMs: fade };
          o.value = m.values[id]; o.fadeMs = fade; retarget(o.f, w, fade);
          o.until = m.duration_ms > 0 ? now() + fade + m.duration_ms : 0;
          S.overrides.set(id, o);
        }
        break;
      }
      case 'params_clear': for (const o of S.overrides.values()) { retarget(o.f, 0, num(m.fade_ms, 300)); o.until = 0; } break;
      case 'persist': S.persist = withFloor(m.values); for (const id in S.persist) S.managed.add(id); break;
      case 'expr': setExpr(m.file, !!m.active, num(m.fade_ms, 250)); break;
      case 'expr_clear': for (const f of S.exprs.values()) retarget(f, 0, num(m.fade_ms, 250)); break;
      case 'emotion': startEmotion(m); break;
      case 'emotion_clear': for (const e of S.emotions) { retarget(e.f, 0, num(m.fade_ms, 300)); e.ending = true; } break;
      case 'motion': await playMotion(m); break;
      case 'motion_stop': stopMotion(); break;
      case 'look': S.look = Object.assign({ mode: 'cursor', x: 0, y: 0 }, m.look); break;
      case 'head': {
        const fade = num(m.fade_ms, 300);
        if (m.clear) { retarget(S.head.f, 0, fade); S.head.until = 0; break; }
        S.head.x = num(m.x, 0); S.head.y = num(m.y, 0); S.head.z = num(m.z, 0); S.head.fadeMs = fade;
        retarget(S.head.f, 1, fade);
        S.head.until = m.duration_ms > 0 ? now() + fade + m.duration_ms : 0;
        break;
      }
      case 'gesture': startGesture(m); break;
      case 'blink': S.blink.forced = true; S.blink.start = 0; S.blink.next = now(); break;
      case 'idle': Object.assign(S.idle, m.idle || {}); applyIdleMotion(); break;
      case 'move': {
        const to = Object.assign({}, S.transform, m.transform);
        if (m.time_ms > 0) S.tween = { t0: now(), dur: m.time_ms, from: Object.assign({}, S.transform), to };
        else { S.tween = null; Object.assign(S.transform, to); }
        break;
      }
      case 'lip_value':
        S.lip.manual = clamp(num(m.value, 0), 0, 1);
        S.lip.manualUntil = S.lip.manual <= 0 ? 0 : (m.duration_ms > 0 ? now() + m.duration_ms : -1);
        break;
      case 'lip_stop': stopAudio(true); S.lip.visemes = null; S.lip.smile = null; S.lip.manual = 0; S.lip.manualUntil = 0; break;
      case 'physics': applyPhysics(m.physics || {}); break;
      case 'tint': applyTint(m.rgba); break;
      case 'reset': resetTransient(); break;
      default: break;
    }
  }

  async function answer(m) {
    let data;
    try { data = await rpc(m.cmd, m.args || {}); } catch (e) { data = { error: String(e && e.message || e) }; }
    send({ t: 'reply', id: m.id, data: data || {} });
  }

  function partDrawables(partIds) {
    // indices of the drawables whose part is one of partIds or sits (at any depth) inside one of them
    if (!M) return [];
    const P = M.raw.parts, D = M.raw.drawables;
    const want = new Set(partIds), pIds = Array.from(P.ids), parents = P.parentIndices;
    const inside = new Array(pIds.length).fill(null);
    const isIn = (i) => {
      if (i < 0) return false;
      if (inside[i] !== null) return inside[i];
      inside[i] = false;                                   // guards against a (broken) cycle
      inside[i] = want.has(pIds[i]) || (parents ? isIn(parents[i]) : false);
      return inside[i];
    };
    const out = [], dp = D.parentPartIndices;
    if (!dp) return out;
    for (let i = 0; i < dp.length; i++) if (isIn(dp[i])) out.push(i);
    return out;
  }

  async function rpc(cmd, args) {
    switch (cmd) {
      case 'snapshot': return snapshot();
      case 'artmeshes': return { ids: M ? Array.from(M.raw.drawables.ids) : [] };
      case 'lip_audio': {
        if (!M) throw new Error('no model');
        S.lip.visemes = null;
        const duration = await playAudio(args.url, num(args.volume, S.lipCfg.volume), args.id, true);
        return { duration };
      }
      case 'visemes': return startVisemes(args);
      case 'mic': await setMic(!!args.enabled); return { enabled: !!S.lip.mic };
      case 'tint_meshes':
        return { matched: tintTargets(args.exact, args.rgba || null, args.contains, args.indices) };
      default: throw new Error('unknown rpc ' + cmd);
    }
  }

  // ---------------------------------------------------------------- loading

  // V6 A1: the texture list with each texture the manifest has a lighter copy of swapped for that copy.
  function phoneTextures(textures, manifest, folder) {
    const have = (manifest && manifest.textures) || {};
    return (textures || []).map((t) => {
      const rel = String(t).replace(/\\/g, '/');
      return Object.prototype.hasOwnProperty.call(have, rel) ? folder + '/' + rel : t;
    });
  }

  async function lighterTextures(base, settings) {
    const refs = settings && settings.FileReferences;
    if (TEX_SET !== '2048' || !refs || !Array.isArray(refs.Textures)) return;
    try {
      const r = await fetch(base + '.tex2048/manifest.json', { cache: 'no-store' });
      if (!r.ok) { log('phone textures: none yet, using the full ones'); return; }
      const before = refs.Textures.slice();
      refs.Textures = phoneTextures(before, await r.json(), '.tex2048');
      log('phone textures: ' + refs.Textures.filter((t, i) => t !== before[i]).length + ' of ' + before.length + ' lighter');
    } catch (e) { log('phone textures: ' + e + ' (using the full ones)'); }
  }

  // Lucy Core (V5 C): "part:<PartId>" in the targets = every art mesh under that part (and its child parts), so a
  // clothing piece can be coloured by its name in the model ("HOODIE", "JEANPANTS") instead of mesh numbers.
  function tintTargets(targets, rgba, contains, extraIndices) {
    const exact = [], parts = [];
    for (const x of targets || []) (String(x).startsWith('part:') ? parts : exact).push(String(x).replace(/^part:/, ''));
    const indices = (extraIndices || []).concat(parts.length ? partDrawables(parts) : []);
    return engine.tintMeshes({ exact, contains, indices, rgba });
  }

  // V6 D1: the look Lucy handed over, put on before the first frame: parameter values as persisted values (the bridge
  // gets the same values right after, quietly) and the item colours on their meshes.
  function applyPreload() {
    if (!M || !PRELOAD) return;
    const vals = PRELOAD.values || {};
    S.persist = Object.assign({}, S.persist, vals);
    lookFloor = Object.keys(vals).length ? Object.assign({}, vals) : null;
    for (const id in vals) S.managed.add(id);
    let meshes = 0;
    for (const t of PRELOAD.tints || []) {
      try { meshes += tintTargets(t.targets, t.rgba) || 0; } catch (e) { log('preload tint: ' + e); }
    }
    log('look "' + (PRELOAD.name || '') + '" on before the first frame: ' + Object.keys(vals).length + ' values, ' + meshes + ' meshes');
  }

  function waitForLook() {
    if (!AWAIT_LOOK || PRELOAD) return Promise.resolve();
    return new Promise((res) => {
      lookWaiters.push(res);
      setTimeout(res, LOOK_WAIT_MS);                       // never stuck: show the model without it
    });
  }

  async function loadModel(pkg) {
    setStatus('Loading ' + pkg.name + ' ...');
    mark('model_msg');
    if (M) { stopAudio(false); engine.unload(); M = null; }
    S.inject.clear(); S.overrides.clear(); S.exprs.clear(); S.exprDefs.clear(); S.emotions = [];
    S.managed = new Set(); S.motionParams = new Set(); S.apiMotion = null; S.gestures = []; S.persist = {};
    Object.assign(S.lipCfg, pkg.lipsync || {});
    S.inputDefaults = pkg.input_defaults || {};
    pkg.base_url = withBase(pkg.base_url);
    const base = pkg.base_url;
    try {
      const settings = await (await fetch(base + encPath(pkg.model3))).json();
      await lighterTextures(base, settings);
      const motions = { Api: pkg.motions.map((x) => x.file) };
      if (pkg.idle_motion) motions.Idle = [pkg.idle_motion];
      const raw = await engine.load({ base, settings, motions });
      mark('engine_loaded');
      await waitForLook();                                 // V6 D1: dressed before she is shown
      const P = raw.parameters;
      const params = new Map();
      for (let i = 0; i < P.count; i++) params.set(P.ids[i], { idx: i, min: P.minimumValues[i], max: P.maximumValues[i], def: P.defaultValues[i] });
      const ci = raw.canvasinfo || {};
      M = { raw, params, pkg, baseW: ci.CanvasWidth || 1, baseH: ci.CanvasHeight || 1, cx: 0, cy: 0, scale: 1, motionCache: new Map() };
      applyPreload();                                      // same tick as M: the first frame already wears it
      lookApplied = true;
      mark('look_on');

      setInputs(pkg.inputs);
      setMappings(pkg.mappings);

      await Promise.all(pkg.expressions.map(async (e) => {
        try {
          const j = await (await fetch(base + encPath(e.file))).json();
          const defs = (j.Parameters || []).map((p) => ({ id: p.Id, value: num(+p.Value, 0), blend: String(p.Blend || 'Add').toLowerCase() }));
          S.exprDefs.set(e.file, defs);
          for (const d of defs) S.managed.add(d.id);
        } catch (err) { log('expression ' + e.file + ': ' + err); }
      }));

      applyIdleMotion();
      applyPhysics(S.physics);
      applyTint(S.tint);
      layout();
      setStatus('');
      mark('model_ready');
      send({ t: 'loaded', info: {
        params: Array.from(P.ids, (id, i) => ({ id, min: P.minimumValues[i], max: P.maximumValues[i], default: P.defaultValues[i] })),
        drawables: raw.drawables.count,
        canvas: { width: ci.CanvasWidth, height: ci.CanvasHeight, ppu: ci.PixelsPerUnit },
        engine: window.L2DEngine.version,
      } });
    } catch (e) {
      M = null;
      setStatus('Could not load the model: ' + (e && e.message || e));
      send({ t: 'load_error', error: String(e && e.stack || e) });
    }
  }

  function setInputs(list) {
    if (!list) return;
    S.inputs = new Map();
    for (const d of list) S.inputs.set(d.name, { min: d.min, max: d.max, def: d.default });
  }

  function setMappings(list) {
    if (!M || !list) return;
    S.mappings = list.filter((m) => M.params.has(m.output));
    S.mappedInputs = new Set(S.mappings.map((m) => m.input).filter(Boolean));
    for (const m of S.mappings) {
      if (m.input && !S.inputs.has(m.input)) S.inputs.set(m.input, { min: Math.min(m.in_min, m.in_max), max: Math.max(m.in_min, m.in_max), def: m.in_min });
    }
    // Neutral input values, like VTube Studio with a relaxed face in front of the camera:
    // tracked-only inputs (pucker, funnel, jaw, tongue...) sit at 0, the smile is light.
    // Only eye openness (whose range is model specific) and inputs VTS doesn't know are solved
    // so that the mapped Live2D parameter lands on its default.
    for (const [name, d] of S.inputs) {
      if (name in S.inputDefaults) { d.def = S.inputDefaults[name]; continue; }
      if (name in VTS_NEUTRAL) { d.def = VTS_NEUTRAL[name]; continue; }
      if (VTS_INPUTS.has(name) && !/^EyeOpen/.test(name)) continue;
      const m = S.mappings.find((x) => x.input === name);
      if (!m) continue;
      const p = M.params.get(m.output), span = m.out_max - m.out_min;
      if (!p || Math.abs(span) < 1e-9) continue;
      const t = (p.def - m.out_min) / span;
      d.def = clamp(m.in_min + t * (m.in_max - m.in_min), Math.min(m.in_min, m.in_max), Math.max(m.in_min, m.in_max));
    }
    const sgn = (input, output) => {
      const m = S.mappings.find((x) => x.input === input && x.output === output) || S.mappings.find((x) => x.input === input);
      if (!m) return 1;
      return (m.out_max - m.out_min) / ((m.in_max - m.in_min) || 1) < 0 ? -1 : 1;
    };
    const eyeX = S.mappedInputs.has('EyeRightX') ? 'EyeRightX' : 'EyeLeftX';
    const eyeY = S.mappedInputs.has('EyeRightY') ? 'EyeRightY' : 'EyeLeftY';
    S.sign = { ax: sgn('FaceAngleX', 'ParamAngleX'), ay: sgn('FaceAngleY', 'ParamAngleY'), az: sgn('FaceAngleZ', 'ParamAngleZ'),
      ex: sgn(eyeX, 'ParamEyeBallX'), ey: sgn(eyeY, 'ParamEyeBallY') };
  }

  function applySync(st) {
    if (!st) return;
    S.exprs.clear();
    for (const f of st.expressions || []) if (S.exprDefs.has(f)) { const fd = fader(1, 0); fd.w = 1; S.exprs.set(f, fd); }
    Object.assign(S.transform, st.transform || {});
    if (lookFloor) mark('sync_after_look');
    S.persist = withFloor(st.persist_params);
    for (const id in S.persist) S.managed.add(id);
    if (st.idle) Object.assign(S.idle, st.idle);
    applyIdleMotion();
    applyPhysics(st.physics || {});
    applyTint(st.tint);
    if (st.look) S.look = Object.assign({ mode: 'cursor', x: 0, y: 0 }, st.look);
  }

  function applyIdleMotion() {
    if (!M) return;
    const want = S.idle.play_idle_motion && M.pkg.idle_motion ? 'Idle' : null;
    if (engine.idleGroup === want) return;
    engine.idleGroup = want;
    if (!want && !S.apiMotion) engine.stopMotions();
  }

  function applyPhysics(p) {
    if (!M) return;
    if (p.enabled !== undefined) { S.physics.enabled = !!p.enabled; engine.setPhysics(S.physics.enabled); }
    if (p.wind !== undefined) {
      S.physics.wind = num(p.wind, 0);
      try { engine.setWind(S.physics.wind); } catch (e) { log('wind: ' + e); }
    }
  }

  function applyTint(rgba) {
    S.tint = rgba || null;
    engine.setColor(rgba || null);
  }

  // ---------------------------------------------------------------- expressions, emotions, motions, gestures

  function setExpr(file, active, fade) {
    if (!S.exprDefs.has(file)) return;
    let f = S.exprs.get(file);
    if (!f) { f = fader(0, fade); S.exprs.set(file, f); }
    retarget(f, active ? 1 : 0, fade);
  }

  function startEmotion(m) {
    const fade = num(m.fade_ms, 300);
    for (const e of S.emotions) { retarget(e.f, 0, fade); e.ending = true; }
    const e = {
      name: m.name, inputs: m.inputs || {}, params: m.params || {}, files: (m.expressions || []).filter((f) => S.exprDefs.has(f)),
      k: clamp(num(m.intensity, 1), 0, 1), f: fader(0, fade), fadeMs: fade, ending: false,
      until: m.duration_ms > 0 ? now() + fade + m.duration_ms : 0,
    };
    retarget(e.f, 1, fade);
    for (const id in e.params) S.managed.add(id);
    S.emotions.push(e);
  }

  async function playMotion(m) {
    const pr = { idle: 1, normal: 2, force: 3 }[m.priority] || 2;
    let ids = M.motionCache.get(m.file);
    if (!ids) {
      try {
        const j = await (await fetch(M.pkg.base_url + encPath(m.file))).json();
        ids = (j.Curves || []).filter((c) => c.Target === 'Parameter').map((c) => c.Id);
      } catch (e) { ids = []; }
      M.motionCache.set(m.file, ids);
    }
    if (!engine.startMotion('Api', m.index, pr)) {
      log('motion did not start: ' + m.file + ' (missing, or a higher priority motion is playing)');
      return;
    }
    S.apiMotion = { file: m.file, ids, loop: !!m.loop, index: m.index, priority: pr };
    S.motionParams = new Set(ids);
    emit('motion_start', { file: m.file });
  }

  function stopMotion() {
    S.apiMotion = null; S.motionParams = new Set();
    engine.stopMotions();
  }

  function onMotionFinish(group, index) {
    const a = S.apiMotion;
    if (group !== 'Api' || !a || a.index !== index) return;
    emit('motion_end', { file: a.file });
    if (a.loop && engine.startMotion('Api', a.index, a.priority)) return;
    S.apiMotion = null; S.motionParams = new Set();
  }

  function startGesture(m) {
    const name = m.name;
    const g = { name, k: clamp(num(m.intensity, 1), 0, 2), t0: now(), dur: num(m.duration_ms, 0) || GESTURE_MS[name] || 1000, dir: Math.random() < 0.5 ? -1 : 1 };
    S.gestures.push(g);
    if (name === 'wave' && M) {
      const file = M.pkg.expressions.map((e) => e.file).find((f) => /wav/i.test(f));
      if (file && !S.exprs.has(file)) {
        setExpr(file, true, 250);
        setTimeout(() => setExpr(file, false, 300), g.dur);
      }
    }
  }

  function resetTransient() {
    S.inject.clear();
    for (const o of S.overrides.values()) { retarget(o.f, 0, 300); o.until = 0; }
    for (const e of S.emotions) { retarget(e.f, 0, 300); e.ending = true; }
    retarget(S.head.f, 0, 300); S.head.until = 0;
    S.gestures = [];
    stopAudio(true); S.lip.visemes = null; S.lip.smile = null; S.lip.manual = 0; S.lip.manualUntil = 0;
  }

  // ---------------------------------------------------------------- audio / lip sync

  let AC = null;
  function audioCtx() {
    if (!AC) AC = new (window.AudioContext || window.webkitAudioContext)();
    if (AC.state === 'suspended') AC.resume();
    return AC;
  }

  async function playAudio(url, volume, id, drive) {
    const ctx = audioCtx();
    const bytes = await (await fetch(withBase(url))).arrayBuffer();
    const buffer = await ctx.decodeAudioData(bytes);
    stopAudio(true);
    const src = ctx.createBufferSource();
    src.buffer = buffer;
    const an = ctx.createAnalyser(); an.fftSize = 1024;
    const gain = ctx.createGain(); gain.gain.value = volume;
    src.connect(an); an.connect(gain); gain.connect(ctx.destination);
    const entry = { src, an, buf: new Float32Array(an.fftSize), drive, id };
    S.lip.play = entry;
    src.onended = () => { if (S.lip.play === entry) { S.lip.play = null; emit('speak_end', { id }); } };
    src.start();
    emit('speak_start', { id, duration: buffer.duration });
    return buffer.duration;
  }

  function stopAudio(notify) {
    const p = S.lip.play;
    if (!p) return;
    S.lip.play = null;
    try { p.src.onended = null; p.src.stop(); } catch (e) { /* already stopped */ }
    if (notify) emit('speak_end', { id: p.id, stopped: true });
  }

  async function startVisemes(args) {
    const frames = (args.frames || [])
      .map((f) => ({ t: num(+f.t, 0), open: clamp(num(+f.open, 0), 0, 1), smile: f.smile == null ? null : clamp(+f.smile, 0, 1) }))
      .sort((a, b) => a.t - b.t);
    if (!frames.length) throw new Error('no frames');
    let duration = frames[frames.length - 1].t;
    if (args.url) duration = Math.max(duration, await playAudio(args.url, num(args.volume, 1), args.id, false));
    else { stopAudio(true); emit('speak_start', { id: args.id || null, duration }); }
    S.lip.visemes = { frames, t0: now(), i: 0, end: duration, emitEnd: !args.url, id: args.id || null };
    return { duration };
  }

  async function setMic(on) {
    if (on && !S.lip.mic) {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
      const ctx = audioCtx();
      const an = ctx.createAnalyser(); an.fftSize = 1024;
      ctx.createMediaStreamSource(stream).connect(an);
      S.lip.mic = { stream, an, buf: new Float32Array(an.fftSize) };
    } else if (!on && S.lip.mic) {
      S.lip.mic.stream.getTracks().forEach((t) => t.stop());
      S.lip.mic = null;
    }
  }

  function rmsLevel(a) {
    a.an.getFloatTimeDomainData(a.buf);
    let sum = 0;
    for (let i = 0; i < a.buf.length; i++) sum += a.buf[i] * a.buf[i];
    const rms = Math.sqrt(sum / a.buf.length);
    return clamp((rms - S.lipCfg.gate) * S.lipCfg.gain, 0, 1);
  }

  function lipLevel(t, dt) {
    const L = S.lip, C = S.lipCfg;
    let target = 0;
    if (L.visemes) {
      const v = L.visemes, e = (t - v.t0) / 1000, fr = v.frames;
      if (e > v.end + 0.15) {
        L.visemes = null; L.smile = null;
        if (v.emitEnd) emit('speak_end', { id: v.id });
      } else if (e >= fr[0].t) {
        let i = v.i;
        while (i + 1 < fr.length && fr[i + 1].t <= e) i++;
        v.i = i;
        const a = fr[i], b = fr[i + 1];
        let open = a.open, smile = a.smile;
        if (b && b.t > a.t) {
          const u = clamp((e - a.t) / (b.t - a.t), 0, 1);
          open = lerp(a.open, b.open, u);
          if (a.smile != null && b.smile != null) smile = lerp(a.smile, b.smile, u);
        }
        target = Math.max(target, open);
        L.smile = smile;
      }
    }
    if (L.play && L.play.drive) target = Math.max(target, rmsLevel(L.play));
    if (L.mic) target = Math.max(target, rmsLevel(L.mic));
    if (L.manualUntil === -1 || t < L.manualUntil) target = Math.max(target, L.manual);
    const k = clamp(target > L.level ? C.attack : C.release, 0.01, 1);
    L.level += (target - L.level) * (1 - Math.pow(1 - k, dt * 60));
    return clamp(L.level, 0, 1);
  }

  // ---------------------------------------------------------------- per-frame pipeline

  function blinkValue(t) {
    const B = S.blink;
    if (!S.idle.auto_blink && !B.forced) return 1;
    if (!B.start && t >= B.next) B.start = t;
    if (!B.start) return 1;
    const e = t - B.start, close = 75, hold = 40, open = 130;
    if (e < close) return 1 - e / close;
    if (e < close + hold) return 0;
    if (e < close + hold + open) return (e - close - hold) / open;
    B.start = 0; B.forced = false;
    if (!B.double && Math.random() < 0.15) { B.double = true; B.next = t + 140; } else { B.double = false; B.next = t + 1800 + Math.random() * 4500; }
    return 1;
  }

  function headPoint() {
    return { x: M.cx, y: M.cy - M.baseH * M.scale * 0.3 };
  }

  function updateGaze(t, dt) {
    let mode = S.look.mode;
    if (mode === 'cursor' && (!S.idle.follow_cursor || !S.cursor.has)) mode = 'center';
    let tx = 0, ty = 0, wander = mode === 'center';
    if (mode === 'off') { S.gaze.x = lerp(S.gaze.x, 0, 1 - Math.exp(-dt * 6)); S.gaze.y = lerp(S.gaze.y, 0, 1 - Math.exp(-dt * 6)); return false; }
    if (mode === 'cursor') {
      const h = headPoint();
      const sz = screenSize();
      tx = clamp((S.cursor.x - h.x) / (sz.width * 0.6), -1, 1);
      ty = clamp((h.y - S.cursor.y) / (sz.height * 0.6), -1, 1);
      wander = t - S.cursor.lastMove > 8000;
    } else if (mode === 'point') { tx = clamp(num(S.look.x, 0), -1, 1); ty = clamp(num(S.look.y, 0), -1, 1); }
    if (wander && S.idle.look_around) {
      if (t > S.around.next) {
        S.around.x = (Math.random() - 0.5) * 0.9; S.around.y = (Math.random() - 0.5) * 0.5;
        if (Math.random() < 0.35) { S.around.x = 0; S.around.y = 0; }
        S.around.next = t + 1800 + Math.random() * 3500;
      }
      tx = mode === 'center' ? S.around.x : lerp(tx, S.around.x, 0.6);
      ty = mode === 'center' ? S.around.y : lerp(ty, S.around.y, 0.6);
    }
    tx = clamp(tx + S.gazeBias.x, -1, 1); ty = clamp(ty + S.gazeBias.y, -1, 1);
    const a = 1 - Math.exp(-dt * 9);
    S.gaze.x = lerp(S.gaze.x, tx, a); S.gaze.y = lerp(S.gaze.y, ty, a);
    return true;
  }

  function beforeMotion() {
    if (!M) return;
    const vals = M.raw.parameters.values;
    for (const id of S.managed) { const p = M.params.get(id); if (p) vals[p.idx] = p.def; }
  }

  function afterMotion() {
    if (!M) return;
    if (!('first_frame' in TIMELINE)) mark('first_frame');
    const t = now();
    const dt = clamp((t - S.lastT) / 1000, 0, 0.1);
    S.lastT = t;
    const vals = M.raw.parameters.values;
    const P = M.params;
    const setV = (id, v) => { const p = P.get(id); if (p) vals[p.idx] = v; };

    // 0. persisted customisation values are the base layer
    for (const id in S.persist) setV(id, S.persist[id]);

    // 1. input parameters
    const inp = {};
    for (const [name, d] of S.inputs) inp[name] = d.def;
    const add = (name, v) => { if (name in inp) inp[name] += v; };
    const sg = S.sign;

    if (S.idle.sway > 0) {
      const s = S.idle.sway, k = t / 1000;
      add('FaceAngleX', s * 6 * (Math.sin(k * 0.31) * 0.6 + Math.sin(k * 0.73 + 1.3) * 0.4));
      add('FaceAngleY', s * 4 * (Math.sin(k * 0.27 + 0.5) * 0.6 + Math.sin(k * 0.61 + 2.1) * 0.4));
      add('FaceAngleZ', s * 4 * (Math.sin(k * 0.19 + 2.0) * 0.7 + Math.sin(k * 0.53) * 0.3));
    }

    // gestures (also produce a gaze bias and a vertical bounce)
    S.bounceY = 0; S.gazeBias.x = 0; S.gazeBias.y = 0;
    S.gestures = S.gestures.filter((g) => t < g.t0 + g.dur);
    for (const g of S.gestures) {
      const u = (t - g.t0) / g.dur;
      const env = Math.min(1, u / 0.12, (1 - u) / 0.12) * g.k;
      switch (g.name) {
        case 'nod': add('FaceAngleY', -Math.sin(u * Math.PI * 4) * 10 * env * sg.ay); break;
        case 'shake': add('FaceAngleX', Math.sin(u * Math.PI * 5) * 14 * env * sg.ax); break;
        case 'tilt': add('FaceAngleZ', 14 * env * g.dir * sg.az); break;
        case 'think': add('FaceAngleZ', 8 * env * sg.az); add('FaceAngleY', 7 * env * sg.ay); S.gazeBias.x -= 0.55 * env; S.gazeBias.y += 0.6 * env; break;
        case 'lookaway': S.gazeBias.x += 0.8 * env * g.dir; S.gazeBias.y -= 0.25 * env; add('FaceAngleX', 8 * env * g.dir * sg.ax); break;
        case 'bounce': S.bounceY += Math.abs(Math.sin(u * Math.PI * 3)) * 0.035 * g.k * Math.min(1, (1 - u) / 0.25); break;
        case 'jump': S.bounceY += Math.sin(u * Math.PI) * 0.07 * g.k; break;
        default: break;
      }
    }

    if (updateGaze(t, dt)) {
      const gx = S.gaze.x, gy = S.gaze.y;
      for (const n of ['EyeLeftX', 'EyeRightX']) if (n in inp) inp[n] = gx * sg.ex;
      for (const n of ['EyeLeftY', 'EyeRightY']) if (n in inp) inp[n] = gy * sg.ey;
      add('FaceAngleX', gx * 14 * sg.ax);
      add('FaceAngleY', gy * 10 * sg.ay);
    }

    stepFader(S.head.f, dt);
    if (S.head.until && t > S.head.until) { retarget(S.head.f, 0, S.head.fadeMs); S.head.until = 0; }
    if (S.head.f.w > 0) {
      const w = S.head.f.w;
      add('FaceAngleX', S.head.x * w * sg.ax); add('FaceAngleY', S.head.y * w * sg.ay); add('FaceAngleZ', S.head.z * w * sg.az);
    }

    // emotions: blend input targets
    const emos = [];
    for (const e of S.emotions) {
      stepFader(e.f, dt);
      if (e.until && t > e.until) { retarget(e.f, 0, e.fadeMs); e.until = 0; e.ending = true; }
      if (e.ending && e.f.w <= 0) { emit('emotion_end', { name: e.name }); continue; }
      emos.push(e);
      for (const k in e.inputs) {
        if (!(k in inp)) continue;
        const d = S.inputs.get(k);
        inp[k] = lerp(inp[k], lerp(d.def, e.inputs[k], e.k), e.f.w);
      }
    }
    S.emotions = emos;

    // blink
    const b = blinkValue(t);
    for (const n of ['EyeOpenLeft', 'EyeOpenRight']) if (n in inp && S.mappedInputs.has(n)) inp[n] = lerp(S.inputs.get(n).min, inp[n], b);

    // lip sync
    const lv = lipLevel(t, dt);
    let lipMapped = false;
    for (const [name, w] of S.lipCfg.inputs) {
      if (!(name in inp) || !S.mappedInputs.has(name)) continue;
      const d = S.inputs.get(name);
      inp[name] = Math.max(inp[name], d.min + lv * w * (d.max - d.min));
      lipMapped = true;
    }
    if (S.lip.smile != null && 'MouthSmile' in inp) inp.MouthSmile = lerp(inp.MouthSmile, S.lip.smile, 0.7);

    // injected values (REST /api/inputs, VTS InjectParameterDataRequest)
    for (const [name, j] of S.inject) {
      if (j.until && t > j.until) { S.inject.delete(name); continue; }
      if (!(name in inp)) continue;
      inp[name] = j.mode === 'add' ? inp[name] + j.value * j.weight : lerp(inp[name], j.value, j.weight);
    }
    S.lastInputs = inp;

    // 2. mappings
    const breath = S.idle.breathing ? 0.5 + 0.5 * Math.sin((t / 1000) * Math.PI * 2 / 3.6) : 0;
    for (const m of S.mappings) {
      if (S.motionParams.has(m.output)) continue;
      let x;
      if (!m.input) { if (!m.use_breathing) continue; x = lerp(m.in_min, m.in_max, breath); } else x = inp[m.input];
      if (x === undefined) continue;
      const lo = Math.min(m.in_min, m.in_max), hi = Math.max(m.in_min, m.in_max);
      if (m.clamp_input) x = clamp(x, lo, hi);
      const span = m.in_max - m.in_min;
      let out = m.out_min + (span ? (x - m.in_min) / span : 0) * (m.out_max - m.out_min);
      if (m.clamp_output) out = clamp(out, Math.min(m.out_min, m.out_max), Math.max(m.out_min, m.out_max));
      if (m.use_blinking) out *= b;
      const tau = (clamp(num(m.smoothing, 0), 0, 100) / 100) * 0.5;
      if (m._s === undefined || tau <= 0) m._s = out; else m._s += (out - m._s) * (1 - Math.exp(-dt / tau));
      setV(m.output, m._s);
    }

    // fallbacks for models without matching mappings: use the model3.json EyeBlink / LipSync groups
    if (!S.mappedInputs.has('EyeOpenLeft') && !S.mappedInputs.has('EyeOpenRight')) {
      for (const id of M.pkg.eye_blink_ids) { const p = P.get(id); if (p) vals[p.idx] = lerp(p.min, vals[p.idx], b); }
    }
    if (!lipMapped && lv > 0) {
      for (const id of M.pkg.lip_sync_ids) { const p = P.get(id); if (p) vals[p.idx] = Math.max(vals[p.idx], lv * p.max); }
    }

    // 3. expressions (toggled ones, then emotion ones)
    const applyExpr = (defs, w) => {
      for (const d of defs) {
        const p = P.get(d.id);
        if (!p) continue;
        const cur = vals[p.idx];
        if (d.blend.indexOf('multiply') >= 0) vals[p.idx] = cur * (1 + (d.value - 1) * w);
        else if (d.blend.indexOf('overwrite') >= 0) vals[p.idx] = lerp(cur, d.value, w);
        else vals[p.idx] = cur + d.value * w; // Add and VTS_Add
      }
    };
    for (const [file, f] of S.exprs) {
      stepFader(f, dt);
      if (f.target <= 0 && f.w <= 0) { S.exprs.delete(file); continue; }
      const defs = S.exprDefs.get(file);
      if (defs) applyExpr(defs, f.w);
    }
    for (const e of S.emotions) {
      const w = e.f.w * e.k;
      if (w <= 0) continue;
      for (const file of e.files) if (!S.exprs.has(file)) applyExpr(S.exprDefs.get(file), w);
      for (const id in e.params) { const p = P.get(id); if (p) vals[p.idx] = lerp(vals[p.idx], lerp(p.def, e.params[id], e.k), e.f.w); }
    }

    // 4. direct parameter overrides (REST /api/parameters)
    for (const [id, o] of S.overrides) {
      stepFader(o.f, dt);
      if (o.until && t > o.until) { retarget(o.f, 0, o.fadeMs); o.until = 0; }
      if (o.f.target <= 0 && o.f.w <= 0) { S.overrides.delete(id); continue; }
      const p = P.get(id);
      if (p) vals[p.idx] = lerp(vals[p.idx], o.value, o.f.w);
    }

    // 5. keep every parameter inside its range, like VTube Studio and the framework's own setters.
    //    Writing raw values past min/max makes Live2D extrapolate (doubled eyelids, stretched mouths).
    const n = M.raw.parameters.count, mins = M.raw.parameters.minimumValues, maxs = M.raw.parameters.maximumValues;
    const rep = M.raw.parameters.repeats;
    for (let i = 0; i < n; i++) {
      if (rep && rep[i]) continue;
      const v = vals[i];
      if (v < mins[i]) vals[i] = mins[i]; else if (v > maxs[i]) vals[i] = maxs[i];
    }
  }

  function layout() {
    if (!M) return;
    const T = S.transform;
    if (S.tween) {
      const tw = S.tween, u = clamp((now() - tw.t0) / tw.dur, 0, 1);
      const e = u < 0.5 ? 2 * u * u : 1 - Math.pow(-2 * u + 2, 2) / 2;
      for (const k of ['x', 'y', 'rotation', 'size']) T[k] = lerp(num(tw.from[k], 0), num(tw.to[k], 0), e);
      if (u >= 1) S.tween = null;
    }
    const { width: W, height: H } = screenSize();
    const fit = Math.min(W / M.baseW, H / M.baseH) * 0.95;
    M.scale = fit * Math.pow(4, num(T.size, 0) / 100);
    M.cx = W / 2 + num(T.x, 0) * W / 2;
    M.cy = H / 2 - (num(T.y, 0) + S.bounceY) * H / 2;
    engine.setPlacement({ cx: M.cx, cy: M.cy, scale: M.scale, rotation: (num(T.rotation, 0) * Math.PI) / 180 });
  }

  // ---------------------------------------------------------------- hit testing, cursor, mouse

  function inTri(px, py, v, a, b, c) {
    const ax = v[a * 2], ay = v[a * 2 + 1], bx = v[b * 2], by = v[b * 2 + 1], cx = v[c * 2], cy = v[c * 2 + 1];
    const d1 = (px - bx) * (ay - by) - (ax - bx) * (py - by);
    const d2 = (px - cx) * (by - cy) - (bx - cx) * (py - cy);
    const d3 = (px - ax) * (cy - ay) - (cx - ax) * (py - ay);
    const neg = d1 < 0 || d2 < 0 || d3 < 0, pos = d1 > 0 || d2 > 0 || d3 > 0;
    return !(neg && pos);
  }

  // Is the point (CSS px) over a visible part of the model?
  function hitTest(x, y) {
    if (!M) return false;
    const bnd = engine.bounds();
    if (x < bnd.x || y < bnd.y || x > bnd.x + bnd.width || y > bnd.y + bnd.height) return false;
    try {
      const D = M.raw.drawables;
      const u = engine.screenToUnits(x, y);
      if (!u) return false;
      const ux = u[0], uy = u[1];
      const visible = Live2DCubismCore.Utils.hasIsVisibleBit;
      for (let i = 0; i < D.count; i++) {
        if (D.opacities[i] < 0.1 || !visible(D.dynamicFlags[i])) continue;
        const v = D.vertexPositions[i], idx = D.indices[i];
        let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
        for (let k = 0; k < v.length; k += 2) {
          const vx = v[k], vy = v[k + 1];
          if (vx < minX) minX = vx; if (vx > maxX) maxX = vx; if (vy < minY) minY = vy; if (vy > maxY) maxY = vy;
        }
        if (ux < minX || ux > maxX || uy < minY || uy > maxY) continue;
        for (let k = 0; k + 2 < idx.length; k += 3) if (inTri(ux, uy, v, idx[k], idx[k + 1], idx[k + 2])) return true;
      }
      return false;
    } catch (e) {
      return true;
    }
  }

  // Linux has no global cursor feed from the host: follow the mouse inside the window instead.
  let lastHostCursor = 0;
  window.addEventListener('pointermove', (e) => {
    if (now() - lastHostCursor < 1000) return;
    if (Math.abs(e.clientX - S.cursor.x) + Math.abs(e.clientY - S.cursor.y) > 2) S.cursor.lastMove = now();
    S.cursor.x = e.clientX; S.cursor.y = e.clientY; S.cursor.has = true;
  });
  document.documentElement.addEventListener('pointerleave', () => { if (now() - lastHostCursor >= 1000) S.cursor.has = false; });

  function onCursor(m) {
    lastHostCursor = now();
    const dpr = window.devicePixelRatio || 1;
    const x = m.x / dpr, y = m.y / dpr;
    if (Math.abs(x - S.cursor.x) + Math.abs(y - S.cursor.y) > 2) S.cursor.lastMove = now();
    S.cursor.x = x; S.cursor.y = y; S.cursor.has = true;
    const inside = x >= 0 && y >= 0 && x < window.innerWidth && y < window.innerHeight;
    const h = inside && hitTest(x, y);
    if (h !== S.hover) { S.hover = h; ipc({ t: 'hover', v: h }); }
  }

  function clickInfo(e) {
    const h = M ? headPoint() : { y: 0 };
    const region = M && e.clientY < h.y + M.baseH * M.scale * 0.12 ? 'head' : 'body';
    return { x: (e.clientX / window.innerWidth) * 2 - 1, y: 1 - (e.clientY / window.innerHeight) * 2, region };
  }

  // Lucy Core (V5 C): inside Lucy's window (no native widget window: no window.ipc) a plain drag MOVES her (pan), the
  // wheel zooms toward the mouse anywhere, two fingers pinch-zoom on a phone, a double-click resets the view. The
  // desktop widget keeps its behaviour (drag = move the window, Ctrl+drag = pan, wheel on her = zoom).
  const EMBEDDED = !window.ipc;
  const pointers = new Map();
  let pinch = null;

  function zoomAt(px, py, newSize) {
    // keep the point under (px, py) where it is while the size changes
    if (!M) return;
    const { width: W, height: H } = screenSize();
    const fit = Math.min(W / M.baseW, H / M.baseH) * 0.95;
    const s0 = M.scale, s1 = fit * Math.pow(4, newSize / 100);
    const cx = px - (px - M.cx) * (s1 / s0), cy = py - (py - M.cy) * (s1 / s0);
    S.transform.size = newSize;
    S.transform.x = (cx - W / 2) / (W / 2);
    S.transform.y = (H / 2 - cy) / (H / 2) - S.bounceY;
    layout();
  }

  function resetView() {
    S.tween = null;
    S.transform.x = 0; S.transform.y = 0; S.transform.size = 0;
    send({ t: 'transform', transform: S.transform });
  }

  let down = null;
  view.addEventListener('pointerdown', (e) => {
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (EMBEDDED && pointers.size === 2) {                 // pinch starts: no pan, no click
      const [a, b] = [...pointers.values()];
      pinch = { d: Math.hypot(a.x - b.x, a.y - b.y) || 1, size: num(S.transform.size, 0) };
      down = null;
      return;
    }
    if (e.button !== 0) return;
    const pan = EMBEDDED || e.ctrlKey;
    down = { x: e.clientX, y: e.clientY, ctrl: pan, moved: false, hit: hitTest(e.clientX, e.clientY), tx: S.transform.x, ty: S.transform.y };
    if (pan) view.setPointerCapture(e.pointerId);
  });
  view.addEventListener('pointermove', (e) => {
    if (pointers.has(e.pointerId)) pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pinch && pointers.size >= 2) {
      const [a, b] = [...pointers.values()];
      const d = Math.hypot(a.x - b.x, a.y - b.y) || 1;
      S.tween = null;
      zoomAt((a.x + b.x) / 2, (a.y + b.y) / 2, clamp(pinch.size + Math.log(d / pinch.d) / Math.log(4) * 100, -100, 100));
      return;
    }
    if (!down) return;
    const dx = e.clientX - down.x, dy = e.clientY - down.y;
    if (down.ctrl) {
      if (!down.moved && Math.hypot(dx, dy) <= 4) return;  // a small wobble is still a click
      down.moved = true;
      S.tween = null;
      const sz = screenSize();
      S.transform.x = down.tx + dx / (sz.width / 2);
      S.transform.y = down.ty - dy / (sz.height / 2);
      return;
    }
    if (Math.hypot(dx, dy) > 4) { const hit = down.hit; down = null; if (hit) ipc({ t: 'drag' }); }
  });
  const endPointer = (e) => {
    pointers.delete(e.pointerId);
    if (pinch) {
      if (pointers.size < 2) { pinch = null; send({ t: 'transform', transform: S.transform }); }
      return;
    }
    if (!down) return;
    if (down.ctrl && down.moved) send({ t: 'transform', transform: S.transform });
    else if (down.hit && e.type === 'pointerup') emit('click', clickInfo(e));
    down = null;
  };
  view.addEventListener('pointerup', endPointer);
  view.addEventListener('pointercancel', endPointer);
  view.addEventListener('wheel', (e) => {
    if (!EMBEDDED && !hitTest(e.clientX, e.clientY)) return;
    e.preventDefault();
    S.tween = null;
    const size = clamp(num(S.transform.size, 0) - e.deltaY * 0.05, -100, 100);
    if (EMBEDDED) zoomAt(e.clientX, e.clientY, size); else S.transform.size = size;
    send({ t: 'transform', transform: S.transform });
  }, { passive: false });
  view.addEventListener('dblclick', (e) => { if (EMBEDDED) { e.preventDefault(); resetView(); } });
  if (EMBEDDED) view.style.touchAction = 'none';            // the page must not scroll / zoom while she is dragged
  window.addEventListener('contextmenu', (e) => e.preventDefault());
  window.addEventListener('keydown', (e) => {
    if (e.key === 'F5' || (e.ctrlKey && (e.key === 'r' || e.key === 'R' || e.key === 'p' || e.key === 'P'))) e.preventDefault();
  });

  // ---------------------------------------------------------------- snapshot

  function snapshot() {
    if (!M) return { loaded: false, params: [], inputs: [] };
    const P = M.raw.parameters, params = [];
    for (let i = 0; i < P.count; i++) params.push({ id: P.ids[i], value: P.values[i], min: P.minimumValues[i], max: P.maximumValues[i], default: P.defaultValues[i] });
    const inputs = [];
    for (const [name, d] of S.inputs) inputs.push({ name, value: num(S.lastInputs[name], d.def), min: d.min, max: d.max, default: d.def });
    return {
      loaded: true, params, inputs,
      expressions: Array.from(S.exprs, ([file, f]) => ({ file, weight: f.w })),
      emotions: S.emotions.map((e) => ({ name: e.name, weight: e.f.w })),
      transform: S.transform, fps: engine.fps, speaking: !!(S.lip.play || S.lip.visemes), lip_level: S.lip.level,
      hover: S.hover, physics: S.physics, motion: S.apiMotion && S.apiMotion.file,
    };
  }

  // ---------------------------------------------------------------- V5 C: wardrobe (item pictures, colour targets)
  // For one picker parameter ("Shirt Type"): which art meshes change when its value changes (= the item itself:
  // its colour target, exact, straight from the model), and a small picture of each variant, cropped to the item.
  // Nothing is kept: the parameter values are put back right after, and the next frame draws her as before.
  function _visibleMeshes() {
    const D = M.raw.drawables, vis = Live2DCubismCore.Utils.hasIsVisibleBit, out = new Set();
    for (let i = 0; i < D.count; i++) if (D.opacities[i] >= 0.05 && vis(D.dynamicFlags[i])) out.add(i);
    return out;
  }

  function _setParamNow(id, v) {
    const p = M.params.get(id);
    if (!p) return false;
    M.raw.parameters.values[p.idx] = clamp(v, p.min, p.max);
    M.raw.update();
    return true;
  }

  function _drawNow() {
    const gl = engine.gl;
    gl.viewport(0, 0, view.width, view.height);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    engine.draw();                                           // the same draw as every frame, just now
  }

  function _meshRect(indices) {
    // the item's rectangle in canvas pixels (the same model-units -> pixels mapping as engine.draw)
    const ci = engine.canvasInfo, pl = engine.place, dpr = engine.dpr || 1;
    const s = pl.scale * dpr, X0 = pl.cx * dpr, Y0 = pl.cy * dpr, c = Math.cos(pl.rotation), sn = Math.sin(pl.rotation);
    const ppu = ci.PixelsPerUnit, ox = ci.CanvasOriginX - ci.CanvasWidth / 2, oy = ci.CanvasOriginY - ci.CanvasHeight / 2;
    const sx0 = X0 + s * c * ox - s * sn * oy, sy0 = Y0 + s * sn * ox + s * c * oy;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    const D = M.raw.drawables;
    for (const i of indices) {
      const v = D.vertexPositions[i];
      for (let k = 0; k < v.length; k += 2) {
        const ux = v[k], uy = v[k + 1];
        const x = s * c * ppu * ux + s * sn * ppu * uy + sx0, y = sy0 + s * sn * ppu * ux - s * c * ppu * uy;
        if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
      }
    }
    return x0 < x1 && y0 < y1 ? { x0, y0, x1, y1 } : null;
  }

  function _crop(rect, size) {
    const w = rect.x1 - rect.x0, h = rect.y1 - rect.y0, side = Math.max(w, h) * 1.12;
    const cx = (rect.x0 + rect.x1) / 2, cy = (rect.y0 + rect.y1) / 2;
    const out = document.createElement('canvas');
    out.width = size; out.height = size;
    out.getContext('2d').drawImage(view, cx - side / 2, cy - side / 2, side, side, 0, 0, size, size);
    return out.toDataURL('image/png');
  }

  function _keyValues(param) {
    // the artist's real variant points for this parameter (Cubism Core: parameters.keyValues), or null if unknown
    const p = M.params.get(param), P = M.raw.parameters;
    try {
      const kv = P.keyValues && P.keyValues[p.idx];
      if (kv && kv.length >= 2) return Array.from(kv).map(Number).filter((v) => v >= p.min - 1e-6 && v <= p.max + 1e-6);
    } catch (e) { /* older Core */ }
    return null;
  }

  function wardrobeRow(args) {
    // Round 4: with args.values = those values (as before); without = the parameter's real variant points (or a fine
    // sample when the Core does not tell them), and only DIFFERENT-looking variants come back: one card per look,
    // "none" first. swaps:false = this parameter does not swap items (it only bends / resizes): it stays a slider.
    if (!M) return { ok: false, error: 'no model' };
    const param = String(args.param || ''), size = Math.max(32, Math.min(256, num(args.size, 96)));
    const p = M.params.get(param);
    if (!p) return { ok: false, error: 'unknown parameter' };
    let values = (args.values || []).map(Number), exact = values.length >= 2, sampled = false;
    if (!exact) {
      values = _keyValues(param);
      if (!values) {
        sampled = true;
        values = [];
        const whole = Math.abs(p.min - Math.round(p.min)) < 1e-6 && Math.abs(p.max - Math.round(p.max)) < 1e-6 && p.max - p.min <= 120;
        if (whole) for (let v = Math.round(p.min); v <= Math.round(p.max); v++) values.push(v);   // artists use whole numbers
        else for (let k = 0; k <= 40; k++) values.push(p.min + (p.max - p.min) * k / 40);
      }
    }
    values = [...new Set(values.map((v) => Math.round(v * 10000) / 10000))].sort((x, y) => x - y).slice(0, 80);
    if (values.length < 2) return { ok: true, swaps: false, meshes: [], options: [] };
    const skip = new Set(partDrawables(args.skipParts || []));           // skin / body: never part of an item
    const P = M.raw.parameters, D = M.raw.drawables, saved = Float32Array.from(P.values);
    try {
      // Round 5: scan on a given outfit (the model's defaults), not on whatever she wears (that may hide this item)
      for (const [id, v] of Object.entries(args.base || {})) {
        const q = M.params.get(id);
        if (q && id !== param) P.values[q.idx] = clamp(Number(v), q.min, q.max);
      }
      const states = values.map((v) => { _setParamNow(param, v); return { v, vis: _visibleMeshes(), op: Float32Array.from(D.opacities) }; });
      const all = new Set(), common = new Set(states[0].vis);
      for (const st of states) { for (const i of st.vis) all.add(i); for (const i of [...common]) if (!st.vis.has(i)) common.delete(i); }
      const changing = [...all].filter((i) => !common.has(i) && !skip.has(i));
      // Round 5: a model also HIDES pieces of other clothes when an item goes on (a hoodie hides the shirt sleeves,
      // boots hide the stocking feet). Those "covered" pieces are not the item. The item's own pieces live in one
      // folder of the model: the pieces that show with exactly one variant (and not in the barest state) are surely
      // the item's, their deepest common folder is the item's folder, and changing pieces outside it are covered.
      const visIn = new Map(changing.map((i) => [i, states.filter((st) => st.vis.has(i)).length]));
      let bare = states[0], nBare = Infinity;
      for (const st of states) {
        const n = changing.filter((i) => st.vis.has(i)).length;
        if (n < nBare) { bare = st; nBare = n; }
      }
      const PP = M.raw.parts.parentIndices, DP = D.parentPartIndices;
      const ancestors = (pi) => { const out = []; let k = pi, guard = 0; while (k >= 0 && guard++ < 64) { out.push(k); k = PP ? PP[k] : -1; } return out; };
      const strong = changing.filter((i) => visIn.get(i) === 1 && !bare.vis.has(i));
      const seed = strong.length ? strong : changing.filter((i) => !bare.vis.has(i));
      let covered = new Set();
      let folder = -1;
      if (seed.length && DP) {
        let shared = ancestors(DP[seed[0]]);
        for (const i of seed.slice(1)) { const a = new Set(ancestors(DP[i])); shared = shared.filter((x) => a.has(x)); }
        folder = shared.length ? shared[0] : -1;                      // the deepest folder all of them share
      }
      if (folder >= 0) covered = new Set(changing.filter((i) => !ancestors(DP[i]).includes(folder)));
      else covered = new Set(changing.filter((i) => bare.vis.has(i) && visIn.get(i) >= 2));   // no folder info
      const variable = new Set(changing.filter((i) => !covered.has(i)));
      if (!variable.size) return { ok: true, swaps: false, meshes: [], options: [], debug: { values, covered: covered.size } };
      let keep = states;
      if (sampled) {                                                   // in-between samples are blends: only crisp ones
        keep = states.filter((st) => [...variable].every((i) => st.op[i] < 0.05 || st.op[i] > 0.95));
      }
      // one card per look: the set of item meshes it shows ("none" = shows none of them); of several values with the
      // same look, the crispest one (fully shown / fully hidden), then the lowest
      const blur = (st) => { let b = 0; for (const i of variable) b += Math.min(st.op[i], 1 - st.op[i]); return b; };
      const looks = new Map();
      for (const st of keep) {
        const mine = [...st.vis].filter((i) => variable.has(i)).sort((x, y) => x - y);
        const sig = mine.join(','), b = blur(st), old = looks.get(sig);
        if (!old || b < old.blur - 1e-6) looks.set(sig, { v: st.v, mine, blur: b });
      }
      const ordered = [...looks.values()].sort((x, y) => (x.mine.length === 0 ? -1 : y.mine.length === 0 ? 1 : x.v - y.v));
      if (!exact && ordered.length < 2) return { ok: true, swaps: false, meshes: [], options: [] };
      const options = ordered.map((look) => {
        if (!look.mine.length) return { value: look.v, empty: true };
        _setParamNow(param, look.v);
        _drawNow();
        const rect = _meshRect(look.mine);
        return rect ? { value: look.v, thumb: _crop(rect, size) } : { value: look.v, empty: true };
      });
      return { ok: true, swaps: true, meshes: [...variable].map((i) => D.ids[i]), options,
               debug: { values, bare: bare.v, item: variable.size, covered: covered.size, looks: options.length } };
    } catch (e) {
      return { ok: false, error: String((e && e.message) || e) };
    } finally {
      P.values.set(saved);
      M.raw.update();
    }
  }

  function partMeshIds(partIds) {
    if (!M) return [];
    return partDrawables(partIds || []).map((i) => M.raw.drawables.ids[i]);
  }

  // Lucy Core: the chat page plays her voice and hands the mouth level in directly (same-origin iframe), so the
  // mouth follows exactly the audio the user hears. A value holds for 250 ms; the usual attack/release smoothing
  // applies. emotions / gestures go through the host API (Lucy's /api/avatar/*), not here.
  window.lucyAvatar = {
    mouth(v) {
      S.lip.manual = clamp(num(v, 0), 0, 1);
      S.lip.manualUntil = S.lip.manual > 0 ? now() + 250 : 0;
    },
    ready: () => !!M && lookApplied,                       // V6 D1: loaded AND dressed
    preload(look) {                                        // V6 D1: the look to wear from the first frame
      PRELOAD = look && typeof look === 'object' ? look : null;
      mark('look_received');
      if (M && PRELOAD) applyPreload();                    // late (the model was quicker): put it on now
      lookWaiters.splice(0).forEach((f) => f());
    },
    timeline: () => Object.assign({}, TIMELINE),           // V6 D0
    resetView,                                             // V5 C: Customize > Avatar > Reset view
    wardrobeRow,                                           // V5 C: item pictures + colour targets per picker
    partMeshIds,                                           // V5 C: old part-based colours -> mesh ids
    status: () => ({ loaded: !!M, connected: !!(ws && ws.readyState === 1), fps: Math.round(engine.fps || 0),
                     look: M && PRELOAD ? (PRELOAD.name || null) : null }),   // V6 D1: the look she wears from the start
  };

  setInterval(() => send({ t: 'fps', fps: Math.round(engine.fps) }), 5000);
  setStatus('Connecting...');
  connect();
  if (window.__bridgeBoot) window.__bridgeBoot('renderer started');
})();
