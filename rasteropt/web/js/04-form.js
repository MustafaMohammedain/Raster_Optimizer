'use strict';
// Raster Optimizer interface, part 4 of 10: the settings form, presets, sample dry-run, disk budget, clip check.
// The parts are classic scripts loaded in order by index.html and share one global scope.

// ── Form, Presets, Settings Dot, Whispers & Preview ──────────────────────────
let _saveTimer = null;
function scheduleSaveForm() {
  storeOwn();                       // a raster's own settings are kept in the page, not saved as the batch's
  clearTimeout(_saveTimer);
  _saveTimer = setTimeout(() => api('/api/settings', { form: batchForm() }).catch(() => {}), 350);
}

function markDryRunStale() {
  if (S.dryRun) S.dryStale = true;
  scheduleEstimate();
}

// The raster as the engine sees it after the "4th band" choice (rasteropt/verify.py apply_fourth_band).
function withFourthBand(inf, choice) {
  if (!inf || !inf.ok || inf.bands !== 4 || inf.dtype !== 'Byte') return inf;
  if (choice === 'data' && inf.alpha_last) return { ...inf, alpha_last: false, alpha_suspect: false };
  if (choice === 'alpha' && !inf.alpha_last) return { ...inf, alpha_last: true, alpha_suspect: inf.band4_binary === false };
  return inf;
}

// Same rule as the engine (rasteropt/common.py route_codec): a 4th band is
// only transparency when it is marked as alpha - RGB + NIR stays lossless.
function routedCodecFor(inf, form = S.form) {
  if (!inf || !inf.ok) return null;
  inf = withFourthBand(inf, form.fourth_band);
  const zstdOk = !S.engine || !!S.engine.zstd;
  if (inf.has_color_table || inf.nbits === 1) return 'DEFLATE';
  // DEMs: LERC within 1 cm when Lossy is chosen, otherwise lossless (same rule as common.route_codec)
  if (['Float16', 'Float32', 'Float64'].includes(inf.dtype)) return (form.quality_mode === 'lossy' && LERC_DTYPES.has(inf.dtype)) ? 'LERC_DEFLATE' : (zstdOk ? 'ZSTD' : 'DEFLATE');
  if (form.quality_mode !== 'lossless' && inf.dtype === 'Byte'
      && (inf.bands === 3 || (inf.bands === 4 && inf.alpha_last && !inf.alpha_suspect))) return 'JPEG';
  return zstdOk ? 'ZSTD' : 'DEFLATE';
}

function updateSettingsDot() {
  const f = S.form;
  const mod = (
    !f.multithread ||
    String(f.files_at_once) !== 'auto' ||
    Number(f.cache_mb || 0) !== 0 ||
    !!f.sparse_tiles ||
    !!f.keep_smaller ||
    String(f.bigtiff) !== 'IF_SAFER' ||
    String(f.notify) !== 'both'
  );
  $('#settingsDot').hidden = !mod;
}

function paintRange(el) {
  const lo = Number(el.min || 0), hi = Number(el.max || 100), v = Number(el.value);
  el.style.setProperty('--p', (hi > lo ? Math.max(0, Math.min(100, (v - lo) / (hi - lo) * 100)) : 0) + '%');
}
document.addEventListener('input', e => { if (e.target instanceof HTMLInputElement && e.target.type === 'range') paintRange(e.target); });

function lercSupported(comp, isCog, eng) {
  if (!eng) return true;
  if (isCog) {
    if (comp === 'LERC') return !!(eng.cog_lerc ?? (eng.cog && eng.lerc));
    if (comp === 'LERC_DEFLATE') return !!(eng.cog_lerc_deflate ?? (eng.cog && eng.lerc));
    if (comp === 'LERC_ZSTD') return !!(eng.cog_lerc_zstd ?? (eng.cog && eng.lerc && eng.zstd));
  } else {
    if (comp === 'LERC') return !!eng.lerc;
    if (comp === 'LERC_DEFLATE') return !!(eng.lerc_deflate ?? eng.lerc);
    if (comp === 'LERC_ZSTD') return !!(eng.lerc_zstd ?? (eng.lerc && eng.zstd));
  }
  return false;
}

