// V5 C: the REAL wardrobe code from lucy_avatar/web/renderer.js, run on fake models (no GPU needed).
// node wardrobe_row.test.js <renderer.js>  -> prints "ok" and exits 0 when every check passes
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
function grab(name) {                       // the exact function text from renderer.js
  const i = src.indexOf('function ' + name + '(');
  if (i < 0) throw new Error('missing function ' + name);
  let depth = 0;
  for (let k = src.indexOf('{', i); k < src.length; k++) {
    if (src[k] === '{') depth++;
    else if (src[k] === '}') { depth--; if (depth === 0) return src.slice(i, k + 1); }
  }
}
const code = ['partDrawables', '_visibleMeshes', '_setParamNow', '_drawNow', '_meshRect', '_crop', '_keyValues', 'wardrobeRow'].map(grab).join('\n');
const fails = [];
const check = (ok, what) => { if (!ok) fails.push(what); };

function makeWorld({ withKeyValues }) {
  // meshes: 0 Body (always) | 1 ShirtA | 2 ShirtB | 3 SkinArm (hides with shirt B) | 4 Bow (only moves: never hides)
  // ParamShirtType 0..30: 0 = none, 10 = shirt A, 20 and 30 = shirt B (the same look twice); in between = blends
  // ParamBowSize: bends the bow, no mesh shows or hides
  const ids = ['Body', 'ShirtA', 'ShirtB', 'SkinArm', 'Bow'];
  const values = new Float32Array([10, 0]);
  const drawables = { count: 5, ids, parentPartIndices: new Int32Array([0, 1, 1, 2, 0]), opacities: new Float32Array(5),
    dynamicFlags: new Uint8Array(5), vertexPositions: [new Float32Array([-10, -10, 10, 10]), new Float32Array([-5, 0, 5, 5]),
      new Float32Array([-6, -2, 6, 6]), new Float32Array([8, 0, 9, 1]), new Float32Array([0, 0, 1, 1])] };
  const parameters = { values, ids: ['ParamShirtType', 'ParamBowSize'] };
  if (withKeyValues) parameters.keyValues = [new Float32Array([0, 10, 20, 30]), new Float32Array([0, 1])];
  const clamp01 = (x) => Math.max(0, Math.min(1, x));
  const raw = { parameters, parts: { ids: ['PBody', 'PShirt', 'PSkin'], parentIndices: new Int32Array([-1, 0, 0]) }, drawables,
    update() {
      const v = values[0];
      const a = v <= 10 ? clamp01(v / 10) : clamp01(1 - (v - 10) / 10);
      const b = clamp01((v - 10) / 10);
      drawables.opacities.set([1, a, b, 1 - b, 1]);
      drawables.dynamicFlags.fill(1);
      drawables.vertexPositions[4] = new Float32Array([0, 0, 1 + values[1], 1 + values[1]]);
    } };
  raw.update();
  const M = { raw, params: new Map([['ParamShirtType', { idx: 0, min: 0, max: 30, def: 10 }], ['ParamBowSize', { idx: 1, min: 0, max: 1, def: 0 }]]) };
  const world = { M, values, draws: 0, crops: [] };
  const engine = { gl: { viewport() {}, clearColor() {}, clear() {}, COLOR_BUFFER_BIT: 1, DEPTH_BUFFER_BIT: 2 }, draw() { world.draws++; },
    canvasInfo: { CanvasWidth: 100, CanvasHeight: 100, CanvasOriginX: 50, CanvasOriginY: 50, PixelsPerUnit: 1 },
    place: { cx: 50, cy: 50, scale: 1, rotation: 0 }, dpr: 1 };
  const document = { createElement: () => ({ width: 0, height: 0, getContext: () => ({ drawImage: (...a) => world.crops.push(a.slice(1, 5)) }), toDataURL: () => 'data:image/png;base64,AAAA' }) };
  const Live2DCubismCore = { Utils: { hasIsVisibleBit: (f) => (f & 1) === 1 } };
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v)), num = (v, d) => (Number.isFinite(Number(v)) ? Number(v) : d);
  world.wardrobeRow = new Function('M', 'engine', 'view', 'document', 'Live2DCubismCore', 'clamp', 'num', code + '\nreturn wardrobeRow;')(
    M, engine, {}, document, Live2DCubismCore, clamp, num);
  return world;
}

