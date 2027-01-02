#!/usr/bin/env node
// V9 K in a real browser (tests/test_dream.py). Usage: node dream.test.js URL. Exit: 0 passed, 1 failed, 3 no browser.
'use strict';
const base = process.argv[2];
let chromium;
try { ({chromium} = require('playwright')); } catch (e) { console.log('SKIP: playwright is not installed'); process.exit(3); }

(async () => {
    let browser;
    try { browser = await chromium.launch(); } catch (e) { console.log('SKIP: no Chromium'); process.exit(3); }
    const errors = [];
    const page = await browser.newPage();
    page.on('pageerror', e => errors.push('page error: ' + e.message));
    const text = (t) => page.waitForFunction(t => document.getElementById('dreamCard').textContent.includes(t), t, {timeout: 30000});
    try {
        await page.goto(base + '/');
        await page.waitForSelector('#dreamPill:not([hidden])');
        if (!(await page.textContent('#dreamPill')).startsWith('2 suggestions')) errors.push('pill: ' + await page.textContent('#dreamPill'));
        await page.click('#dreamPill');
        await text('tea <b>');                                   // shown as text, never as markup
        await page.click('#dreamCard button:text-is("Approve")');
        await text('coffee');
        await page.click('#dreamCard button:text-is("Decline")');
        await text('No suggestions waiting');
        await page.waitForFunction(() => document.getElementById('dreamPill').hidden);
    } catch (e) {
        errors.push(e.message.split('\n').slice(0, 3).join(' '));
    }
    await browser.close();
    if (errors.length) { console.log(errors.join('\n')); process.exit(1); }
    console.log('dream OK');
})();
