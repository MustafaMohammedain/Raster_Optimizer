'use strict';
const el = id => document.getElementById(id);
const all = s => Array.from(document.querySelectorAll(s));
const esc = t => String(t).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
const prefersReducedMotion = () => window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

const BADGE_DEFS = '<defs><filter id="labelShadow" x="-20%" y="-20%" width="140%" height="140%"><feDropShadow dx="0" dy="1" stdDeviation="1.4" flood-color="#0f1722" flood-opacity="0.16"/></filter></defs>';

function renderBadge(x, y, label, role, dims) {
  const { w, h, rx, fontSize } = dims;
  const x0 = +(x - w / 2).toFixed(2);
  const y0 = +(y - h / 2).toFixed(2);
  let fill = 'var(--label-bg)', stroke = 'var(--label-border)', strokeWidth = '1.6', textFill = 'var(--label-ink)', filter = ' filter="url(#labelShadow)"';
  if (role === 'start') {
    fill = '#c50f22'; stroke = '#ffffff'; strokeWidth = '2'; textFill = '#ffffff';
  } else if (role === 'end') {
    fill = 'var(--label-end-bg)'; stroke = '#ffffff'; strokeWidth = '2'; textFill = 'var(--label-end-ink)';
  } else if (role === 'ok') {
    fill = '#15803d'; stroke = '#ffffff'; strokeWidth = '2'; textFill = '#ffffff';
  }
  return '<rect x="' + x0 + '" y="' + y0 + '" width="' + w + '" height="' + h + '" rx="' + rx + '" fill="' + fill + '" stroke="' + stroke + '" stroke-width="' + strokeWidth + '"' + filter + '/>' +
    '<text x="' + x + '" y="' + +(y + fontSize * 0.36).toFixed(2) + '" text-anchor="middle" font-size="' + fontSize + '" font-weight="700" fill="' + textFill + '">' + esc(label) + '</text>';
}

function animateSequence(svgEl) {
  if (!svgEl || prefersReducedMotion()) return;
  const segs = Array.from(svgEl.querySelectorAll('.seq-seg'));
  const hits = Array.from(svgEl.querySelectorAll('.hit'));
  segs.forEach((seg, idx) => {
    let len = 60;
    try { len = Math.ceil(seg.getTotalLength()); } catch {}
    if (!len || !isFinite(len)) len = 60;
    seg.style.transition = 'none';
    seg.style.strokeDasharray = len + ' ' + len;
    seg.style.strokeDashoffset = String(len);
    seg.getBoundingClientRect();
    seg.style.transition = 'stroke-dashoffset 280ms cubic-bezier(.22,.61,.36,1) ' + (idx * 75) + 'ms';
    seg.style.strokeDashoffset = '0';
  });
  hits.forEach((hit, idx) => {
    hit.style.transformOrigin = 'center';
    hit.style.transformBox = 'fill-box';
    hit.style.animation = 'seqPop 200ms cubic-bezier(.2,.8,.3,1) ' + (idx * 22) + 'ms both';
  });
}

const SLIDES = [
  {
    id: 'cog',
    tab: 'Optimize to COG',
    tag: '01 / Cloud streaming',
    title: 'Optimize to Cloud Optimized GeoTIFF',
    desc: 'Arrange pixels into internal tiles and overviews so web maps and GIS clients fetch only the viewport bytes via HTTP range requests.',
    chips: ['Internal tiles + pyramids', 'HTTP range requests', 'OGC COG 1.0'],
    actionHref: '#benchmarks',
    actionText: 'See real benchmarks ↓',
    modes: [['cog', 'Cloud Optimized (COG)'], ['legacy', 'Legacy Stripped TIFF']],
    subOptions: [['4x', 'Overview 4×'], ['2x', 'Overview 2×'], ['1x', 'Full 1×']]
  },
  {
    id: 'autoroute',
    tab: 'Auto-Route Codecs',
    tag: '02 / Smart codec routing',
    title: 'Pick the right codec per raster',
    desc: 'Share one batch across orthophotos, 4-band RGB+NIR, Float32 DEMs, and thematic maps. Auto-route inspects bands and protects NIR from lossy compression.',
    chips: ['Byte RGB → JPEG/WebP', '4th-band NIR guard', 'DEM → ZSTD P3'],
    actionHref: '#guide',
    actionText: 'See routing rules ↓',
    modes: [['drone', 'Drone RGB'], ['rgbnir', 'RGB + NIR'], ['dem', 'DEM'], ['nlcd', 'Land Cover']]
  },
  {
    id: 'compress',
    tab: 'Compress & LERC',
    tag: '03 / Storage & fidelity',
    title: 'Lossless, WebP, or bounded-error LERC',
    desc: 'Compare exact storage savings and fidelity across DEFLATE, ZSTD, JPEG, WebP, and LERC_ZSTD before writing—using real grid-sampled tile estimates.',
    chips: ['Grid-sampled ±4%', 'LERC MAX_Z_ERROR', 'Size guard (--keep-smaller)'],
    actionHref: '#app-tour',
    actionText: 'Open Codec Advisor tour ↓',
    modes: [['dem', '1 m DEM'], ['drone', '1 cm Drone Ortho']]
  },
  {
    id: 'safety',
    tab: 'Safe by Design',
    tag: '04 / Atomic verification',
    title: 'Sources stay strictly read-only',
    desc: 'Every output writes to a temporary file, passes a 7-point structural and geospatial check against the source, and only then promotes via atomic os.replace().',
    chips: ['Read-only sources', '7-point verify gate', 'Atomic os.replace()'],
    actionHref: '#get-started',
    actionText: 'Get started ↓',
    modes: [['ok', 'Normal Run'], ['cancel', 'Cancel Mid-Write'], ['drift', 'NoData Drift Blocked']]
  }
];

