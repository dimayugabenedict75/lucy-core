// V6 A1: the REAL phoneTextures / lighterTextures code from lucy_avatar/web/renderer.js, with a fake fetch.
// node phone_textures.test.js <renderer.js>  -> prints "ok" and exits 0 when every check passes
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
function grab(name) {
  const i = src.search(new RegExp('(async )?function ' + name + '\\('));
  if (i < 0) throw new Error('missing function ' + name);
  let depth = 0;
  for (let k = src.indexOf('{', i); k < src.length; k++) {
    if (src[k] === '{') depth++;
    else if (src[k] === '}') { depth--; if (depth === 0) return src.slice(i, k + 1); }
  }
}
const code = ['phoneTextures', 'lighterTextures'].map(grab).join('\n');
const fails = [];
const check = (ok, what) => { if (!ok) fails.push(what); };
const make = (TEX_SET, answer) => {
  const asked = [];
  const fetch = async (url) => { asked.push(url); return answer ? { ok: true, json: async () => answer } : { ok: false, json: async () => ({}) }; };
  const fn = new Function('TEX_SET', 'fetch', 'log', code + '\nreturn {phoneTextures, lighterTextures};')(TEX_SET, fetch, () => {});
  return { fn, asked };
};
const manifest = { size: 2048, textures: { 'tex/texture_00.png': {}, 'tex/texture_02.png': {} }, small: ['tex/texture_01.png'] };

(async () => {
  // 1) only listed textures are swapped, order kept, Windows slashes understood
  const { fn } = make('2048', manifest);
  const got = fn.phoneTextures(['tex/texture_00.png', 'tex/texture_01.png', 'tex\\texture_02.png'], manifest, '.tex2048');
  check(JSON.stringify(got) === JSON.stringify(['.tex2048/tex/texture_00.png', 'tex/texture_01.png', '.tex2048/tex/texture_02.png']),
        'swap: ' + JSON.stringify(got));
  // 2) a phone page (?tex=2048) rewrites the model's texture list before the engine loads it
  const p = make('2048', manifest);
  const settings = { FileReferences: { Textures: ['tex/texture_00.png', 'tex/texture_01.png'] } };
  await p.fn.lighterTextures('/model/1/', settings);
  check(p.asked[0] === '/model/1/.tex2048/manifest.json', 'manifest url: ' + p.asked[0]);
  check(settings.FileReferences.Textures[0] === '.tex2048/tex/texture_00.png' && settings.FileReferences.Textures[1] === 'tex/texture_01.png',
        'phone list: ' + JSON.stringify(settings.FileReferences.Textures));
  // 3) the PC page never asks and never changes anything
  const pc = make('', manifest);
  const s2 = { FileReferences: { Textures: ['tex/texture_00.png'] } };
  await pc.fn.lighterTextures('/model/1/', s2);
  check(pc.asked.length === 0 && s2.FileReferences.Textures[0] === 'tex/texture_00.png', 'pc page changed textures');
  // 4) no copies yet (404): the full textures stay
  const none = make('2048', null);
  const s3 = { FileReferences: { Textures: ['tex/texture_00.png'] } };
  await none.fn.lighterTextures('/model/1/', s3);
  check(s3.FileReferences.Textures[0] === 'tex/texture_00.png', 'no manifest: textures changed');
  // 5) "__proto__"-style names in a manifest are not treated as listed
  check(fn.phoneTextures(['toString'], { textures: {} }, '.tex2048')[0] === 'toString', 'inherited key swapped');
  if (fails.length) { console.log(fails.join('\n')); process.exit(1); }
  console.log('ok');
})();
