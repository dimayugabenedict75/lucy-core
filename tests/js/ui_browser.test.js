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
        // D1: pinned chat first, Rename (in-page dialog, Electron has no prompt()), Pin; D3 tool rule; D4 audit; import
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
            const bubbles = await av.page.$$eval('#avatarChatLog .avatar-msg', els => els.map(e => [e.className, e.textContent]));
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
        await page.waitForTimeout(400);
        const rows = await page.$$eval('.auth-session-row', els => els.map(e => e.textContent));
        if (rows.length !== 2 || !rows.some(r => r.includes('this device'))) fail('settings: signed-in devices not shown: ' + JSON.stringify(rows));
        const md = await page.evaluate(() => renderMarkdown('**hi** <img src=x onerror=alert(1)><script>alert(2)</script>'));
        if (/onerror|<script/i.test(md) || !md.includes('<strong>hi</strong>')) fail('chat: renderMarkdown not sanitized: ' + md);
        const inline = await page.evaluate(() => [...document.querySelectorAll('*')]
            .filter(e => [...e.attributes].some(a => /^on/i.test(a.name)))
            .map(e => e.outerHTML.slice(0, 160)));
        inline.forEach(h => fail('chat: element with an inline handler: ' + h));
        // The desktop app (Electron) has no window.prompt(): the approval PIN must use the in-page dialog.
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