// 1) the artist's real variant points: one card per look (20 and 30 are the same shirt), "None" first
{
  const w = makeWorld({ withKeyValues: true });
  const r = w.wardrobeRow({ param: 'ParamShirtType', size: 96, skipParts: ['PSkin'] });
  check(r.ok && r.swaps === true, 'shirt swaps items');
  check(JSON.stringify(r.options.map((o) => [o.value, !!o.empty])) === JSON.stringify([[0, true], [10, false], [20, false]]),
        'one card per look, none first: ' + JSON.stringify(r.options.map((o) => [o.value, !!o.empty])));
  check(JSON.stringify(r.meshes.sort()) === JSON.stringify(['ShirtA', 'ShirtB']), 'colour target = the shirt only (no body, no skin): ' + r.meshes);
  check(w.values[0] === 10, 'the worn value is put back: ' + w.values[0]);
  check(w.draws === 2, 'one draw per picture: ' + w.draws);
  check(JSON.stringify(w.crops[0].map(Math.round)) === JSON.stringify([44, 42, 11, 11]), 'crop of shirt A: ' + w.crops[0].map(Math.round));
  const bow = w.wardrobeRow({ param: 'ParamBowSize', size: 96 });
  check(bow.ok && bow.swaps === false, 'a setting that only bends is not an item row');
}
// 2) a Core without keyValues: a fine sample, blends (half-visible) are dropped, still one card per look
{
  const w = makeWorld({ withKeyValues: false });
  const r = w.wardrobeRow({ param: 'ParamShirtType', size: 96, skipParts: ['PSkin'] });
  check(r.ok && r.swaps === true, 'sampled: shirt swaps');
  check(JSON.stringify(r.options.map((o) => [o.value, !!o.empty])) === JSON.stringify([[0, true], [10, false], [20, false]]),
        'sampled: no blend cards, no repeats: ' + JSON.stringify(r.options.map((o) => [o.value, !!o.empty])));
}
// 3) explicit values still work; unknown parameters are refused
{
  const w = makeWorld({ withKeyValues: true });
  const r = w.wardrobeRow({ param: 'ParamShirtType', values: [0, 10, 20], size: 96, skipParts: ['PSkin'] });
  check(r.ok && r.options.length === 3, 'explicit values');
  check(w.wardrobeRow({ param: 'Nope' }).ok === false, 'unknown parameter refused');
}
// ---- round 5: a general fake model --------------------------------------------------------------------------
// parts: [{id, parent}] ; meshes: [{id, part}] ; params: {id: {min, max, def, keys}} ; visible(values) -> Set of mesh ids
function makeModel({ parts, meshes, params, visible }) {
  const pIds = Object.keys(params), values = new Float32Array(pIds.map((k) => params[k].def));
  const drawables = { count: meshes.length, ids: meshes.map((m) => m.id), parentPartIndices: new Int32Array(meshes.map((m) => parts.findIndex((p) => p.id === m.part))),
    opacities: new Float32Array(meshes.length), dynamicFlags: new Uint8Array(meshes.length).fill(1),
    vertexPositions: meshes.map((m, k) => new Float32Array([k, k, k + 1, k + 1])) };
  const raw = { parameters: { values, ids: pIds, keyValues: pIds.map((k) => new Float32Array(params[k].keys)) },
    parts: { ids: parts.map((p) => p.id), parentIndices: new Int32Array(parts.map((p) => parts.findIndex((q) => q.id === p.parent))) }, drawables,
    update() { const named = {}; pIds.forEach((k, i) => { named[k] = values[i]; }); const on = visible(named); drawables.opacities.set(meshes.map((m) => (on.has(m.id) ? 1 : 0))); } };
  raw.update();
  const M = { raw, params: new Map(pIds.map((k, i) => [k, { idx: i, min: params[k].min, max: params[k].max, def: params[k].def }])) };
  const w = { M, values, draws: 0 };
  const engine = { gl: { viewport() {}, clearColor() {}, clear() {}, COLOR_BUFFER_BIT: 1, DEPTH_BUFFER_BIT: 2 }, draw() { w.draws++; },
    canvasInfo: { CanvasWidth: 100, CanvasHeight: 100, CanvasOriginX: 50, CanvasOriginY: 50, PixelsPerUnit: 1 }, place: { cx: 50, cy: 50, scale: 1, rotation: 0 }, dpr: 1 };
  const document = { createElement: () => ({ width: 0, height: 0, getContext: () => ({ drawImage() {} }), toDataURL: () => 'data:image/png;base64,AAAA' }) };
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v)), num = (v, d) => (Number.isFinite(Number(v)) ? Number(v) : d);
  w.row = new Function('M', 'engine', 'view', 'document', 'Live2DCubismCore', 'clamp', 'num', code + '\nreturn wardrobeRow;')(
    M, engine, {}, document, { Utils: { hasIsVisibleBit: (f) => (f & 1) === 1 } }, clamp, num);
  return w;
}
const looks = (r) => JSON.stringify(r.options.map((o) => [o.value, !!o.empty]));
const PARTS = [{ id: 'ROOT', parent: null }, { id: 'SHIRT', parent: 'ROOT' }, { id: 'HOODIE', parent: 'ROOT' }, { id: 'SHOES', parent: 'ROOT' },
  { id: 'STOCKINGS', parent: 'ROOT' }, { id: 'CARDIGAN', parent: 'ROOT' }];
