// Run by tests/test_web_logic.py (node tests/js/auto_route.js). Exit code 1 on a failed check.
// What Auto-route, the 4th-band choice and the presets show and send, against the engine's rules.
const fs = require('fs'), vm = require('vm'), path = require('path');
const W = path.join(__dirname, '..', '..', 'rasteropt', 'web', 'js') + path.sep;
const el = () => ({ hidden: false, textContent: '', title: '', style: {}, dataset: {}, classList: { toggle() {} }, setAttribute() {} });
const ctx = {
  console, localStorage: { getItem: () => null, setItem() {} }, sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  document: { addEventListener() {}, documentElement: { dataset: {} }, querySelector: el, querySelectorAll: () => [] },
  window: { matchMedia: () => ({ matches: false, addEventListener() {} }), addEventListener() {} },
  fetch: () => Promise.resolve({}), setTimeout, clearTimeout,
};
vm.createContext(ctx);
const src = ['01-core', '02-util', '03-nav', '04-form', '05-queue', '06-run'].map(f => fs.readFileSync(W + f + '.js', 'utf8')).join('\n')
  + `;for (const f of ['syncFormToDom','renderQueue','scheduleSaveForm','markDryRunStale','scheduleClipCheck']) globalThis[f] = () => {};
  globalThis.T = { S, PRESETS, effectiveCfg, routedCodecFor, fileIssues, queuePlan, activePreset, applyPreset, switchMode, withMzeUnit, heightUnitNote, fkey };`;
vm.runInContext(src, ctx);
const { S, PRESETS, effectiveCfg, routedCodecFor, fileIssues, queuePlan, activePreset, applyPreset, switchMode, withMzeUnit, heightUnitNote } = ctx.T;
const ok = (c, m) => { if (!c) { console.log('FAIL', m); process.exitCode = 1; } else console.log('ok  ', m); };
const inf = o => ({ ok: true, width: 100, height: 100, bands: 1, dtype: 'Byte', nbits: null, nodata: null, ...o });
const msgs = (i, f) => fileIssues(i, null, { ...S.form, ...f }).map(x => x.msg);
const auto = q => ({ auto_route: true, quality_mode: q });

// 1. the hidden max error never reaches Auto-route
Object.assign(S.form, { max_z_error: 0.5, max_z_error_unit: 'file' });
const sent = effectiveCfg({}, { ...S.form, ...auto('lossy') });
ok(sent.max_z_error === 1 && sent.max_z_error_unit === 'cm', 'Auto-route + Lossy sends 1 cm, not a leftover 0.5');
ok(effectiveCfg({}, { ...S.form, ...auto('lossless') }).max_z_error === 0, 'Auto-route + Lossless sends 0');
const own = effectiveCfg({}, { ...S.form, auto_route: false });
ok(own.max_z_error === 0.5 && own.max_z_error_unit === 'file', 'a codec picked by hand keeps its max error and unit');
Object.assign(S.form, { max_z_error: 0, max_z_error_unit: 'cm' });

// the unit: settings saved before there was one were in the raster's own units
ok(withMzeUnit({ max_z_error: 0.01 }).max_z_error_unit === 'file', 'an old saved 0.01 stays in the raster\'s units');
ok(withMzeUnit({ max_z_error: 1, max_z_error_unit: 'cm' }).max_z_error_unit === 'cm', 'a saved unit is kept');
const dem = (path, unit, unit_metres) => { S.files.push({ path }); S.finfo[ctx.T.fkey(path)] = { ok: true, dtype: 'Float32', unit, unit_metres }; };
const cm = { max_z_error: 1, max_z_error_unit: 'cm' };
dem('a.tif', 'metre', 1); ok(heightUnitNote(cm) === '', 'metres need no note');
dem('b.tif', 'US survey foot', 1200 / 3937); ok(/0\.0328 US survey foot/.test(heightUnitNote(cm)), 'feet: the converted number is shown');
dem('c.tif', null, null); ok(/metres assumed/.test(heightUnitNote(cm)), 'no height unit in a file: it says so');
S.files.length = 0; S.finfo = {};

// 2. the 4th-band choice changes the routed codec, as in the engine
const rgba = inf({ bands: 4, alpha_last: true, alpha_suspect: false });
const rgbx = inf({ bands: 4, alpha_last: false, band4_binary: true }), rgbn = inf({ bands: 4, alpha_last: false, band4_binary: false });
const route = (i, fb, q = 'lossy') => routedCodecFor(i, { ...S.form, ...auto(q), fourth_band: fb });
ok(route(rgba, 'auto') === 'JPEG' && route(rgba, 'data') === 'ZSTD', 'marked alpha: JPEG, or lossless as data');
ok(route(rgbx, 'auto') === 'ZSTD' && route(rgbx, 'alpha') === 'JPEG', 'unmarked 0/255 band: lossless, or JPEG as transparency');
ok(route(rgbn, 'alpha') === 'ZSTD', 'NIR stays lossless even when called transparency');
ok(route(rgbx, 'alpha', 'lossless') === 'ZSTD', 'Lossless is never overruled');
ok(msgs(rgbx, { auto_route: false, compression: 'WEBP', fourth_band: 'alpha' }).every(m => m !== 'Band 4 not alpha'), 'WebP accepts band 4 called transparency');
ok(msgs(rgba, { auto_route: false, compression: 'WEBP', fourth_band: 'data' }).includes('Band 4 not alpha'), 'WebP refuses band 4 called data');

// 3. JPEG over NoData warns with Auto-route as it does with the preset
const rgbNd = inf({ bands: 3, nodata: 0 });
ok(msgs(rgbNd, auto('lossy')).includes('NoData edges'), 'Auto-route to JPEG warns about NoData edges');
ok(!msgs(rgbNd, auto('lossless')).includes('NoData edges'), 'no warning when it is written lossless');
ok(!msgs(inf({ dtype: 'Float32', nodata: -9999 }), auto('lossy')).includes('NoData edges'), 'no JPEG warning on a DEM');

// 4. one preset is active at a time, and it is followed into the other workspace
S.form.mode = 'compress';
applyPreset('thematic'); ok(activePreset() === 'thematic', 'Compress: Thematic stays Thematic');
applyPreset('archive'); ok(activePreset() === 'archive', 'Compress: Max Archive stays Max Archive');
for (const k of Object.keys(PRESETS)) {
  S.form.mode = 'cog'; applyPreset(k); switchMode('compress');
  const want = PRESETS[k].compress;
  ok(activePreset() === k && Object.entries(want).every(([a, b]) => String(S.form[a]) === String(b)), `${k}: Optimize to Compress uses the Compress values`);
}
S.form.mode = 'cog'; applyPreset('archive'); S.form.effort = 'fast'; S.form.zlevel = 4; switchMode('compress');
ok(S.form.zlevel === 4, 'settings changed by hand are not overwritten by a preset');
