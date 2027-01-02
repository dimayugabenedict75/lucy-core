#!/usr/bin/env node
// V9 N: two real browser pages on one real server. Served by tests/test_live_sync_browser.py.
// Usage: node tests/js/live_sync.test.js http://127.0.0.1:PORT FLAG_DIR
// Exit codes: 0 passed, 1 failed, 3 no browser available (pytest skips).
'use strict';
const fs = require('fs');
const path = require('path');
const [base, flags] = process.argv.slice(2);
let chromium;
try { ({chromium} = require('playwright')); } catch (e) { console.log('SKIP: playwright is not installed'); process.exit(3); }

(async () => {
    let browser;
    try { browser = await chromium.launch(); } catch (e) { console.log('SKIP: no Chromium (npx playwright install chromium)'); process.exit(3); }
    const errors = [];
    const t0 = Date.now();
    const step = (s) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1)}s] ${s}`);
    const context = await browser.newContext();
    async function open() {
        const page = await context.newPage();
        page.on('pageerror', e => errors.push('page error: ' + e.message));
        await page.goto(base + '/');
        await page.waitForSelector('#liveDot.live');
        return page;
    }
    const replies = (p) => p.$$eval('#chatContainer .message-row:not(.user-message) .message-bubble, #chatContainer .message-row:not(.user-message) .message',
        els => els.map(e => e.textContent.trim()).filter(Boolean));
    const shows = (p, text) => p.waitForFunction(t => document.getElementById('chatContainer').textContent.includes(t), text, {timeout: 30000})
        .catch(async () => { throw new Error(`never showed "${text}"; the chat says: ` + (await p.$eval('#chatContainer', e => e.textContent.replace(/\s+/g, ' ').slice(-300)))); });
    const count = (p, text) => p.evaluate(t => document.getElementById('chatContainer').textContent.split(t).length - 1, text);
    const button = (p) => p.$eval('#sendButton', e => e.getAttribute('aria-label'));
    const release = (name) => fs.writeFileSync(path.join(flags, name), 'go');
    const check = (ok, what) => { if (!ok) errors.push(what); };

    try {
        step('start');
        // 1. a second screen joins in the middle and sees it live
        const a = await open();
        await a.fill('#messageInput', 'task-one');
        await a.click('#sendButton');
        await shows(a, 'alpha-task-one');
        const b = await open();
        // the chat is slow to load and a sync event arrives meanwhile: the live reply must survive the load
        await b.route('**/api/sessions/*', async r => { await new Promise(done => setTimeout(done, 400)); await r.continue(); }, {times: 1});
        await b.click('.history-item');
        await b.evaluate(() => followTurn(currentSessionId));
        await b.waitForTimeout(900);
        await shows(b, 'alpha-task-one');
        check(await button(b) === 'Stop', 'the joining screen should offer Stop, got ' + await button(b));
        release('task-one');
        await shows(a, 'omega-task-one');
        await shows(b, 'omega-task-one');
        await a.waitForTimeout(600);
        for (const [name, p] of [['sender', a], ['viewer', b]]) {
            check(await count(p, 'alpha-task-one') === 1, `${name}: the reply is shown ${await count(p, 'alpha-task-one')} times`);
            check(await button(p) === 'Send', `${name}: still busy after the reply`);
        }

        step('two');
        // 2. a screen that is already open follows a message sent elsewhere
        await a.fill('#messageInput', 'task-two');
        await a.click('#sendButton');
        await shows(b, 'alpha-task-two');
        step('three');
        // 3. the sender is closed; the other screen stops her
        await a.close();
        await b.click('#sendButton');
        await shows(b, '(stopped)');
        await b.waitForTimeout(600);
        check(await count(b, 'alpha-task-two') === 1, 'stop: the partial reply is shown ' + await count(b, 'alpha-task-two') + ' times');
        check(await button(b) === 'Send', 'stop: still busy');

        step('four');
        // 4. the sender switches away and back while she works
        await b.fill('#messageInput', 'task-three');
        await b.click('#sendButton');
        await shows(b, 'alpha-task-three');
        await b.evaluate(() => newSession());
        check(await button(b) === 'Send', 'a new chat should not look busy');
        await b.click('.history-item');
        await shows(b, 'alpha-task-three');
        release('task-three');
        await shows(b, 'omega-task-three');
        await b.waitForTimeout(600);
        check(await count(b, 'omega-task-three') === 1, 'switch back: shown twice');
        check(await count(b, 'alpha-task-two') === 1, 'history: task two shown ' + await count(b, 'alpha-task-two') + ' times');

        step('five');
        // 5. Stop on the sender itself: one copy
        await b.fill('#messageInput', 'task-four');
        await b.click('#sendButton');
        await shows(b, 'alpha-task-four');
        await b.click('#sendButton');
        await b.waitForTimeout(1200);
        check(await count(b, 'alpha-task-four') === 1, 'own stop: shown ' + await count(b, 'alpha-task-four') + ' times');
    } catch (e) {
        errors.push(e.message.split('\n').slice(0, 3).join(' '));
    }
    step('closing');
    await browser.close();
    step('closed');
    if (errors.length) { console.log(errors.join('\n')); process.exit(1); }
    console.log('live sync OK');
})();