let slideIndex = 0;
let activeMode = 'cog';
let cogZoom = '4x';
let cogWindow = { col: 2, row: 1 };
let compressPick = 3;

function drawCogStage(shouldAnimate) {
  const svg = el('stageSvg');
  const isCog = activeMode === 'cog';
  const cols = 8, rows = 6, tw = 42, th = 36, gx = 32, gy = 60;
  let out = '<title>COG tile grid vs legacy stripped TIFF</title>' + BADGE_DEFS;

  out += '<text x="32" y="38" fill="var(--ink)" font-size="13.5" font-weight="700">' + (isCog ? 'Internal 512×512 Tile Grid (click any tile)' : 'Sequential Strip Layout (full-file read)') + '</text>';

  let hitIdx = 0;
  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      const x = gx + c * (tw + 3);
      const y = gy + r * (th + 3);
      const inWin = isCog && c >= cogWindow.col && c <= cogWindow.col + 1 && r >= cogWindow.row && r <= cogWindow.row + 1;
      const fill = !isCog ? 'var(--pale)' : inWin ? 'var(--pale)' : 'var(--tile-idle)';
      const stroke = !isCog ? 'var(--accent)' : inWin ? 'var(--red)' : 'var(--tile-stroke)';
      const sw = inWin ? 2 : 1.2;
      out += '<g class="hit" role="button" tabindex="0" data-col="' + c + '" data-row="' + r + '" aria-label="Tile column ' + (c + 1) + ', row ' + (r + 1) + '">';
      out += '<rect class="tile-box" x="' + x + '" y="' + y + '" width="' + tw + '" height="' + th + '" rx="5" fill="' + fill + '" stroke="' + stroke + '" stroke-width="' + sw + '"/>';
      if (inWin) {
        hitIdx++;
        out += renderBadge(x + tw / 2, y + th / 2, 'T0' + hitIdx, hitIdx === 1 ? 'start' : hitIdx === 4 ? 'end' : 'step', { w: 28, h: 18, rx: 5, fontSize: 10 });
      }
      out += '</g>';
    }
  }

  // Viewport outline in COG mode
  if (isCog) {
    const vx = gx + cogWindow.col * (tw + 3) - 3;
    const vy = gy + cogWindow.row * (th + 3) - 3;
    out += '<rect x="' + vx + '" y="' + vy + '" width="' + (tw * 2 + 9) + '" height="' + (th * 2 + 9) + '" rx="7" fill="none" stroke="var(--red)" stroke-width="2.2" stroke-dasharray="5 3" pointer-events="none"/>';
  }

  // Right panel: Overview pyramid
  const px = 420;
  out += '<text x="' + px + '" y="38" fill="var(--ink)" font-size="13.5" font-weight="700">Overview Pyramid</text>';
  const levels = [
    { key: '1x', label: '1× Full Res', w: 192, h: 52, y: 62 },
    { key: '2x', label: '2× Overview', w: 150, h: 44, y: 128 },
    { key: '4x', label: '4× Overview', w: 118, h: 38, y: 186 },
    { key: '8x', label: '8× Overview', w: 98, h: 32, y: 238 }
  ];
  levels.forEach(lv => {
    const active = isCog && cogZoom === lv.key;
    out += '<rect x="' + px + '" y="' + lv.y + '" width="' + lv.w + '" height="' + lv.h + '" rx="7" fill="' + (active ? 'var(--pale)' : 'var(--tile-idle)') + '" stroke="' + (active ? 'var(--red)' : 'var(--tile-stroke)') + '" stroke-width="' + (active ? 2 : 1.3) + '"/>';
    out += '<text x="' + (px + 10) + '" y="' + (lv.y + lv.h / 2 + 4) + '" fill="' + (active ? 'var(--red)' : 'var(--sub)') + '" font-size="12" font-weight="' + (active ? '700' : '550') + '">' + lv.label + '</text>';
  });

  if (!isCog) {
    out += '<text x="' + px + '" y="294" fill="var(--red)" font-size="12" font-weight="650">No internal tiles or overviews</text>';
  } else {
    out += '<text x="' + px + '" y="294" fill="var(--ok)" font-size="12" font-weight="650">Reads only 4 tiles at ' + cogZoom + '</text>';
  }

  svg.setAttribute('viewBox', '0 0 640 318');
  svg.innerHTML = out;

  all('#stageSvg .hit').forEach(g => {
    const moveWin = () => {
      cogWindow = { col: Math.min(cols - 2, +g.dataset.col), row: Math.min(rows - 2, +g.dataset.row) };
      drawCogStage(false);
    };
    g.onclick = moveWin;
    g.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); moveWin(); } };
  });

  el('detail').textContent = isCog
    ? 'HTTP Range Request · 4 of 48 tiles (2.4 MB) · Zoom ' + cogZoom
    : 'Sequential Scan · 48 of 48 strips (100% of file · 3.31 GB)';
  el('caption').innerHTML = isCog
    ? '<b>Click any tile</b> to move the viewport window. Only the 4 intersecting tiles are fetched.'
    : '<b>Legacy TIFF:</b> Without internal tiles or overviews, clients must read the entire file.';
  if (shouldAnimate) animateSequence(svg);
}