// 4) a hoodie hides the shirt sleeves: the sleeves are not the hoodie; "none" is there; the colour is the hoodie only
{
  const w = makeModel({ parts: PARTS,
    meshes: [{ id: 'ShirtBody', part: 'SHIRT' }, { id: 'ShirtSleeve', part: 'SHIRT' }, { id: 'HoodieBody', part: 'HOODIE' }, { id: 'HoodieZip', part: 'HOODIE' }, { id: 'HoodieHood', part: 'HOODIE' }],
    params: { ParamHoodieType: { min: 0, max: 2, def: 0, keys: [0, 1, 2] } },
    visible: (v) => new Set(['ShirtBody'].concat(v.ParamHoodieType === 0 ? ['ShirtSleeve'] : v.ParamHoodieType === 1 ? ['HoodieBody', 'HoodieZip'] : ['HoodieBody', 'HoodieHood'])) });
  const r = w.row({ param: 'ParamHoodieType', size: 96 });
  check(looks(r) === JSON.stringify([[0, true], [1, false], [2, false]]), 'hoodie: None + two hoodies ' + looks(r));
  check(JSON.stringify(r.meshes.sort()) === JSON.stringify(['HoodieBody', 'HoodieHood', 'HoodieZip']), 'hoodie colour = the hoodie only (not the shirt sleeve): ' + r.meshes);
}
// 5) shoes with no barefoot option; boots hide the stocking feet: three shoes, no fake "none", feet not part of shoes
{
  const w = makeModel({ parts: PARTS,
    meshes: [{ id: 'Sandal', part: 'SHOES' }, { id: 'MaryJane', part: 'SHOES' }, { id: 'Boots', part: 'SHOES' }, { id: 'StockingFoot', part: 'STOCKINGS' }],
    params: { ParamShoeType: { min: 0, max: 2, def: 0, keys: [0, 1, 2] } },
    visible: (v) => new Set(v.ParamShoeType === 0 ? ['Sandal', 'StockingFoot'] : v.ParamShoeType === 1 ? ['MaryJane', 'StockingFoot'] : ['Boots']) });
  const r = w.row({ param: 'ParamShoeType', size: 96 });
  check(looks(r) === JSON.stringify([[0, false], [1, false], [2, false]]), 'shoes: three shoes, no fake none ' + looks(r));
  check(JSON.stringify(r.meshes.sort()) === JSON.stringify(['Boots', 'MaryJane', 'Sandal']), 'shoe colour = shoes only (not the stocking feet): ' + r.meshes);
}
// 6) her current outfit hides the cardigan (a hoodie on top): scanned on the model's defaults it shows up
{
  const w = makeModel({ parts: PARTS,
    meshes: [{ id: 'CardiganA', part: 'CARDIGAN' }, { id: 'CardiganB', part: 'CARDIGAN' }, { id: 'HoodieBody', part: 'HOODIE' }],
    params: { ParamCardiganType: { min: 0, max: 2, def: 0, keys: [0, 1, 2] }, ParamHoodieType: { min: 0, max: 1, def: 0, keys: [0, 1] } },
    visible: (v) => v.ParamHoodieType === 1 ? new Set(['HoodieBody']) : new Set(v.ParamCardiganType === 1 ? ['CardiganA'] : v.ParamCardiganType === 2 ? ['CardiganB'] : []) });
  w.values[1] = 1; w.M.raw.update();                                 // she wears the hoodie now
  const hidden = w.row({ param: 'ParamCardiganType', size: 96 });
  check(hidden.swaps === false, 'under the hoodie the cardigan never changes (the old scan saw nothing)');
  const r = w.row({ param: 'ParamCardiganType', size: 96, base: { ParamHoodieType: 0 } });
  check(r.swaps === true && looks(r) === JSON.stringify([[0, true], [1, false], [2, false]]), 'on the default outfit: None + two cardigans ' + looks(r));
  check(w.values[1] === 1, 'her own outfit is put back after the scan: ' + w.values[1]);
}
if (fails.length) { console.log('FAIL ' + fails.join('; ')); process.exit(1); }
console.log('ok');
