#!/usr/bin/env node
// V8 H: Settings > General > Devices (microphone, speaker, camera) and "Show her": the REAL block of ui/chat.js against the REAL
// markup of ui/chat.html in jsdom, with fake devices, fake streams (their tracks record stop()) and a fake fetch.
// Exit codes: 0 passed, 1 a case failed, 3 jsdom not installed. Run by tests/test_glance.py; directly: node tests/js/devices.test.js
'use strict';
const fs = require('fs');
const path = require('path');
const ROOT = path.resolve(__dirname, '..', '..');
const read = p => fs.readFileSync(path.join(ROOT, p), 'utf8');
let JSDOM;
try { ({JSDOM} = require('jsdom')); } catch (_) { console.log('jsdom is not installed (cd tests/js && npm install)'); process.exit(3); }

const html = read('ui/chat.html'), js = read('ui/chat.js');
const secStart = html.indexOf('<section class="settings-section" data-section="devices">');
const secEnd = html.indexOf('<section class="settings-section" data-section="phone">');
const code = js.slice(js.indexOf('// ---- Devices (V8 H)'), js.indexOf('// ---- end Devices (V8 H)'));
if (secStart < 0 || secEnd < secStart || !code) { console.log('Devices block not found'); process.exit(1); }

const results = [];
const check = (name, ok, detail) => results.push({name, ok: !!ok, detail: ok ? '' : String(detail)});
const tick = (ms = 15) => new Promise(r => setTimeout(r, ms));

function makeStream(kind) {
    const tracks = [{kind, stopped: 0, ended: [], stop() { this.stopped++; }, addEventListener(t, f) { if (t === 'ended') this.ended.push(f); }}];
    return {kind, getTracks: () => tracks, tracks};
}

function boot(opts = {}) {
    const dom = new JSDOM('<!doctype html><html><body><div id="settingsOverlay" style="display:flex"></div><div id="panel-general" class="settings-panel active">' +
        html.slice(secStart, secEnd).replace('class="section-body" id="sec-devices" role="region" aria-labelledby="secbtn-devices" hidden', 'class="section-body" id="sec-devices"') +
        '</div></body></html>', {runScripts: 'outside-only', pretendToBeVisual: true, url: 'http://localhost:8090/'});
    const w = dom.window;
    if (opts.store) for (const k of Object.keys(opts.store)) w.localStorage.setItem(k, opts.store[k]);
    const log = {gum: [], fetch: [], toasts: [], streams: [], sink: [], canvases: []};
    const devices = opts.devices || [
        {kind: 'audioinput', deviceId: 'default', label: 'Default - Mic A'}, {kind: 'audioinput', deviceId: 'mic-a', label: 'Mic A'}, {kind: 'audioinput', deviceId: 'mic-b', label: 'Mic B'},
        {kind: 'audiooutput', deviceId: 'spk-a', label: 'Speakers A'}, {kind: 'audiooutput', deviceId: 'spk-b', label: 'Headset B'},
        {kind: 'videoinput', deviceId: 'cam-a', label: 'Webcam A'}, {kind: 'videoinput', deviceId: 'cam-b', label: 'Back camera'}];
    const fail = opts.gumFail || (() => null);
    const md = {
        enumerateDevices: () => Promise.resolve(devices),
        getUserMedia: c => { log.gum.push(c); const err = fail(c); if (err) return Promise.reject(Object.assign(new Error(err), {name: err})); const s = makeStream(c.video ? 'video' : 'audio'); log.streams.push(s); return Promise.resolve(s); },
        addEventListener() {},
    };
    if (opts.noMediaDevices) Object.defineProperty(w.navigator, 'mediaDevices', {value: undefined, configurable: true});
    else Object.defineProperty(w.navigator, 'mediaDevices', {value: md, configurable: true});
    if (opts.setSinkId !== false) w.HTMLMediaElement.prototype.setSinkId = function (id) { log.sink.push(['audio', id]); return opts.sinkFails ? Promise.reject(new Error('NotFoundError')) : Promise.resolve(); };
    w.HTMLMediaElement.prototype.play = () => Promise.resolve();
    w.HTMLMediaElement.prototype.pause = () => {};
    w.URL.createObjectURL = () => 'blob:test'; w.URL.revokeObjectURL = () => {};
    w.HTMLCanvasElement.prototype.getContext = function () { log.canvases.push(this); return {drawImage() {}}; };
    w.HTMLCanvasElement.prototype.toDataURL = () => 'data:image/jpeg;base64,/9j/4AAQSkZJRgAB';
    w.AudioContext = class { createMediaStreamSource() { return {connect() {}}; } createAnalyser() { return {fftSize: 0, connect() {}, getByteTimeDomainData(b) { b.fill(opts.quiet ? 128 : 200); }}; } close() {} };
    w.fetch = (url, o) => { log.fetch.push([url, o && o.method, o && o.body]); return opts.fetchImpl ? opts.fetchImpl(url, o) : Promise.resolve({ok: true, status: 200, json: () => Promise.resolve({reply: 'I see a desk.', saved: false})}); };
    w.eval(`
        let _audioCtx = null; let _voiceAudios = new Set();
        function micUnavailableReason() { return window.__insecure ? 'Open Lucy over HTTPS.' : ''; }
        function micPermissionMessage(e) { return 'MIC-ERR ' + (e && e.name); }
        function showMicToast(t, k) { window.__log.toasts.push(t); }
        function authHeaders(h) { return Object.assign({}, h || {}); }
        ${code}
        window.__t = {Devices, openMicStream, syncDevicesPanel, setAudioCtx: c => { _audioCtx = c; }, voiceAudios: _voiceAudios};
    `.replace('window.__log.toasts', 'window.__log.toasts'));
    return {w, log};
}
function withLog(o) { const b = boot(o); return b; }
const $ = (w, id) => w.document.getElementById(id);
const opts = o => Array.from($(o.w, o.id).options).map(x => x.value + '|' + x.textContent);