const ROUTE_DATA = {
  drone: {
    name: 'drone_ortho_1cm.tif', dims: '30,999 × 35,552 · UInt8 3-Band', check: '3-band RGB (no NIR)',
    codec: 'WebP q75 / JPEG q80', before: '3.31 GB', after: '116.8 MB', pct: 4, save: '−96.5%',
    note: 'Byte 3-band RGB routes to WebP q75 or JPEG q80 with 7 internal overviews.'
  },
  rgbnir: {
    name: 'naip_60cm_rgbn.tif', dims: 'UInt8 4-Band · NIR present', check: '4th band = spectral data',
    codec: 'ZSTD (Predictor 2)', before: '840 MB', after: '352 MB', pct: 42, save: '−58.1% · NIR intact',
    note: 'alpha_looks_like_data() detects non-binary values in Band 4 and blocks lossy JPEG/WebP.'
  },
  dem: {
    name: 'usgs_1m_lidar_dem.tif', dims: '10,012 × 10,012 · Float32', check: 'Continuous elevation',
    codec: 'ZSTD (Predictor 3)', before: '399.5 MB', after: '200.3 MB', pct: 50, save: '−49.9% · 0.000 m diff',
    note: 'Float32 rasters route to ZSTD with floating-point predictor 3 for bit-exact elevation.'
  },
  nlcd: {
    name: 'nlcd_conus_30m.tif', dims: '161,190 × 104,424 · Palette', check: '256-entry Color Table',
    codec: 'ZSTD Sparse + NEAREST', before: '16.83 GB', after: '1.621 GB', pct: 10, save: '−90.4% · 0 mismatches',
    note: 'Indexed palettes use NEAREST overviews and sparse tile skipping so class IDs never blur.'
  }
};

function drawAutoRouteStage(shouldAnimate) {
  const svg = el('stageSvg');
  const d = ROUTE_DATA[activeMode] || ROUTE_DATA.drone;
  let out = '<title>Auto-Route Codec Flow</title>' + BADGE_DEFS;

  // Connections
  out += '<path class="seq-seg" d="M194 96 H226" stroke="var(--accent)" stroke-width="2.8" fill="none"/>';
  out += '<path class="seq-seg" d="M402 96 H434" stroke="var(--accent)" stroke-width="2.8" fill="none"/>';

  // Node 1: Source
  out += '<rect class="hit" x="18" y="54" width="176" height="84" rx="10" fill="var(--tile-idle)" stroke="var(--tile-stroke)" stroke-width="1.5"/>';
  out += renderBadge(106, 54, '01 SOURCE', 'start', { w: 84, h: 22, rx: 7, fontSize: 10.5 });
  out += '<text x="106" y="92" text-anchor="middle" fill="var(--ink)" font-size="11.5" font-weight="700">' + esc(d.name) + '</text>';
  out += '<text x="106" y="114" text-anchor="middle" fill="var(--dim)" font-size="10">' + esc(d.dims) + '</text>';

  // Node 2: Guard & Inspect
  out += '<rect class="hit" x="226" y="54" width="176" height="84" rx="10" fill="var(--tile-idle)" stroke="var(--tile-stroke)" stroke-width="1.5"/>';
  out += renderBadge(314, 54, '02 INSPECT', 'step', { w: 88, h: 22, rx: 7, fontSize: 10.5 });
  out += '<text x="314" y="92" text-anchor="middle" fill="var(--ink)" font-size="11.5" font-weight="700">4th-Band &amp; Type Scan</text>';
  out += '<text x="314" y="114" text-anchor="middle" fill="var(--red)" font-size="10.5" font-weight="600">' + esc(d.check) + '</text>';

  // Node 3: Routed Codec
  out += '<rect class="hit" x="434" y="54" width="186" height="84" rx="10" fill="var(--pale)" stroke="var(--red)" stroke-width="1.8"/>';
  out += renderBadge(527, 54, '03 ROUTED', 'ok', { w: 86, h: 22, rx: 7, fontSize: 10.5 });
  out += '<text x="527" y="92" text-anchor="middle" fill="var(--ink)" font-size="12" font-weight="700">' + esc(d.codec) + '</text>';
  out += '<text x="527" y="114" text-anchor="middle" fill="var(--ok)" font-size="11" font-weight="700">' + esc(d.save) + '</text>';

  // Storage Comparison Bars
  out += '<rect x="24" y="168" width="592" height="122" rx="10" fill="var(--surface)" stroke="var(--line)" stroke-width="1.4"/>';
  out += '<text x="42" y="196" fill="var(--dim)" font-size="12" font-weight="600">BEFORE (' + esc(d.before) + ')</text>';
  out += '<rect x="42" y="206" width="554" height="14" rx="7" fill="var(--shade)"/>';
  out += '<rect x="42" y="206" width="554" height="14" rx="7" fill="var(--silver)" opacity="0.55"/>';

  out += '<text x="42" y="246" fill="var(--ink)" font-size="12" font-weight="700">AFTER (' + esc(d.after) + ')</text>';
  out += '<rect x="42" y="256" width="554" height="14" rx="7" fill="var(--shade)"/>';
  out += '<rect x="42" y="256" width="' + Math.max(24, Math.round(5.54 * d.pct)) + '" height="14" rx="7" fill="var(--ok)"/>';

  svg.setAttribute('viewBox', '0 0 640 318');
  svg.innerHTML = out;
  el('detail').textContent = d.name + ' → ' + d.codec + ' (' + d.save + ')';
  el('caption').innerHTML = '<b>Auto-route:</b> ' + esc(d.note);
  if (shouldAnimate) animateSequence(svg);
}

