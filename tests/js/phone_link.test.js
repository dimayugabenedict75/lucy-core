#!/usr/bin/env node
// Settings > General > Phone link (V8 B): runs the REAL block from ui/chat.js against the REAL markup from ui/chat.html
// in jsdom, with the vendored qrcode.js and a fake fetch. Exit codes: 0 passed, 1 a case failed, 3 jsdom not installed.
// Run by tests/test_tailscale_link.py; directly: node tests/js/phone_link.test.js
'use strict';
const fs = require('fs');
const path = require('path');
const ROOT = path.resolve(__dirname, '..', '..');
const read = p => fs.readFileSync(path.join(ROOT, p), 'utf8');
let JSDOM;
try { ({JSDOM} = require('jsdom')); } catch (_) { console.log('jsdom is not installed (cd tests/js && npm install)'); process.exit(3); }

const html = read('ui/chat.html');
const hs = html.indexOf('<div class="phone-link" id="phoneLink">');
const he = html.indexOf('<!-- D1: bring back a chat');
const js = read('ui/chat.js');
const js0 = js.indexOf('// ---- Phone link (V8 B)');
const js1 = js.indexOf('const UI_ACTIONS = {');
if (hs < 0 || he < hs || js0 < 0 || js1 < js0) { console.log('Phone link block not found'); process.exit(1); }
const code = js.slice(js0, js1) + '\nwindow.__pl = {renderPhoneLink, loadPhoneLink, setPhoneServe, getAddr: () => lucyLinkAddress};\n';

const results = [];
const check = (name, ok, detail) => results.push({name, ok: !!ok, detail: ok ? '' : String(detail)});

async function scenario(states, fetchImpl) {
    const dom = new JSDOM('<!doctype html><body>' + html.slice(hs, he) + '</body>', {runScripts: 'outside-only', pretendToBeVisual: true});
    const w = dom.window;
    w.eval(read('ui/vendor/qrcode.js'));                   // the vendored library defines window.qrcode (a classic script)
    w.fetch = fetchImpl;
    w.eval(code);
    return w;
}
const json = (status, body) => Promise.resolve({ok: status < 400, status, json: () => Promise.resolve(body)});
const base = {installed: true, running: true, signed_in: true, magicdns: true, https_certs: true, serve_on: false, serve_ours: false,
              funnel_on: false, address: null, can_serve_on: false, can_serve_off: false, next_step: ''};
const tick = () => new Promise(r => setTimeout(r, 30));
const $ = (w, id) => w.document.getElementById(id);

(async () => {
    // 1. not installed
    let w = await scenario(null, () => json(200, Object.assign({}, base, {installed: false, running: null, next_step: 'Install Tailscale on this PC'})));
    await w.__pl.loadPhoneLink(); await tick();
    check('not installed: text, no address, both buttons off',
          $(w, 'phoneLinkState').textContent.includes('not found') && $(w, 'phoneLinkNext').textContent.includes('Install Tailscale') &&
          $(w, 'phoneLinkAddress').hidden && $(w, 'phoneServeOn').disabled && $(w, 'phoneServeOff').disabled, $(w, 'phoneLinkState').textContent);

    // 2. Serve on: address, QR drawn as SVG, hostile text stays text
    const evil = '<img src=x onerror=alert(1)><script>alert(2)</script>';
    w = await scenario(null, () => json(200, Object.assign({}, base, {serve_on: true, serve_ours: true, can_serve_off: true,
        address: 'https://desktop-test.tail1234.ts.net', next_step: evil})));
    await w.__pl.loadPhoneLink(); await tick(); await tick();
    const svg = $(w, 'phoneLinkQr').querySelector('svg');
    check('serve on: address shown', !$(w, 'phoneLinkAddress').hidden && $(w, 'phoneLinkUrl').textContent === 'https://desktop-test.tail1234.ts.net', $(w, 'phoneLinkUrl').textContent);
    check('serve on: QR is an svg with a path and a white tile', svg && svg.querySelector('path') && svg.querySelector('rect').getAttribute('fill') === '#fff', 'no svg');
    check('serve on: off button enabled, on button disabled', !$(w, 'phoneServeOff').disabled && $(w, 'phoneServeOn').disabled, '');
    check('hostile next_step stays text', $(w, 'phoneLinkNext').textContent === evil && !w.document.querySelector('#phoneLink img, #phoneLink script'), $(w, 'phoneLinkNext').innerHTML);
    check('mic hint address is remembered', w.__pl.getAddr() === 'https://desktop-test.tail1234.ts.net', w.__pl.getAddr());

    // 3. Serve off and ready: the switch is enabled, no address, no QR
    w = await scenario(null, () => json(200, Object.assign({}, base, {can_serve_on: true, address: 'https://x.ts.net', next_step: 'Press Switch on.'})));
    await w.__pl.loadPhoneLink(); await tick();
    check('ready: switch on enabled, address hidden, nothing remembered',
          !$(w, 'phoneServeOn').disabled && $(w, 'phoneServeOff').disabled && $(w, 'phoneLinkAddress').hidden && w.__pl.getAddr() === '', '');

    // 4. a refused switch-on keeps the reason visible after the reload
    const calls = [];
    w = await scenario(null, (url, opt) => {
        calls.push([url, opt && opt.method, opt && opt.body]);
        if (url === '/api/link/serve') return json(409, {detail: {message: 'Tailscale needs you to allow Serve once: https://login.tailscale.com/f/serve?node=abc', state: base}});
        return json(200, Object.assign({}, base, {can_serve_on: true, next_step: 'Press Switch on.'}));
    });
    await w.__pl.setPhoneServe('on'); await tick();
    check('refused switch-on shows tailscale\'s reason', $(w, 'phoneLinkNext').textContent.includes('allow Serve once'), $(w, 'phoneLinkNext').textContent);
    check('POST sends {enabled:true} as JSON and no key', calls.some(c => c[0] === '/api/link/serve' && c[1] === 'POST' && c[2] === '{"enabled":true}'), JSON.stringify(calls));
    check('buttons come back after the error', !$(w, 'phoneServeOn').disabled, '');

    // 5. the page can not reach Lucy
    w = await scenario(null, () => Promise.reject(new Error('down')));
    await w.__pl.loadPhoneLink(); await tick();
    check('unreachable: plain message', $(w, 'phoneLinkState').textContent.includes('Could not read'), $(w, 'phoneLinkState').textContent);

    let bad = 0;
    for (const r of results) { console.log((r.ok ? 'ok   ' : 'FAIL ') + r.name + (r.ok ? '' : '  -> ' + r.detail)); if (!r.ok) bad++; }
    process.exit(bad ? 1 : 0);
})().catch(e => { console.log('crashed: ' + e.stack); process.exit(1); });
