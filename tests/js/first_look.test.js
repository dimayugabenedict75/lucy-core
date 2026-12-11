// V6 D1: the REAL tintTargets / applyPreload / waitForLook from lucy_avatar/web/renderer.js with a fake engine.
// node first_look.test.js <renderer.js>  -> prints "ok" and exits 0 when every check passes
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
const code = ['tintTargets', 'applyPreload', 'waitForLook', 'withFloor'].map(grab).join('\n');
const fails = [];
const check = (ok, what) => { if (!ok) fails.push(what); };

function make(awaitLook) {
  const calls = [];
  const harness = new Function('AWAIT_LOOK', 'calls', `
    let M = null, PRELOAD = null, lookWaiters = [], lookFloor = null;
    const marks = [];
    function mark(n) { marks.push(n); }
    const LOOK_WAIT_MS = 150;
    const S = { persist: { Old: 1 }, managed: new Set() };
    const engine = { tintMeshes: (o) => { calls.push(o); return (o.exact || []).length + (o.indices || []).length; } };
    function partDrawables(parts) { return parts.map((p, i) => 100 + i); }
    function log() {}
    ${code}
    return { S, applyPreload, waitForLook, withFloor, marks, setM: (m) => { M = m; },
             hand: (look) => { PRELOAD = look; lookWaiters.splice(0).forEach((f) => f()); } };`);
  return Object.assign(harness(awaitLook, calls), { calls });
}

(async () => {
  const look = { name: 'Cafe date', values: { ParamShirtType: 2, ParamHairHue: 0.8 },
                 tints: [{ targets: ['ArtMesh12', 'ArtMesh13'], rgba: [0.9, 0.2, 0.3, 1] },
                         { targets: ['part:HOODIE'], rgba: [0.1, 0.1, 0.1, 1] }] };
  // 1) the model waits for the look (it arrives after 50 ms, well before the 150 ms limit)
  const a = make(true);
  const t0 = Date.now();
  setTimeout(() => a.hand(look), 50);
  await a.waitForLook();
  const waited = Date.now() - t0;
  check(waited >= 40 && waited < 140, 'waited ' + waited + ' ms for the hand-over');
  // 2) applied: values persisted + managed, meshes and parts coloured
  a.setM({});
  a.applyPreload();
  check(a.S.persist.ParamShirtType === 2 && a.S.persist.ParamHairHue === 0.8 && a.S.persist.Old === 1, 'persist ' + JSON.stringify(a.S.persist));
  check(a.S.managed.has('ParamShirtType') && a.S.managed.has('ParamHairHue'), 'managed');
  check(a.calls.length === 2, 'tint calls ' + a.calls.length);
  const [m0, m1] = [a.calls[0] || {}, a.calls[1] || {}];
  check(JSON.stringify(m0.exact) === '["ArtMesh12","ArtMesh13"]' && (m0.rgba || [])[0] === 0.9, 'mesh tint ' + JSON.stringify(m0));
  check((m1.exact || [1]).length === 0 && JSON.stringify(m1.indices) === '[100]', 'part tint ' + JSON.stringify(m1));
  // 3) never stuck: no hand-over -> shown after the limit
  const b = make(true);
  const t1 = Date.now();
  await b.waitForLook();
  const gave = Date.now() - t1;
  check(gave >= 130 && gave < 600, 'gave up after ' + gave + ' ms');
  // 4) no look asked for: no wait at all; nothing to apply without a model or a look
  const c = make(false);
  const t2 = Date.now();
  await c.waitForLook();
  check(Date.now() - t2 < 30, 'waited without ?look=1');
  c.applyPreload();
  check(c.calls.length === 0, 'applied without a model');
  // 5) the floor (session 8 video): an empty value list from the bridge right after she appears does not take her
  //    look off; the first real look from the bridge ends the floor, so later changes clear normally
  const f1 = a.withFloor({});
  check(f1.ParamShirtType === 2 && f1.ParamHairHue === 0.8, 'empty bridge values took the look off: ' + JSON.stringify(f1));
  check(a.marks.includes('empty_values_after_look'), 'empty values not marked');
  const f2 = a.withFloor({ ParamShirtType: 4 });
  check(JSON.stringify(f2) === '{"ParamShirtType":4}', 'a real look from the bridge: ' + JSON.stringify(f2));
  check(JSON.stringify(a.withFloor({})) === '{}', 'the floor did not end: a later clear must clear');
  if (fails.length) { console.log(fails.join('\n')); process.exit(1); }
  console.log('ok');
})();
