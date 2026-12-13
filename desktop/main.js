'use strict';
/*
 * Lucy Core desktop app (Electron).
 *
 * - Starting the app starts Lucy Core (port 47820 + everything it launches), exactly like the .bat files.
 *   The web UI stays reachable from a browser / Tailscale at http://<ip>:47820; this app is one more window onto it.
 * - If Lucy Core is already running when the app starts, the app just attaches to it.
 * - Closing the window only closes the window. Lucy Core keeps running; the tray icon brings the window back.
 * - Lucy Core stops only via: the Stop button in the chat UI, the tray menu "Stop Lucy Core", or killing it
 *   from a terminal.
 * - Restart (button or tray): window closes, server restarts, window reopens.
 *
 * Server side (src/lucy/server/api.py): started with LUCY_SUPERVISED=1, /api/server/stop exits with code 0 and
 * /api/server/restart exits with code 75. This app reads the exit code, so a stop/restart triggered from the web
 * UI on a phone behaves the same as one triggered here.
 *
 * Paths: everything is resolved from the Lucy_Core folder (the parent of desktop/), the same root the Python side
 * uses, so models/ and lucy_audio/ are found where they always were. Nothing here copies or bundles them.
 */
const { app, BrowserWindow, Tray, Menu, nativeImage, ipcMain, shell, dialog, session } = require('electron');
const path = require('path');
const fs = require('fs');
const net = require('net');
const http = require('http');
const { spawn, spawnSync } = require('child_process');

// ---------------------------------------------------------------- config
const ROOT = path.resolve(process.env.LUCY_ROOT || path.join(__dirname, '..'));
const HOST = '127.0.0.1';
const PORT = Number(process.env.LUCY_PORT) || 47820;   // src/lucy/ports.py (was 8090)
const BASE = `http://${HOST}:${PORT}`;
const LOGO_PNG = path.join(ROOT, 'assets', 'logo', 'lucy_logo.png');
const LOGO_ICO = path.join(ROOT, 'assets', 'logo', 'lucy_logo.ico');
const LOG_DIR = path.join(ROOT, 'runtime', 'logs');
const SERVER_LOG = path.join(LOG_DIR, 'desktop_server.log');
const API_KEY = process.env.DEV_API_KEY || 'dev-harness';   // same default as api.py; sent as the X-API-Key header
const RESTART_EXIT_CODE = 75;          // must match RESTART_EXIT_CODE in api.py
const START_TIMEOUT_MS = 180000;       // server may take a while on a cold start
const LOG_MAX_BYTES = 5 * 1024 * 1024;
const IS_WIN = process.platform === 'win32';

// optional desktop/desktop.config.json: { "python": "C:/path/to/python.exe" }
function readLocalConfig() {
  try { return JSON.parse(fs.readFileSync(path.join(__dirname, 'desktop.config.json'), 'utf8')); } catch (_) { return {}; }
}

// ---------------------------------------------------------------- state
let win = null;
let splash = null;
let tray = null;
let serverProc = null;     // the server this app started (null when attached to an already-running one)
let attached = false;      // true: Lucy Core was already running; this app does not own the process
let busy = false;          // a start / restart / stop is in progress
let quitting = false;
let attachedWatch = null;
let loadRetries = 0;

const sleep = (ms) => new Promise(r => setTimeout(r, ms));

// ---------------------------------------------------------------- single instance
if (!app.requestSingleInstanceLock()) {
  app.quit();
  process.exit(0);
}
app.on('second-instance', () => showWindow());      // launching the app again just brings the window back
app.setAppUserModelId('com.lucy.core.desktop');

// ---------------------------------------------------------------- http / port helpers
function httpRequest(method, urlPath, timeoutMs = 2000) {
  return new Promise((resolve) => {
    // The key goes in a header (never in the URL, which ends up in logs). The window itself needs no key:
    // it loads http://127.0.0.1:47820, which signs a browser on this PC in automatically (docs/NETWORK_AND_LOGIN.md).
    const req = http.request({ host: HOST, port: PORT, path: urlPath, method, timeout: timeoutMs,
                               headers: { 'X-API-Key': API_KEY } }, (res) => {
      res.resume();
      res.on('end', () => resolve(res.statusCode));
    });
    req.on('timeout', () => { req.destroy(); resolve(null); });
    req.on('error', () => resolve(null));
    req.end();
  });
}
// /api/health also probes llama-server (up to 2s), so give it room.
const isHealthy = async () => (await httpRequest('GET', '/api/health', 6000)) === 200;
const isInternal = (u) => typeof u === 'string' && (u === BASE || u.startsWith(BASE + '/'));

