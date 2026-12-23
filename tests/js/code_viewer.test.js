#!/usr/bin/env node
// V8 N4: the code viewer (Code / Preview tabs, Download, Expand) on Lucy's code blocks: the REAL block of ui/chat.js in jsdom, with a fake
// fetch to /api/preview. Exit codes: 0 passed, 1 a case failed, 3 jsdom not installed. Run by tests/test_preview.py.
'use strict';
const fs = require('fs');
const path = require('path');
const ROOT = path.resolve(__dirname, '..', '..');
const js = fs.readFileSync(path.join(ROOT, 'ui', 'chat.js'), 'utf8');
let JSDOM;
try { ({JSDOM} = require('jsdom')); } catch (_) { console.log('jsdom is not installed (cd tests/js && npm install)'); process.exit(3); }
const a = js.indexOf('// ---- Code viewer (V8 N4)'), b = js.indexOf("// Cards live in the message's file group");
const aliases = js.slice(js.indexOf('const CODE_FENCE_ALIASES = {'), js.indexOf('const TEXT_PREVIEW_LIMIT'));
if (a < 0 || b < a || !aliases) { console.log('code viewer block not found'); process.exit(1); }
const code = js.slice(a, b);
const results = [];
const check = (name, ok, detail) => results.push({name, ok: !!ok, detail: ok ? '' : String(detail)});
const tick = (ms = 15) => new Promise(r => setTimeout(r, ms));

const PAGE = '<!doctype html><html><head><title>Genshin Impact Version 7.3 Official Showcase</title></head><body><button onclick="x()">Hi</button><script>function x(){}</script></body></html>';
const SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><circle cx="5" cy="5" r="4"/></svg>';

function boot(opts = {}) {
    const dom = new JSDOM('<!doctype html><html><body><div id="msg"></div></body></html>', {runScripts: 'outside-only', pretendToBeVisual: true, url: 'http://localhost:8090/'});
    const w = dom.window;
    const log = {fetch: [], blobs: [], downloads: [], revoked: [], copied: []};
    w.fetch = (url, o) => {
        log.fetch.push([url, o && o.method, o && o.body]);
        if (opts.fetchImpl) return opts.fetchImpl(url, o);
        return Promise.resolve({ok: true, status: 200, json: () => Promise.resolve({id: 'x'.repeat(24), url: '/preview/' + 'x'.repeat(24), expires_in: 3600})});
    };
    w.URL.createObjectURL = blob => { log.blobs.push(blob); return 'blob:test/' + log.blobs.length; };
    w.URL.revokeObjectURL = u => log.revoked.push(u);
    w.HTMLAnchorElement.prototype.click = function () { log.downloads.push({download: this.download, href: this.href, type: log.blobs[log.blobs.length - 1] && log.blobs[log.blobs.length - 1].type}); };
    w.eval(`
        ${aliases}
        function authHeaders(h) { return Object.assign({}, h || {}); }
        function highlightCode(c, l) { return c.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'); }
        function flashButton(b, t) { b.dataset.flash = t; }
        async function copyText(t) { window.__copied = t; return true; }
        ${code}
        window.__t = {CodeView, enhanceCodeBlocks};
    `);
    return {w, log};
}
function addBlock(w, lang, text) {
    const pre = w.document.createElement('pre'), c = w.document.createElement('code');
    if (lang) c.className = 'language-' + lang;
    c.textContent = text;
    pre.appendChild(c);
    w.document.getElementById('msg').appendChild(pre);
    w.__t.enhanceCodeBlocks(w.document.getElementById('msg'));
    return Array.from(w.document.querySelectorAll('.code-block')).pop();
}
const btn = (el, label) => Array.from(el.querySelectorAll('button')).find(x => x.textContent === label);