function syncFormToDom() {
  const f = S.form;
  const setSeg = (sel, val) => $$(sel + ' button').forEach(b => b.classList.toggle('on', String(b.dataset.v) === String(val)));
  // the Lossless / Lossy switch follows the chosen codec; with Auto-route it is the user's own choice
  if (!f.auto_route && f.type_chosen) f.quality_mode = qualityOf(f.compression, f.max_z_error);
  setSeg('#segQual', (f.type_chosen || f.auto_route) ? (f.quality_mode || 'lossless') : '');
  setSeg('#segComp', f.compression);
  setSeg('#segEffort', f.effort);

  $$('[data-k]').forEach(el => {
    const k = el.dataset.k;
    if (!(k in f)) return;
    if (el.type === 'checkbox') el.checked = !!f[k];
    else if (el.type === 'number' && el === document.activeElement && (f[k] === '' || Number(el.value) === Number(f[k]))) return;      // being typed: "1.0" on the way to "1.05"
    else if (el.value !== String(f[k] ?? '')) el.value = String(f[k] ?? '');
  });

  $('#zlevelVal').textContent = f.zlevel;
  $('#zstdVal').textContent = f.zstd_level;
  $('#jqVal').textContent = f.jpeg_quality;
  $('#lblQuality').textContent = f.compression === 'WEBP' ? 'WebP quality' : 'JPEG quality';
  $$('#zlevelChips button').forEach(b => b.classList.toggle('on', Number(b.dataset.val) === Number(f.zlevel)));
  $$('#zstdChips button').forEach(b => b.classList.toggle('on', Number(b.dataset.val) === Number(f.zstd_level)));
  $$('#jqChips button').forEach(b => b.classList.toggle('on', Number(b.dataset.val) === Number(f.jpeg_quality)));
  const mzeNum = Number(f.max_z_error || 0);
  $$('#mzeChips button').forEach((b, i) => {
    b.dataset.val = b.textContent = (f.max_z_error_unit === 'cm' ? [0, 0.1, 1, 10] : [0, 0.001, 0.01, 0.1])[i];
    b.classList.toggle('on', Number(b.dataset.val) === mzeNum);
  });
  $$('input[type="range"]').forEach(paintRange);
  syncChoiceAria();

  renderFormVisibility();
  updateSettingsDot();
  renderWhispers();
  renderNamePreview();
  renderOptPreview();
  renderPresetState();
  renderDiskBudget();
  renderRunState();
  renderTelemetry();
}

// What the max error means in the float rasters of the queue: their height unit comes from the file.
function heightUnitNote(f) {
  const infs = S.files.map(x => !x.isdir && S.finfo[fkey(x.path)]).filter(i => i && i.ok && /^Float/.test(i.dtype || ''));
  if (!infs.length) return '';
  const known = [...new Map(infs.filter(i => i.unit_metres).map(i => [i.unit, i.unit_metres]))];
  if (f.max_z_error_unit !== 'cm') return known.length === 1 && infs.every(i => i.unit_metres) ? `. In these files: ${known[0][0]}` : '';
  const parts = known.filter(([, m]) => m !== 1).map(([name, m]) => `${Number((f.max_z_error / 100 / m).toPrecision(3))} ${name}`);
  if (infs.some(i => !i.unit_metres)) parts.push('metres assumed where the file names no height unit');
  return parts.length ? '. In these files: ' + parts.join('; ') : '';
}