const COMPRESS_DATA = {
  dem: [
    { label: 'Legacy LZW (USGS)', size: '399.5 MB', pct: 100, note: 'Baseline legacy GeoTIFF (predictor 1, non-COG)', role: 'step' },
    { label: 'DEFLATE (Predictor 3)', size: '226.4 MB', pct: 57, note: 'Lossless · −43.3% · 0.000 m max elevation diff', role: 'step' },
    { label: 'ZSTD (Predictor 3)', size: '200.3 MB', pct: 50, note: 'Lossless · −49.9% · 0.000 m max diff (1.44 s)', role: 'end' },
    { label: 'LERC_ZSTD (±0.01 m)', size: '71.9 MB', pct: 18, note: 'Bounded error · −82.0% · ±0.01 m max per-pixel error', role: 'ok' }
  ],
  drone: [
    { label: 'Raw Uncompressed', size: '3.31 GB', pct: 100, note: 'Baseline 1.10-GP stripped BigTIFF (30,999 × 35,552)', role: 'step' },
    { label: 'Lossless ZSTD (P2)', size: '1.14 GB', pct: 34, note: 'Bit-exact · −65.6% · 0 pixel loss', role: 'step' },
    { label: 'Auto-Route JPEG q80', size: '166.5 MB', pct: 5, note: 'Visual · −95.0% · 46.79 dB PSNR · 7 overviews', role: 'end' },
    { label: 'WebP q75 COG', size: '116.8 MB', pct: 4, note: 'Smallest · −96.5% · 37.83 dB PSNR · mask preserved', role: 'ok' }
  ]
};

function drawCompressStage(shouldAnimate) {
  const svg = el('stageSvg');
  const rows = COMPRESS_DATA[activeMode] || COMPRESS_DATA.dem;
  if (compressPick >= rows.length) compressPick = rows.length - 1;
  let out = '<title>Codec Size &amp; Fidelity Comparison</title>' + BADGE_DEFS;
  out += '<text x="28" y="34" fill="var(--ink)" font-size="13.5" font-weight="700">Click any codec row to inspect size &amp; fidelity</text>';

  rows.forEach((r, i) => {
    const y = 52 + i * 62;
    const sel = i === compressPick;
    const barW = Math.max(18, Math.round(3.4 * r.pct));
    out += '<g class="hit' + (sel ? ' mark' : '') + '" role="button" tabindex="0" data-ci="' + i + '">';
    out += '<rect class="bar-hit" x="24" y="' + y + '" width="592" height="50" rx="9" fill="' + (sel ? 'var(--pale)' : 'var(--tile-idle)') + '" stroke="' + (sel ? 'var(--red)' : 'var(--tile-stroke)') + '" stroke-width="' + (sel ? 1.8 : 1.2) + '"/>';
    out += '<text x="40" y="' + (y + 30) + '" fill="var(--ink)" font-size="12.5" font-weight="700">' + esc(r.label) + '</text>';
    out += '<rect x="210" y="' + (y + 18) + '" width="340" height="14" rx="7" fill="var(--shade)"/>';
    out += '<rect x="210" y="' + (y + 18) + '" width="' + barW + '" height="14" rx="7" fill="' + (i === 0 ? 'var(--silver)' : sel ? 'var(--red)' : 'var(--ok)') + '"/>';
    out += renderBadge(580, y + 25, r.size, i === rows.length - 1 ? 'ok' : i === 0 ? 'step' : 'end', { w: 72, h: 24, rx: 7, fontSize: 11 });
    out += '</g>';
  });

  svg.setAttribute('viewBox', '0 0 640 318');
  svg.innerHTML = out;
  const cur = rows[compressPick];
  el('detail').textContent = cur.label + ' · ' + cur.size;
  el('caption').innerHTML = '<b>' + esc(cur.label) + ':</b> ' + esc(cur.note);

  all('#stageSvg .hit').forEach(g => {
    const pick = () => { compressPick = +g.dataset.ci; drawCompressStage(false); };
    g.onclick = pick;
    g.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); } };
  });
  if (shouldAnimate) animateSequence(svg);
}

