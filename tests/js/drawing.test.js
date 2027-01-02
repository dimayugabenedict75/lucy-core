#!/usr/bin/env node
// V9 I in a real browser against a real server (tests/test_drawing.py). Usage: node drawing.test.js URL FLAG_DIR
// Exit codes: 0 passed, 1 failed, 3 no browser available.
'use strict';
const fs = require('fs');
const path = require('path');
const [base, flags] = process.argv.slice(2);
let chromium;
try { ({chromium} = require('playwright')); } catch (e) { console.log('SKIP: playwright is not installed'); process.exit(3); }

(async () => {
    let browser;
    try { browser = await chromium.launch(); } catch (e) { console.log('SKIP: no Chromium'); process.exit(3); }
    const errors = [];
    const check = (ok, what) => { if (!ok) errors.push(what); };
    const page = await browser.newPage({acceptDownloads: true});
    page.on('pageerror', e => errors.push('page error: ' + e.message));
    page.on('dialog', d => { errors.push('a script ran'); d.dismiss(); });
    const shapes = () => page.$$eval('.lucy-drawing svg rect, .lucy-drawing svg circle, .lucy-drawing svg path, .lucy-drawing svg text', e => e.length);
    const until = (n) => page.waitForFunction(n => document.querySelectorAll('.lucy-drawing svg rect, .lucy-drawing svg circle, .lucy-drawing svg path, .lucy-drawing svg text').length >= n, n, {timeout: 30000});
    try {
        await page.goto(base + '/');
        await page.waitForSelector('#liveDot.live');
        await page.fill('#messageInput', 'draw it');
        await page.click('#sendButton');
        await until(1);
        check(await shapes() === 1, 'a half-written shape was drawn: ' + await shapes());
        await page.$eval('.lucy-drawing', n => { n.dataset.same = '1'; });
        fs.writeFileSync(path.join(flags, 'go'), 'go');
        await until(3);
        await page.waitForFunction(() => document.getElementById('sendButton').getAttribute('aria-label') === 'Send', null, {timeout: 30000});
        check(await shapes() === 3, 'shapes: ' + await shapes());
        check(await page.$eval('.lucy-drawing', n => n.dataset.same === '1'), 'the canvas was rebuilt while she wrote');
        const html = await page.$eval('.lucy-drawing svg', s => s.outerHTML);
        for (const bad of ['script', 'foreignObject', '<image', 'onload', 'href', 'evil', 'style'])
            check(!html.includes(bad), 'unsafe content kept: ' + bad);
        check(await page.$eval('.lucy-drawing svg text', t => t.textContent) === 'Tom & <sea>', 'text is wrong');
        check(/url\(#ld\d+-sky\)/.test(html) && /id="ld\d+-sky"/.test(html), 'the gradient link is broken');
        for (const [label, name] of [['SVG', 'drawing.svg'], ['PNG', 'drawing.png']]) {
            const [file] = await Promise.all([page.waitForEvent('download', {timeout: 15000}),
                                              page.click(`.lucy-drawing button:text-is("${label}")`)]);
            check(file.suggestedFilename() === name, 'download name ' + file.suggestedFilename());
            check(fs.statSync(await file.path()).size > 100, name + ' is empty');
        }
        await page.click('.lucy-drawing button:text-is("Hide")');
        check(!(await page.isVisible('.lucy-drawing svg')), 'Hide did not hide it');
        await page.reload();
        await page.waitForSelector('#liveDot.live');
        await page.click('.history-item');
        await until(3);
        check(await shapes() === 3, 'after a reload: ' + await shapes());
    } catch (e) {
        errors.push(e.message.split('\n').slice(0, 3).join(' '));
    }
    await browser.close();
    if (errors.length) { console.log(errors.join('\n')); process.exit(1); }
    console.log('drawing OK');
})();