function portInUse() {
  return new Promise((resolve) => {
    const s = net.createConnection({ host: HOST, port: PORT });
    s.setTimeout(800);
    s.once('connect', () => { s.destroy(); resolve(true); });
    s.once('timeout', () => { s.destroy(); resolve(false); });
    s.once('error', () => resolve(false));
  });
}
async function waitPortFree(ms) {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) { if (!(await portInUse())) return true; await sleep(300); }
  return false;
}
async function waitHealthy(ms, abort = () => false) {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    if (abort()) return false;
    if (await isHealthy()) return true;
    await sleep(500);
  }
  return false;
}

// ---------------------------------------------------------------- python / server process
function haveCmd(cmd, args) {
  try { return spawnSync(cmd, args, { windowsHide: true, timeout: 8000 }).status === 0; } catch (_) { return false; }
}
function findPython() {
  const cfg = readLocalConfig();
  const mod = ['-m', 'lucy.server.server'];
  const home = process.env.USERPROFILE || process.env.HOME || '';
  const venvPy = (...p) => path.join(...p, IS_WIN ? 'Scripts' : 'bin', IS_WIN ? 'python.exe' : 'python');
  const candidates = [process.env.LUCY_PYTHON, cfg.python, venvPy(ROOT, '.venv'), venvPy(home, 'venvs', 'agents-harness')];
  for (const c of candidates) if (c && fs.existsSync(c)) return { cmd: c, args: mod, label: c };
  // same launcher as start_lucy_core.bat
  if (haveCmd('uv', ['--version'])) return { cmd: 'uv', args: ['run', '--no-project', 'python', ...mod], label: 'uv run python' };
  if (IS_WIN && haveCmd('py', ['-3.11', '--version'])) return { cmd: 'py', args: ['-3.11', ...mod], label: 'py -3.11' };
  return { cmd: IS_WIN ? 'python' : 'python3', args: mod, label: 'python' };
}

function startServer() {
  fs.mkdirSync(LOG_DIR, { recursive: true });
  const py = findPython();
  try { if (fs.statSync(SERVER_LOG).size > LOG_MAX_BYTES) fs.renameSync(SERVER_LOG, SERVER_LOG + '.old'); } catch (_) { }
  const out = fs.openSync(SERVER_LOG, 'a');
  fs.writeSync(out, `\n===== ${new Date().toISOString()} desktop start: ${py.label} ${py.args.join(' ')} =====\n`);
  const child = spawn(py.cmd, py.args, {
    cwd: ROOT,
    env: {
      ...process.env, PYTHONPATH: path.join(ROOT, 'src'), LUCY_ROOT: ROOT, LUCY_SUPERVISED: '1',
      PYTHONUNBUFFERED: '1', PYTHONIOENCODING: 'utf-8'
    },
    windowsHide: true,
    stdio: ['ignore', out, out],
  });
  fs.closeSync(out);
  const sp = { child, done: false, code: null, label: py.label };
  sp.exited = new Promise((resolve) => {
    const finish = (code) => {
      if (sp.done) return;
      sp.done = true; sp.code = code; resolve(code);
      if (serverProc === sp) handleServerExit(sp);
    };
    child.on('exit', (code) => finish(code === null ? -1 : code));
    child.on('error', (err) => { sp.error = err; finish(-1); });
  });
  serverProc = sp;
  attached = false;
  return sp;
}

async function waitExit(sp, ms) {
  if (!sp || sp.done) return true;
  return Promise.race([sp.exited.then(() => true), sleep(ms).then(() => false)]);
}
function killTree(pid) {
  if (!pid) return;
  try {
    if (IS_WIN) spawnSync('taskkill', ['/F', '/T', '/PID', String(pid)], { windowsHide: true });
    else process.kill(pid, 'SIGKILL');
  } catch (_) { }
}
function killStrayAudio() {                 // only used when the server had to be force-killed
  if (IS_WIN) try { spawnSync('taskkill', ['/F', '/IM', 'lucy_audio_server.exe'], { windowsHide: true }); } catch (_) { }
}
async function forceStop(sp) {
  if (!sp || sp.done) return;
  killTree(sp.child.pid);
  killStrayAudio();
  await waitExit(sp, 5000);
}

