#!/usr/bin/env node
// V8 N: Settings tabs and sections, Appearance, motion setting and the attachment tray: the REAL blocks of ui/chat.js run against
// the REAL markup of ui/chat.html in jsdom (with stub loaders and a fake fetch). Exit codes: 0 passed, 1 a case failed, 3 no jsdom.
// Run by tests/test_ui_appearance.py; directly: node tests/js/settings_ui.test.js
'use strict';
const fs = require('fs');
const path = require('path');
const ROOT = path.resolve(__dirname, '..', '..');
const read = p => fs.readFileSync(path.join(ROOT, p), 'utf8');
let JSDOM;
try { ({JSDOM} = require('jsdom')); } catch (_) { console.log('jsdom is not installed (cd tests/js && npm install)'); process.exit(3); }

const html = read('ui/chat.html');
const js = read('ui/chat.js');
const cut = (a, b, incl) => {
    const i = js.indexOf(a), j = js.indexOf(b, i);
    if (i < 0 || j < 0) { console.log('block not found: ' + a); process.exit(1); }
    return js.slice(i, j + (incl ? b.length : 0));
};
const sectionsCode = cut('// V8 N1: 5 tabs', 'restoreSectionStates();', true);
const appearanceCode = cut('// ---- Motion preference (V8 N2)', 'restoreAppearance();', true);
const trayCode = cut('// V8 N3: one card per attachment', 'function updateSendButtonState()', false);
const settingsHtml = html.slice(html.indexOf('<div class="settings-tabs">'), html.indexOf('<!-- SAFETY'));

const results = [];
const check = (name, ok, detail) => results.push({name, ok: !!ok, detail: ok ? '' : String(detail)});
const tick = () => new Promise(r => setTimeout(r, 20));