function renderFormVisibility() {
  const f = S.form;
  const isCog = f.mode === 'cog';
  const comp = f.compression;
  const isLossy = LOSSY.has(comp);
  const isLerc = LERC.has(comp);
  const auto = !!f.auto_route;

  const eng = S.engine;
  // a codec is off when this GDAL cannot write it, or when it cannot write any of the rasters
  // the panel is for (e.g. JPEG / WebP on a Float32 DSM); "partly" when only some of them
  const engOk = v => !eng || ({
    ZSTD: !!eng.zstd, WEBP: !!(isCog ? eng.cog_webp : eng.webp),
    LERC: lercSupported('LERC', isCog, eng), LERC_DEFLATE: lercSupported('LERC_DEFLATE', isCog, eng),
    LERC_ZSTD: lercSupported('LERC_ZSTD', isCog, eng),
  }[v] ?? true);
  const targets = codecTargets();
  $$('#segComp button').forEach(b => {
    const v = b.dataset.v;
    if (b.dataset.tip === undefined) b.dataset.tip = b.title || '';
    const bad = targets.filter(t => !codecFits(v, t.path, t.inf));
    const none = targets.length > 0 && bad.length === targets.length;
    b.disabled = !engOk(v) || none;
    b.classList.toggle('partly', bad.length > 0 && !none);
    const dt = [...new Set(bad.map(t => t.inf.dtype + (t.inf.has_color_table ? ' palette' : '')))].join(', ');
    b.title = !engOk(v) ? 'Not available in this GDAL build'
      : none ? `Cannot write ${dt} rasters`
      : bad.length ? `Not for ${bad.length} of ${targets.length} rasters (${dt}): those are skipped`
      : b.dataset.tip;
  });
  $('#preDemSub').textContent = (eng && !eng.zstd) ? 'DEFLATE · Float P3' : 'ZSTD · Float P3';
  $('#presetRail [data-preset="dem"]').title = 'DEM / DSM, lossless: ' + $('#preDemSub').textContent;
  for (const [k, d] of Object.entries(PRESET_DESC[isCog ? 'cog' : 'compress'])) {
    const b = $(`#presetRail [data-preset="${k}"]`);
    if (b) { b.querySelector('small').textContent = d; b.title = d; }
  }

  $('#btnAutoRoute').classList.toggle('on', auto);
  $('#btnAutoRoute').setAttribute('aria-pressed', auto);
  $('#autoRouteBanner').hidden = !auto;
  // Compression type first: until Lossless or Lossy is chosen the codec settings stay locked,
  // and the presets show only those of the chosen type
  const chosen = !!f.type_chosen || auto;
  $('#cardComp').classList.toggle('type-pending', !chosen);
  $('#qualWhisper').textContent = chosen ? '' : 'Choose Lossless or Lossy first: the codecs and presets follow from it';
  $$('#presetRail [data-preset]').forEach(b => {
    const p = PRESETS[b.dataset.preset];
    const lercOff = LERC.has((p[isCog ? 'cog' : 'compress'] || p.cog).compression) && eng && !lercSupported('LERC_DEFLATE', isCog, eng);
    // presets appear once Lossless or Lossy is chosen (Auto-route too: it routes by that choice)
    b.hidden = !chosen || (b.dataset.q && b.dataset.q !== f.quality_mode) || lercOff;
  });
  $('#presetHint').hidden = chosen;
  $('#presetRail').hidden = !chosen;
  // the level behind Fast / Balanced / Smallest for this codec
  const lv = EFFORT_LEVELS[comp];
  $$('#segEffort button').forEach(b => {
    const txt = (!auto && lv) ? `level ${lv[b.dataset.v]}` : '';
    const sm = b.querySelector('.lvl'); if (sm) sm.textContent = txt;
    b.title = txt ? `${codecLabel(comp)} ${txt}` : '';
  });
  $('#autoRgbRule').textContent = f.quality_mode === 'lossless' ? 'RGB / RGBA → ZSTD (lossless)' : 'RGB / RGBA → JPEG';
  const zstdName = (eng && !eng.zstd) ? 'DEFLATE' : 'ZSTD';
  $('#autoDemRule').textContent = f.quality_mode === 'lossy' ? `Float (DEM) \u2192 LERC+DEFLATE \u00b1${AUTO_LOSSY_MZE} ${AUTO_LOSSY_UNIT} (lossy)`
    : `Float (DEM) \u2192 ${zstdName} (P3)`;
  $('#rowCodec').style.display = auto ? 'none' : '';

  // codec buttons: the chosen Lossless / Lossy group, the advanced ones only when asked for
  // (or when the current codec is one of them, so a preset or the Advisor never hides it)
  const grp = CODEC_GROUPS[f.quality_mode] || CODEC_GROUPS.lossless;
  const advOn = !!f.adv_codecs || grp.adv.includes(comp);
  $$('#segComp button').forEach(b => {
    const v = b.dataset.v;
    b.style.display = (grp.main.includes(v) || (advOn && grp.adv.includes(v))) ? '' : 'none';
  });
  $('#chkAdvCodecs').checked = advOn;

  $('#rowEffort').style.display = (isCog && (auto || comp === 'DEFLATE' || comp === 'ZSTD' || comp === 'LERC_DEFLATE' || comp === 'LERC_ZSTD')) ? '' : 'none';
  $('#rowZlevel').style.display = (!isCog && (auto || comp === 'DEFLATE' || comp === 'LERC_DEFLATE')) ? '' : 'none';
  $('#rowZstdLevel').style.display = (!isCog && (auto || comp === 'ZSTD' || comp === 'LERC_ZSTD')) ? '' : 'none';
  $('#rowQuality').style.display = (auto || isLossy) ? '' : 'none';
  // LERC: the max error belongs to Lossy; in Lossless it is 0 and only "Keep LERC" is offered
  $('#rowMaxZError').style.display = (!auto && isLerc && f.quality_mode === 'lossy') ? '' : 'none';
  $$('#mzeChips button').forEach(b => { b.style.display = Number(b.dataset.val) === 0 ? 'none' : ''; });
  $('#rowKeepLerc').style.display = (!auto && isLerc && f.quality_mode === 'lossless') ? '' : 'none';
  $('#keepLercWhisper').textContent = f.keep_lossless_lerc
    ? 'Float rasters stay LERC: about 2x the size of ZSTD, same pixels'
    : 'Float rasters are written as ZSTD/DEFLATE + predictor 3 (same pixels, about half the size); integer rasters stay LERC';
  // the 4th-band choice only matters for 4-band 8-bit rasters (or when it was changed)
  const fourth = S.files.some(x => { const i = !x.isdir && S.finfo[fkey(x.path)]; return i && i.ok && i.bands === 4 && i.dtype === 'Byte'; });
  $('#rowFourthBand').style.display = (fourth || (S.form.fourth_band || 'auto') !== 'auto') ? '' : 'none';
  // exact NoData edges: for JPEG / WebP over a raster with a NoData value
  const lossyNoData = S.files.some(x => { const i = !x.isdir && S.finfo[fkey(x.path)]; return i && i.ok && i.nodata != null && !i.alpha_last && LOSSY.has(auto ? routedCodecFor(i, f) : comp); });
  $('#rowNodataMask').style.display = (lossyNoData || f.nodata_mask) ? '' : 'none';
  $('#rowPredictor').style.display = (!isCog && !auto && !isLossy && !isLerc) ? '' : 'none';

  const mzeVal = Number(f.max_z_error || 0);
  $('#mzeWhisper').textContent = (isFinite(mzeVal) && mzeVal > 0)
    ? `Error-bounded (±${mzeText(f)} per pixel · lossy)${heightUnitNote(f)}`
    : `Enter a max error above 0 (e.g. ${f.max_z_error_unit === 'cm' ? '0.1 = 1 mm, 1 = 1 cm' : '0.01'})`;

  // Tiling & Overviews: Open card in Optimize, Collapsed fold (Off by default) in Compress
  $('#cardTileCog').hidden = !isCog;
  $('#foldTiling').hidden = isCog;
  $('#rowOvrResamp').style.display = f.overviews ? '' : 'none';
  $('#ovrOffWarn').hidden = !!f.overviews;
  $('#rowCompBlock').style.display = f.compress_tiled ? '' : 'none';
  $('#rowCompOvrResamp').style.display = f.compress_overviews ? '' : 'none';

  const tileParts = [];
  if (f.compress_tiled) tileParts.push(`Tiled ${f.compress_blocksize} px`);
  if (f.compress_overviews) tileParts.push('Overviews');
  $('#compTileBadge').textContent = tileParts.length ? tileParts.join(', ') : 'Off';

  // the closed setting rows show what is set inside them
  const vis = id => $(id).style.display !== 'none';
  const codecName = codecLabel(comp);
  const cparts = auto ? [] : [codecName];
  if (vis('#rowMaxZError')) cparts.push(mzeVal > 0 ? `±${mzeText(f)}` : 'max error missing');
  if (vis('#rowEffort')) cparts.push({ fast: 'Fast', balanced: 'Balanced', max: 'Smallest' }[f.effort] || f.effort);
  if (vis('#rowZlevel')) cparts.push(auto ? `DEFLATE ${f.zlevel}` : `level ${f.zlevel}`);
  if (vis('#rowZstdLevel')) cparts.push(auto ? `ZSTD ${f.zstd_level}` : `level ${f.zstd_level}`);
  if (vis('#rowQuality')) cparts.push(`quality ${f.jpeg_quality}`);
  $('#compFoldVal').textContent = cparts.join(' · ') || (auto ? 'Auto-route' : codecName);
  $('#compFoldVal').title = auto ? 'Auto-route: a codec for each raster' : (COMP_HINTS[comp] || '');
  $('#tileFoldVal').textContent = `${f.blocksize} px${f.overviews ? '' : ' · no pyramids'}`;
  const tparts = [f.pixel_size_enabled && 'Resample', f.clip_enabled && 'Clip mask', f.mask_black && 'Mask black border'].filter(Boolean);
  $('#transFoldVal').textContent = tparts.length ? tparts.join(', ') : 'None';

  // Compact 1-Row Transforms (Optimize only)
  $('#cardTransforms').hidden = !isCog;
  $('#resampBody').hidden = !f.pixel_size_enabled;
  $('#clipBody').hidden = !f.clip_enabled;
  $('#maskBlackBody').hidden = !f.mask_black;
  $('#transPanels').hidden = !(f.pixel_size_enabled || f.clip_enabled || f.mask_black);
  $('#clipNodataField').style.display = f.clip_mode === 'alpha' ? 'none' : '';

  const clipAdvCustom = !!(
    (f.clip_where || '').trim() ||
    f.clip_mode !== 'auto' ||
    (f.clip_nodata || '').trim() ||
    !f.clip_crop ||
    !!f.clip_all_touched
  );
  $('#clipAdvBadge').hidden = !clipAdvCustom;

  $('#rowOutFolder').style.display = f.same_folder ? 'none' : '';

  const units = new Set(S.files.map(x => S.finfo[fkey(x.path)]?.units).filter(Boolean));
  $('#resampUnits').textContent = units.size === 1 ? [...units][0] : (units.size > 1 ? 'CRS' : '');
}