const SAFETY_SCENES = {
  ok: {
    steps: [
      { id: '01', name: 'Source', sub: 'Read-only', role: 'start' },
      { id: '02', name: 'Temp File', sub: '.ro_tmp_4812', role: 'step' },
      { id: '03', name: '7-Pt Verify', sub: '7 / 7 PASS', role: 'step' },
      { id: '04', name: 'Atomic Swap', sub: 'os.replace()', role: 'ok' }
    ],
    sourceStatus: 'Untouched (read-only)',
    targetStatus: 'Promoted after 7-point check',
    caption: '<b>Normal run:</b> Temp output is promoted only after verifying size, bands, CRS, geotransform, NoData, and mask.'
  },
  cancel: {
    steps: [
      { id: '01', name: 'Source', sub: 'Read-only', role: 'start' },
      { id: '02', name: 'Temp File', sub: 'Aborted 44%', role: 'start' },
      { id: '03', name: 'Cleanup', sub: 'Temp deleted', role: 'step' },
      { id: '04', name: 'Target', sub: 'Unchanged', role: 'end' }
    ],
    sourceStatus: '100% Untouched',
    targetStatus: 'No half-written file created',
    caption: '<b>Cancel mid-write:</b> Worker detects cancel_file within 0.2 s, stops encoding, and deletes the temporary file.'
  },
  drift: {
    steps: [
      { id: '01', name: 'Source', sub: 'NoData -9999', role: 'start' },
      { id: '02', name: 'Temp File', sub: 'Encoded', role: 'step' },
      { id: '03', name: '7-Pt Verify', sub: 'FAIL NoData', role: 'start' },
      { id: '04', name: 'Blocked', sub: 'Temp discarded', role: 'end' }
    ],
    sourceStatus: '100% Untouched',
    targetStatus: 'Existing deliverable preserved',
    caption: '<b>Verification failure:</b> If CRS or NoData drifts in the temp file, verify.compare() aborts promotion.'
  }
};

function drawSafetyStage(shouldAnimate) {
  const svg = el('stageSvg');
  const sc = SAFETY_SCENES[activeMode] || SAFETY_SCENES.ok;
  let out = '<title>Safe-by-Design Pipeline</title>' + BADGE_DEFS;

  for (let i = 0; i < 3; i++) {
    const x1 = 148 + i * 150, x2 = x1 + 36;
    out += '<line class="seq-seg" x1="' + x1 + '" y1="108" x2="' + x2 + '" y2="108" stroke="var(--accent)" stroke-width="2.8"/>';
    out += '<path transform="translate(' + (x2 - 4) + ' 108)" d="M-5 -5 L6 0 L-5 5 L-2.5 0Z" fill="var(--accent)"/>';
  }

  sc.steps.forEach((st, i) => {
    const x = 34 + i * 150;
    out += '<g class="hit">';
    out += '<rect x="' + x + '" y="66" width="114" height="84" rx="10" fill="var(--tile-idle)" stroke="var(--tile-stroke)" stroke-width="1.5"/>';
    out += renderBadge(x + 57, 66, st.id + ' ' + st.name.toUpperCase(), st.role, { w: 98, h: 22, rx: 7, fontSize: 10 });
    out += '<text x="' + (x + 57) + '" y="114" text-anchor="middle" fill="var(--ink)" font-size="12" font-weight="700">' + esc(st.sub) + '</text>';
    out += '</g>';
  });

  // Two summary cards at bottom
  out += '<rect x="34" y="182" width="278" height="90" rx="10" fill="var(--surface)" stroke="var(--line)" stroke-width="1.4"/>';
  out += '<text x="52" y="212" fill="var(--dim)" font-size="12" font-weight="600">SOURCE FILE</text>';
  out += '<text x="52" y="242" fill="var(--ok)" font-size="14" font-weight="700">' + esc(sc.sourceStatus) + '</text>';

  out += '<rect x="328" y="182" width="278" height="90" rx="10" fill="var(--surface)" stroke="var(--line)" stroke-width="1.4"/>';
  out += '<text x="346" y="212" fill="var(--dim)" font-size="12" font-weight="600">TARGET DELIVERABLE</text>';
  out += '<text x="346" y="242" fill="var(--ink)" font-size="14" font-weight="700">' + esc(sc.targetStatus) + '</text>';

  svg.setAttribute('viewBox', '0 0 640 318');
  svg.innerHTML = out;
  el('detail').textContent = 'Source: ' + sc.sourceStatus + ' · Target: ' + sc.targetStatus;
  el('caption').innerHTML = sc.caption;
  if (shouldAnimate) animateSequence(svg);
}

