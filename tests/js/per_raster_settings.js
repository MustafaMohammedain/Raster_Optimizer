// Run by tests/test_web_logic.py (node tests/js/per_raster_settings.js). Exit code 1 on a failed check.
// Exercise the per-raster settings logic (01-core + 02-util) with stand-ins for the page.
const fs = require('fs'), vm = require('vm');
const W = require('path').join(__dirname, '..', '..', 'rasteropt', 'web', 'js') + require('path').sep;
const store = {};
const el = () => ({ hidden: false, textContent: '', title: '', style: {}, classList: { toggle() {} }, setAttribute() {} });
const ctx = {
  console, localStorage: { getItem: k => store[k] ?? null, setItem: (k, v) => { store[k] = v; } },
  document: { addEventListener() {}, documentElement: { dataset: {} }, querySelector: () => el() },
  window: { matchMedia: () => ({ matches: false, addEventListener() {} }), addEventListener() {} },
  fetch: () => Promise.resolve({}), setTimeout, clearTimeout, TOKEN: 'x',
};
vm.createContext(ctx);
// classic scripts share one scope: concatenate them into one script
let src = fs.readFileSync(W + '01-core.js', 'utf8') + '\n' + fs.readFileSync(W + '02-util.js', 'utf8');
src += `
let calls = [];
const __realQ = $; 


function markDryRunStale() { calls.push('stale'); }
function syncFormToDom() { calls.push('sync'); }
function renderQueue() { calls.push('queue'); }

function jobActive() { return !!globalThis.__running; }
globalThis.T = { S, PER_FILE_KEYS, formFor, runFormFor, planFormFor, editRaster, storeOwn, resetOwn, runGroups, hasOwn, batchForm, calls, loadOwn, effectiveCfg };
`;
ctx.__el = el;
vm.runInContext(src, ctx);
const { S, formFor, runFormFor, planFormFor, editRaster, storeOwn, resetOwn, runGroups, hasOwn, batchForm, loadOwn, effectiveCfg } = ctx.T;
const ok = (c, m) => { if (!c) { console.log('FAIL', m); process.exitCode = 1; } else console.log('ok  ', m); };
const fkey = p => String(p || '').toLowerCase().replace(/\//g, '\\');
S.files = [{ path: 'C:/a/dem.tif' }, { path: 'C:/a/ortho.tif' }, { path: 'C:/a/dir', isdir: true }];
S.form.compression = 'ZSTD'; S.form.output_folder = 'D:/out';
// 1. edit one raster: its own settings, batch untouched
editRaster(fkey('C:/a/dem.tif'));
S.form.compression = 'LERC_DEFLATE'; S.form.max_z_error = 0.01; S.form.output_folder = 'D:/out2';  // codec own, folder batch-wide
storeOwn();
ok(formFor('C:/a/dem.tif').compression === 'LERC_DEFLATE', 'edited raster gets its own codec');
ok(formFor('C:/a/ortho.tif').compression === 'ZSTD', 'other rasters keep the batch codec');
ok(batchForm().output_folder === 'D:/out2', 'output folder changed while editing is batch-wide');
ok(hasOwn('C:/a/dem.tif') && !hasOwn('C:/a/ortho.tif'), 'own marker only on the edited raster');
// 2. back to batch settings: form shows batch codec, own kept
editRaster(null);
ok(S.form.compression === 'ZSTD' && S.edit === null, 'Done shows the batch settings again');
ok(S.form.output_folder === 'D:/out2', 'batch-wide change kept after leaving');
ok(formFor('C:/a/dem.tif').max_z_error === 0.01, 'own settings remembered');
// 3. a batch change reaches rasters without own settings, and own keys still win
S.form.effort = 'max';
ok(formFor('C:/a/ortho.tif').effort === 'max' && formFor('C:/a/dem.tif').effort === 'max', 'batch change applies where not overridden');
// 4. groups: two settings -> two batches; folder joins the batch group
const g = runGroups(S.files);
ok(g.length === 2, 'two settings groups');
const big = g.find(x => x.files.includes('C:/a/ortho.tif'));
ok(big && big.folders.includes('C:/a/dir'), 'folder grouped with the batch settings');
const cfg = effectiveCfg({ input_files: g[0].files }, g[0].form);
ok(cfg.compression === g[0].form.compression && cfg.input_files.length === 1, 'cfg built from the group form');
// 5. persistence and reset
const saved = JSON.parse(store['ro_own_v1']);
ok(saved[fkey('C:/a/dem.tif')].compression === 'LERC_DEFLATE', 'own settings saved in the browser');
S.fileOwn = {}; loadOwn();
ok(formFor('C:/a/dem.tif').compression === 'LERC_DEFLATE', 'own settings restored after reload');
resetOwn(fkey('C:/a/dem.tif'));
ok(formFor('C:/a/dem.tif').compression === 'ZSTD' && runGroups(S.files).length === 1, 'reset: follows batch again, one group');
// 6. editing a raster then resetting while still editing
editRaster(fkey('C:/a/ortho.tif')); S.form.compression = 'JPEG'; storeOwn();
resetOwn(fkey('C:/a/ortho.tif'));
ok(S.form.compression === 'ZSTD', 'reset while editing shows batch values');
editRaster(fkey('C:/a/ortho.tif'));   // same row again = leave
ok(S.edit === null, 'clicking the edited row again goes back to batch');
// 7. a running raster keeps the plan it was started with while the panel changes
S.runForms = { [fkey('C:/a/ortho.tif')]: { ...formFor('C:/a/ortho.tif') } };
ctx.__running = true;
const before = planFormFor('C:/a/ortho.tif').compression;
S.form.compression = 'DEFLATE';
ok(planFormFor('C:/a/ortho.tif').compression === before && formFor('C:/a/ortho.tif').compression === 'DEFLATE',
   'panel change during a run leaves the running raster\'s plan alone');
ctx.__running = false; S.runPlan = [];
ok(runFormFor('C:/a/ortho.tif') === null && planFormFor('C:/a/ortho.tif').compression === 'DEFLATE', 'after the run the plan follows the panel again');