// Called when the server we started exits on its own (stop / restart from the web UI, or a crash).
function handleServerExit(sp) {
  serverProc = null;
  if (quitting || busy) return;             // the flow that is running already knows
  if (sp.code === RESTART_EXIT_CODE) { restartLucy({ serverGone: true }); return; }
  if (sp.code === 0) { quitAll({ serverStopped: true }); return; }
  const detail = sp.error ? `Could not start "${sp.label}": ${sp.error.message}` : `Lucy Core stopped unexpectedly (exit code ${sp.code}).`;
  const pick = dialog.showMessageBoxSync({
    type: 'error', title: 'Lucy Core', message: detail, detail: `Log: ${SERVER_LOG}`,
    buttons: ['Restart Lucy Core', 'Exit'], defaultId: 0, cancelId: 1,
  });
  if (pick === 0) restartLucy({ serverGone: true }); else quitAll({ serverStopped: true });
}

// ---------------------------------------------------------------- windows
function iconImage() {
  const p = fs.existsSync(LOGO_ICO) && IS_WIN ? LOGO_ICO : LOGO_PNG;
  const img = nativeImage.createFromPath(p);
  return img.isEmpty() ? undefined : img;
}
function stateFile() { return path.join(app.getPath('userData'), 'window-state.json'); }
function loadBounds() {
  try { return JSON.parse(fs.readFileSync(stateFile(), 'utf8')); } catch (_) { return {}; }
}
function saveBounds() {
  if (!win || win.isDestroyed()) return;
  try {
    const b = win.getNormalBounds();
    fs.writeFileSync(stateFile(), JSON.stringify({ ...b, maximized: win.isMaximized() }));
  } catch (_) { }
}

function showSplash(msg) {
  if (splash && !splash.isDestroyed()) { splash.loadFile(path.join(__dirname, 'splash.html'), { query: { msg } }); return; }
  splash = new BrowserWindow({
    width: 380, height: 300, frame: false, resizable: false, maximizable: false, minimizable: false,
    backgroundColor: '#0f0f12', show: false, skipTaskbar: false, icon: iconImage(), title: 'Lucy',
    webPreferences: { sandbox: true, contextIsolation: true },
  });
  splash.once('ready-to-show', () => splash && !splash.isDestroyed() && splash.show());
  splash.on('closed', () => { splash = null; });
  splash.loadFile(path.join(__dirname, 'splash.html'), { query: { msg } });
}
function closeSplash() { if (splash && !splash.isDestroyed()) splash.destroy(); splash = null; }
function closeWindow() { if (win && !win.isDestroyed()) { saveBounds(); win.destroy(); } win = null; }