(async () => {
    let {w, log} = boot();
    // ---------------- what each kind of block offers
    let html = addBlock(w, 'html', PAGE), py = addBlock(w, 'python', 'print("hi")'), plain = addBlock(w, '', 'just some text'), svg = addBlock(w, 'svg', SVG);
    const labels = el => Array.from(el.querySelectorAll('.code-block-head button')).map(x => x.textContent);
    check('an HTML block offers Code, Preview, Copy, Download, Expand', JSON.stringify(labels(html)) === '["Code","Preview","Copy","Download","Expand"]', labels(html));
    check('a Python block has no tabs but still Copy, Download, Expand', JSON.stringify(labels(py)) === '["Copy","Download","Expand"]', labels(py));
    check('a block with no language is a plain code view with Download', JSON.stringify(labels(plain)) === '["Copy","Download","Expand"]' && plain.querySelector('.code-block-lang').textContent === 'code', labels(plain));
    check('an SVG block can be previewed', labels(svg).includes('Preview'), labels(svg));
    const sniff = addBlock(w, '', '<!DOCTYPE html>\n<html><body>x</body></html>');
    const sniffSvg = addBlock(w, 'xml', '<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"/>');
    const notPage = addBlock(w, 'xml', '<config><a/></config>');
    check('a page or SVG without a language tag is recognised; ordinary XML is not', labels(sniff).includes('Preview') && labels(sniffSvg).includes('Preview') && !labels(notPage).includes('Preview'), [labels(sniff), labels(sniffSvg), labels(notPage)]);
    check('the code view is what shows first, and nothing has started', !html.querySelector('pre').hidden && html.querySelector('.code-preview').hidden && log.fetch.length === 0 && !html.querySelector('iframe'), log.fetch.length);
    check('the tabs say which one is on', btn(html, 'Code').getAttribute('aria-pressed') === 'true' && btn(html, 'Preview').getAttribute('aria-pressed') === 'false', '');

    // ---------------- HTML preview is a sandboxed frame from the server
    btn(html, 'Preview').click();
    await tick();
    const post = log.fetch[0];
    const frame = html.querySelector('iframe');
    check('Preview posts the exact code, as JSON, to /api/preview', post[0] === '/api/preview' && post[1] === 'POST' && JSON.parse(post[2]).html === PAGE, JSON.stringify(log.fetch));
    check('and shows the returned address in a frame', frame && frame.getAttribute('src') === '/preview/' + 'x'.repeat(24), frame && frame.outerHTML);
    const sb = frame.getAttribute('sandbox').split(/\s+/).sort();
    check('the frame is sandboxed: scripts, forms and dialogs only', JSON.stringify(sb) === '["allow-forms","allow-modals","allow-scripts"]', sb);
    check('never same-origin, popups, top navigation or downloads', !/same-origin|popups|top-navigation|downloads|pointer-lock|presentation|orientation/.test(frame.getAttribute('sandbox')), frame.getAttribute('sandbox'));
    check('no referrer, no device permissions, a title, and the sandbox note', frame.getAttribute('referrerpolicy') === 'no-referrer' && frame.getAttribute('allow') === '' && frame.title.length > 5 && html.querySelector('.code-preview-note').textContent.includes('sandbox'), frame.outerHTML);
    check('the code view is hidden while the preview shows, and back again', html.querySelector('pre').hidden && !html.querySelector('.code-preview').hidden && btn(html, 'Preview').getAttribute('aria-pressed') === 'true', '');
    btn(html, 'Code').click();
    check('Code brings the code back and keeps the frame', !html.querySelector('pre').hidden && html.querySelector('.code-preview').hidden, '');
    btn(html, 'Preview').click(); await tick();
    check('Preview again does not post the page a second time', log.fetch.length === 1, log.fetch.length);

    // ---------------- failures say so and open nothing
    const evil = boot({fetchImpl: () => Promise.resolve({ok: true, status: 200, json: () => Promise.resolve({url: 'https://evil.example/x'})})});
    let e1 = addBlock(evil.w, 'html', PAGE); btn(e1, 'Preview').click(); await tick();
    check('an address that is not a Lucy preview is never opened', !e1.querySelector('iframe') && e1.querySelector('.code-preview').textContent.includes('not a preview'), e1.querySelector('.code-preview').textContent);
    for (const bad of ['/preview/../api/x', '/preview/short', 'javascript:alert(1)', '/api/preview/xxxxxxxxxxxxxxxxxxxxxxxx', '//evil.example/preview/xxxxxxxxxxxxxxxxxxxxxxxx']) {
        const t = boot({fetchImpl: () => Promise.resolve({ok: true, status: 200, json: () => Promise.resolve({url: bad})})});
        const bl = addBlock(t.w, 'html', PAGE); btn(bl, 'Preview').click(); await tick();
        if (bl.querySelector('iframe')) check('refused address ' + bad, false, 'a frame was opened');
    }
    const down = boot({fetchImpl: () => Promise.reject(new Error('offline'))});
    let e2 = addBlock(down.w, 'html', PAGE); btn(e2, 'Preview').click(); await tick();
    check('Lucy not reachable: plain message, no frame', !e2.querySelector('iframe') && e2.querySelector('.code-preview').textContent.includes('could not be reached'), e2.querySelector('.code-preview').textContent);
    const big = boot({fetchImpl: () => Promise.resolve({ok: false, status: 413, json: () => Promise.resolve({detail: 'The page is too big to preview.'})})});
    let e3 = addBlock(big.w, 'html', PAGE); btn(e3, 'Preview').click(); await tick();
    check('a refusal from Lucy is shown in her words', e3.querySelector('.code-preview').textContent === 'The page is too big to preview.', e3.querySelector('.code-preview').textContent);

    // ---------------- SVG: a picture, never a page
    btn(svg, 'Preview').click(); await tick();
    const img = svg.querySelector('img.code-preview-img');
    check('an SVG preview is an <img> from a blob (no frame, no request to Lucy)', img && img.src.startsWith('blob:') && !svg.querySelector('iframe') && log.fetch.length === 1 && log.blobs.some(b => b.type === 'image/svg+xml'), svg.querySelector('.code-preview').innerHTML);

    // ---------------- download
    btn(html, 'Download').click();
    btn(py, 'Download').click();
    btn(plain, 'Download').click();
    btn(svg, 'Download').click();
    const names = log.downloads.map(d => d.download), types = log.downloads.map(d => d.type);
    check('the file name comes from the page title, the language or a default', JSON.stringify(names) === '["genshin-impact-version-7-3-official-show.html","code.py","code.txt","image.svg"]', names);
    check('with a matching type', JSON.stringify(types) === '["text/html;charset=utf-8","text/plain;charset=utf-8","text/plain;charset=utf-8","image/svg+xml;charset=utf-8"]', types);
    const blobText = await new Promise(res => { const fr = new w.FileReader(); fr.onload = () => res(fr.result); fr.readAsText(log.blobs[log.blobs.length - 4]); });
    check('the file is exactly the code', blobText === PAGE, blobText.slice(0, 60));
    check('the button says it saved', btn(html, 'Download').dataset.flash.includes('Saved'), btn(html, 'Download').dataset.flash);
    btn(py, 'Copy').click(); await tick();
    check('Copy gives the code text', w.__copied === 'print("hi")', w.__copied);
    const exts = {javascript: 'js', typescript: 'ts', bash: 'sh', powershell: 'ps1', json: 'json', csharp: 'cs', rust: 'rs', yml: 'yaml', css: 'css', sql: 'sql', dos: 'bat', nonsense: 'txt', '': 'txt'};
    let badExt = [];
    for (const [l, ext] of Object.entries(exts)) if (w.__t.CodeView.fileName(l, 'x') !== 'code.' + ext) badExt.push(l + '->' + w.__t.CodeView.fileName(l, 'x'));
    check('every common language gets its file extension, unknown ones .txt', badExt.length === 0, badExt);
    check('an odd page title is made safe for a file name', w.__t.CodeView.fileName('html', '<title>../../Evil: <b>name</b>*?.exe</title>').match(/^[a-z0-9-]+\.html$/) && w.__t.CodeView.fileName('html', '<html></html>') === 'page.html', w.__t.CodeView.fileName('html', '<title>../../Evil: <b>name</b>*?.exe</title>'));

    // ---------------- large viewer
    ({w, log} = boot());
    html = addBlock(w, 'html', PAGE); py = addBlock(w, 'python', 'print("hi")');
    const opener = btn(html, 'Expand');
    opener.click();
    const dlg = w.document.querySelector('.code-viewer[role="dialog"]');
    check('Expand opens a labelled modal dialog with the file name', dlg && dlg.getAttribute('aria-modal') === 'true' && dlg.getAttribute('aria-label').includes('genshin-impact') && w.__t.CodeView.isOpen(), dlg && dlg.outerHTML.slice(0, 100));
    check('it starts on the view the block was showing, with the code highlighted', !dlg.querySelector('pre').hidden && dlg.querySelector('pre code').textContent === PAGE, '');
    Array.from(dlg.querySelectorAll('button')).find(x => x.textContent === 'Preview').click(); await tick();
    const bigFrame = dlg.querySelector('iframe');
    check('Preview in the viewer is the same sandboxed frame', bigFrame && bigFrame.getAttribute('sandbox') === 'allow-scripts allow-forms allow-modals' && bigFrame.getAttribute('src').startsWith('/preview/'), bigFrame && bigFrame.outerHTML);
    Array.from(dlg.querySelectorAll('button')).find(x => x.textContent === 'Download').click();
    check('Download works inside the viewer', log.downloads.length === 1 && log.downloads[0].download.endsWith('.html'), JSON.stringify(log.downloads));
    w.document.dispatchEvent(new w.KeyboardEvent('keydown', {key: 'Escape', bubbles: true, cancelable: true}));
    check('Esc closes it and the focus goes back to the button that opened it', !w.document.querySelector('.code-viewer-overlay') && !w.__t.CodeView.isOpen() && w.document.activeElement === opener, w.document.activeElement && w.document.activeElement.outerHTML);
    btn(py, 'Expand').click();
    const pd = w.document.querySelector('.code-viewer');
    check('a code-only block opens without tabs, with Download and Close', !Array.from(pd.querySelectorAll('button')).some(x => x.textContent === 'Preview') && Array.from(pd.querySelectorAll('button')).some(x => x.textContent === 'Download') && pd.querySelector('.code-viewer-close'), '');
    pd.querySelector('.code-viewer-close').click();
    check('the close button works', !w.document.querySelector('.code-viewer-overlay'), '');
    btn(py, 'Expand').click();
    w.document.querySelector('.code-viewer-overlay').dispatchEvent(new w.MouseEvent('mousedown', {bubbles: true}));
    check('clicking outside the window closes it', !w.document.querySelector('.code-viewer-overlay'), '');
    btn(py, 'Expand').click(); btn(html, 'Expand').click();
    check('only one viewer is ever open', w.document.querySelectorAll('.code-viewer-overlay').length === 1, w.document.querySelectorAll('.code-viewer-overlay').length);

    // ---------------- safety of the code itself
    ({w, log} = boot());
    const hostile = addBlock(w, 'html', '<img src=x onerror=alert(1)><script>alert(2)</script>');
    check('hostile code is shown as text in the code view (nothing runs or is created in the page)', !w.document.querySelector('#msg img') && !w.document.querySelector('#msg script') && hostile.querySelector('code').textContent.includes('<script>'), hostile.innerHTML);
    check('the block builds no HTML strings from the code except the highlighter\'s escaped output',
          (code.match(/innerHTML\s*=/g) || []).length === 2 && !/insertAdjacentHTML|document\.write/.test(code) && (code.match(/innerHTML\s*=\s*highlightCode\(/g) || []).length === 2, (code.match(/innerHTML\s*=.*/g) || []));
    let bad = 0;
    for (const r of results) { console.log((r.ok ? 'ok   ' : 'FAIL ') + r.name + (r.ok ? '' : '  -> ' + r.detail)); if (!r.ok) bad++; }
    process.exit(bad ? 1 : 0);
})().catch(e => { console.log('crashed: ' + e.stack); process.exit(1); });
