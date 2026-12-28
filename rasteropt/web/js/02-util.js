'use strict';
// Raster Optimizer interface, part 2 of 10: effective settings, API calls, formatting, help badges.
// The parts are classic scripts loaded in order by index.html and share one global scope.

// ── Effective Mode Config Helper ─────────────────────────────────────────────
function effectiveCfg(extra = {}, form = S.form) {
  const f = form;
  const isCog = f.mode === 'cog';
  return {
    ...f,
    tiled: isCog ? true : !!f.compress_tiled,
    blocksize: isCog ? Number(f.blocksize || 512) : Number(f.compress_blocksize || 512),
    overviews: isCog ? !!f.overviews : !!f.compress_overviews,
    resampling: isCog ? (f.resampling || 'AUTO') : (f.compress_resampling || 'AUTO'),
    ovr_resampling: isCog ? (f.resampling || 'AUTO') : (f.compress_resampling || 'AUTO'),
    // With Auto-route the max-error box is hidden: always the documented 1 cm, never a value left
    // over from an earlier raster
    max_z_error: f.auto_route ? (f.quality_mode === 'lossy' ? AUTO_LOSSY_MZE : 0)
      : Math.max(0, Number(f.max_z_error || 0) || 0),
    max_z_error_unit: f.auto_route ? AUTO_LOSSY_UNIT : (f.max_z_error_unit || 'file'),
    ...extra,
  };
}

// ── Per-raster settings ──────────────────────────────────────────────────────
const OWN_KEY = 'ro_own_v1';
function saveOwn() { try { localStorage.setItem(OWN_KEY, JSON.stringify(S.fileOwn)); } catch {} }
function loadOwn() {
  try { const v = JSON.parse(localStorage.getItem(OWN_KEY) || '{}'); S.fileOwn = {};
    for (const [k, own] of Object.entries(v && typeof v === 'object' ? v : {})) {
      S.fileOwn[k] = withMzeUnit(own);
      if (own.max_z_error === '') Object.assign(S.fileOwn[k], { max_z_error: 1, max_z_error_unit: 'cm' });     // closed while it was typed
    } }
  catch { S.fileOwn = {}; }
}
// The batch settings, also while the panel shows one raster's settings.
function batchForm() { return S.edit ? S.batchForm : S.form; }
// The settings one raster (or folder) of the queue is written with.
function formFor(path) {
  const k = fkey(path);
  if (S.edit && k === S.edit) return S.form;
  const own = S.fileOwn[k];
  return own ? { ...batchForm(), ...own } : batchForm();
}
function hasOwn(path) { const k = fkey(path); return !!S.fileOwn[k] || (S.edit === k && Object.keys(ownDiff(S.form, S.batchForm)).length > 0); }
function ownDiff(form, base) {
  const d = {};
  for (const k of PER_FILE_KEYS) if (JSON.stringify(form[k]) !== JSON.stringify(base[k])) d[k] = form[k];
  return d;
}
// While a raster is shown: batch-wide changes go to the batch settings, the rest is the raster's own.
function storeOwn() {
  if (!S.edit) return;
  for (const k of Object.keys(S.form)) if (!PER_FILE_KEYS.includes(k)) S.batchForm[k] = S.form[k];
  const d = ownDiff(S.form, S.batchForm);
  if (Object.keys(d).length) S.fileOwn[S.edit] = d; else delete S.fileOwn[S.edit];
  saveOwn();
}
// Show one raster's settings in the panel (k = its fkey), or the batch settings again (null).
function editRaster(k) {
  if (k === S.edit) k = null;
  if (S.edit) {
    storeOwn();
    const keep = {};
    for (const key of PER_FILE_KEYS) keep[key] = S.batchForm[key];
    S.form = { ...S.form, ...keep };
    S.edit = null; S.batchForm = null;
  }
  if (k) {
    S.batchForm = { ...S.form };
    S.edit = k;
    S.form = { ...S.batchForm, ...(S.fileOwn[k] || {}) };
  }
  markDryRunStale(); syncFormToDom(); renderQueue(); renderEditBar();
}
// The raster's own settings dropped: it follows the batch settings again.
function resetOwn(k) {
  delete S.fileOwn[k]; saveOwn();
  if (S.edit === k) { S.form = { ...S.form, ...Object.fromEntries(PER_FILE_KEYS.map(x => [x, S.batchForm[x]])) }; }
  markDryRunStale(); syncFormToDom(); renderQueue(); renderEditBar();
}
function renderEditBar() {
  const bar = $('#editBar');
  if (!bar) return;
  const x = S.edit && S.files.find(f => fkey(f.path) === S.edit);
  if (!x) { bar.hidden = true; return; }
  bar.hidden = false;
  $('#editName').textContent = baseName(x.path);
  $('#editName').title = x.path;
  $('#btnEditReset').hidden = !S.fileOwn[S.edit];
}
// The setting groups of a run still to start, and the results of those done: kept for this
// browser tab, so a reload during a run still starts the next group when the current one ends.
const PLAN_KEY = 'ro_runplan_v1';
function savePlan() {
  try {
    if (S.runPlan.length || S.chainResults.length || Object.keys(S.runForms).length) {
      sessionStorage.setItem(PLAN_KEY, JSON.stringify({ plan: S.runPlan, chain: S.chainResults, secs: S.chainSecs, forms: S.runForms, est: S.runEst || {} }));
    }
    else sessionStorage.removeItem(PLAN_KEY);
  } catch {}
}
function loadPlan() {
  try {
    const v = JSON.parse(sessionStorage.getItem(PLAN_KEY) || 'null');
    if (v && Array.isArray(v.plan)) {
      S.runPlan = v.plan; S.chainResults = Array.isArray(v.chain) ? v.chain : [];
      S.chainSecs = Number(v.secs) || 0;
      S.runForms = v.forms && typeof v.forms === 'object' ? v.forms : {};
      if (v.est && typeof v.est === 'object') S.runEst = v.est;
    }
  } catch {}
}