function renderWhispers() {
  const f = S.form;
  const inspected = S.files.filter(x => !x.isdir).map(x => S.finfo[fkey(x.path)]).filter(i => i && i.ok);

  const pw = $('#predWhisper');
  if (f.predictor === 'auto' && inspected.length) {
    const picks = new Set(inspected.map(i => {
      if (['Float16', 'Float32', 'Float64'].includes(i.dtype)) return 'P3 (Float)';
      if (i.has_color_table) return 'P1 (Palette)';
      return 'P2 (Int)';
    }));
    pw.textContent = picks.size === 1 ? `→ ${[...picks][0]}` : `→ ${[...picks].join(' / ')}`;
  } else pw.textContent = '';

  const ovrPick = inspected.length
    ? (() => {
      // same rule as rasteropt/common.py auto_overview_resampling
      const picks = new Set(inspected.map(i => (i.has_color_table || i.nbits === 1 || i.class_like) ? 'Nearest'
        : (i.dtype === 'Byte' && (i.bands === 3 || i.bands === 4)) ? 'Lanczos' : 'Average'));
      return `→ ${[...picks].join(' / ')}`;
    })()
    : '';
  $('#ovrWhisper').textContent = f.resampling === 'AUTO' ? ovrPick : '';
  $('#compOvrWhisper').textContent = f.compress_resampling === 'AUTO' ? ovrPick : '';
}

function renderNamePreview() {
  const el = $('#namePreview');
  const first = S.files.find(x => !x.isdir);
  if (!first) { el.innerHTML = ''; return; }
  const srcName = baseName(first.path);
  const sfx = S.form.output_suffix ?? '';
  const outName = `${stemName(first.path)}${sfx}.tif`;
  el.innerHTML = `<span>${esc(srcName)}</span> &rarr; <b>${esc(outName)}</b>`;
}

