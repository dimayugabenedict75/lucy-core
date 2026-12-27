#!/usr/bin/env node
// X2: real-browser checks of the pages, served by tests/test_ui_browser.py with the real CSP headers.
// Usage: node tests/js/ui_browser.test.js http://127.0.0.1:PORT
// Exit codes: 0 passed, 1 failed, 3 no browser available (pytest skips). Needs Playwright + Chromium:
//   cd tests\js && npm install && npx playwright install chromium
'use strict';
const base = process.argv[2];
let chromium;
try { ({chromium} = require('playwright')); } catch (e) { console.log('SKIP: playwright is not installed'); process.exit(3); }

(async () => {
    let browser;
    try { browser = await chromium.launch(); } catch (e) { console.log('SKIP: no Chromium (npx playwright install chromium)'); process.exit(3); }
    const failures = [];
    const fail = (m) => failures.push(m);
    async function open(path, viewport) {
        const page = await browser.newPage(viewport ? {viewport} : {});
        const problems = [];
        await page.exposeFunction('__cspViolation', (d) => {
            if (/purify\.min\.js/.test(d.source) && d.directive === 'script-src-attr') return;   // see the note below
            problems.push(`CSP blocked ${d.directive} in ${d.source}: ${d.html}`);
        });
        await page.addInitScript(() => document.addEventListener('securitypolicyviolation', e =>
            window.__cspViolation({directive: e.violatedDirective, source: e.sourceFile || '',
                                   html: (e.target && e.target.outerHTML || '').slice(0, 200)})));
        page.on('console', m => { const t = m.text(); if (/Content Security Policy|Refused to/i.test(t)) {
            const loc = m.location() || {};
            // Chrome REPORTS (but never runs) handlers in the hostile test string while DOMPurify parses it in its
            // inert document; checked 2026-11-28: without any CSP the handler does not run either. Not a problem.
            if (/purify\.min\.js$/.test(loc.url || '') && /script-src-attr/.test(t)) return;
            problems.push(`CSP at ${loc.url || '?'}:${loc.lineNumber ?? '?'}: ` + t.slice(0, 120)); } });
        page.on('pageerror', e => problems.push('page error: ' + e.message));
        await page.route('**/*', r => {
            const u = new URL(r.request().url());
            if (u.origin !== new URL(base).origin) { problems.push('external request: ' + u.href); return r.abort(); }
            return r.continue();
        });
        await page.goto(base + path);
        await page.waitForTimeout(800);
        return {page, problems};
    }
    try {
        for (const path of ['/', '/health-panel', '/memory-panel', '/login']) {
            const {page, problems} = await open(path);
            problems.forEach(p => fail(`${path}: ${p}`));
            if (path === '/health-panel') {
                await page.waitForTimeout(400);
                const doc = await page.$$eval('#doctor tr', rows => rows.map(r => r.textContent));
                if (doc.length !== 2 || !doc[1].includes('see docs/BACKUP.md')) fail('/health-panel: setup check not shown: ' + JSON.stringify(doc));
                const disk = await page.$eval('#disk', e => e.textContent);
                if (!disk.includes('50.0 MB in total') || !disk.includes('1 databases ok')) fail('/health-panel: disk card: ' + disk);
                const usage = await page.$$eval('#usage tr', rows => rows.map(r => r.textContent));
                if (usage.length !== 2 || !usage[1].includes('25% ok') || !usage[1].includes('exit 1')) fail('/health-panel: tools card: ' + JSON.stringify(usage));
                const speed = await page.$eval('#speed', e => e.textContent);
                if (!speed.includes('31.5 tokens/s') || !speed.includes('90% overall') || !speed.includes('only 20%')) fail('/health-panel: speed card: ' + speed);
            }
            if (path === '/login') {
                if (await page.$('script')) fail('/login: has a script');
                if (!(await page.$('form[action="/login"] input[name="key"]'))) fail('/login: no key form');
            }
            await page.close();
        }
        // C1 + C4: the Memory page's Review tab (health numbers, one queued memory, Keep posts the review)
        {
            const mem = await open('/memory-panel');
            await mem.page.click('.tabs button[data-t="review"]');
            await mem.page.waitForTimeout(500);
            const health = await mem.page.$eval('.health', e => e.textContent).catch(() => '');
            if (!health.includes('1 to review')) fail('memory review: health summary: ' + health);
            const cards = await mem.page.$$eval('#view .item', els => els.map(e => e.textContent));
            if (cards.length !== 1 || !cards[0].includes('Merge into #2')) fail('memory review: cards: ' + JSON.stringify(cards));
            const link = await mem.page.$eval('#view .item a', a => a.getAttribute('href')).catch(() => '');
            if (link !== '/?open=s1') fail('memory review: chat link: ' + link);
            await mem.page.click('#view .item button');                       // Keep
            await mem.page.waitForTimeout(400);
            // exact-word search on the same page: highlighted hit, link to the message
            await mem.page.click('.tabs button[data-t="search"]');
            await mem.page.fill('#view input', 'drivers');
            await mem.page.click('#view button');
            await mem.page.waitForTimeout(400);
            const hit = await mem.page.$eval('#view .item mark', m => m.textContent).catch(() => '');
            const href = await mem.page.$eval('#view .item a', a => a.getAttribute('href')).catch(() => '');
            if (hit !== 'drivers' || href !== '/?open=s1&msg=7') fail(`memory search: mark ${hit}, link ${href}`);
            if (await mem.page.$('#view .item b')) fail('memory search: the snippet rendered HTML');
            mem.problems.forEach(p => fail('memory (after clicks): ' + p));
            await mem.page.close();
        }
        // C3: the sidebar search box, then jumping to the message; and the /?open=..&msg=.. link
        {
            const s = await open('/');
            await s.page.fill('#chatSearch', 'drivers');
            await s.page.waitForSelector('#chatSearchResults .search-hit', {timeout: 3000}).catch(() => {});
            const hits = await s.page.$$eval('#chatSearchResults .search-hit', els => els.map(e => e.textContent));
            if (hits.length !== 1 || !hits[0].includes('GPU talk')) fail('chat search: results ' + JSON.stringify(hits));
            if (!(await s.page.$('#chatHistory[hidden]'))) fail('chat search: the Recent list is still shown');
            if (await s.page.$('#chatSearchResults .search-hit b')) fail('chat search: snippet rendered HTML');
            await s.page.click('#chatSearchResults .search-hit');
            await s.page.waitForTimeout(600);
            if (!(await s.page.$('.message-row.jump-target[data-mid="7"]'))) fail('chat search: did not jump to message 7');
            await s.page.fill('#chatSearch', '');
            await s.page.press('#chatSearch', 'Escape');
            await s.page.waitForTimeout(200);
            if (await s.page.$('#chatHistory[hidden]')) fail('chat search: Recent list not back after clearing');
            s.problems.forEach(p => fail('chat search: ' + p));
            await s.page.close();
            const d = await open('/?open=s1&msg=7');
            await d.page.waitForTimeout(700);
            if (!(await d.page.$('.message-row.jump-target[data-mid="7"]'))) fail('/?open=s1&msg=7 did not open at message 7');
            d.problems.forEach(p => fail('deep link: ' + p));
            await d.page.close();
        }
        // V7 G2: a long streamed reply is drawn at most ~15 times a second, and the final text is complete
        {
            const ls = await open('/');
            await ls.page.evaluate(() => {          // count every markdown parse, whoever calls it
                window._mdCalls = 0;
                const orig = window.renderMarkdown;
                window.renderMarkdown = (...a) => { window._mdCalls++; return orig(...a); };
            });
            await ls.page.fill('#messageInput', 'long stream please');
            await ls.page.click('#sendButton');
            await ls.page.waitForFunction(() => !isStreaming, null, {timeout: 15000}).catch(() => {});
            await ls.page.waitForTimeout(300);
            const r = await ls.page.evaluate(() => {
                const rows = [...document.querySelectorAll('.message-row.assistant-message')];
                const last = rows[rows.length - 1];
                return {renders: window._mdCalls, end: !!last && last.textContent.includes('THE END'),
                        lines: last ? (last.textContent.match(/Line \d+:/g) || []).length : 0};
            });
            if (!r.end || r.lines !== 600) fail('long stream: final text incomplete ' + JSON.stringify(r));
            if (r.renders > 60) fail('long stream: rendered ' + r.renders + ' times for 601 chunks (wanted a few)');
            ls.problems.forEach(p => fail('long stream: ' + p));
            await ls.page.close();
        }
        // V7 C3: two screens: a message sent in page A shows in page B (same chat open) without a reload, and B's
        // half-typed text stays; the live dot says "in sync"
        {
            const b = await open('/?open=s1');
            await b.page.waitForTimeout(800);
            await b.page.fill('#messageInput', 'half-typed draft');
            const dotB = await b.page.$eval('#liveDot', e => e.className);
            const a = await open('/?open=s1');
            await a.page.waitForTimeout(500);
            await a.page.fill('#messageInput', 'sync me');
            await a.page.click('#sendButton');
            await b.page.waitForTimeout(2500);
            const got = await b.page.evaluate(() => ({
                text: [...document.querySelectorAll('.message-row[data-mid]')].map(r => r.dataset.mid + ':' + r.textContent.trim().slice(0, 40)),
                draft: document.getElementById('messageInput').value,
                dot: document.getElementById('liveDot').className}));
            if (!got.text.some(t => t.startsWith('8:') && t.includes('sent from the phone'))) fail('sync: page B did not get the message: ' + JSON.stringify(got));
            if (got.draft !== 'half-typed draft') fail('sync: the draft in page B was lost: ' + got.draft);
            if (!/live/.test(dotB + ' ' + got.dot)) fail('sync: live dot never said live: ' + dotB + ' / ' + got.dot);
            if (got.text.filter(t => t.startsWith('6:')).length !== 1) fail('sync: old messages were rendered twice: ' + JSON.stringify(got.text));
            a.problems.forEach(p => fail('sync A: ' + p));
            b.problems.forEach(p => fail('sync B: ' + p));
            await a.page.close();
            await b.page.close();
        }
        // V7 C1: drag files anywhere (drop zone shows), drop -> chips, a folder is refused with a note, paste -> chip
        {
            const dd = await open('/');
            const r = await dd.page.evaluate(async () => {
                const realEntry = DataTransferItem.prototype.webkitGetAsEntry;
                DataTransferItem.prototype.webkitGetAsEntry = function () {
                    const f = this.getAsFile();
                    return f && f.name === 'myfolder' ? {isDirectory: true, name: 'myfolder'} : (realEntry ? realEntry.call(this) : null);
                };
                const dt = new DataTransfer();
                dt.items.add(new File(['hello'], 'notes.txt', {type: 'text/plain'}));
                dt.items.add(new File([new Uint8Array([137, 80, 78, 71])], 'shot.png', {type: 'image/png'}));
                dt.items.add(new File([''], 'myfolder', {type: ''}));
                window.dispatchEvent(new DragEvent('dragenter', {dataTransfer: dt, bubbles: true, cancelable: true}));
                const shown = document.getElementById('dropZone').classList.contains('active');
                const drop = new DragEvent('drop', {dataTransfer: dt, bubbles: true, cancelable: true});
                window.dispatchEvent(drop);
                await new Promise(res => setTimeout(res, 300));
                const hidden = !document.getElementById('dropZone').classList.contains('active');
                const chips = [...document.querySelectorAll('#filePreviewContainer .file-preview')].map(e => e.dataset.filename);
                const note = (document.getElementById('dropNote') || {}).textContent || '';
                const clip = new DataTransfer();
                clip.items.add(new File([new Uint8Array([1, 2])], 'image.png', {type: 'image/png'}));
                document.getElementById('messageInput').dispatchEvent(new ClipboardEvent('paste', {clipboardData: clip, bubbles: true, cancelable: true}));
                await new Promise(res => setTimeout(res, 300));
                const after = [...document.querySelectorAll('#filePreviewContainer .file-preview')].map(e => e.dataset.filename);
                return {shown, hidden, prevented: drop.defaultPrevented, chips, note, after};
            });
            if (!r.shown || !r.hidden || !r.prevented) fail('drop zone: ' + JSON.stringify(r));
            if (!(r.chips.includes('notes.txt') && r.chips.includes('shot.png')) || r.chips.includes('myfolder')) fail('drop chips: ' + JSON.stringify(r.chips));
            if (!/Folders can't be attached \(myfolder\)/.test(r.note)) fail('drop folder note: ' + r.note);
            if (!r.after.some(n => /^pasted-.*\.png$/.test(n))) fail('paste chip: ' + JSON.stringify(r.after));
            dd.problems.forEach(p => fail('drag and drop: ' + p));
            await dd.page.close();
        }
        // V7 D4: Settings > Thoughts: hidden until opened, text only as text, Forget sends a DELETE, pause posts
        {
            const th = await open('/');
            const sent = [];
            th.page.on('request', rq => { if (rq.url().includes('/api/thoughts')) sent.push(rq.method() + ' ' + new URL(rq.url()).pathname); });
            await th.page.click('[data-click="openSettings"]');
            await th.page.evaluate(() => switchSettingsTab('thoughts'));          // V8 N1: Thoughts is a section of Core now
            await th.page.waitForTimeout(500);
            const rows = await th.page.$$eval('#thoughtsBody tr', trs => trs.map(t => ({text: t.textContent, html: t.innerHTML})));
            if (rows.length !== 1 || !rows[0].text.includes("mentioned 'speed' 3 times <b>bold</b>") || rows[0].html.includes('<b>bold'))
                fail('thoughts panel rows: ' + JSON.stringify(rows));
            const lvl = await th.page.$eval('#thoughtsLevel', e => e.textContent);
            if (!lvl.includes('heavy load')) fail('thoughts panel level: ' + lvl);
            await th.page.click('#thoughtsBody button');
            await th.page.click('#thoughtsPaused');
            await th.page.waitForTimeout(500);
            if (!sent.includes('DELETE /api/thoughts/7') || !sent.includes('POST /api/thoughts/pause'))
                fail('thoughts panel requests: ' + JSON.stringify(sent));
            await th.page.screenshot({path: (process.env.LUCY_SHOT_DIR || require('os').tmpdir()) + '/thoughts.png'});
            th.problems.forEach(p => fail('thoughts: ' + p));
            await th.page.close();
        }
        // V7 A: "Context compacted" lines (like Claude): a stored one sits right before the message of the turn where it
        // happened, a click opens the summary (sanitized), a live one appears above the message just sent
        {
            const c = await open('/?open=s1');
            await c.page.waitForTimeout(700);
            const pos = await c.page.evaluate(() => {
                const d = document.querySelector('.compact-divider');
                const n = d && d.nextElementSibling;
                return d ? {label: d.querySelector('.compact-label').textContent, next: n && n.dataset.mid,
                            hidden: d.querySelector('.compact-summary').hidden} : null;
            });
            if (!pos || pos.next !== '6' || !pos.label.includes('12 earlier messages summarized') || !pos.hidden)
                fail('compaction line (stored): ' + JSON.stringify(pos));
            await c.page.click('.compact-label');
            const sum = await c.page.$eval('.compact-summary', e => ({hidden: e.hidden, text: e.textContent, html: e.innerHTML}));
            if (sum.hidden || !sum.text.includes('port 47820') || /onerror/i.test(sum.html))
                fail('compaction summary: ' + JSON.stringify(sum));
            await c.page.fill('#messageInput', 'long chat now');
            await c.page.click('#sendButton');
            await c.page.waitForTimeout(1200);
            const live = await c.page.evaluate(() => {
                const ds = [...document.querySelectorAll('.compact-divider')];
                const d = ds[ds.length - 1];
                const n = d && d.nextElementSibling;
                return {count: ds.length, label: d && d.textContent, nextUser: !!(n && n.classList.contains('user-message')),
                        nextText: n && n.textContent};
            });
            if (live.count !== 2 || !live.nextUser || !/long chat now/.test(live.nextText || '') || !/3 earlier messages summarized/.test(live.label || ''))
                fail('compaction line (live): ' + JSON.stringify(live));
            await c.page.screenshot({path: (process.env.LUCY_SHOT_DIR || require('os').tmpdir()) + '/compaction.png'});
            c.problems.forEach(p => fail('compaction: ' + p));
            await c.page.close();
        }
        // V5 B4: the Tools / Audit tables fill even when the first answer is slow and empty (server still starting),
        // and reopening Settings on the Safety tab loads them again
        {
            const tb = await open('/');
            let toolCalls = 0, auditCalls = 0;
            await tb.page.route('**/api/safety/tools', async r => {
                toolCalls++;
                if (toolCalls === 1) {
                    await new Promise(res => setTimeout(res, 400));
                    return r.fulfill({status: 200, contentType: 'application/json', body: '{"rules": [], "tools": []}'});
                }
                return r.continue();
            });
            await tb.page.route('**/api/safety/audit*', r => { auditCalls++; return r.continue(); });
            await tb.page.click('[data-click="openSettings"]');
            await tb.page.click('[data-click="switchSettingsTab"][data-arg="safety"]');
            await tb.page.waitForTimeout(2600);
            const toolRows = await tb.page.$$eval('#toolRulesBody tr', els => els.filter(e => !e.querySelector('.settings-table-empty')).length);
            if (toolCalls < 2 || toolRows < 1) fail(`B4 tools table after a slow empty answer: calls ${toolCalls}, rows ${toolRows}`);
            const auditBefore = auditCalls;
            await tb.page.evaluate(() => closeSettings());
            await tb.page.click('[data-click="openSettings"]');
            await tb.page.waitForTimeout(500);
            if (auditCalls <= auditBefore) fail('B4: reopening Settings on Safety did not reload the audit log');
            tb.problems.forEach(p => fail('B4 tables: ' + p));
            await tb.page.close();
        }
        // V5 B2: Settings > Skills: the switch, Remove (confirm) and Add (three in-page dialogs) reach the server
        {
            const sk = await open('/');
            sk.page.on('dialog', d => d.accept());                // the Remove confirmation
            await sk.page.click('[data-click="openSettings"]');
            await sk.page.evaluate(() => switchSettingsTab('skills'));            // V8 N1: Skills is a section of Abilities now
            await sk.page.waitForSelector('#skillsTableBody tr[data-id="2"]', {timeout: 3000}).catch(() => {});
            const rows = await sk.page.$$eval('#skillsTableBody tr[data-id]', els => els.map(e =>
                [e.dataset.id, e.classList.contains('skill-off'), e.querySelector('.skill-toggle').checked]));
            if (JSON.stringify(rows) !== JSON.stringify([['1', false, true], ['2', true, false]]))
                fail('skills table: ' + JSON.stringify(rows));
            await sk.page.click('#skillsTableBody tr[data-id="1"] .skill-toggle');
            await sk.page.waitForTimeout(200);
            await sk.page.click('#skillsTableBody tr[data-id="2"] .skill-remove');
            await sk.page.waitForTimeout(200);
            await sk.page.click('[data-click="addSkill"]');
            for (const v of ['Haiku', 'poem, haiku', 'Write a three-line haiku.']) {
                try {
                    await sk.page.waitForSelector('.lucy-dialog-input', {timeout: 3000});
                    await sk.page.fill('.lucy-dialog-input', v);
                    await sk.page.press('.lucy-dialog-input', 'Enter');
                    await sk.page.waitForTimeout(150);
                } catch (e) { fail('add skill: no dialog for ' + v); break; }
            }
            await sk.page.waitForTimeout(300);
            sk.problems.forEach(p => fail('skills: ' + p));
            await sk.page.close();
        }
        // The header status line follows the server and the chat model (it said "Connected" forever before)
        {
            const st = await open('/');
            await st.page.waitForTimeout(600);
            const shown = await st.page.$eval('#statusText', e => e.textContent);
            if (shown !== 'Lucy 4B ready') fail('status line after load: ' + shown);
            const cases = await st.page.evaluate(() => {
                const m = [{id: 'lucy-4b', label: 'Lucy 4B', ready: false}, {id: 'lucy-12b', label: 'Lucy 12B', ready: true}];
                return [
                    statusFromLlm({active: 'lucy-4b', phase: 'loading', models: m})[0],
                    statusFromLlm({active: 'lucy-4b', phase: 'stopping', models: m})[0],
                    statusFromLlm({active: 'lucy-4b', phase: 'sleeping', sleeping: true, models: m})[0],
                    statusFromLlm({active: 'lucy-4b', phase: 'error', message: 'out of memory', models: m}).join('|'),
                    statusFromLlm({active: 'lucy-4b', phase: 'idle', models: m})[0],
                    statusFromLlm({active: 'lucy-12b', phase: 'idle', models: m})[0],
                ];
            });
            const want = ['Loading Lucy 4B...', 'Unloading...', 'Lucy 4B unloaded', 'Model error|var(--danger)|out of memory',
                          'Lucy 4B offline', 'Lucy 12B ready'];
            if (JSON.stringify(cases) !== JSON.stringify(want)) fail('statusFromLlm: ' + JSON.stringify(cases));
            // the server goes away: first "Connecting...", then "Disconnected"
            await st.page.route('**/api/llm/status', r => r.abort());
            const down = await st.page.evaluate(async () => {
                await pollStatus(); const a = document.getElementById('statusText').textContent;
                await pollStatus(); const b = document.getElementById('statusText').textContent;
                return [a, b];
            });
            if (JSON.stringify(down) !== JSON.stringify(['Connecting...', 'Disconnected'])) fail('status when down: ' + JSON.stringify(down));
            st.problems.forEach(p => fail('status line: ' + p));
            await st.page.close();
        }
        // V5 D: every theme: readable text (contrast), no errors, no sideways scroll on a phone; the choice is kept in
        // Lucy (it comes back after a reload with the browser's own copy gone)
        {
            const th = await open('/');
            const themes = await th.page.evaluate(() => THEMES.map(t => t.id));
            if (JSON.stringify(themes) !== JSON.stringify(['circuit', 'oilslick', 'luxury', 'rgb', 'glass', 'paper', 'minimal', 'christmas', 'newyear'])) fail('themes: ' + themes);
            const tiles = await th.page.$$eval('#themeTiles .theme-tile', els => els.map(e => e.dataset.theme));
            if (tiles.length !== themes.length) fail('theme tiles: ' + JSON.stringify(tiles));
            for (const t of themes) {
                const r = await th.page.evaluate(async (t) => {
                    chooseTheme(t);
                    await new Promise(res => setTimeout(res, 60));
                    const probe = document.createElement('span');
                    document.body.appendChild(probe);
                    const rgb = (v) => { probe.style.color = ''; probe.style.color = v; return getComputedStyle(probe).color.match(/[\d.]+/g).map(Number); };
                    const lum = (c) => { const f = (x) => { x /= 255; return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); };
                        return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
                    const cs = getComputedStyle(document.documentElement);
                    const ratio = (a, b) => { const x = lum(rgb(cs.getPropertyValue(a))), y = lum(rgb(cs.getPropertyValue(b)));
                        return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
                    const out = {theme: document.documentElement.getAttribute('data-theme'), text: ratio('--text', '--bg-deep'),
                        muted: ratio('--text-muted', '--bg-deep'), raised: ratio('--text', '--bg-raised'),
                        accent: ratio('--on-accent', '--accent'), fx: getComputedStyle(document.querySelector('.fx')).display,
                        oil: getComputedStyle(document.querySelector('.fx-oil')).display,
                        lux: getComputedStyle(document.querySelector('.fx-lux')).display};
                    probe.remove();
                    return out;
                }, t);
                if (r.theme !== t) fail(`theme ${t}: not applied (${r.theme})`);
                if (r.text < 7 || r.muted < 4.5 || r.raised < 7 || r.accent < 4.5)
                    fail(`theme ${t}: contrast too low ${JSON.stringify(r)}`);
                if ((t === 'circuit') !== (r.fx !== 'none')) fail(`theme ${t}: circuitry layer ${r.fx}`);
                if ((t === 'oilslick') !== (r.oil !== 'none')) fail(`theme ${t}: oil layer ${r.oil}`);
                if ((t === 'luxury') !== (r.lux !== 'none')) fail(`theme ${t}: facet layer ${r.lux}`);
                if (t === 'luxury' || t === 'oilslick') {                    // V7 C5: screenshots to look at
                    await th.page.waitForTimeout(1500);
                    await th.page.screenshot({path: (process.env.LUCY_SHOT_DIR || require('os').tmpdir()) + `/theme-${t}.png`});
                    await th.page.setViewportSize({width: 390, height: 844});
                    await th.page.waitForTimeout(400);
                    await th.page.screenshot({path: (process.env.LUCY_SHOT_DIR || require('os').tmpdir()) + `/theme-${t}-phone.png`});
                    await th.page.setViewportSize({width: 1280, height: 720});
                }
                if (t === 'oilslick') {                                   // V6 A1: the coloured buttons shimmer
                    const sheen = await th.page.evaluate(() => ['#newSessionBtn', '#sendButton'].map(q => {
                        const c = getComputedStyle(document.querySelector(q)); return [q, c.animationName, c.backgroundSize]; }));
                    for (const [q, name, size] of sheen) if (name !== 'oilSheen' || size !== '260% 100%') fail(`oilslick ${q}: ${name} ${size}`);
                }
            }
            await th.page.evaluate(() => { chooseTheme('glass'); });
            await th.page.waitForTimeout(200);
            await th.page.evaluate(() => localStorage.removeItem('lucy.theme'));
            await th.page.reload();
            await th.page.waitForTimeout(700);
            const after = await th.page.evaluate(() => document.documentElement.getAttribute('data-theme'));
            if (after !== 'glass') fail('theme not kept in Lucy across a reload: ' + after);
            for (const path of ['/health-panel', '/memory-panel']) {               // the other pages follow it
                await th.page.evaluate(() => localStorage.setItem('lucy.theme', 'paper'));
                await th.page.goto(base + path);
                await th.page.waitForTimeout(300);
                const bg = await th.page.evaluate(() => [document.documentElement.getAttribute('data-theme'), getComputedStyle(document.body).backgroundColor]);
                if (bg[0] !== 'paper' || bg[1] !== 'rgb(245, 239, 228)') fail(`${path}: does not follow the theme ${JSON.stringify(bg)}`);
            }
            if (th.problems.length) fail('themes: ' + th.problems.join(' | '));
            await th.page.close();
            const ph = await open('/', {width: 390, height: 844});
            for (const t of themes) {
                const wide = await ph.page.evaluate(async (t) => { applyTheme(t); await new Promise(r => setTimeout(r, 50));
                    return document.documentElement.scrollWidth - window.innerWidth; }, t);
                if (wide > 1) fail(`theme ${t} on a phone: scrolls sideways by ${wide}px`);
            }
            await ph.page.evaluate(() => chooseTheme('circuit'));                     // leave the stub as it was
            await ph.page.close();
        }
        // V6 B3: Settings > Model has the reading-speed switch (Fast = flash attention off), Fast by default
        {
            const fs = await open('/');
            const sw = await fs.page.evaluate(() => {
                const sel = document.getElementById('flashAttnSelect');
                return sel ? {value: sel.value, options: [...sel.options].map(o => o.value)} : null;
            });
            if (!sw || sw.value !== 'off' || sw.options.join() !== 'off,on') fail('reading speed switch: ' + JSON.stringify(sw));
            await fs.page.close();
        }
        // V6 UI: no Thinking / Plan first / Rewind / model dropdown above the input; a logo button in the input bar switches
        // the model (dark Lucy = 4B, light = 12B) and the sidebar logo follows; your attachments sit under your text
        {
            const ui6 = await open('/');
            await ui6.page.waitForTimeout(900);
            const bar = await ui6.page.evaluate(() => ['deskModel', 'deskThink', 'deskPlan', 'deskRewind'].filter(id => document.getElementById(id)));
            if (bar.length) fail('composer still has: ' + bar.join(', '));
            const mb = await ui6.page.evaluate(() => {
                const b = document.getElementById('modelBtn'), row = document.getElementById('chatForm');
                const kids = [...row.children].map(c => c.id).filter(Boolean);
                return {img: document.getElementById('modelBtnImg').getAttribute('src'), title: b.title, disabled: b.disabled,
                        brand: document.querySelector('.brand-logo').getAttribute('src'),
                        beforeEmoji: kids.indexOf('modelBtn') === kids.indexOf('pickerBtn') - 1};
            });
            if (!/lucy_dark_logo/.test(mb.img) || !/lucy_dark_logo/.test(mb.brand) || !/Lucy 4B/.test(mb.title)
                || !/switch to Lucy 12B/.test(mb.title) || mb.disabled || !mb.beforeEmoji) fail('model button (4B): ' + JSON.stringify(mb));
            await ui6.page.click('#modelBtn');
            await ui6.page.waitForTimeout(600);
            const after = await ui6.page.evaluate(() => ({img: document.getElementById('modelBtnImg').getAttribute('src'),
                                                           brand: document.querySelector('.brand-logo').getAttribute('src')}));
            if (!/lucy_light_logo/.test(after.img) || !/lucy_light_logo/.test(after.brand)) fail('after switching to the 12B: ' + JSON.stringify(after));
            const att = await ui6.page.evaluate(() => {
                const b = addMessage('can you look at this?', true, [{name: 'shot.png', url: '/assets/logo/lucy_logo.png', type: 'image/png'}]);
                const row = b.closest('.message-row'), fg = row.querySelector('.file-group');
                const rb = b.getBoundingClientRect(), rf = fg.getBoundingClientRect(), rr = row.getBoundingClientRect();
                return {below: rf.top >= rb.bottom - 1, right: Math.abs(rr.right - rf.right) < 40 || rf.right >= rb.right - 2};
            });
            if (!att.below || !att.right) fail('your attachment is not under your text: ' + JSON.stringify(att));
            await ui6.page.close();
        }
        // V6 E: the "Noticing" chip shows what she notices and pauses with one click; Settings > Awareness has the mode
        {
            const aw = await open('/');
            await aw.page.waitForTimeout(2200);                             // the first status load (1.5 s)
            const chip = await aw.page.evaluate(() => {
                const c = document.getElementById('noticeChip');
                return c ? {hidden: c.hidden, text: document.getElementById('noticeChipText').textContent, title: c.title} : null;
            });
            if (!chip || chip.hidden || chip.text !== 'Noticing' || !/coding, in flow/.test(chip.title)) fail('noticing chip: ' + JSON.stringify(chip));
            await aw.page.click('#noticeChip');
            await aw.page.waitForTimeout(400);
            const paused = await aw.page.evaluate(() => ({text: document.getElementById('noticeChipText').textContent,
                                                          cls: document.getElementById('noticeChip').classList.contains('paused')}));
            if (paused.text !== 'Paused' || !paused.cls) fail('noticing chip did not pause: ' + JSON.stringify(paused));
            // V6 UI: an eye only (closed while paused); the word shows on hover
            await aw.page.mouse.move(5, 400);                                 // not hovering any more
            await aw.page.waitForTimeout(400);
            const eye = await aw.page.evaluate(() => {
                const c = document.getElementById('noticeChip'), st = (sel) => getComputedStyle(c.querySelector(sel)).display;
                return {open: st('.eye-open'), closed: st('.eye-closed'), word: c.querySelector('span').getBoundingClientRect().width};
            });
            if (eye.open !== 'none' || eye.closed === 'none' || eye.word > 2) fail('paused eye: ' + JSON.stringify(eye));
            await aw.page.hover('#noticeChip');
            await aw.page.waitForTimeout(400);
            const shown = await aw.page.evaluate(() => document.querySelector('#noticeChip span').getBoundingClientRect().width);
            if (shown < 20) fail('the word does not slide out on hover: ' + shown);
            await aw.page.mouse.move(5, 400);
            await aw.page.click('#noticeChip');                               // resume (the Python side checks both posts)
            await aw.page.waitForTimeout(400);
            await aw.page.evaluate(() => { openSettings(); switchSettingsTab('awareness'); });
            await aw.page.waitForTimeout(500);
            const tab = await aw.page.evaluate(() => ({mode: [...document.getElementById('lucyModeSelect').options].map(o => o.value).join(),
                enabled: document.getElementById('awEnabled').checked, titles: document.getElementById('awTitles').checked,
                now: document.getElementById('awNow').textContent, privateDefault: document.getElementById('awPrivateDefault').textContent,
                screen: [...document.getElementById('awScreen').options].map(o => o.value).join() + '=' + document.getElementById('awScreen').value}));
            if (tab.mode !== 'lazy,proactive' || !tab.enabled || !tab.titles || tab.screen !== 'ask,watch=ask' || !/Code\.exe \(coding\), in flow/.test(tab.now)
                || !/keepass/.test(tab.privateDefault)) fail('awareness tab: ' + JSON.stringify(tab));
            await aw.page.close();
        }
        // V6 D1: with a default look, Video asks the renderer to wait for it (?look=1), hands it over before her first
        // frame and then only stores it (quiet). The Python side checks the quiet wear and the timeline (D0).
        {
            const fl = await open('/');
            const look = {name: 'Cafe date', values: {ParamShirtType: 2}, tints: [{targets: ['ArtMesh12'], rgba: [1, 0, 0, 1]}]};
            await fl.page.evaluate((l) => fetch('/__test/preload', {method: 'POST', body: JSON.stringify(l)}), look);
            await fl.page.evaluate(() => openAvatar());
            await fl.page.waitForTimeout(2500);
            const got = await fl.page.evaluate(() => {
                const f = document.getElementById('avatarFrame');
                return {src: f.getAttribute('src'), worn: f.contentWindow && f.contentWindow.__preloaded ? f.contentWindow.__preloaded.name : null};
            });
            if (!/[?&]look=1\b/.test(got.src || '') || got.worn !== 'Cafe date') fail('D1 first look: ' + JSON.stringify(got));
            await fl.page.evaluate(() => { closeAvatar && closeAvatar(); return fetch('/__test/preload', {method: 'POST', body: '{"name": null}'}); });
            await fl.page.close();
        }
        // V6: Lucy's pop-ups (greetings, reminders) follow the theme instead of Circuit's cyan everywhere
        {
            const pt = await open('/');
            await pt.page.addScriptTag({url: '/proactive.js'});
            await pt.page.waitForSelector('.lucy-pro.reminder', {timeout: 4000}).catch(() => {});
            for (const t of ['circuit', 'oilslick', 'luxury', 'glass', 'paper', 'minimal']) {
                const r = await pt.page.evaluate(async (t) => {
                    applyTheme(t);
                    await new Promise(res => setTimeout(res, 60));
                    const probe = document.createElement('span');
                    document.body.appendChild(probe);
                    const tok = (v) => { probe.style.color = ''; probe.style.color = getComputedStyle(document.documentElement).getPropertyValue(v); return getComputedStyle(probe).color; };
                    const g = document.querySelector('.lucy-pro.greeting'), rm = document.querySelector('.lucy-pro.reminder');
                    const bg = (v) => { probe.style.backgroundColor = ''; probe.style.backgroundColor = getComputedStyle(document.documentElement).getPropertyValue(v); return getComputedStyle(probe).backgroundColor; };
                    const out = g && rm ? {accent: tok('--accent'), warn: tok('--warn'), text: tok('--text'), raised: bg('--bg-raised'),
                        gBorder: getComputedStyle(g).borderTopColor, rBorder: getComputedStyle(rm).borderTopColor,
                        gText: getComputedStyle(g).color, gBg: getComputedStyle(g).backgroundColor} : null;
                    probe.remove();
                    return out;
                }, t);
                if (!r) { fail('toast: Lucy\'s pop-ups did not show'); break; }
                if (r.gBorder !== r.accent || r.rBorder !== r.warn || r.gText !== r.text || r.gBg !== r.raised)
                    fail(`toast in theme ${t} does not follow it: ${JSON.stringify(r)}`);
            }
            await pt.page.evaluate(() => chooseTheme('circuit'));
            if (pt.problems.length) fail('toast: ' + pt.problems.join(' | '));
            await pt.page.close();
        }
        // V6: while she is not done, "Reading..." sits UNDER her reply (after her text and approval cards), like Claude
        {
            const rd = await open('/');
            await rd.page.fill('#messageInput', 'slow reply please');
            await rd.page.click('#sendButton');
            await rd.page.waitForSelector('.approval-card', {timeout: 4000}).catch(() => {});
            await rd.page.waitForTimeout(400);
            const where = await rd.page.evaluate(() => {
                const ti = document.getElementById('thinkingIndicator');
                const card = document.querySelector('.approval-card');
                if (!ti || !card) return {ti: !!ti, card: !!card};
                const row = card.closest('.message-row');
                return {ti: true, card: true, shown: getComputedStyle(ti).display !== 'none',
                        after: !!(card.compareDocumentPosition(ti) & Node.DOCUMENT_POSITION_FOLLOWING),
                        rowFirst: ti.previousElementSibling === row,
                        below: ti.getBoundingClientRect().top >= card.getBoundingClientRect().bottom - 1};
            });
            if (!where.ti || !where.card) fail('reading line: ' + JSON.stringify(where));
            else if (!where.shown || !where.after || !where.rowFirst || !where.below) fail('reading line is not under her reply: ' + JSON.stringify(where));
            await rd.page.waitForTimeout(2600);                                 // the reply ends: the line goes away
            if (await rd.page.$('#thinkingIndicator')) fail('reading line still there after the reply ended');
            // V6 UI: the answered approval folded into "Ran 1 command" (closed until you click it), like Claude
            const fold = await rd.page.evaluate(() => {
                const g = document.querySelector('details.tool-group');
                if (!g) return null;
                return {open: g.open, summary: g.querySelector('summary').textContent,
                        inside: !!g.querySelector('.approval-card.yes'),
                        loose: document.querySelectorAll('.file-group > .approval-card').length,
                        hidden: !g.querySelector('.approval-card').checkVisibility()};
            });
            if (!fold || fold.open || fold.summary !== 'Ran 1 command' || !fold.inside || fold.loose || !fold.hidden)
                fail('approved commands not folded: ' + JSON.stringify(fold));
            await rd.page.click('details.tool-group > summary');
            const opened = await rd.page.evaluate(() => document.querySelector('details.tool-group .approval-card').checkVisibility());
            if (!opened) fail('the folded group does not open');
            await rd.page.close();
        }
        // V5: Chat / Voice / Video line up (the desktop app's Chromium did not centre the <button> tabs' content)
        {
            const mt = await open('/');
            const tops = await mt.page.$$eval('.mode-tab .ico', els => els.map(e => Math.round(e.getBoundingClientRect().top)));
            const faces = await mt.page.$$eval('.mode-tab .mode-face', els => els.map(e => Math.round(e.getBoundingClientRect().height)));
            if (tops.length !== 3 || Math.max(...tops) - Math.min(...tops) > 1) fail('mode tabs: icons not level ' + JSON.stringify(tops));
            if (faces.some(h => h < 64)) fail('mode tabs: a face does not fill its tab ' + JSON.stringify(faces));
            await mt.page.close();
        }
        // D1: pinned chat first, Rename (in-page dialog, no prompt()), Pin; D3 tool rule; D4 audit; import
        {
            const d1 = await open('/');
            const titles = await d1.page.$$eval('#chatHistory .history-item', els => els.map(e => [e.querySelector('.history-title').textContent, e.classList.contains('pinned')]));
            if (!titles.length || titles[0][0] !== 'Pinned plans' || !titles[0][1]) fail('pinned chat not first: ' + JSON.stringify(titles));
            const other = '#chatHistory .history-item:nth-child(2)';
            await d1.page.click(other + ' .session-menu-btn');
            await d1.page.click(other + ' .session-menu-item.rename');
            try {
                await d1.page.waitForSelector('.lucy-dialog-input', {timeout: 3000});
                await d1.page.fill('.lucy-dialog-input', 'GPU drivers');
                await d1.page.press('.lucy-dialog-input', 'Enter');
                await d1.page.waitForTimeout(300);
            } catch (e) { fail('rename: no dialog: ' + e.message); }
            const renamed = await d1.page.$$eval('#chatHistory .history-title', els => els.map(e => e.textContent));
            if (!renamed.includes('GPU drivers')) fail('rename: sidebar not updated: ' + JSON.stringify(renamed));
            const s1 = '#chatHistory .history-item:nth-child(2)';
            await d1.page.click(s1 + ' .session-menu-btn');
            await d1.page.click(s1 + ' .session-menu-item.pin');
            await d1.page.waitForTimeout(300);
            const pinnedNow = await d1.page.$$eval('#chatHistory .history-item.pinned', els => els.length);
            if (pinnedNow !== 2) fail('pin: expected 2 pinned chats, got ' + pinnedNow);
            await d1.page.click('[data-click="openSettings"]');
            await d1.page.click('[data-click="switchSettingsTab"][data-arg="safety"]');
            await d1.page.waitForTimeout(500);
            const tools = await d1.page.$$eval('#toolRulesBody tr', rs => rs.map(r => r.textContent));
            if (tools.length !== 2 || !tools[0].includes('25%')) fail('tool rules table: ' + JSON.stringify(tools));
            await d1.page.selectOption('#toolRulesBody tr:first-child select', 'ask');
            await d1.page.waitForTimeout(300);
            await d1.page.fill('#toolRulesFilter', 'web');
            await d1.page.waitForTimeout(200);
            const filtered = await d1.page.$$eval('#toolRulesBody tr', rs => rs.length);
            if (filtered !== 1) fail('tool filter: ' + filtered + ' rows');
            const audit = await d1.page.$$eval('#auditBody tr', rs => rs.map(r => r.textContent));
            if (audit.length !== 2 || !audit[0].includes('mode') || !audit[1].includes('web_search (auto)')) fail('audit table: ' + JSON.stringify(audit));
            if (/"h"|"prev"/.test(audit.join(''))) fail('audit table shows the hash fields');
            const chain = await d1.page.$eval('#auditChain', e => e.textContent);
            if (!chain.includes('Tamper check: OK')) fail('audit chain line: ' + chain);
            const evs = await d1.page.$$eval('#auditEvent option', os => os.map(o => o.value));
            if (evs.join(',') !== ',mode,tool_call') fail('audit events: ' + evs.join(','));
            await d1.page.click('[data-click="switchSettingsTab"][data-arg="general"]');
            await d1.page.setInputFiles('#chatImportFile', {name: 'chat.json', mimeType: 'application/json',
                buffer: Buffer.from(JSON.stringify({title: 'GPU talk', messages: [{role: 'user', content: 'hi'}, {role: 'assistant', content: 'hello'}]}))});
            await d1.page.waitForTimeout(600);
            if (await d1.page.$eval('#settingsOverlay', e => getComputedStyle(e).display !== 'none').catch(() => false)) fail('import: settings still open');
            // D2: the project's changes box and its review button (sends the review message in a new chat)
            const d2 = await d1.page.evaluate(async () => {
                window.__sent = null; window.deskSend = (t) => { window.__sent = t; };
                const box = deskChangesBox('p1', () => {}); document.body.appendChild(box);
                await new Promise(r => setTimeout(r, 400));
                const text = box.textContent; box.querySelector('button').click();
                await new Promise(r => setTimeout(r, 200));
                return [text, window.__sent];
            });
            if (!d2[0].includes('Branch main: 1 changed, 1 new') || !d2[0].includes('app.py')) fail('D2 changes box: ' + d2[0]);
            if (!d2[1] || !d2[1].startsWith('Please review')) fail('D2 review button did not send: ' + d2[1]);
            // E1 barge-in: something is playing -> hushSpeech() stops it and tells the server
            const e1 = await d1.page.evaluate(async () => {
                let stopped = 0;
                _pcmSources.push({stop: () => { stopped++; }});
                const a = {pause: () => { stopped++; }}; _voiceAudios.add(a);
                const was = hushSpeech();
                await new Promise(r => setTimeout(r, 300));
                return [was, stopped, _pcmSources.length, _voiceAudios.size, hushSpeech()];
            });
            if (JSON.stringify(e1) !== JSON.stringify([true, 2, 0, 0, false])) fail('E1 hushSpeech: ' + JSON.stringify(e1));
            d1.problems.forEach(p => fail('D1/D3/D4: ' + p));
            await d1.page.close();
        }
        // V4 Lucy Avatar: Video opens the modal, starts the avatar AND voice mode; her mouth follows the voice
        // actually playing; closing stops both.
        {
            const av = await open('/');
            if (await av.page.$eval('#modeVideo', b => b.disabled)) fail('avatar: the Video button is still disabled');
            await av.page.click('#modeVideo');
            await av.page.waitForTimeout(900);
            const shown = await av.page.$eval('#avatarModal', e => getComputedStyle(e).display);
            if (shown !== 'flex') fail('avatar: modal not shown: ' + shown);
            const src = await av.page.$eval('#avatarFrame', f => f.getAttribute('src'));
            if (src !== '/avatar/') fail('avatar: iframe src ' + src);
            if (!(await av.page.$eval('#voiceToggle', c => c.checked))) fail('avatar: voice mode not switched on');
            if ((await av.page.$eval('#modeVideo', b => b.getAttribute('aria-pressed'))) !== 'true') fail('avatar: Video not pressed');
            // play one loud chunk the way a streamed reply does; the mouth must open while it plays
            const peak = await av.page.evaluate(async () => {
                playPcmChunk('/test/loud.pcm', 24000, 1);
                await new Promise(r => setTimeout(r, 1700));
                const m = document.getElementById('avatarFrame').contentWindow.__mouth || [];
                return m.length ? Math.max(...m) : -1;
            });
            if (!(peak > 0.3)) fail('avatar: the mouth did not follow the voice (peak ' + peak + ')');
            // V5 A2: a chunk that comes inline ({"pcm": base64}) plays the same way; a stutter inside a reply counts
            // once, fades instead of clicking, and makes the next restart wait longer (0.8 s -> 1.2 s)
            const v5 = await av.page.evaluate(async () => {
                const mk = (ms) => {
                    const n = Math.round(24 * ms), b = new Uint8Array(n * 2);
                    for (let i = 0; i < n; i++) {
                        const v = Math.round(12000 * Math.sin(2 * Math.PI * 220 * i / 24000));
                        b[2 * i] = v & 255; b[2 * i + 1] = (v >> 8) & 255;
                    }
                    let s = '';
                    for (let i = 0; i < b.length; i++) s += String.fromCharCode(b[i]);
                    return btoa(s);
                };
                hushSpeech();
                _pcmTextAt = 0;                                    // not writing: the normal lead (V6 C3)
                await new Promise(r => setTimeout(r, 50));
                const s0 = Object.assign({}, window.__pcmStats);
                await playPcmBase64(mk(200), 24000);
                await new Promise(r => setTimeout(r, 1500));      // 1.0 s lead + 0.2 s of sound + 0.3 s dry
                await playPcmBase64(mk(200), 24000);
                const s1 = Object.assign({}, window.__pcmStats);
                return {chunks: s1.chunks - s0.chunks, underruns: s1.underruns - s0.underruns, resume: s1.resume};
            });
            if (v5.chunks !== 2 || v5.underruns !== 1 || Math.abs(v5.resume - 1.5) > 0.01)
                fail('V5 inline pcm / stutter lead: ' + JSON.stringify(v5));
            // V6 C3: a longer head start while her text is still arriving (the GPU is shared then), the normal one after
            const c3 = await av.page.evaluate(async () => {
                const mk = (ms) => { const b = new Uint8Array(Math.round(24 * ms) * 2); let s = '';
                    for (let i = 0; i < b.length; i++) s += String.fromCharCode(b[i]); return btoa(s); };
                const pure = [_pcmStartLead(200), _pcmStartLead(1400), _pcmStartLead(1600), _pcmStartLead(-1)];
                const saved = [_pcmRate, _pcmLastArrival, _pcmLastDur];   // the next checks must not see this one
                hushSpeech();
                await new Promise(r => setTimeout(r, 1600));      // the queue empty long enough: a new reply
                pcmNoteText();                                     // a text piece just arrived
                await playPcmBase64(mk(100), 24000);
                const writing = window.__pcmStats.startLead;
                hushSpeech();
                await new Promise(r => setTimeout(r, 1600));
                _pcmTextAt = performance.now() - 5000;             // the text ended 5 s ago
                await playPcmBase64(mk(100), 24000);
                const done = window.__pcmStats.startLead;
                hushSpeech();
                [_pcmRate, _pcmLastArrival, _pcmLastDur] = saved;
                return {pure, writing, done};
            });
            if (JSON.stringify(c3.pure) !== '[1.25,1.25,1,1]' || c3.writing !== 1.25 || c3.done !== 1)
                fail('C3 start lead while writing: ' + JSON.stringify(c3));
            // V5 B0: pauses only between sentences. A new piece waits at its start when the voice is behind, so it
            // never runs dry mid-sentence; that wait is not counted as a stutter.
            const b0 = await av.page.evaluate(async () => {
                const mk = (ms) => {
                    const n = Math.round(24 * ms), b = new Uint8Array(n * 2);
                    let s = '';
                    for (let i = 0; i < b.length; i++) s += String.fromCharCode(b[i]);
                    return btoa(s);
                };
                const pure = [_pcmPieceHold(200, 0.96, 1.2), _pcmPieceHold(200, 0.96, 0.9), _pcmPieceHold(5000, 0.96, 1.5),
                              _pcmPieceHold(0, 0.96, 1.5)];
                const out = {pure: pure.map(x => Math.round(x * 100) / 100)};
                for (const rate of [1.3, 0.9]) {
                    hushSpeech();
                    await new Promise(r => setTimeout(r, 50));
                    const u0 = window.__pcmStats.underruns;
                    await playPcmBase64(mk(300), 24000, 40);              // piece 1 (a new reply)
                    _pcmRate = rate;                                      // the voice runs behind (1.3) or ahead (0.9)
                    await playPcmBase64(mk(300), 24000, 200);             // piece 2 arrives while piece 1 is queued
                    out['hold@' + rate] = Math.round(window.__pcmStats.lastHold * 100) / 100;
                    out['stutters@' + rate] = window.__pcmStats.underruns - u0;
                }
                hushSpeech();
                return out;
            });
            // the exact wait depends on how much of piece 1 is still queued (machine speed): only "clearly waits" is checked
            const b0want = {pure: [1.2, 0, 2.5, 0]};
            if (JSON.stringify(b0.pure) !== JSON.stringify(b0want.pure) || b0['stutters@1.3'] !== 0 ||
                b0['hold@0.9'] !== 0 || !(b0['hold@1.3'] > 0.5 && b0['hold@1.3'] <= 2.5))
                fail('B0 sentence holds: ' + JSON.stringify(b0));
            // V4 phase 2: send a message; the stub reply carries [emotion:joy] as an avatar_act before its voice chunk
            await av.page.evaluate(() => {
                window.__joyWhilePlaying = null;
                const orig = window.sendAvatarAct;
                window.sendAvatarAct = (a) => { if (a && a.emotion === 'joy') window.__joyWhilePlaying = _pcmSources.length > 0; return orig(a); };
            });
            // the window's own mini chat (right of the avatar), not the main chat box behind it
            const sideBySide = await av.page.evaluate(() => {
                const a = document.querySelector('.avatar-stage').getBoundingClientRect();
                const c = document.querySelector('.avatar-chat').getBoundingClientRect();
                return c.left >= a.right - 1 && c.width > 250;
            });
            if (!sideBySide) fail('avatar: the mini chat is not on her right');
            await av.page.fill('#avatarChatInput', 'I got the job!');
            await av.page.press('#avatarChatInput', 'Enter');
            await av.page.waitForTimeout(1800);
            const bubbles = await av.page.$$eval('#avatarChatLog .avatar-msg', els => els.map(e => [e.className, e.textContent.trim()]));
            if (bubbles.length !== 2 || !bubbles[0][0].includes('user') || bubbles[1][1] !== 'That is wonderful! Well done.')
                fail('avatar mini chat: ' + JSON.stringify(bubbles));
            const painted = await av.page.evaluate(() => {
                const f = document.getElementById('avatarFrame');
                return [getComputedStyle(f.contentDocument.body).backgroundColor,
                        getComputedStyle(document.querySelector('.settings-modal')).backgroundColor];
            });
            if (painted[0] !== painted[1]) fail('avatar background is not the Settings blue: ' + painted.join(' vs '));
            const joy = await av.page.evaluate(() => window.__joyWhilePlaying);
            if (joy !== true) fail('face tag did not fire with its voice chunk (fired while playing: ' + joy + ')');
            const shownText = await av.page.evaluate(() => document.body.innerText);
            if (/\[emotion/.test(shownText)) fail('face tag text visible in the chat');
            // a click on her head (the renderer calls lucyAvatar.onClick, hooked up by chat.js when she is ready)
            const hooked = await av.page.evaluate(() => {
                const api = document.getElementById('avatarFrame').contentWindow.lucyAvatar;
                if (!api || typeof api.onClick !== 'function') return false;
                api.onClick({region: 'head'});
                return true;
            });
            if (!hooked) fail('avatar: chat.js did not hook the click reaction');
            await av.page.waitForTimeout(300);
            const sends = await av.page.evaluate(() => avatarIsOpen());
            if (!sends) fail('avatar: avatarIsOpen() is false while open');
            // V5 C: Customize = the look editor in place of the mini chat; live preview, undo, save, default per model
            await av.page.click('#lookToggle');
            await av.page.waitForSelector('#lookTabs .look-tab', {timeout: 3000}).catch(() => {});
            const tabs = await av.page.$$eval('#lookTabs .look-tab', els => els.map(e => e.textContent));
            if (JSON.stringify(tabs.slice(0, 4)) !== JSON.stringify(['Hair', 'Face & eyes', 'Clothing', 'Body & extras']))
                fail('look editor tabs: ' + JSON.stringify(tabs));
            if (await av.page.$eval('#avatarLook', e => e.classList.contains('collapsed'))) fail('Customize panel did not open');
            if (await av.page.$eval('#avatarChat', e => e.classList.contains('collapsed'))) fail('the chat panel closed with Customize');
            // round 3: no item pictures yet -> the banner; the renderer makes them, the cards then show pictures
            await av.page.waitForSelector('#lookMakePictures', {timeout: 3000}).catch(() => fail('no "Make item pictures" banner'));
            await av.page.click('#lookMakePictures');
            await av.page.waitForSelector('#lookMakePictures', {state: 'detached', timeout: 8000}).catch(() => {});
            const madeRows = await av.page.evaluate(() => document.getElementById('avatarFrame').contentWindow.__rows.map(r => r.param));
            if (!madeRows.includes('ParamShirtType')) fail('item pictures: the renderer was not asked for the shirt row ' + JSON.stringify(madeRows));
            if (await av.page.$('#lookMakePictures')) fail('item pictures: the banner is still there after making them');
            await av.page.$eval('input[data-id="ParamHairHue"]', el => {
                el.value = '0.8'; el.dispatchEvent(new Event('input')); el.dispatchEvent(new Event('change'));
            });
            await av.page.waitForTimeout(300);
            await av.page.click('#lookTabs .look-tab:nth-child(3)');                    // Clothing
            await av.page.$eval('.look-item-row[data-param="ParamShirtType"]', r => { r.closest('details').open = true; });
            const cards = await av.page.$$eval('.look-item-row[data-param="ParamShirtType"] .look-card-btn',
                els => els.map(b => [b.dataset.value, !!b.querySelector('img'), b.textContent.trim()]));
            if (cards[0][2] !== 'None' || !cards[1][1]) fail('shirt cards: ' + JSON.stringify(cards));
            const lenScanned = await av.page.evaluate(() => document.getElementById('avatarFrame').contentWindow.__rows
                .filter(r => r.param === 'ParamShirtType' && !r.values).length);
            if (lenScanned !== 1) fail('the shirt was not scanned without fixed values (round 4)');
            await av.page.$eval('input[data-tint="ParamShirtType"]', el => {          // the colour icon in the shirt row
                el.dispatchEvent(new Event('focus'));
                el.value = '#ff0000'; el.dispatchEvent(new Event('input')); el.dispatchEvent(new Event('change'));
            });
            await av.page.waitForTimeout(250);
            if (cards.length !== 3 || cards[1][0] !== '10') fail('shirt cards: one per look (None, 10, 20) ' + JSON.stringify(cards));
            // round 5: a combo row (Demon A / B / C): a card turns on exactly one of them, None turns all off
            const combo = await av.page.evaluate(() => {
                for (const id of ['PDA', 'PDB', 'PDC']) { lk.values[id] = 0; lk.base[id] = 0; lk.ranges[id] = {min: 0, max: 1}; }
                const c = {kind: 'combo', id: 'combo:Horns - Demon', item: 'Demon Horns', meshes: ['mA', 'mB'],
                    options: [{value: 'none', empty: true, set: {PDA: 0, PDB: 0, PDC: 0}},
                              {value: 'A', set: {PDA: 1, PDB: 0, PDC: 0}}, {value: 'B', set: {PDA: 0, PDB: 1, PDC: 0}},
                              {value: 'C', set: {PDA: 0, PDB: 0, PDC: 1}}]};
                const row = lookItemRow(c);
                document.body.appendChild(row);
                const labels = [...row.querySelectorAll('.look-card-btn')].map(b => b.textContent.trim());
                row.querySelector('.look-card-btn[data-value="B"]').click();
                const afterB = ['PDA', 'PDB', 'PDC'].map(id => lk.values[id]);
                const checked = row.querySelector('.look-card-btn[aria-checked="true"]').dataset.value;
                row.querySelector('.look-card-btn[data-value="none"]').click();
                const afterNone = ['PDA', 'PDB', 'PDC'].map(id => lk.values[id]);
                row.remove();
                lookUndo(); lookUndo();                                // leave the editor as it was
                return {labels, afterB, checked, afterNone, tint: !!row.querySelector('input[data-tint="combo:Horns - Demon"]')};
            });
            if (JSON.stringify(combo.labels) !== JSON.stringify(['None', 'A', 'B', 'C']) || JSON.stringify(combo.afterB) !== '[0,1,0]'
                || combo.checked !== 'B' || JSON.stringify(combo.afterNone) !== '[0,0,0]' || !combo.tint)
                fail('combo row (Demon A/B/C): ' + JSON.stringify(combo));
            await av.page.click('.look-item-row[data-param="ParamShirtType"] .look-card-btn[data-value="10"]');  // shirt 1
            await av.page.waitForTimeout(300);
            await av.page.click('[data-click="lookUndo"]');                           // undo the shirt
            await av.page.waitForTimeout(300);
            await av.page.click('[data-click="lookSaveAs"]');
            try {
                await av.page.waitForSelector('.lucy-dialog-input', {timeout: 3000});
                await av.page.fill('.lucy-dialog-input', 'Gaming');
                await av.page.press('.lucy-dialog-input', 'Enter');
                await av.page.waitForTimeout(400);
            } catch (e) { fail('look editor: no name dialog for Save as'); }
            await av.page.click('#lookTabs .look-tab:nth-child(5)');                    // the Looks tab
            const lookRows = await av.page.$$eval('#lookList .look-item', els => els.map(e => e.dataset.look));
            if (!lookRows.includes('Rebel')) fail('Looks tab: saved looks list ' + JSON.stringify(lookRows));
            await av.page.selectOption('#lookDefaults select[data-model="lucy-12b"]', 'Rebel');
            await av.page.waitForTimeout(300);
            await av.page.click('#lookTabs .look-tab:nth-child(6)');                    // Avatar: her settings live here now
            if (!(await av.page.$eval('#lookPaneAvatar', e => !e.hidden && !!e.querySelector('[data-idle="follow_cursor"]'))))
                fail('Avatar tab: the behaviour settings are missing');
            await av.page.click('#lookToggle');                                         // saved: closes without asking
            await av.page.waitForTimeout(400);
            if (!(await av.page.$eval('#avatarLook', e => e.classList.contains('collapsed')))) fail('Customize did not collapse');
            await av.page.click('#chatToggle');                                          // the chat collapses to a rail
            await av.page.waitForTimeout(350);
            if (!(await av.page.$eval('#avatarChat', e => e.classList.contains('collapsed')))) fail('Chat did not collapse');
            await av.page.click('#chatToggle');
            await av.page.waitForTimeout(350);
            if (await av.page.$eval('#avatarChat', e => e.classList.contains('collapsed'))) fail('Chat did not open again');
            await av.page.keyboard.press('Escape');
            await av.page.waitForTimeout(500);
            if ((await av.page.$eval('#avatarModal', e => getComputedStyle(e).display)) !== 'none') fail('avatar: Esc did not close it');
            if (await av.page.$eval('#voiceToggle', c => c.checked)) fail('avatar: voice mode still on after closing');
            if ((await av.page.$eval('#avatarFrame', f => f.getAttribute('src'))) !== 'about:blank') fail('avatar: iframe not cleared');
            if ((await av.page.$$eval('#avatarChatLog .avatar-msg', els => els.length)) !== 0) fail('avatar: mini chat not cleared on close');
            av.problems.forEach(p => fail('avatar: ' + p));
            const phone = await open('/', {width: 390, height: 844});
            await phone.page.evaluate(() => openAvatar());     // on a phone the Video button sits in the side drawer
            await phone.page.waitForTimeout(700);
            const box = await phone.page.$eval('.avatar-modal', e => { const r = e.getBoundingClientRect(); return [r.width, r.height]; });
            if (box[0] < 380 || box[1] < 600) fail('avatar on a phone: modal is ' + box.join('x'));
            // V6 A1: a phone asks the renderer for the lighter 2048 px textures
            const phoneSrc = await phone.page.$eval('#avatarFrame', f => f.getAttribute('src'));
            if (phoneSrc !== '/avatar/?tex=2048') fail('avatar on a phone: iframe src ' + phoneSrc + ' (wanted the 2048 textures)');
            // V5 C: on a phone both panels start closed; an open one slides over her, the backdrop closes it
            if (!(await phone.page.$eval('#avatarChat', e => e.classList.contains('collapsed')))) fail('phone: chat open over her at start');
            // V8 G: on a phone the side rails are gone; two buttons and the mic sit under her
            if (await phone.page.isVisible('#chatToggle')) fail('phone: the side rail still shows');
            if (!(await phone.page.isVisible('#avatarHold'))) fail('phone: no talk button');
            await phone.page.click('.avatar-fabs [data-click="toggleAvatarChat"]');
            await phone.page.waitForTimeout(350);
            const over = await phone.page.$eval('#avatarChat', e => getComputedStyle(e).position);
            if (over !== 'absolute') fail('phone: the chat panel does not slide over the avatar (' + over + ')');
            if (!(await phone.page.$eval('#avatarBackdrop', e => e.classList.contains('active')))) fail('phone: no backdrop');
            // V7 C4: the sheet covers only the bottom half; the avatar stage sits in the top half, undimmed
            const half = await phone.page.evaluate(() => {
                const s = document.getElementById('avatarChat').getBoundingClientRect();
                const st = document.querySelector('.avatar-stage').getBoundingClientRect();
                const m = document.querySelector('.avatar-modal').getBoundingClientRect();
                return {sheetTop: (s.top - m.top) / m.height, sheetW: s.width / m.width, stageBottom: st.bottom, sheetTopPx: s.top,
                        stageH: st.height, dim: getComputedStyle(document.getElementById('avatarBackdrop')).backgroundColor};
            });
            if (half.sheetTop < 0.4 || half.sheetW < 0.95 || half.stageBottom > half.sheetTopPx + 2 || half.stageH < 200 || !/0\)$|transparent/.test(half.dim))
                fail('phone: avatar sheet not in the bottom half: ' + JSON.stringify(half));
            await phone.page.screenshot({path: (process.env.LUCY_SHOT_DIR || require('os').tmpdir()) + '/avatar-phone-chat.png'});
            await phone.page.click('#avatarBackdrop', {position: {x: 60, y: 200}});
            await phone.page.waitForTimeout(350);
            if (!(await phone.page.$eval('#avatarChat', e => e.classList.contains('collapsed')))) fail('phone: the backdrop did not close it');
            await phone.page.click('#avatarModal .token-modal-close');
            await phone.page.close();
            await av.page.close();
        }
        const {page, problems} = await open('/');
        const bound = await page.evaluate(() => [document.querySelectorAll('[data-click]').length,
                                                 document.querySelectorAll('[data-boundclick]').length]);
        if (!bound[0] || bound[0] !== bound[1]) fail(`chat: ${bound[1]} of ${bound[0]} controls wired up`);
        await page.click('[data-click="openSettings"]');
        await page.click('[data-click="switchSettingsTab"][data-arg="general"]');
        await page.evaluate(() => switchSettingsTab('chats'));                      // V8 N1: the signed-in devices live in "Chats and sign-ins"
        await page.waitForTimeout(400);
        const rows = await page.$$eval('.auth-session-row', els => els.map(e => e.textContent));
        if (rows.length !== 2 || !rows.some(r => r.includes('this device'))) fail('settings: signed-in devices not shown: ' + JSON.stringify(rows));
        const md = await page.evaluate(() => renderMarkdown('**hi** <img src=x onerror=alert(1)><script>alert(2)</script>'));
        if (/onerror|<script/i.test(md) || !md.includes('<strong>hi</strong>')) fail('chat: renderMarkdown not sanitized: ' + md);
        const inline = await page.evaluate(() => [...document.querySelectorAll('*')]
            .filter(e => [...e.attributes].some(a => /^on/i.test(a.name)))
            .map(e => e.outerHTML.slice(0, 160)));
        inline.forEach(h => fail('chat: element with an inline handler: ' + h));
        // Some app windows have no window.prompt(): the approval PIN must use the in-page dialog.
        await page.evaluate(() => { window.prompt = () => { throw new Error('prompt() is not supported'); };
            window.__pin = fetchWithPin('/api/safety/approvals/test-pin', {method: 'POST'}).then(r => r.status); });
        try {
            await page.waitForSelector('.lucy-dialog-input', {timeout: 3000});
            await page.fill('.lucy-dialog-input', '4821');
            await page.press('.lucy-dialog-input', 'Enter');
            const st = await page.evaluate(() => window.__pin);
            if (st !== 200) fail('PIN dialog: approval answered with HTTP ' + st);
            if (await page.$('.lucy-dialog-backdrop')) fail('PIN dialog: still open after Enter');
        } catch (e) { fail('PIN dialog did not appear: ' + e.message); }
        problems.forEach(p => fail('chat (after clicks): ' + p));
        await page.close();
        // Sign in the way a phone does (2026-11-28: the form arrived with "Origin: null" and was refused).
        const login = await open('/login', {width: 390, height: 844});
        await login.page.fill('input[name="key"]', 'browser-test-key-0123456789abcdef');
        const [resp] = await Promise.all([login.page.waitForNavigation(), login.page.click('button[type="submit"]')]);
        const landed = new URL(login.page.url()).pathname;
        const body = await login.page.content();
        if (landed !== '/' || /Cross-origin request refused/.test(body)) fail(`login form: ended on ${landed}: ${body.slice(0, 120)}`);
        login.problems.forEach(p => fail('login: ' + p));
        await login.page.close();
        const phone = await open('/', {width: 390, height: 844});
        const overflow = await phone.page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
        if (overflow > 1) fail(`chat on a phone screen scrolls sideways by ${overflow}px`);
        await phone.page.close();
    } finally {
        await browser.close();
    }
    if (failures.length) { failures.forEach(f => console.log('FAIL ' + f)); process.exit(1); }
    console.log('browser checks passed');
    process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
