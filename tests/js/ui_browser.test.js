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