function buildOptsPreview() {
  const f = effectiveCfg();
  const opts = [];
  if (f.mode === 'cog') {
    opts.push('-of COG', `COMPRESS=${f.auto_route ? 'AUTO(per-file)' : f.compression}`, `BLOCKSIZE=${f.blocksize}`, `BIGTIFF=${f.bigtiff}`);
    if (f.auto_route || LOSSY.has(f.compression)) opts.push(`QUALITY=${f.jpeg_quality}`);
    if (!f.auto_route && LERC.has(f.compression)) {
      opts.push(`MAX_Z_ERROR=${mzeText(f)}`);
      if (f.compression === 'LERC_DEFLATE' || f.compression === 'LERC_ZSTD') {
        const lv = f.compression === 'LERC_ZSTD' ? { fast: 1, balanced: 3, max: 9 }[f.effort]
                 : { fast: 1, balanced: 6, max: 9 }[f.effort];
        if (lv) opts.push(`LEVEL=${lv}`);
      }
    } else if (f.auto_route || !LOSSY.has(f.compression)) {
      opts.push('PREDICTOR=AUTO(2/3)');
      const lv = f.compression === 'ZSTD' ? { fast: 1, balanced: 3, max: 9 }[f.effort]
               : { fast: 1, balanced: 6, max: 9 }[f.effort];
      if (lv) opts.push(`LEVEL=${lv}`);
    }
    if (f.overviews) {
      opts.push(`OVERVIEW_RESAMPLING=${f.resampling}`);
      if (!f.auto_route && LERC.has(f.compression)) {
        opts.push(`OVERVIEW_COMPRESS=${f.compression}`, `MAX_Z_ERROR_OVERVIEW=${mzeText(f)}`);
      }
    } else {
      opts.push('OVERVIEWS=NONE');
    }
    if (f.sparse_tiles) opts.push('SPARSE_OK=TRUE');
    if (f.mask_black) opts.push('MASK_BLACK=(0,0,0)->ALPHA');
    if (f.pixel_size_enabled && f.pixel_size) opts.push(`-tr ${f.pixel_size} ${f.pixel_size} (${f.pixel_resampling})`);
    if (f.clip_enabled && f.clip_path) opts.push(`-cutline "${baseName(f.clip_path)}"`);
  } else {
    opts.push('-of GTiff', `COMPRESS=${f.auto_route ? 'AUTO(per-file)' : f.compression}`);
    if (f.auto_route || f.compression === 'DEFLATE' || f.compression === 'LERC_DEFLATE') opts.push(`ZLEVEL=${f.zlevel}`);
    if (f.auto_route || f.compression === 'ZSTD' || f.compression === 'LERC_ZSTD') opts.push(`ZSTD_LEVEL=${f.zstd_level}`);
    if (f.auto_route || f.compression === 'JPEG') opts.push(`JPEG_QUALITY=${f.jpeg_quality}`, 'PHOTOMETRIC=YCBCR');
    else if (f.compression === 'WEBP') opts.push(`WEBP_LEVEL=${f.jpeg_quality}`);
    if (!f.auto_route && LERC.has(f.compression)) {
      opts.push(`MAX_Z_ERROR=${mzeText(f)}`);
    } else if (f.auto_route || !LOSSY.has(f.compression)) {
      opts.push(`PREDICTOR=${f.auto_route ? 'AUTO' : String(f.predictor).toUpperCase()}`);
    }
    if (f.tiled) opts.push('TILED=YES', `BLOCKXSIZE=${f.blocksize}`, `BLOCKYSIZE=${f.blocksize}`);
    else opts.push('TILED=NO');
    opts.push(`BIGTIFF=${f.bigtiff}`);
    if (f.sparse_tiles) opts.push('SPARSE_OK=TRUE');
    if (f.overviews) {
      opts.push(`OVERVIEWS=INTERNAL(${f.resampling})`);
      if (!f.auto_route && LERC.has(f.compression)) opts.push(`MAX_Z_ERROR_OVERVIEW=${mzeText(f)}`);
    }
  }
  opts.push(`NUM_THREADS=${f.multithread ? 'ALL_CPUS' : '1'}`);
  return opts.join('  ');
}

function renderOptPreview() { $('#optPreview').textContent = buildOptsPreview(); }

// What a preset sets in one workspace, with DEFLATE where this GDAL has no ZSTD.
function presetPatch(key, mode) {
  const patch = { ...(PRESETS[key][mode] || PRESETS[key].cog) };
  if (patch.compression === 'ZSTD' && S.engine && !S.engine.zstd) patch.compression = 'DEFLATE';
  return patch;
}

// The preset the current settings follow, or null. In Compress, Thematic and Max Archive set the same
// values: the one that was clicked wins.
function activePreset() {
  if (S.form.auto_route) return null;
  const hits = Object.keys(PRESETS).filter(k =>
    Object.entries(presetPatch(k, S.form.mode)).every(([pk, pv]) => String(S.form[pk]) === String(pv)));
  return hits.includes(S.lastPreset) ? S.lastPreset : (hits[0] || null);
}

function applyPreset(key) {
  if (!PRESETS[key]) return;
  Object.assign(S.form, presetPatch(key, S.form.mode), { auto_route: false, type_chosen: true });
  S.lastPreset = key;
  markDryRunStale();
  syncFormToDom();
  scheduleSaveForm();
  renderQueue();
}