// The settings a raster of the current run was started with: changing the panel during the run
// does not change what the queue shows for it (or what it is written with). null when not in a run.
function runFormFor(path) {
  const f = S.runForms[fkey(path)];
  return f && (jobActive() || S.runPlan.length) ? f : null;
}
function planFormFor(path) { return runFormFor(path) || formFor(path); }

// How many rasters the whole run has: the settings groups done before, the one at work and those still to come.
function runTotal(j) {
  const later = S.runPlan.reduce((n, g) => n + (g.count ?? g.files.length), 0);
  const now = Math.max(j?.file_count || 0, jobActive() ? S.groupCount || 0 : 0);           // the engine counts them a moment later
  return Math.max((j?.results || []).length, S.chainResults.length + now + later);
}

// The rasters and folders of the list that lie inside a folder of the list.
function insideFolder(dir, items = S.files) {
  const pre = fkey(dir).replace(/\\+$/, '') + '\\';
  return items.filter(x => fkey(x.path).startsWith(pre)).map(x => x.path);
}

// Queue items grouped by the settings they are written with: one engine batch per group. The settings are copies: a change
// in the panel during the run is for the next run, also for the groups that have not started yet. ``leave_out``: what a
// folder of the group must not write, because it is in the list itself and belongs to another group.
function runGroups(items) {
  const groups = new Map();
  for (const x of items) {
    const fm = formFor(x.path);
    const key = JSON.stringify(PER_FILE_KEYS.map(k => fm[k]));
    if (!groups.has(key)) groups.set(key, { form: { ...fm }, files: [], folders: [] });
    (x.isdir ? groups.get(key).folders : groups.get(key).files).push(x.path);
  }
  const all = [...groups.values()];
  for (const g of all) {
    const own = new Set([...g.files, ...g.folders]);
    g.count = g.files.length + items.filter(x => x.isdir && g.folders.includes(x.path)).reduce((n, d) => n + (d.count || 0), 0);
    g.leave_out = [...new Set(g.folders.flatMap(d => insideFolder(d, items)))].filter(p => !own.has(p));
  }
  return all;
}