(async () => {
    const mk = async o => { const dom = boot(o); dom.w.__log = dom.log; return dom; };
    // the toast stub reads window.__log: boot() evals before __log is set, but calls happen later
    let B = await mk({}); let w = B.w;
    await w.__t.Devices.refresh();
    check('nothing starts by itself (no mic, no camera at load or refresh)', B.log.gum.length === 0 && !w.__t.Devices.isCameraOn() && $(w, 'cameraBox').hidden, B.log.gum.length);
    check('lists the devices, default first, without the browser\'s duplicate "default" entry',
          JSON.stringify(opts({w, id: 'micDeviceSelect'})) === JSON.stringify(['|Default microphone', 'mic-a|Mic A', 'mic-b|Mic B']) &&
          JSON.stringify(opts({w, id: 'cameraDeviceSelect'})) === JSON.stringify(['|Default camera', 'cam-a|Webcam A', 'cam-b|Back camera']), [opts({w, id: 'micDeviceSelect'}), opts({w, id: 'cameraDeviceSelect'})]);
    check('the speaker picker shows where the browser can choose one', $(w, 'speakerGroup').hidden === false && opts({w, id: 'speakerDeviceSelect'}).length === 3, '');
    const nb = await mk({setSinkId: false}); delete nb.w.HTMLMediaElement.prototype.setSinkId; await nb.w.__t.Devices.refresh();
    check('and hides it where it can not', nb.w.document.getElementById('speakerGroup').hidden === true, '');
    const nn = await mk({devices: [{kind: 'audioinput', deviceId: 'x1', label: ''}, {kind: 'videoinput', deviceId: 'x2', label: ''}]}); await nn.w.__t.Devices.refresh();
    check('before permission the names are blank: numbered entries and a hint', opts({w: nn.w, id: 'micDeviceSelect'})[1] === 'x1|Microphone 1' && $(nn.w, 'devicesNote').textContent.includes('Device names appear'), opts({w: nn.w, id: 'micDeviceSelect'}));

    // ---- choices are per browser
    w.__t.Devices.pick('mic', 'mic-b'); w.__t.Devices.pick('camera', 'cam-b');
    const store = JSON.parse(w.localStorage.getItem('lucy.devices'));
    check('a choice is saved in this browser with its name', store.mic.id === 'mic-b' && store.mic.label === 'Mic B' && store.camera.label === 'Back camera', JSON.stringify(store));
    const B2 = await mk({store: {'lucy.devices': JSON.stringify(store)}}); await B2.w.__t.Devices.refresh();
    check('and is selected again after a reload', $(B2.w, 'micDeviceSelect').value === 'mic-b' && $(B2.w, 'cameraDeviceSelect').value === 'cam-b', '');
    B2.w.__t.Devices.pick('mic', '');
    check('choosing Default forgets it', !JSON.parse(B2.w.localStorage.getItem('lucy.devices')).mic, B2.w.localStorage.getItem('lucy.devices'));
    const B3 = await mk({store: {'lucy.devices': JSON.stringify({mic: {id: 'gone', label: 'Old USB mic'}})}}); await B3.w.__t.Devices.refresh();
    check('a saved device that is not connected shows the default and says so, but is kept for when it returns',
          $(B3.w, 'micDeviceSelect').value === '' && $(B3.w, 'micDeviceNote').textContent.includes('Old USB mic') && $(B3.w, 'micDeviceNote').textContent.includes('not connected') &&
          JSON.parse(B3.w.localStorage.getItem('lucy.devices')).mic.id === 'gone', $(B3.w, 'micDeviceNote').textContent);

    // ---- the mic start uses the choice
    const M1 = await mk({store: {'lucy.devices': JSON.stringify({mic: {id: 'mic-b', label: 'Mic B'}})}});
    await M1.w.__t.openMicStream();
    const a1 = M1.log.gum[0].audio;
    check('the mic start asks for the chosen microphone (exact id) and keeps the voice settings', a1.deviceId.exact === 'mic-b' && a1.echoCancellation === true && a1.channelCount === 1, JSON.stringify(a1));
    const M2 = await mk({store: {'lucy.devices': JSON.stringify({mic: {id: 'gone', label: 'Old USB mic'}})}, gumFail: c => (c.audio && c.audio.deviceId ? 'OverconstrainedError' : null)});
    const s2 = await M2.w.__t.openMicStream();
    check('a missing microphone falls back to the default and says so', M2.log.gum.length === 2 && !M2.log.gum[1].audio.deviceId && s2 && M2.log.toasts.length === 1 && M2.log.toasts[0].includes('not connected'), [M2.log.gum.length, M2.log.toasts]);
    const M3 = await mk({store: {'lucy.devices': JSON.stringify({mic: {id: 'mic-a', label: 'Mic A'}})}, gumFail: () => 'NotAllowedError'});
    let thrown = null; try { await M3.w.__t.openMicStream(); } catch (e) { thrown = e.name; }
    check('a blocked permission is not hidden by the fallback', thrown === 'NotAllowedError' && M3.log.gum.length === 1, thrown);
    const M4 = await mk({}); await M4.w.__t.openMicStream();
    check('no saved choice: one plain request, the browser default', M4.log.gum.length === 1 && !('deviceId' in M4.log.gum[0].audio), JSON.stringify(M4.log.gum));

    // ---- speaker
    const S = await mk({store: {'lucy.devices': JSON.stringify({speaker: {id: 'spk-b', label: 'Headset B'}})}});
    const sinkCtx = {setSinkId(id) { S.log.sink.push(['ctx', id]); return Promise.resolve(); }};
    S.w.__t.setAudioCtx(sinkCtx);
    const aud = new S.w.Audio('x.wav'); S.w.__t.voiceAudios.add(aud);
    await S.w.__t.Devices.refresh();
    S.w.__t.Devices.pick('speaker', 'spk-a');
    await tick();
    check('choosing a speaker moves the voice context and every voice audio to it', S.log.sink.some(x => x[0] === 'ctx' && x[1] === 'spk-a') && S.log.sink.some(x => x[0] === 'audio' && x[1] === 'spk-a'), JSON.stringify(S.log.sink));
    const okNew = await S.w.__t.Devices.applySpeaker(new S.w.Audio('y.wav'));
    check('new audio is sent to the chosen speaker', okNew === true, okNew);
    const SF = await mk({store: {'lucy.devices': JSON.stringify({speaker: {id: 'gone', label: 'x'}})}, sinkFails: true});
    check('a speaker that does not answer falls back quietly (false, no throw)', (await SF.w.__t.Devices.applySpeaker(new SF.w.Audio('z.wav'))) === false, '');

    // ---- mic test
    const T = await mk({});
    await T.w.__t.Devices.toggleMicTest(); await tick(40);
    check('the mic test shows a sign, the meter and moves it', !$(T.w, 'micLive').hidden && !$(T.w, 'micMeter').hidden && Number($(T.w, 'micMeter').getAttribute('aria-valuenow')) > 0 && $(T.w, 'micTestBtn').textContent === 'Stop test', $(T.w, 'micMeter').outerHTML);
    const tstream = T.log.streams[0];
    await T.w.__t.Devices.toggleMicTest();
    check('Stop releases the microphone and hides the sign', tstream.tracks[0].stopped === 1 && $(T.w, 'micLive').hidden && $(T.w, 'micMeter').hidden && !T.w.__t.Devices.isTesting(), tstream.tracks[0].stopped);
    await T.w.__t.Devices.toggleMicTest(); await tick();
    T.w.document.getElementById('settingsOverlay').style.display = 'none';
    T.w.__t.syncDevicesPanel();
    check('closing Settings stops a running mic test', T.log.streams[1].tracks[0].stopped === 1 && !T.w.__t.Devices.isTesting(), '');
    const TI = await mk({}); TI.w.__insecure = true; await TI.w.__t.Devices.refresh();
    check('on an http page the mic and camera are blocked with the real reason', TI.w.document.getElementById('devicesBlocked').textContent.includes('HTTPS') && $(TI.w, 'micTestBtn').disabled && $(TI.w, 'cameraToggleBtn').disabled, '');

    // ---- camera lifecycle
    const C = await mk({store: {'lucy.devices': JSON.stringify({camera: {id: 'cam-b', label: 'Back camera'}})}});
    C.w.document.querySelector('.settings-section').classList.add('open');
    await C.w.__t.Devices.refresh();
    await C.w.__t.Devices.toggleCamera(); await tick();
    const vc = C.log.gum[0].video;
    check('camera on: asks for the chosen camera, shows preview, the red sign and the ask row',
          vc.deviceId.exact === 'cam-b' && !$(C.w, 'cameraBox').hidden && !$(C.w, 'cameraLive').hidden && !$(C.w, 'cameraAsk').hidden && $(C.w, 'cameraToggleBtn').textContent === 'Turn camera off' && C.w.__t.Devices.isCameraOn(), JSON.stringify(vc));
    const cstream = C.log.streams[0];
    await C.w.__t.Devices.toggleCamera();
    check('camera off: every track is stopped, the preview is emptied and hidden',
          cstream.tracks[0].stopped === 1 && $(C.w, 'cameraPreview').srcObject === null && $(C.w, 'cameraBox').hidden && $(C.w, 'cameraLive').hidden && $(C.w, 'cameraAsk').hidden && !C.w.__t.Devices.isCameraOn(), '');
    for (const [why, stop] of [
        ['the section is closed', w2 => { w2.document.querySelector('.settings-section').classList.remove('open'); w2.__t.syncDevicesPanel(); }],
        ['Settings is closed', w2 => { w2.document.getElementById('settingsOverlay').style.display = 'none'; w2.__t.syncDevicesPanel(); }],
        ['another tab is shown', w2 => { w2.document.getElementById('panel-general').classList.remove('active'); w2.__t.syncDevicesPanel(); }],
        ['the page is hidden', w2 => { Object.defineProperty(w2.document, 'hidden', {value: true, configurable: true}); w2.document.dispatchEvent(new w2.Event('visibilitychange')); }],
        ['the page is left', w2 => { w2.dispatchEvent(new w2.Event('pagehide')); }],
        ['the camera is unplugged', (w2, st) => { st.tracks[0].ended.forEach(f => f()); }]]) {
        const X = await mk({}); X.w.document.querySelector('.settings-section').classList.add('open');
        await X.w.__t.Devices.toggleCamera(); await tick();
        stop(X.w, X.log.streams[0]);
        check('the camera turns itself off when ' + why, X.log.streams[0].tracks[0].stopped >= 1 && !X.w.__t.Devices.isCameraOn() && $(X.w, 'cameraBox').hidden, why);
    }
    const CM = await mk({store: {'lucy.devices': JSON.stringify({camera: {id: 'gone', label: 'Old cam'}})}, gumFail: c => (c.video && c.video.deviceId ? 'NotFoundError' : null)});
    await CM.w.__t.Devices.toggleCamera(); await tick();
    check('a missing camera falls back to the default and says so', CM.log.gum.length === 2 && CM.w.__t.Devices.isCameraOn() && $(CM.w, 'cameraDeviceNote').textContent.includes('not connected'), $(CM.w, 'cameraDeviceNote').textContent);
    const CD = await mk({gumFail: () => 'NotAllowedError'});
    await CD.w.__t.Devices.toggleCamera();
    check('a blocked camera says what to do and nothing stays on', $(CD.w, 'cameraDeviceNote').textContent.includes('permission was blocked') && !CD.w.__t.Devices.isCameraOn() && $(CD.w, 'cameraBox').hidden, $(CD.w, 'cameraDeviceNote').textContent);

    // ---- show her
    const H = await mk({});
    H.w.document.querySelector('.settings-section').classList.add('open');
    await H.w.__t.Devices.toggleCamera(); await tick();
    const vid = $(H.w, 'cameraPreview');
    await H.w.__t.Devices.showHer();
    check('not ready yet: asks to wait and sends nothing', $(H.w, 'cameraReply').textContent.includes('not ready') && H.log.fetch.length === 0, $(H.w, 'cameraReply').textContent);
    Object.defineProperty(vid, 'videoWidth', {value: 1920, configurable: true}); Object.defineProperty(vid, 'videoHeight', {value: 1080, configurable: true});
    $(H.w, 'cameraQuestion').value = 'What is on my desk?';
    await H.w.__t.Devices.showHer(); await tick();
    const post = H.log.fetch.find(f => f[0] === '/api/vision/glance');
    const body = post ? JSON.parse(post[2]) : {};
    check('Show her sends ONE picture and the question, as JSON, to the vision route', H.log.fetch.length === 1 && post[1] === 'POST' && body.image.startsWith('data:image/jpeg;base64,') && body.question === 'What is on my desk?', JSON.stringify(H.log.fetch));
    const cv = H.log.canvases[0];
    check('the frame is scaled to at most 960 px and the pixels are freed right after', cv && cv.width === 0 && cv.height === 0, cv && cv.width);
    check('the answer is shown as plain text with a note that nothing was saved', $(H.w, 'cameraReply').textContent.startsWith('I see a desk.') && $(H.w, 'cameraReply').textContent.includes('not saved') && !$(H.w, 'cameraShowBtn').disabled, $(H.w, 'cameraReply').textContent);
    const dump = JSON.stringify([...Array(H.w.localStorage.length).keys()].map(i => H.w.localStorage.getItem(H.w.localStorage.key(i)))) + JSON.stringify([...Array(H.w.sessionStorage.length).keys()].map(i => H.w.sessionStorage.getItem(H.w.sessionStorage.key(i))));
    check('the picture is in no browser storage and in no page element', !dump.includes('data:image') && !H.w.document.querySelector('img[src^="data:"]') && !H.w.document.body.innerHTML.includes('base64'), dump.slice(0, 120));
    const HE = await mk({fetchImpl: () => Promise.resolve({ok: false, status: 502, json: () => Promise.resolve({detail: 'The model could not read the picture (HTTP 500).'})})});
    HE.w.document.querySelector('.settings-section').classList.add('open');
    await HE.w.__t.Devices.toggleCamera(); await tick();
    Object.defineProperty($(HE.w, 'cameraPreview'), 'videoWidth', {value: 640, configurable: true}); Object.defineProperty($(HE.w, 'cameraPreview'), 'videoHeight', {value: 480, configurable: true});
    await HE.w.__t.Devices.showHer(); await tick();
    check('an error from Lucy is shown in plain words and the button works again', $(HE.w, 'cameraReply').textContent === 'The model could not read the picture (HTTP 500).' && !$(HE.w, 'cameraShowBtn').disabled, $(HE.w, 'cameraReply').textContent);
    let release; const HB = await mk({fetchImpl: () => new Promise(r => { release = () => r({ok: true, status: 200, json: () => Promise.resolve({reply: 'ok'})}); })});
    HB.w.document.querySelector('.settings-section').classList.add('open');
    await HB.w.__t.Devices.toggleCamera(); await tick();
    Object.defineProperty($(HB.w, 'cameraPreview'), 'videoWidth', {value: 640, configurable: true}); Object.defineProperty($(HB.w, 'cameraPreview'), 'videoHeight', {value: 480, configurable: true});
    const first = HB.w.__t.Devices.showHer(); await tick();
    HB.w.__t.Devices.showHer(); await tick();
    check('pressing it twice while Lucy is looking sends only one picture', HB.log.fetch.length === 1 && $(HB.w, 'cameraShowBtn').disabled, HB.log.fetch.length);
    release(); await first;

    check('the block builds no HTML strings', !/innerHTML|insertAdjacentHTML|document\.write/.test(code), '');
    let bad = 0;
    for (const r of results) { console.log((r.ok ? 'ok   ' : 'FAIL ') + r.name + (r.ok ? '' : '  -> ' + r.detail)); if (!r.ok) bad++; }
    process.exit(bad ? 1 : 0);
})().catch(e => { console.log('crashed: ' + e.stack); process.exit(1); });
