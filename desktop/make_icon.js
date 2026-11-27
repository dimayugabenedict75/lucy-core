'use strict';
// Builds assets/logo/lucy_logo.ico from assets/logo/lucy_logo.png (used by the desktop shortcut).
// Run:  npm run icon      (executed by Electron so no extra image library is needed)
const { app, nativeImage } = require('electron');
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..');
const SRC = path.join(ROOT, 'assets', 'logo', 'lucy_logo.png');
const OUT = path.join(ROOT, 'assets', 'logo', 'lucy_logo.ico');
const SIZES = [16, 24, 32, 48, 64, 128, 256];

app.whenReady().then(() => {
  try {
    const src = nativeImage.createFromPath(SRC);
    if (src.isEmpty()) throw new Error('cannot read ' + SRC);
    const pngs = SIZES.map(s => src.resize({ width: s, height: s, quality: 'best' }).toPNG());
    const head = Buffer.alloc(6);
    head.writeUInt16LE(0, 0); head.writeUInt16LE(1, 2); head.writeUInt16LE(SIZES.length, 4);
    let offset = 6 + 16 * SIZES.length;
    const entries = SIZES.map((s, i) => {
      const e = Buffer.alloc(16);
      e.writeUInt8(s >= 256 ? 0 : s, 0); e.writeUInt8(s >= 256 ? 0 : s, 1);
      e.writeUInt8(0, 2); e.writeUInt8(0, 3);
      e.writeUInt16LE(1, 4); e.writeUInt16LE(32, 6);
      e.writeUInt32LE(pngs[i].length, 8); e.writeUInt32LE(offset, 12);
      offset += pngs[i].length;
      return e;
    });
    fs.writeFileSync(OUT, Buffer.concat([head, ...entries, ...pngs]));
    console.log('wrote', OUT);
    app.exit(0);
  } catch (e) {
    console.error('icon build failed:', e.message);
    app.exit(1);
  }
});