// What a group must never write to: the other rasters of the list, and what this and earlier runs wrote from them.
function reservedPaths(g) {
  const mine = new Set(g.files.map(fkey));
  for (const d of g.folders) for (const p of S.files.find(x => x.path === d)?.list || []) mine.add(fkey(p));
  for (const p of g.leave_out || []) mine.delete(fkey(p));
  const listed = S.files.flatMap(x => (x.isdir ? x.list || [] : [x.path]));
  const known = new Set(listed.map(fkey));
  const written = [...Object.values(S.written), ...(S.job?.results || []), ...S.chainResults]
    .filter(r => r.output && r.input && (known.has(fkey(r.input)) || S.chainResults.includes(r)) && !mine.has(fkey(r.input)) && ['OK', 'SKIPPED'].includes(r.status))
    .map(r => r.output);
  return [...new Set([...listed.filter(p => !mine.has(fkey(p))), ...written])];
}

// ── API & Formatting ─────────────────────────────────────────────────────────
async function api(url, body) {
  const opt = { headers: { 'X-Token': TOKEN } };
  if (body !== undefined) {
    opt.method = 'POST';
    opt.headers['Content-Type'] = 'application/json';
    opt.body = JSON.stringify(body);
  }
  const r = await fetch(url, opt);
  const d = await r.json().catch(() => ({}));
  if (!r.ok || d.error) throw new Error(d.error || `HTTP ${r.status}`);
  return d;
}

function fmtBytes(n) {
  if (n == null || !isFinite(n)) return '—';
  const sign = n < 0 ? '-' : '';
  let v = Math.abs(Number(n));
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return sign + (i === 0 ? Math.round(v) : v.toFixed(v >= 100 ? 0 : v >= 10 ? 1 : 2)) + ' ' + u[i];
}