function createWindow() {
  if (win && !win.isDestroyed()) { win.show(); win.focus(); return win; }
  const b = loadBounds();
  win = new BrowserWindow({
    width: b.width || 1320, height: b.height || 880, x: b.x, y: b.y, minWidth: 420, minHeight: 560,
    show: false, backgroundColor: '#0f0f12', title: 'Lucy', icon: iconImage(), autoHideMenuBar: true,
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, nodeIntegration: false, sandbox: true },
  });
  if (b.maximized) win.maximize();
  const reveal = () => { if (win && !win.isDestroyed() && !win.isVisible()) win.show(); closeSplash(); };
  win.once('ready-to-show', reveal);
  setTimeout(reveal, 10000);                   // never leave the splash up if the first load goes wrong
  win.on('close', saveBounds);                 // closing only closes the window; Lucy Core keeps running
  win.on('closed', () => { win = null; });

  const wc = win.webContents;
  wc.on('page-title-updated', (e) => e.preventDefault());   // keep the window/taskbar title as "Lucy" (the page says "Lucy Core")
  wc.setWindowOpenHandler(({ url }) => {
    if (isInternal(url)) return { action: 'allow', overrideBrowserWindowOptions: { autoHideMenuBar: true, icon: iconImage() } };
    if (/^(https?|mailto):/i.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  wc.on('will-navigate', (e, url) => {
    if (!isInternal(url)) { e.preventDefault(); if (/^(https?|mailto):/i.test(url)) shell.openExternal(url); }
  });
  wc.on('before-input-event', (e, input) => {   // F12 / Ctrl+Shift+I for dev tools, Ctrl+R reload
    if (input.type !== 'keyDown') return;
    if (input.key === 'F12' || (input.control && input.shift && input.key.toLowerCase() === 'i')) wc.toggleDevTools();
    if (input.control && !input.shift && input.key.toLowerCase() === 'r') wc.reload();
    if (input.key === 'F5') wc.reload();                                  // V7 C3e: like a browser
    if (input.control && (input.key === '=' || input.key === '+')) wc.setZoomLevel(wc.getZoomLevel() + 0.5);   // menu is removed,
    if (input.control && input.key === '-') wc.setZoomLevel(wc.getZoomLevel() - 0.5);                         // so zoom keys are manual
    if (input.control && input.key === '0') wc.setZoomLevel(0);
  });
  wc.on('did-finish-load', () => { loadRetries = 0; });
  wc.on('did-fail-load', (_e, code, _d, url, isMain) => {
    if (!isMain || code === -3 || quitting || !win) return;   // -3 = aborted (normal during navigation)
    if (++loadRetries <= 5) setTimeout(() => { if (win && !win.isDestroyed() && !busy) win.loadURL(BASE + '/'); }, 1500);
  });
  win.loadURL(BASE + '/');
  return win;
}

function showWindow() {
  if (quitting || busy) return;                // splash is showing; the flow opens the window when ready
  if (win && !win.isDestroyed()) {
    if (win.isMinimized()) win.restore();
    win.show(); win.focus();
  } else {
    createWindow();
  }
}

// ---------------------------------------------------------------- tray
function buildTray() {
  let img = IS_WIN && fs.existsSync(LOGO_ICO) ? nativeImage.createFromPath(LOGO_ICO) : nativeImage.createFromPath(LOGO_PNG);
  img = img.isEmpty() ? nativeImage.createEmpty() : (IS_WIN && fs.existsSync(LOGO_ICO) ? img : img.resize({ width: 32, height: 32, quality: 'best' }));
  tray = new Tray(img);
  tray.setToolTip('Lucy Core');
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: 'Open Lucy', click: () => showWindow() },
    { label: 'Open in browser', click: () => shell.openExternal(BASE) },
    { label: 'Reload page', click: () => { if (win && !win.isDestroyed()) { win.webContents.reloadIgnoringCache(); showWindow(); } } },   // V7 C3e
    { type: 'separator' },
    { label: 'Restart Lucy Core', click: () => restartLucy() },
    { label: 'Stop Lucy Core (exit)', click: () => quitAll() },
  ]));
  tray.on('click', () => showWindow());
  tray.on('double-click', () => showWindow());
}

// ---------------------------------------------------------------- flows
async function launchServerAndWindow() {
  // Returns when the window is open or the user chose to exit.
  for (; ;) {
    showSplash('Starting Lucy Core…');
    const sp = startServer();
    const ok = await waitHealthy(START_TIMEOUT_MS, () => sp.done);
    if (ok) { createWindow(); return; }
    let msg;
    if (sp.done) msg = sp.error ? `Could not start "${sp.label}": ${sp.error.message}` : `Lucy Core exited during startup (exit code ${sp.code}).`;
    else { msg = 'Lucy Core did not answer within 3 minutes.'; await forceStop(sp); }
    closeSplash();
    const pick = dialog.showMessageBoxSync({
      type: 'error', title: 'Lucy Core', message: msg, detail: `Log: ${SERVER_LOG}`,
      buttons: ['Try again', 'Exit'], defaultId: 0, cancelId: 1,
    });
    if (pick !== 0) { await quitAll({ serverStopped: true }); return; }
    serverProc = null;
    await waitPortFree(10000);
  }
}

async function restartLucy({ serverGone = false } = {}) {
  if (busy || quitting) return;
  busy = true;
  try {
    closeWindow();
    showSplash('Restarting Lucy Core…');
    if (!attached) {                                             // we own the server (or it just exited by itself)
      const sp = serverProc;
      if (sp && !sp.done && !serverGone) {
        await httpRequest('POST', `/api/server/restart`, 5000);
        if (!(await waitExit(sp, 25000))) await forceStop(sp);    // it did not leave by itself
      }
      serverProc = null;
      await waitPortFree(15000);
      await launchServerAndWindow();
    } else {                                                     // attached to a server we did not start
      await httpRequest('POST', `/api/server/restart`, 5000);
      let wentDown = false;
      for (let i = 0; i < 40; i++) { await sleep(500); if (!(await isHealthy())) { wentDown = true; break; } }
      const back = await waitHealthy(START_TIMEOUT_MS);
      closeSplash();
      if (back) createWindow();
      if (!wentDown && tray) tray.displayBalloon?.({ title: 'Lucy Core', content: 'The restart had no visible effect (Lucy Core was not started with auto-reload). Start Lucy through the desktop app to get full restart support.' });
    }
  } finally {
    busy = false;
  }
}