function boot(store) {
    const dom = new JSDOM('<!doctype html><html><body>' + html.slice(html.indexOf('<div class="settings-tabs">'), html.indexOf('<!-- SAFETY')) +
        '<div id="filePreviewContainer"></div></body></html>', {runScripts: 'outside-only', pretendToBeVisual: true, url: 'http://localhost:8090/'});
    const w = dom.window;
    if (store) for (const k of Object.keys(store)) w.localStorage.setItem(k, store[k]);
    if (!w.CSS) w.CSS = {escape: s => String(s).replace(/"/g, '\\"')};
    w.__calls = [];
    w.__posts = [];
    w.fetch = (url, opt) => { w.__posts.push([url, opt && opt.method, opt && opt.body]); return Promise.resolve({ok: true, status: 200, json: () => Promise.resolve({})}); };
    const stubs = ['loadPhoneLink', 'loadAuthSessions', 'loadLlmStatus', 'loadPersona', 'loadAwareness', 'loadThoughts', 'loadSkills',
                   'loadConnectors', 'loadMcp', 'loadEvolve', 'loadToolRules', 'loadAuditLog', 'deskLoadOverview', 'startTasksPolling', 'stopTasksPolling']
        .map(n => `function ${n}() { window.__calls.push('${n}'); }`).join('\n');
    w.eval(stubs + `
        function syncDevicesPanel() { window.__calls.push('syncDevices'); }
        const Devices = {refresh() { window.__calls.push('devicesRefresh'); }};
        function authHeaders(h) { return Object.assign({}, h || {}); }
        function flashSaved() { window.__calls.push('flashSaved'); }
        function formatFileSize(n) { return n + ' B'; }
        let selectedFiles = [];
        function updateSendButtonState() { window.__calls.push('updateSend'); }
        const filePreviewContainer = document.getElementById('filePreviewContainer');
        ${appearanceCode}
        ${sectionsCode}
        ${trayCode}
        window.__t = {switchSettingsTab, toggleSection, setSectionOpen, restoreSectionStates, applyAppearance, chooseAppearance, MotionPref,
                      addFilePreview, SETTINGS_TAB_OF, SECTION_LOADERS, getFiles: () => selectedFiles, setFiles: f => { selectedFiles = f; }};
    `);
    return w;
}
const $ = (w, sel) => w.document.querySelector(sel);
const open = (w, name) => $(w, `.settings-section[data-section="${name}"] .section-toggle`).getAttribute('aria-expanded') === 'true';
const hiddenBody = (w, name) => $(w, `.settings-section[data-section="${name}"] .section-body`).hidden;

(async () => {
    // ---------------- N1 tabs and sections
    let w = boot();
    const tabs = [...w.document.querySelectorAll('.settings-tab-btn')].map(b => b.textContent.trim());
    check('five tabs in order', JSON.stringify(tabs) === JSON.stringify(['General', 'Core', 'Abilities', 'Safety', 'Overview']), tabs);
    check('first section of each tab open, the rest closed',
          open(w, 'appearance') && open(w, 'model') && open(w, 'skills') &&
          ['language', 'devices', 'phone', 'chats', 'persona', 'awareness', 'thoughts', 'tasks', 'connectors', 'evolve'].every(n => !open(w, n) && hiddenBody(w, n)),
          [...w.document.querySelectorAll('.section-toggle')].map(b => b.id + '=' + b.getAttribute('aria-expanded')));
    check('section headers are real buttons wired to their body', [...w.document.querySelectorAll('.section-toggle')].every(b =>
          b.tagName === 'BUTTON' && b.type === 'button' && w.document.getElementById(b.getAttribute('aria-controls')) &&
          w.document.getElementById(b.getAttribute('aria-controls')).getAttribute('aria-labelledby') === b.id), '');

    w.__t.toggleSection('thoughts');
    check('opening a section shows it and loads it once', open(w, 'thoughts') && !hiddenBody(w, 'thoughts') && w.__calls.filter(c => c === 'loadThoughts').length === 1, w.__calls);
    w.__t.toggleSection('thoughts');
    check('closing hides it again', !open(w, 'thoughts') && hiddenBody(w, 'thoughts'), '');
    w.__t.toggleSection('persona');
    const saved = JSON.parse(w.localStorage.getItem('lucy.settings.sections') || '{}');
    check('open / closed is remembered per browser', saved.persona === true && saved.thoughts === false, JSON.stringify(saved));
    const w2 = boot({'lucy.settings.sections': JSON.stringify({persona: true, model: false})});
    check('a saved choice wins over the default after a reload', open(w2, 'persona') && !open(w2, 'model') && open(w2, 'appearance'), '');

    w = boot();
    w.__t.switchSettingsTab('thoughts');
    const active = [...w.document.querySelectorAll('.settings-tab-btn.active')].map(b => b.dataset.tab);
    const panels = [...w.document.querySelectorAll('.settings-panel.active')].map(p => p.id);
    check('an old tab name opens its new tab and section', JSON.stringify(active) === '["core"]' && JSON.stringify(panels) === '["panel-core"]' &&
          open(w, 'thoughts') && w.__calls.includes('loadThoughts'), [active, panels, w.__calls]);
    check('open sections of that tab load too, closed ones do not', w.__calls.includes('loadLlmStatus') && !w.__calls.includes('loadAwareness'), w.__calls);
    const old = {model: 'core', persona: 'core', awareness: 'core', thoughts: 'core', tasks: 'core', skills: 'abilities', connectors: 'abilities',
                 evolve: 'abilities', phone: 'general', devices: 'general', appearance: 'general', chats: 'general', safety: 'safety', overview: 'overview', general: 'general', nonsense: 'general'};
    let bad = [];
    for (const [name, tab] of Object.entries(old)) {
        const ww = boot();
        ww.__t.switchSettingsTab(name);
        const a = [...ww.document.querySelectorAll('.settings-tab-btn.active')].map(b => b.dataset.tab);
        if (JSON.stringify(a) !== JSON.stringify([tab])) bad.push(name + '->' + a);
        if (!['safety', 'overview', 'general', 'nonsense'].includes(name) && !open(ww, name)) bad.push(name + ' closed');
    }
    check('every old tab name still lands in the right place', bad.length === 0, bad);
    w = boot();
    w.__t.switchSettingsTab('safety');
    check('safety and overview load their tables', w.__calls.includes('loadToolRules') && w.__calls.includes('loadAuditLog'), w.__calls);
    w.__t.switchSettingsTab('overview');
    check('overview loads', w.__calls.includes('deskLoadOverview'), w.__calls);
    w = boot();
    w.__t.switchSettingsTab('tasks');
    check('tasks refresh only while Core and Tasks are shown', w.__calls.includes('startTasksPolling'), w.__calls);
    w.__calls.length = 0;
    w.__t.switchSettingsTab('safety');
    check('and stop when you leave', w.__calls.includes('stopTasksPolling') && !w.__calls.includes('startTasksPolling'), w.__calls);

    // ---------------- N2 appearance
    w = boot();
    const root = w.document.documentElement;
    w.__t.applyAppearance({font: 'vt323', font_size: 'xlarge', zoom: 125, density: 'compact', chat_width: 'wide', animations: 'calm'});
    check('each setting becomes an attribute on <html>', root.getAttribute('data-font') === 'vt323' && root.getAttribute('data-font-size') === 'xlarge' &&
          root.getAttribute('data-zoom') === '125' && root.getAttribute('data-density') === 'compact' && root.getAttribute('data-width') === 'wide' &&
          root.getAttribute('data-anim') === 'calm', root.outerHTML.slice(0, 200));
    check('the selects follow', w.document.getElementById('fontSelect').value === 'vt323' && w.document.getElementById('zoomSelect').value === '125' &&
          w.document.getElementById('animationsSelect').value === 'calm', '');
    w.__t.applyAppearance({font: 'theme', font_size: 'medium', zoom: '100', density: 'comfortable', chat_width: 'normal', animations: 'full'});
    check('a default value removes the attribute', !['data-font', 'data-font-size', 'data-zoom', 'data-density', 'data-width', 'data-anim'].some(a => root.hasAttribute(a)), '');
    w.__t.applyAppearance({font: '<script>', zoom: 999, density: 'x'});
    check('unknown values fall back to the default', !root.hasAttribute('data-font') && !root.hasAttribute('data-zoom') && !root.hasAttribute('data-density'), '');
    await w.__t.chooseAppearance('zoom', '110%');
    check('choosing applies at once, keeps a local copy and saves to Lucy as a number',
          root.getAttribute('data-zoom') === '110' && JSON.parse(w.localStorage.getItem('lucy.appearance')).zoom === '110' &&
          w.__posts.some(p => p[0] === '/api/ui/settings' && p[1] === 'POST' && p[2] === '{"zoom":110}') && w.__calls.includes('flashSaved'), [w.__posts, w.localStorage.getItem('lucy.appearance')]);
    const w3 = boot({'lucy.appearance': JSON.stringify({font: 'space-mono', animations: 'off'})});
    check('this browser restores its last look at load', w3.document.documentElement.getAttribute('data-font') === 'space-mono' &&
          w3.document.documentElement.getAttribute('data-anim') === 'off', '');

    const M = w.__t.MotionPref;
    w.__t.applyAppearance({animations: 'full'});
    check('motion: full = animate', M.matches === false && M.skip(1000, 'a') === false, M.matches);
    w.__t.applyAppearance({animations: 'off'});
    check('motion: Off = reduced motion for every canvas theme', M.matches === true, '');
    w.__t.applyAppearance({animations: 'calm'});
    check('motion: Calm leaves frames out (about 12 a second), per loop', M.matches === false && M.skip(1000, 'a') === false && M.skip(1030, 'a') === true &&
          M.skip(1030, 'b') === false && M.skip(1100, 'a') === false, '');
    let fired = 0;
    M.addEventListener('change', () => fired++);
    w.__t.applyAppearance({animations: 'off'});
    check('changing Animations tells the canvas themes', fired >= 1, fired);

    // ---------------- N3 tray
    w = boot();
    const evil = '<img src=x onerror=alert(1)>.pdf';
    w.__t.addFilePreview({name: evil, size: 1234, type: 'application/pdf'}, null);
    w.__t.addFilePreview({name: 'photo.png', size: 99, type: 'image/png'}, 'data:image/png;base64,AAAA');
    w.__t.addFilePreview({name: 'README', size: 5, type: ''}, null);
    const cards = [...w.document.querySelectorAll('#filePreviewContainer .file-preview')];
    check('one card per file, in the tray', cards.length === 3, cards.length);
    check('a hostile file name stays text', !w.document.querySelector('#filePreviewContainer img[src="x"]') && cards[0].querySelector('.file-name').textContent === evil, cards[0].innerHTML);
    check('badge shows the type, an image shows its thumbnail, no extension says FILE',
          cards[0].querySelector('.fp-badge').textContent === 'PDF' && cards[1].querySelector('.fp-thumb img').getAttribute('src') === 'data:image/png;base64,AAAA' &&
          cards[2].querySelector('.fp-badge').textContent === 'FILE', cards.map(c => c.innerHTML));
    check('size shown, remove is a labelled button', cards[0].querySelector('.file-size').textContent === '1234 B' &&
          cards[0].querySelector('button.remove-file').getAttribute('aria-label') === 'Remove ' + evil, '');
    w.__t.setFiles([{name: 'photo.png'}, {name: 'README'}]);
    cards[1].querySelector('.remove-file').click();
    check('remove drops the card and the file and refreshes the send button', w.document.querySelectorAll('.file-preview').length === 2 &&
          w.__t.getFiles().length === 1 && w.__t.getFiles()[0].name === 'README' && w.__calls.includes('updateSend'), w.__t.getFiles());

    // ---------------- N2 preview mode: the real early script of chat.html, framed and not framed
    const bootJs = html.match(/<script nonce="__CSP_NONCE__">([\s\S]*?)<\/script>/)[1];
    function previewWin(query, framed, store) {
        const d = new JSDOM('<!doctype html><html><body></body></html>', {runScripts: 'outside-only', url: 'http://localhost:8090/' + query});
        const pw = d.window;
        if (framed) pw._top = {};                                        // jsdom's way to say "I am inside another page"
        if (store) for (const k of Object.keys(store)) pw.localStorage.setItem(k, store[k]);
        pw.Response = class { constructor(b, init) { this._b = b; this.ok = !init || init.status < 400; this.status = init ? init.status : 200; } json() { return Promise.resolve(JSON.parse(this._b)); } };
        pw.__real = {fetch: (pw.fetch = () => 'REAL-FETCH')};
        pw.eval(bootJs);
        return pw;
    }
    let pwin = previewWin('?preview=oilslick', true, {'lucy.theme': 'circuit', 'lucy.appearance': JSON.stringify({font: 'vt323', zoom: '110'})});
    const pr = pwin.document.documentElement;
    check('preview: framed with a known theme switches the mode on', pwin.__LUCY_PREVIEW__ === 'oilslick' && pr.getAttribute('data-preview') === '1' && pr.getAttribute('data-theme') === 'oilslick', pr.outerHTML.slice(0, 160));
    check('preview: it still shows the user\'s font and zoom', pr.getAttribute('data-font') === 'vt323' && pr.getAttribute('data-zoom') === '110', '');
    const fr = await pwin.fetch('/api/anything', {method: 'POST'});
    check('preview: fetch never leaves the frame (empty answer)', fr !== 'REAL-FETCH' && fr.ok === true && JSON.stringify(await fr.json()) === '{}', fr);
    let es, ws, xhrBlocked = false, beacon;
    es = new pwin.EventSource('/api/events'); ws = new pwin.WebSocket('ws://x');
    try { new pwin.XMLHttpRequest(); } catch (e) { xhrBlocked = true; }
    beacon = pwin.navigator.sendBeacon('/api/x', 'y');
    check('preview: no event stream, socket, XHR or beacon to the server', typeof es.close === 'function' && typeof ws.send === 'function' && xhrBlocked && beacon === true, '');
    check('preview: no microphone and no notifications', pwin.navigator.mediaDevices === undefined && pwin.Notification.permission === 'denied', '');
    pwin.localStorage.setItem('lucy.theme', 'paper');
    pwin.localStorage.removeItem('lucy.appearance');
    pwin.localStorage.clear();
    check('preview: nothing can be written to storage (the real settings stay)', pwin.localStorage.getItem('lucy.theme') === 'circuit' && pwin.localStorage.getItem('lucy.appearance') !== null, pwin.localStorage.getItem('lucy.theme'));
    for (const [q, framed, why] of [['?preview=oilslick', false, 'not framed (someone opened the address directly)'], ['?preview=hacker', true, 'an unknown theme'],
                                    ['?preview=', true, 'an empty value'], ['', true, 'no preview asked']]) {
        const x = previewWin(q, framed);
        check('preview: stays OFF when ' + why, x.__LUCY_PREVIEW__ === undefined && !x.document.documentElement.hasAttribute('data-preview') && x.fetch() === 'REAL-FETCH', q);
    }

    let badN = 0;
    for (const r of results) { console.log((r.ok ? 'ok   ' : 'FAIL ') + r.name + (r.ok ? '' : '  -> ' + r.detail)); if (!r.ok) badN++; }
    process.exit(badN ? 1 : 0);
})().catch(e => { console.log('crashed: ' + e.stack); process.exit(1); });