function fmtTime(s) {
  if (s == null || !isFinite(s)) return '—';
  s = Math.max(0, Number(s));
  if (s < 10) return s.toFixed(1) + 's';
  if (s < 60) return Math.round(s) + 's';
  const m = Math.floor(s / 60), r = Math.round(s % 60);
  if (m < 60) return `${m}m ${String(r).padStart(2, '0')}s`;
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m`;
}

// Seconds left, no finer than such an estimate can be: 'About 12 min', 'About 2 h 10 min'. '' when it is not known.
function timeLeft(s) {
  if (s == null || !isFinite(s)) return '';
  let m = Math.round(s / 60);
  if (m < 1) return 'Less than a minute';
  if (m > 20) m = Math.round(m / 5) * 5;
  if (m >= 120) m = Math.round(m / 10) * 10;
  const h = Math.floor(m / 60);
  return `About ${[h && `${h} h`, m % 60 && `${m % 60} min`].filter(Boolean).join(' ')}`;
}

function fmtArea(sqkm) {
  if (sqkm == null || !isFinite(sqkm)) return '—';
  if (sqkm < 0.01) return `${Math.round(sqkm * 1e6).toLocaleString()} m²`;
  if (sqkm < 1) return `${(sqkm * 100).toFixed(2)} ha`;
  return `${sqkm.toFixed(sqkm >= 100 ? 1 : 2)} km²`;
}

function baseName(p) { return String(p || '').split(/[\\/]/).pop() || p; }
function dirName(p) {
  const s = String(p || '').replace(/[\\/]+$/, '');
  const i = Math.max(s.lastIndexOf('\\'), s.lastIndexOf('/'));
  return i > 0 ? s.slice(0, i) : '';
}
function stemName(p) { const b = baseName(p); const i = b.lastIndexOf('.'); return i > 0 ? b.slice(0, i) : b; }

function toast(msg, kind = 'info', action = null) {
  const el = document.createElement('div');
  el.className = 'toast' + (kind === 'err' ? ' err' : '');
  el.innerHTML = (kind === 'err' ? ICON.err : kind === 'ok' ? ICON.ok : ICON.info) + `<div>${esc(msg)}</div>`;
  if (action) {
    const b = document.createElement('button');
    b.className = 'btn sm'; b.textContent = action.label;
    b.onclick = () => { el.remove(); action.fn(); };
    el.appendChild(b);
  }
  $('#toasts').appendChild(el);
  setTimeout(() => el.remove(), kind === 'err' ? 6000 : 3800);
}

function ask(title, bodyHtml, yesLabel = 'OK', danger = false, noLabel = 'Cancel') {
  return new Promise(resolve => {
    const d = $('#ask');
    $('#askTitle').textContent = title;
    $('#askBody').innerHTML = bodyHtml;
    $('#askNo').textContent = noLabel;
    const yes = $('#askYes');
    yes.textContent = yesLabel;
    yes.className = 'btn ' + (danger ? 'danger solid' : 'primary');
    const onClose = () => { d.removeEventListener('close', onClose); resolve(d.returnValue === 'yes'); };
    d.addEventListener('close', onClose);
    d.showModal();
  });
}

// ── Enhanced Geometric ? Parameter Help Badges & Popover ─────────────────────
function enhanceHelpIcons() {
  $$('.phelp').forEach(btn => { btn.innerHTML = QMARK_SVG; });
}

function applyParamHelp(on) {
  S.showHelp = !!on;
  document.body.classList.toggle('no-phelp', !S.showHelp);
  const b = $('#btnParamHelp');
  b.classList.toggle('on', S.showHelp);
  b.setAttribute('aria-pressed', S.showHelp);
  if (!S.showHelp) hideHelpPop();
  try { localStorage.setItem('ro_phelp_v5', S.showHelp ? '1' : '0'); } catch {}
}

let _popAnchor = null;
function showHelpPop(btn) {
  const info = PARAM_HELP[btn.dataset.help];
  if (!info || !S.showHelp) return;
  _popAnchor = btn;
  $('#helpPopTitle').textContent = info.title;
  $('#helpPopBody').textContent = info.body;
  $('#helpPopTip').textContent = info.tip || '';
  const pop = $('#helpPop');
  pop.hidden = false;
  const r = btn.getBoundingClientRect();
  const pw = pop.offsetWidth, ph = pop.offsetHeight;
  let left = r.right + 10;
  if (left + pw > window.innerWidth - 12) left = r.left - pw - 10;
  if (left < 12) left = Math.max(12, Math.min(window.innerWidth - pw - 12, r.left));
  let top = r.top - 10;
  if (top + ph > window.innerHeight - 12) top = window.innerHeight - ph - 12;
  if (top < 60) top = 60;
  pop.style.left = `${Math.round(left)}px`;
  pop.style.top = `${Math.round(top)}px`;
}
function hideHelpPop() { _popAnchor = null; $('#helpPop').hidden = true; }

document.addEventListener('pointerover', e => { const b = e.target.closest('.phelp'); if (b) showHelpPop(b); });
document.addEventListener('pointerout', e => { if (_popAnchor && e.target.closest('.phelp') === _popAnchor) hideHelpPop(); });
document.addEventListener('focusin', e => { const b = e.target.closest('.phelp'); if (b) showHelpPop(b); });
document.addEventListener('focusout', e => { if (_popAnchor && e.target.closest('.phelp') === _popAnchor) hideHelpPop(); });
document.addEventListener('click', e => {
  const b = e.target.closest('.phelp');
  if (b) { e.preventDefault(); e.stopPropagation(); showHelpPop(b); }
  else if (_popAnchor) hideHelpPop();
});