async function quitAll({ serverStopped = false } = {}) {
  if (quitting) return;
  quitting = true;
  if (attachedWatch) clearInterval(attachedWatch);
  closeWindow();
  showSplash('Stopping Lucy Core…');
  try {
    if (!serverStopped) {
      if (serverProc && !serverProc.done) {
        const code = await httpRequest('POST', `/api/server/stop`, 5000);
        if (code === null || !(await waitExit(serverProc, 12000))) await forceStop(serverProc);   // no answer = hung or still starting
      } else if (attached) {
        await httpRequest('POST', `/api/server/stop`, 5000);   // stop an externally started Lucy Core too
        await waitPortFree(12000);
      }
    }
  } catch (e) {
    console.error('stop failed:', e);
  } finally {
    closeSplash();
    if (tray) { tray.destroy(); tray = null; }
    app.exit(0);
  }
}

// When attached to a server we did not start: follow it. Liveness is a plain TCP check (the health endpoint can be slow
// while llama-server is busy). If the port disappears for good (stopped from a phone, say) the app closes too. If it
// comes back (a --reload restart after Lucy edits her own code) the window just reloads, it is not closed and reopened.
function watchAttached() {
  let fails = 0;
  let checking = false;
  attachedWatch = setInterval(async () => {
    if (checking || quitting || busy || !attached) return;
    checking = true;
    try {
      if (await portInUse()) {
        if (fails >= 2 && win && !win.isDestroyed()) win.webContents.reloadIgnoringCache();   // it was down for a while: refresh the UI
        fails = 0;
        return;
      }
      if (++fails < 3) return;                                   // ~9 s of silence
      if (await waitHealthy(30000)) { fails = 0; if (win && !win.isDestroyed()) win.webContents.reloadIgnoringCache(); }
      else await quitAll({ serverStopped: true });
    } finally { checking = false; }
  }, 3000);
}

// ---------------------------------------------------------------- IPC (called from the chat UI buttons)
function fromLucyUi(e) {
  try { return isInternal(e.senderFrame.url); } catch (_) { return false; }
}
ipcMain.handle('lucy:stop', (e) => { if (!fromLucyUi(e)) return false; setImmediate(() => quitAll()); return true; });
ipcMain.handle('lucy:restart', (e) => { if (!fromLucyUi(e)) return false; setImmediate(() => restartLucy()); return true; });

// ---------------------------------------------------------------- app lifecycle
app.on('window-all-closed', () => { /* stay alive in the tray: closing the window does not stop Lucy Core */ });
app.on('before-quit', (e) => { if (!quitting) { e.preventDefault(); quitAll(); } });
app.on('session-end', () => { if (serverProc && !serverProc.done) killTree(serverProc.child.pid); });

app.whenReady().then(async () => {
  Menu.setApplicationMenu(null);
  const allowed = ['media', 'microphone', 'audioCapture', 'clipboard-read', 'clipboard-sanitized-write', 'notifications', 'fullscreen'];
  session.defaultSession.setPermissionRequestHandler((wc, permission, cb, details) =>
    cb(isInternal((details && details.requestingUrl) || wc.getURL()) && allowed.includes(permission)));
  session.defaultSession.setPermissionCheckHandler((_wc, permission, origin) => isInternal(origin) && allowed.includes(permission));
  buildTray();
  busy = true;
  try {
    if (await isHealthy()) {                                      // already running (bat file, earlier session): attach
      attached = true;
      createWindow();
      watchAttached();
    } else if (await portInUse()) {                               // something is starting up on the port: give it a moment
      showSplash('Waiting for Lucy Core…');
      if (await waitHealthy(90000)) { attached = true; createWindow(); watchAttached(); }
      else { closeSplash(); dialog.showErrorBox('Lucy Core', `Port ${PORT} is in use by something that is not answering as Lucy Core.`); await quitAll({ serverStopped: true }); }
    } else {
      await launchServerAndWindow();
    }
  } finally {
    busy = false;
  }
});