function renderPresetState() {
  const matched = activePreset();
  $$('#presetRail [data-preset]').forEach(btn => {
    const on = btn.dataset.preset === matched;
    btn.classList.toggle('on', on);
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
  const pname = S.form.auto_route ? 'Auto-route' : matched ? PRESETS[matched].label : 'Custom';
  $('#drawerLbl').textContent = `Configure · ${pname}`;
  const st = $('#fmtState');
  if (matched || S.form.auto_route) { st.className = 'fstate'; st.textContent = ''; }
  else if (S.lastPreset && PRESETS[S.lastPreset]) {
    st.className = 'fstate mod';
    st.innerHTML = `Modified <button type="button" id="btnResetPreset">Reset</button>`;
    $('#btnResetPreset').onclick = () => applyPreset(S.lastPreset);
  } else { st.className = 'fstate'; st.textContent = ''; }
  renderRecipes();
}

function renderRecipes() {
  const row = $('#recipeRow');
  const names = Object.keys(S.recipes || {});
  if (!names.length) { row.hidden = true; row.innerHTML = ''; updatePresetArrows(); return; }
  row.hidden = false;
  row.innerHTML = names.map(n =>
    `<button class="rchip" type="button" data-recipe="${esc(n)}" title="Apply saved preset: ${esc(n)}">
      <span>${esc(n)}</span><span class="del" data-delrec="${esc(n)}" title="Delete preset">&times;</span>
    </button>`
  ).join('');
  requestAnimationFrame(updatePresetArrows);
}

// ── Output size estimate (grid sampling, run in the background) & Disk Budget Planner ──
// A raster the batch will not write with the current settings (a codec its data cannot take, or
// outside the clip): it fails or is skipped, so it adds nothing to the output.
function blockedFile(f, inf = S.finfo[fkey(f.path)]) {
  return !f.isdir && fileIssues(inf, f.path).some(i => i.lvl === 'err');
}

// The measured estimate of one raster, or null while it is not (or no longer) measured.
function measuredFor(f) {
  const dr = S.dryByFile[fkey(f.path)];
  return dr && dr.status === 'ok' && dr.est_bytes != null && !S.dryStale ? dr : null;
}

// Bytes the raster will take, as measured by the sampler; 0 until then. There are no
// fixed per-codec ratios any more: a number is only shown once it has been measured.
function estimateBytesForFile(f, inf) {
  if (blockedFile(f, inf)) return 0;
  const dr = measuredFor(f);
  return dr ? dr.est_bytes : 0;
}

// "+/- 6%" for a measured raster (the 95% range), or '' when it is exact or unknown.
function estRangeText(dr) {
  const p = dr && dr.rel_range != null ? Math.round(dr.rel_range * 100) : 0;
  return p >= 1 ? ` (±${p}%)` : '';
}

function estimateOutputBytes() {
  if (!S.dryRun || S.dryStale) return 0;
  let t = S.dryRun.total_est_bytes || 0;
  for (const x of S.files) {            // measured, but this raster will not be written with these settings
    if (!x.isdir && blockedFile(x)) t -= measuredFor(x)?.est_bytes || 0;
  }
  return Math.max(0, t);
}

// True when the whole queue (folders included) has a current measurement.
function estimateComplete() {
  if (!S.dryRun || S.dryStale || !S.files.length) return false;
  return S.files.every(x => x.isdir || blockedFile(x) || measuredFor(x));
}

let _estTimer = null, _estAgain = false;
function scheduleEstimate() {
  clearTimeout(_estTimer);
  if (!S.engine || !S.files.length || jobActive()) return;
  _estTimer = setTimeout(() => runEstimate(true), 700);
}

async function runEstimate(auto = false) {
  if (S.dryBusy) { _estAgain = true; return; }
  if (!S.engine) { if (!auto) { toast('Select a GDAL environment first.', 'err'); openDeps(); } return; }
  const files = S.files.filter(x => !x.isdir).map(x => x.path);
  const folders = S.files.filter(x => x.isdir).map(x => x.path);
  if (!files.length && !folders.length) { if (!auto) toast('Add at least one raster first.', 'info'); return; }
  if (jobActive() || S.files.some(x => needsMaxError(formFor(x.path)))) return;
  S.dryBusy = true;
  _estAgain = false;
  renderDiskBudget();
  renderQueue();
  try {
    // one estimate per settings group (rasters with their own settings are measured with them)
    const res = { files: [], total_est_bytes: 0, count: 0, seconds: 0 };
    for (const g of runGroups(S.files)) {
      const part = await api('/api/estimate', { cfg: effectiveCfg({ input_files: g.files, input_folders: g.folders, leave_out: g.leave_out }, g.form) });
      if (_estAgain || jobActive()) return;     // settings changed or a run started: measure again later
      res.files.push(...(part.files || []));
      res.total_est_bytes += part.total_est_bytes || 0;
      res.count += part.count || 0;
      res.seconds = Math.round((res.seconds + (part.seconds || 0)) * 100) / 100;
    }
    S.dryByFile = {};
    let srcTotal = 0;
    for (const r of res.files || []) S.dryByFile[fkey(r.path)] = r;
    for (const x of S.files) srcTotal += x.size_bytes || 0;
    S.dryRun = { total_est_bytes: res.total_est_bytes || 0, total_count: res.count, sampled_count: res.count,
                 total_src_bytes: srcTotal, seconds: res.seconds };
    S.dryStale = false;
    if (!auto) toast(`Measured ${res.count} raster${res.count === 1 ? '' : 's'} in ${res.seconds} s.`, 'ok');
  } catch (e) {
    if (!auto) toast('Size estimate failed: ' + e.message, 'err');
  } finally {
    S.dryBusy = false;
    renderDiskBudget();
    renderQueue();
    renderTelemetry();
    renderRunState();
    if (_estAgain) { _estAgain = false; scheduleEstimate(); }
  }
}
// kept for the old button id and callers
const runDryRun = () => runEstimate(false);

function renderDiskBudget() {
  const btn = $('#btnDryRun');
  const running = jobActive();
  btn.disabled = S.dryBusy || !S.files.length || !S.engine || running;
  btn.hidden = running;
  btn.innerHTML = S.dryBusy ? '<span class="spin" style="width:12px;height:12px"></span><span>Measuring…</span>' : 'Re-measure';

  const hasFiles = S.files.length > 0;
  $('#sumStrip').hidden = !hasFiles;
  $('#dropZone').hidden = !hasFiles;
  $('#dropZoneTxt').textContent = running
    ? 'Files you add now can be queued for the next batch'
    : 'Drop more rasters or folders here to add them';
  if (!hasFiles) return;

  const count = S.files.filter(x => !x.isdir).length + S.files.filter(x => x.isdir).reduce((a, d) => a + (d.count || 0), 0);
  const total = S.files.reduce((a, x) => a + (x.size_bytes || 0), 0);
  const blocked = S.files.filter(x => blockedFile(x));
  const nb = blocked.length;
  const totalWritten = total - blocked.reduce((a, x) => a + (x.size_bytes || 0), 0);   // inputs that get an output
  const est = estimateOutputBytes();
  const measured = !!(S.dryRun && !S.dryStale) && estimateComplete();
  const measuring = !measured && (S.dryBusy || !!S.engine);

  $('#sumIn').textContent = fmtBytes(total);
  $('#sumInSub').textContent = `${count} raster${count === 1 ? '' : 's'}`;

  $('#sumOut').textContent = measured ? '≈ ' + fmtBytes(est) : measuring ? 'measuring…' : '—';
  const outSub = $('#sumOutSub');
  if (measured) {
    const files = S.files.filter(x => !x.isdir && measuredFor(x));
    const half = files.reduce((a, x) => a + (measuredFor(x).high_bytes - measuredFor(x).low_bytes) / 2, 0);
    const pctR = est > 0 ? Math.round(half / est * 100) : 0;
    outSub.textContent = `Measured on tiles of each raster${pctR >= 1 ? ` · ±${pctR}%` : ''}`;
  } else {
    outSub.textContent = S.engine ? (measuring ? 'Sampling tiles · you can start now' : 'Sampling tiles of each raster') : 'Select a GDAL environment';
  }
  if (nb) outSub.textContent += ` · ${nb} not written`;
  outSub.className = nb ? 'warn' : '';
  $('#sumOutTile').title = 'Measured by encoding real tiles spread over each raster with your settings, with a 95% range';

  const pct = totalWritten > 0 ? Math.round((totalWritten - est) / totalWritten * 100) : 0;
  $('#sumSave').textContent = !totalWritten || !measured ? '—' : pct >= 0 ? `${pct}% smaller` : `${-pct}% larger`;
  $('#sumSaveTile').className = 'sum-tile' + (measured && totalWritten && pct > 0 ? ' ok' : measured && totalWritten && pct < 0 ? ' warn' : '');
  $('#sumSaveSub').textContent = (measured ? 'Measured' : 'Not needed to start') + (nb ? ` on ${count - nb} of ${count} rasters` : '');

  const free = S.disk?.free ?? null;
  const tile = $('#sumDiskTile');
  if (free != null && free > 0 && measured) {
    // very large images: the temporary files of the largest one need room next to the outputs
    const temp = Math.max(0, ...S.files.map(x => (!x.isdir && measuredFor(x)?.temp_bytes) || 0));
    const p = (est + temp) / free * 100, rem = free - est;
    const cls = p >= 95 ? 'err' : p >= 70 ? 'warn' : '';
    const verdict = p >= 95 ? 'Insufficient space' : p >= 70 ? 'Disk space tight' : 'Fits comfortably';
    const kind = /^[a-z]+$/i.test(S.disk.kind || '') ? ` (${S.disk.kind.toUpperCase()})` : '';
    $('#sumDisk').textContent = `${fmtBytes(free)} free`;
    $('#sumDiskSub').textContent = verdict + (S.disk.drive ? ` on ${S.disk.drive}${kind}` : '');
    tile.className = 'sum-tile' + (cls ? ' ' + cls : '');
    tile.title = (rem >= 0 ? `After the batch: ${fmtBytes(rem)} left` : `Short by ${fmtBytes(-rem)}`)
      + (temp ? `. During it, up to ${fmtBytes(temp)} more for temporary files` : '');
  } else if (free != null && free > 0) {
    $('#sumDisk').textContent = `${fmtBytes(free)} free`;
    $('#sumDiskSub').textContent = 'Waiting for the size measurement';
    tile.className = 'sum-tile';
    tile.title = '';
  } else {
    $('#sumDisk').textContent = '—';
    $('#sumDiskSub').textContent = 'Choose an output folder for the drive check';
    tile.className = 'sum-tile';
    tile.title = '';
  }
}

// ── Instant Out-of-Bounds Clip Pre-Flight Checker (No Map) ───────────────────
// The rasters of a running batch keep the clip they were started with, so a clip chosen for the next
// rasters says nothing about them: not checked, not marked, not offered for removal.
let _clipTimer = null;
function clipCheckPaths() { return S.files.filter(x => !x.isdir && !runFormFor(x.path)).map(x => x.path); }
function scheduleClipCheck() {
  clearTimeout(_clipTimer);
  const f = S.form;
  const filePaths = clipCheckPaths();
  if (f.mode !== 'cog' || !f.clip_enabled || !(f.clip_path || '').trim() || !filePaths.length || !S.engine) {
    S.clipCheck = null;
    S.clipByFile = {};
    renderClipBoundsBar();
    renderQueue();
    renderRunState();
    return;
  }
  _clipTimer = setTimeout(runClipCheck, 280);
}

async function runClipCheck() {
  const f = S.form;
  const filePaths = clipCheckPaths();
  if (f.mode !== 'cog' || !f.clip_enabled || !(f.clip_path || '').trim() || !filePaths.length || !S.engine) return;
  S.clipBusy = true;
  renderClipBoundsBar();
  try {
    const res = await api('/api/clipcheck', {
      paths: filePaths,
      clip_path: f.clip_path,
      clip_layer: f.clip_layer || '',
      clip_where: f.clip_where || '',
    });
    S.clipCheck = res;
    S.clipByFile = {};
    for (const r of res.results || []) S.clipByFile[fkey(r.path)] = r;
  } catch (e) {
    S.clipCheck = { error: e.message };
    S.clipByFile = {};
  } finally {
    S.clipBusy = false;
    renderClipBoundsBar();
    renderQueue();
    renderRunState();
  }
}

function removeOutOfBounds() {
  const before = S.files.length;
  S.files = S.files.filter(x => x.isdir || runFormFor(x.path) || S.clipByFile[fkey(x.path)]?.status !== 'outside');
  const removed = before - S.files.length;
  if (removed > 0) {
    markDryRunStale();
    toast(`Removed ${removed} out-of-bounds raster${removed === 1 ? '' : 's'} from inputs.`, 'ok');
    scheduleClipCheck();
    renderQueue();
    syncBenchQuickPick();
    refreshDisk();
  }
}

function renderClipBoundsBar() {
  const bar = $('#clipBoundsBar');
  if (S.form.mode !== 'cog' || !S.form.clip_enabled || !(S.form.clip_path || '').trim() || !S.files.some(x => !x.isdir)) {
    bar.hidden = true;
    bar.innerHTML = '';
    return;
  }
  bar.hidden = false;
  if (S.clipBusy) {
    bar.className = 'clip-bounds-bar';
    bar.innerHTML = '<span class="spin" style="width:12px;height:12px"></span><span>Checking raster extents against clip polygon&hellip;</span>';
    return;
  }
  if (!S.clipCheck) { bar.hidden = true; return; }
  if (S.clipCheck.error) {
    bar.className = 'clip-bounds-bar err';
    bar.innerHTML = `${ICON.err}<span>${esc(S.clipCheck.error)}</span>`;
    return;
  }
  const sm = S.clipCheck.summary || {};
  const oob = sm.outside || 0;
  const noCrs = sm.no_crs || 0;
  const okCnt = (sm.inside || 0) + (sm.overlap || 0);
  if (oob > 0) {
    bar.className = 'clip-bounds-bar err';
    bar.innerHTML = `${ICON.err}<span><b>${oob} of ${sm.total} raster${sm.total === 1 ? '' : 's'} ${oob === 1 ? 'is' : 'are'} out of bounds</b> (0% overlap).${okCnt ? ` ${okCnt} intersect${okCnt === 1 ? 's' : ''}.` : ''}</span>
      <button class="btn xs danger solid" type="button" id="btnRemoveOob">Remove (${oob})</button>`;
    $('#btnRemoveOob').onclick = removeOutOfBounds;
  } else if (noCrs > 0) {
    bar.className = 'clip-bounds-bar warn';
    bar.innerHTML = `${ICON.warn}<span>${noCrs} raster${noCrs === 1 ? '' : 's'} missing CRS/extent — spatial bounds could not be verified.</span>`;
  } else {
    bar.className = 'clip-bounds-bar';
    bar.innerHTML = `${ICON.ok}<span>${sm.total === 1 ? '<b>1</b> raster intersects' : `All <b>${sm.total}</b> rasters intersect`} the clip polygon (${sm.inside || 0} inside, ${sm.overlap || 0} partial).</span>`;
  }
}