function drawActiveSlide(shouldAnimate = true) {
  const s = SLIDES[slideIndex];
  if (s.id === 'cog') drawCogStage(shouldAnimate);
  else if (s.id === 'autoroute') drawAutoRouteStage(shouldAnimate);
  else if (s.id === 'compress') drawCompressStage(shouldAnimate);
  else drawSafetyStage(shouldAnimate);
}

function renderSlide(idx, shouldAnimate = true) {
  slideIndex = ((idx % SLIDES.length) + SLIDES.length) % SLIDES.length;
  const s = SLIDES[slideIndex];
  activeMode = s.modes[0][0];

  all('#slidePills button').forEach((b, i) => b.setAttribute('aria-selected', String(i === slideIndex)));
  const counterText = (slideIndex + 1) + ' / ' + SLIDES.length;
  el('slideCounter').textContent = counterText;
  el('slideMobileCounter').textContent = counterText;

  el('slideTag').textContent = s.tag;
  el('slideTitle').textContent = s.title;
  el('slideDesc').textContent = s.desc;
  el('slideChips').innerHTML = s.chips.map(c => '<span>' + esc(c) + '</span>').join('');
  el('slideAction').href = s.actionHref;
  el('slideAction').textContent = s.actionText;

  el('modes').innerHTML = s.modes.map(([id, label]) => '<button type="button" data-m="' + id + '">' + esc(label) + '</button>').join('');
  const syncModes = () => all('[data-m]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.m === activeMode)));
  all('[data-m]').forEach(b => b.onclick = () => {
    activeMode = b.dataset.m;
    syncModes();
    if (s.id === 'cog') el('subSelect').hidden = activeMode !== 'cog';
    drawActiveSlide(true);
  });
  syncModes();

  const sub = el('subSelect');
  if (s.subOptions) {
    sub.hidden = activeMode !== 'cog';
    sub.innerHTML = s.subOptions.map(([v, l]) => '<option value="' + v + '">' + esc(l) + '</option>').join('');
    sub.value = cogZoom;
    sub.onchange = () => { cogZoom = sub.value; drawActiveSlide(false); };
  } else {
    sub.hidden = true;
  }

  drawActiveSlide(shouldAnimate);
}

// Initialize slider
el('slidePills').innerHTML = SLIDES.map((s, i) =>
  '<button type="button" role="tab" aria-selected="' + (i === 0) + '" data-slide="' + i + '">' + esc(s.tab) + '</button>'
).join('');
all('#slidePills button').forEach(b => b.onclick = () => renderSlide(+b.dataset.slide, true));
el('prevSlide').onclick = () => renderSlide(slideIndex - 1, true);
el('nextSlide').onclick = () => renderSlide(slideIndex + 1, true);
el('prevSlideMobile').onclick = () => renderSlide(slideIndex - 1, true);
el('nextSlideMobile').onclick = () => renderSlide(slideIndex + 1, true);
el('replayBtn').onclick = () => drawActiveSlide(true);

el('showcase').addEventListener('keydown', e => {
  if (e.target.closest('select, input, button.hit')) return;
  if (e.key === 'ArrowLeft') { e.preventDefault(); renderSlide(slideIndex - 1, true); }
  else if (e.key === 'ArrowRight') { e.preventDefault(); renderSlide(slideIndex + 1, true); }
});

let touchStartX = null;
el('showcase').addEventListener('touchstart', e => {
  if (e.touches.length === 1) touchStartX = e.touches[0].clientX;
}, { passive: true });
el('showcase').addEventListener('touchend', e => {
  if (touchStartX === null || e.changedTouches.length !== 1) return;
  const dx = e.changedTouches[0].clientX - touchStartX;
  touchStartX = null;
  if (Math.abs(dx) > 55) renderSlide(slideIndex + (dx < 0 ? 1 : -1), true);
}, { passive: true });

// Section 2: Benchmarks
const BENCHMARKS = {
  drone: {
    title: '1.10-GP Drone Orthophoto',
    dims: '30,999 × 35,552 · 1.0 cm/px · EPSG:32632',
    badge: '−96.5% vs raw',
    img: 'images/example-1cm-gigapixel-cog.png',
    alt: 'Whole 1.10-gigapixel Kråkerøy Kirke drone orthophoto compressed to a 116.8 MB WebP COG',
    summary: 'Starting from a 3.31 GB uncompressed BigTIFF of the Kråkerøy Kirke drone survey, WebP q75 COG compressed the entire raster to 116.8 MB (−25.6% smaller than the OpenAerialMap JPEG COG) while keeping all 7 overviews and its transparency mask.',
    before: '3.31 GB raw',
    after: '116.8 MB',
    codec: 'WebP q75 COG',
    check: '7 overviews · 37.83 dB',
    pct: 4,
    cli: 'python -m rasteropt --cli cog drone_ortho_1cm_gigapixel_rgb.tif -c WEBP -q 75'
  },
  nlcd: {
    title: 'Full-CONUS NLCD 2021 Land Cover',
    dims: '161,190 × 104,424 · 16.83 GP UInt8 Palette',
    badge: '−90.4% vs raw',
    img: 'images/example-conus-nlcd-cog.png',
    alt: 'Whole Continental US NLCD 2021 land-cover map optimized bit-exact to a 1.621 GB ZSTD COG',
    summary: 'Streamed the entire contiguous United States (16.83 billion categorical pixels) with ZSTD max effort and sparse empty-tile skipping in 78.4 s—smaller than USGS LZW (1.636 GB) with 0 class mismatches and all 11 NEAREST overviews preserved.',
    before: '16.83 GB raw',
    after: '1.621 GB',
    codec: 'ZSTD Sparse COG',
    check: 'Bit-exact (0 diffs)',
    pct: 10,
    cli: 'python -m rasteropt --cli cog nlcd_2021_conus_30m_palette.tif -c ZSTD --effort max --sparse'
  },
  dem: {
    title: 'Christchurch DEM',
    dims: '9,600 × 14,400 · Float32 · 1 m/px',
    badge: '69% smaller',
    img: 'images/city-1.webp',
    alt: 'Color hillshade of a detail from the optimized Christchurch surface model',
    summary: 'Four LINZ tiles joined into one uncompressed GeoTIFF. The color hillshade shows a detail of the LERC output. Lossless ZSTD produced 417 MiB.',
    before: '527.4 MiB',
    after: '165.5 MiB',
    codec: 'LERC + DEFLATE',
    check: '±1 cm limit',
    pct: 31.4,
    cli: 'python -m rasteropt --cli cog "Christchurch DSM 1m 2020-21 2x2 uncompressed.tif" -c LERC_DEFLATE --max-z-error 0.01'
  }
};

function showBenchmark(key) {
  const b = BENCHMARKS[key] || BENCHMARKS.drone;
  all('[data-bench]').forEach(btn => btn.setAttribute('aria-pressed', String(btn.dataset.bench === key)));
  el('benchLink').href = b.img;
  el('benchImg').src = b.img;
  el('benchImg').alt = b.alt;
  el('benchTitle').textContent = b.title;
  el('benchDims').textContent = b.dims;
  el('benchBadge').textContent = b.badge;
  el('benchSummary').textContent = b.summary;
  el('benchBefore').textContent = b.before;
  el('benchAfter').textContent = b.after;
  el('benchCodec').textContent = b.codec;
  el('benchCheck').textContent = b.check;
  el('benchBarBefore').textContent = b.before;
  el('benchBarAfter').textContent = b.after;
  el('benchOptBar').style.width = b.pct + '%';
  el('benchCli').textContent = b.cli;
}
all('[data-bench]').forEach(btn => btn.onclick = () => showBenchmark(btn.dataset.bench));
el('benchCopy').onclick = async () => {
  const txt = el('benchCli').textContent;
  try { await navigator.clipboard.writeText(txt); el('benchCopy').textContent = 'Copied!'; }
  catch { el('benchCopy').textContent = 'Select text'; }
  setTimeout(() => { el('benchCopy').textContent = 'Copy'; }, 1600);
};

// Section 3: App Tour
const TOURS = {
  optimize: {
    title: 'Batch Optimize to COG with live size estimates',
    desc: 'Queue mixed folders, preview grid-sampled output sizes before running, and pick presets or custom codecs in one clean pane.',
    link: 'images/cloud-optimize.png',
    shots: [
      { src: 'images/cloud-optimize.png', alt: 'Optimize to COG workspace with queued rasters and Configure pane', cap: 'Optimize (COG) workspace with grid-sampled size estimates.' }
    ]
  },
  inspect: {
    title: 'Inspect properties, histograms & COG validation',
    desc: 'Check coordinate systems, extents, pixel size, band health notes, colour-ramps for DEMs, and GDAL COG validation before converting.',
    link: 'images/inspect.png',
    shots: [
      { src: 'images/inspect.png', alt: 'Inspect workspace showing raster metadata, quick-look DEM preview, and COG check', cap: 'Inspect workspace with DEM preview and COG validator.' }
    ]
  },
  advisor: {
    title: 'Benchmark codecs on sample windows with Codec Advisor',
    desc: 'Compare estimated whole-raster size, write/read speed, and fidelity (PSNR or max elevation error) across every suitable codec.',
    link: 'images/codec-advisor.png',
    shots: [
      { src: 'images/codec-advisor.png', alt: 'Codec Advisor ranking codecs by estimated size, speed, and fidelity', cap: 'Codec Advisor benchmarking DEFLATE, ZSTD, LERC, JPEG, and WebP.' }
    ]
  },
  results: {
    title: 'Verified batch results & native dark mode',
    desc: 'Inspect per-file savings after each batch completes, or switch smoothly to dark mode matching your OS.',
    link: 'images/results.png',
    shots: [
      { src: 'images/results.png', alt: 'Batch results showing 3 of 3 converted and 59% storage saved', cap: 'Batch results summary with per-file verification.' },
      { src: 'images/compress-dark.png', alt: 'Compress workspace in dark theme', cap: 'Compress workspace in dark mode.' }
    ]
  }
};

function showTour(key) {
  const t = TOURS[key] || TOURS.optimize;
  all('[data-tour]').forEach(btn => btn.setAttribute('aria-pressed', String(btn.dataset.tour === key)));
  el('tourTitle').textContent = t.title;
  el('tourDesc').textContent = t.desc;
  el('tourFullLink').href = t.link;
  const wrap = el('tourShots');
  wrap.className = 'tour-shots' + (t.shots.length > 1 ? ' two' : '');
  wrap.innerHTML = t.shots.map(s =>
    '<a href="' + s.src + '" target="_blank" rel="noopener"><img src="' + s.src + '" alt="' + esc(s.alt) + '" loading="lazy"><div class="tour-cap">' + esc(s.cap) + '</div></a>'
  ).join('');
}
all('[data-tour]').forEach(btn => btn.onclick = () => showTour(btn.dataset.tour));

// Section 4: Platform Parity
const PARITY = [
  { cap: 'Optimize (COG) & Compress (GeoTIFF)', d: true, c: true, q: true, r: true },
  { cap: 'LERC / LERC_DEFLATE / LERC_ZSTD + max error', d: true, c: true, q: true, r: true },
  { cap: '4th-Band Choice (auto / data / alpha) & Sparse Tiles', d: true, c: true, q: true, r: true },
  { cap: 'Polygon Clip (SQL filter, crop, all-touched)', d: true, c: true, q: true, r: false },
  { cap: 'Inspect + COG Validator + Codec Advisor', d: true, c: true, q: true, r: true },
  { cap: 'Grid-Sampled Output Size Estimate (± range)', d: true, c: false, q: false, r: false },
  { cap: '7-Point Source Safety Verification', d: true, c: true, q: true, r: true }
];
const yes = '<span class="chk-ok" aria-label="Supported">✓</span>';
const no = '<span class="chk-no" aria-label="Not applicable">—</span>';
el('parityBody').innerHTML = PARITY.map(r =>
  '<tr><td><strong>' + esc(r.cap) + '</strong></td><td>' + (r.d ? yes : no) + '</td><td>' + (r.c ? yes : no) + '</td><td>' + (r.q ? yes : no) + '</td><td>' + (r.r ? yes : no) + '</td></tr>'
).join('');

// Section 5: Searchable Guide
const topics = all('.topic'), query = el('filter');
let beforeSearch = null;
query.addEventListener('input', () => {
  const words = query.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
  if (words.length && !beforeSearch) beforeSearch = topics.map(d => d.open);
  let count = 0;
  topics.forEach((item, i) => {
    const content = (item.id + ' ' + item.textContent).toLowerCase();
    item.hidden = !words.every(w => content.includes(w));
    if (!item.hidden) count++;
    if (words.length) item.open = !item.hidden;
    else if (beforeSearch) item.open = beforeSearch[i];
  });
  if (!words.length) beforeSearch = null;
  el('matches').textContent = words.length ? (count === 0 ? 'No matching topics. Try “LERC”, “NIR” or “GDAL”.' : count + ' matching topic' + (count === 1 ? '' : 's')) : '';
});

// Theme switcher
function syncTheme() {
  const root = document.documentElement;
  all('#theme button').forEach(b => {
    b.setAttribute('aria-pressed', String(root.dataset.theme === b.value));
    b.onclick = () => {
      root.dataset.theme = b.value;
      try { localStorage.setItem('ro-docs-theme', b.value); } catch {}
      syncTheme();
    };
  });
}

// Download links: they open the latest release page, and go straight to its files once GitHub has named them,
// so they never point to a version that is not out yet
fetch('https://api.github.com/repos/MustafaMohammedain/Raster_Optimizer/releases/latest')
  .then(r => r.ok ? r.json() : Promise.reject(r.status))
  .then(release => {
    const files = { setup: /win64.*setup\.exe$/, portable: /win64.*\.zip$/ };
    for (const [kind, name] of Object.entries(files)) {
      const file = release.assets.find(a => name.test(a.name));
      if (!file) continue;
      all('[data-download=' + kind + ']').forEach(a => { a.href = file.browser_download_url; });
      all('[data-size=' + kind + ']').forEach(s => { s.textContent = ' \u00a0·\u00a0 ' + Math.round(file.size / 1048576) + ' MB'; });
    }
  })
  .catch(() => {});

syncTheme();
renderSlide(0, true);
showBenchmark('drone');
showTour('optimize');
