/* Raster Optimizer front end (served by rasteropt/app.py; talks to it through /api/*).
   Optimize / Compress: raster table (what will happen to each file, then what happened)
   with the batch bar below it, and the Configure panel on the right. Inspect and Advisor
   are three-panel views. Settings, GDAL environment, help and paste are dialogs. */
'use strict';
// Raster Optimizer interface, part 1 of 10: constants, icons, help texts, defaults, presets and the shared state S.
// The parts are classic scripts loaded in order by index.html and share one global scope.

const TOKEN = window.RO_TOKEN || '';
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

const QMARK_SVG = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M5.95 5.95C5.95 4.7 6.85 3.9 8.05 3.9c1.25 0 2.15.8 2.15 1.95 0 1-.75 1.6-1.45 2.1-.5.35-.7.7-.7 1.4"/><circle cx="8.05" cy="11.95" r="1.05" fill="currentColor" stroke="none"/></svg>';

const ICON = {
  ok:'<svg class="i ic-ok" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M8 12.5l3 3 5-6"/></svg>',
  err:'<svg class="i ic-err" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16h.01"/></svg>',
  warn:'<svg class="i ic-warn" viewBox="0 0 24 24"><path d="M12 3l9.5 17h-19z"/><path d="M12 10v4M12 17h.01"/></svg>',
  x:'<svg class="i" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg>',
  more:'<svg class="i" viewBox="0 0 24 24"><circle cx="5.5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="18.5" cy="12" r="1.3"/></svg>',
  file:'<svg class="i" viewBox="0 0 24 24" style="color:var(--faint)"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/></svg>',
  folder:'<svg class="i" viewBox="0 0 24 24"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>',
  upload:'<svg class="i" viewBox="0 0 24 24"><path d="M12 16V5M7 10l5-5 5 5M5 20h14"/></svg>',
  play:'<svg class="i" viewBox="0 0 24 24"><path d="M7 4l13 8-13 8z"/></svg>',
  stop:'<svg class="i" viewBox="0 0 24 24"><path d="M6 6h12v12H6z"/></svg>',
  info:'<svg class="i" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/></svg>',
  search:'<svg class="i" viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/></svg>',
  bench:'<svg class="i" viewBox="0 0 24 24"><path d="M4 19h16"/><path d="M7 16V10M12 16V5M17 16v-4"/></svg>',
  skip:'<svg class="i ic-skip" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M9 8.5l4 3.5-4 3.5M14.5 8.5v7"/></svg>',
  retry:'<svg class="i" viewBox="0 0 24 24"><path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/></svg>',
  open:'<svg class="i" viewBox="0 0 24 24"><path d="M14 4h6v6M20 4l-9 9"/><path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/></svg>',
  sun:'<svg class="i" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
  moon:'<svg class="i" viewBox="0 0 24 24"><path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/></svg>',
  monitor:'<svg class="i" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/></svg>',
  check:'<svg class="i" viewBox="0 0 24 24"><path d="M5 12l5 5L20 7"/></svg>',
  paste:'<svg class="i" viewBox="0 0 24 24"><path d="M9 3h6v3H9z"/><path d="M7 4.5H5v16.5h14V4.5h-2"/></svg>',
  chev:'<svg class="i echev" viewBox="0 0 24 24"><path d="m9 6 6 6-6 6"/></svg>',
  // COG status: a filled seal, check (valid) or cross (not a COG)
  cogOk:'<svg class="cog-ic ok" viewBox="0 0 24 24"><path d="M12 1.8l2.6 1.9 3.2-.1 1 3 2.6 1.9-1 3 1 3-2.6 1.9-1 3-3.2-.1L12 22.2l-2.6-1.9-3.2.1-1-3L2.6 15.5l1-3-1-3 2.6-1.9 1-3 3.2.1z"/><path class="mk" d="M7.8 12.3l2.7 2.7 5.7-6"/></svg>',
  cogNo:'<svg class="cog-ic no" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><path class="mk" d="M8.5 8.5l7 7M15.5 8.5l-7 7"/></svg>',
  cogErr:'<svg class="cog-ic err" viewBox="0 0 24 24"><path d="M12 2.5 22 20.5H2z"/><path class="mk" d="M12 9.5v5M12 17.3v.2"/></svg>',
};
for (const k in ICON) ICON[k] = ICON[k].replace('<svg ', '<svg aria-hidden="true" ');

const PARAM_HELP = {
  presets: {
    title: 'Sliding Presets & Auto-Route',
    body: 'Pre-configured compression, tile size, and resampling bundles tuned for common geospatial rasters. Use "+ Save" to store your own.',
    tip: 'Pick "Auto-route" to process mixed orthophotos, DEMs, and thematic maps in one batch automatically.'
  },
  multithread: {
    title: 'Use All CPU Cores',
    body: 'Sets GDAL_NUM_THREADS=ALL_CPUS so tile compression runs across every CPU core simultaneously.',
    tip: 'Recommended: On. Use Advisor, Read Speed to measure the effect on your PC.'
  },
  parallel: {
    title: 'Parallel Files',
    body: 'Processes multiple smaller rasters (under 256 MB uncompressed) concurrently on SSDs. Large rasters always run one at a time using all threads.',
    tip: 'Recommended: Auto (avoids thrashing HDDs or network drives).'
  },
  cache_mb: {
    title: 'GDAL RAM Cache',
    body: 'Memory budget for GDAL block caching. Set to 0 (Auto) to let Raster Optimizer switch to streaming cache on multi-GB rasters automatically.',
    tip: 'Recommended: 0 (Auto).'
  },
  sparse_tiles: {
    title: 'Sparse Empty Tiles',
    body: 'Writes SPARSE_OK=TRUE so completely empty/NoData tiles take zero bytes on disk instead of storing blank blocks.',
    tip: 'Great for irregular corridors or clipped footprints with large empty margins; leave Off for maximum legacy viewer compatibility.'
  },
  keep_smaller: {
    title: 'Size Guard (Skip If Larger)',
    body: 'In Compress mode, compares output size to input size and discards the output if the file did not shrink.',
    tip: 'Useful for folders that already contain pre-compressed imagery.'
  },
  notify: {
    title: 'Batch Completion Alert',
    body: 'Plays a chime and/or shows a Windows notification when a batch lasting longer than 20 seconds finishes.',
    tip: 'Default: Sound & notification combined.'
  },
  dryrun: {
    title: 'Output size and Disk Budget',
    body: 'After a raster is inspected, the app encodes real tiles spread over the whole raster (including blank margins) with your exact settings, measures the overview levels the same way, and shows the output size with a 95% range. Pixel size and clip are applied before measuring; the black-border mask is not. It re-measures when you change a setting; Re-measure runs it again.',
    tip: 'The size and the disk check appear once the measurement is done. After a batch, Results shows the estimate next to the real size.'
  },
  compression: {
    title: 'Compression Codec',
    body: 'Algorithm used to compress raster tiles. Lossless shows ZSTD and DEFLATE (exact pixel values). Lossy shows LERC+DEFLATE for DEMs and scientific rasters (every pixel within the max error you set) and JPEG / WebP for 8-bit imagery. LZW, LERC and LERC+ZSTD are under Advanced codecs. Advisor measures all suitable codecs on your raster.',
    tip: 'Orthophotos: JPEG or WebP. DEM/DSM: ZSTD (lossless) or LERC+DEFLATE (lossy). Thematic: DEFLATE.'
  },
  quality_mode: {
    title: 'Lossless or Lossy',
    body: 'Lossless keeps every pixel value exactly (ZSTD, DEFLATE). Lossy makes much smaller files and lets pixels change: within the LERC max error you set for DEMs, or by JPEG / WebP quality for imagery. With Auto-route on, Lossless also keeps RGB imagery lossless (ZSTD / DEFLATE instead of JPEG).',
    tip: 'Measured on a 5 cm LiDAR DSM: LERC+DEFLATE at 1 mm was 64% smaller than lossless DEFLATE, at 1 cm 82% smaller.'
  },
  keep_lossless_lerc: {
    title: 'Keep LERC (lossless)',
    body: 'LERC at max error 0 hardly compresses float rasters: on a 5 cm LiDAR DSM it was about twice the size of ZSTD or DEFLATE with predictor 3, with the same pixels. So float rasters are written with ZSTD (or DEFLATE) and predictor 3 instead. Turn this on only if you need LERC itself, for example when a receiving system expects LERC.',
    tip: 'Integer rasters always keep LERC: it is lossless and compact for them.'
  },
  effort: {
    title: 'Compression Level',
    body: 'Trade-off between encoding speed and output file size for DEFLATE, ZSTD, LERC+DEFLATE, and LERC+ZSTD COGs. The lossless stage stays exact.',
    tip: 'Balanced for daily work; Smallest for archives or cloud publishing.'
  },
  zlevel: {
    title: 'DEFLATE Level (1–9)',
    body: 'Controls zlib compression strength for DEFLATE and LERC+DEFLATE GeoTIFFs. Higher levels write smaller files more slowly; read speed stays identical.',
    tip: 'Recommended: 6 (Balanced) or 9 (Maximum savings).'
  },
  zstd_level: {
    title: 'ZSTD Level (1–22)',
    body: 'Zstandard compression strength for ZSTD and LERC+ZSTD GeoTIFFs. Levels 3–9 offer strong ratios at very high throughput.',
    tip: 'Recommended: 6 for everyday DEMs; 12–18 for archival storage.'
  },
  quality: {
    title: 'Lossy Quality (40–100)',
    body: 'Visual fidelity vs. file size for JPEG and WebP imagery. JPEG stores RGB as YCbCr; an alpha band becomes an internal on/off transparency mask (partial transparency is not kept). A 4th band that is not alpha (e.g. NIR) stays a band.',
    tip: 'Recommended: 80–85 for orthophotos.'
  },
  fourth_band: {
    title: '4th band of a 4-band 8-bit raster',
    body: 'Auto follows the file: a band marked alpha is transparency unless its values are not strictly 0 / 255 (then the raster stays lossless), and an unmarked 4th band (NIR) is data. Data keeps band 4 as an ordinary band, lossless, even if it is marked alpha. Transparency treats band 4 as alpha even if it is not marked; JPEG then stores it as an on/off mask and partial transparency is not kept.',
    tip: 'Leave on Auto unless a drone or satellite product marks its bands wrongly.'
  },
  nodata_mask: {
    title: 'Exact NoData edges (JPEG, WebP)',
    body: 'JPEG and WebP change pixel values, so along the edge of a NoData area some pixels no longer hold the NoData value and show as a thin fringe. With this on, the NoData area is stored as an on/off mask beside the image, which stays exact, and the NoData value is removed. A pixel is masked only when every band holds the NoData value.',
    tip: 'Measured on a 2.4-megapixel RGB test image: 31,438 wrong edge pixels without it, none with it, and the file was 2% larger. QGIS and ArcGIS Pro show the mask as transparency.'
  },
  max_z_error: {
    title: 'LERC Max Error (MAX_Z_ERROR)',
    body: 'Maximum allowed error per pixel. In cm, it is converted for each raster from the height unit stored in the file (metres, feet, US survey feet); a file that names no height unit is taken as metres. "Raster\'s units" uses the number as it is, for data that is not a height, such as temperature. 0 is lossless; LERC uses no TIFF predictor. On float rasters, 0 is written as ZSTD (or DEFLATE) with predictor 3 instead, because lossless LERC barely compresses floats. Note: some readers (e.g. GeoServer\'s default imageio-ext GeoTIFF reader) require the GDAL-backed reader to open LERC files.',
    tip: 'Use 0 for exact values, or 0.1 to 1 cm on Float32 DEMs for much smaller files.'
  },
  predictor: {
    title: 'TIFF Predictor',
    body: 'Encodes differences between neighboring pixels before lossless compression so smooth gradients compress dramatically smaller.',
    tip: 'Auto picks: 3 (Float) for Float32/64 DEMs, 2 (Horizontal) for 8/16-bit imagery, 1 (None) for palette maps.'
  },
  tiled: {
    title: 'Internal Tiling',
    body: 'Stores pixels in rectangular tiles rather than full-width strips so GIS viewers read only the tiles visible on screen.',
    tip: 'Off by default in Compress to keep simple GeoTIFFs lightweight; turn On for large GIS layers.'
  },
  blocksize: {
    title: 'Tile Size (Block Dimensions)',
    body: 'Width and height of each internal tile in pixels.',
    tip: 'Recommended: 512 × 512 px for general GIS & COG; 256 × 256 px for small thematic layers.'
  },
  bigtiff: {
    title: 'BigTIFF Container',
    body: 'Classic GeoTIFFs are capped at 4 GB. BigTIFF uses 64-bit offsets for arbitrarily large rasters.',
    tip: 'Recommended: Auto (IF_SAFER).'
  },
  overviews: {
    title: 'Overview Pyramids',
    body: 'Pre-computed reduced-resolution levels embedded inside the GeoTIFF so zooming out is instantaneous in QGIS, ArcGIS Pro, and web maps.',
    tip: 'Each level has a quarter of the pixels of the one above, so the pyramid adds at most about one third of the full-resolution pixel count.'
  },
  resample: {
    title: 'Resample Pixel Size',
    body: 'Re-grids the raster to a target pixel resolution (in CRS units) in the same warp pass.',
    tip: 'Example: 2 cm → 0.10 m keeps 1/25 of the pixels (5 × 5 fewer).'
  },
  clip: {
    title: 'Clip Mask',
    body: 'Cuts each raster to polygons from a GPKG, SHP, KML/KMZ, or GeoJSON file. Automatically checks spatial overlap beforehand and highlights out-of-bounds rasters in red.',
    tip: 'Expand "Advanced clip options" for SQL attribute filters, custom NoData values, or cropping controls.'
  },
  clip_where: {
    title: 'Attribute Filter (SQL)',
    body: 'Optional OGR SQL WHERE clause to clip only against matching polygon features inside the vector layer.',
    tip: 'Example: status = \'approved\' OR phase = 2'
  },
  clip_mode: {
    title: 'Outside Polygon Fill',
    body: 'Controls how pixels outside the clip polygon are masked: Auto picks Alpha for RGB orthos and NoData for elevation/single-band rasters.',
    tip: 'Keep Auto unless downstream tools require an explicit NoData value.'
  },
  mask_black: {
    title: 'Mask Black Border',
    body: 'Makes every pure-black (0, 0, 0) pixel transparent. This removes the black border around many orthophotos; pure-black pixels inside the image become transparent too.',
    tip: 'Only applies to 3-band Byte RGB rasters without an alpha band.'
  },
  output_folder: {
    title: 'Output Destination',
    body: 'Folder where processed rasters are written. Switch on "Same folder" to write each output beside its input.',
    tip: 'Inputs are never overwritten: an output named like its own input fails, and one named like another input gets _2.'
  },
  suffix: {
    title: 'Filename Suffix',
    body: 'Text appended before .tif (e.g. ortho.tif → ortho_COG.tif).',
    tip: 'Keep a non-empty suffix when saving in the same folder as input.'
  },
  if_exists: {
    title: 'Conflict Behavior',
    body: 'Choose whether to overwrite existing outputs, skip already-complete outputs, or auto-rename with _2, _3.',
    tip: 'Skip existing automatically detects and re-runs incomplete outputs from cancelled batches.'
  },
  advisor_file: {
    title: 'Target Raster',
    body: 'Choose one representative raster (or click a queued file chip) to benchmark codecs or disk read speed.',
    tip: 'Testing one tile takes seconds and guides settings for the whole folder.'
  },
  advisor_mode: {
    title: 'Advisor Test Mode',
    body: 'Codec Advisor tries every suitable codec on sample windows and reports size, speed and fidelity (PSNR for 8-bit data, otherwise the largest error). Read Speed converts strips of a large raster with different GDAL cache and thread settings and times them.',
    tip: 'Use Codecs when deciding between ZSTD, DEFLATE, LERC+ZSTD, JPEG and WebP.'
  },
  advisor_sample: {
    title: 'Sample Window Size',
    body: 'Dimensions of the crop extracted for codec comparison.',
    tip: '4096 × 4096 px balances accuracy and speed.'
  },
  advisor_spread: {
    title: 'Sampling Strategy',
    body: 'Center window tests one crop; 5 windows samples across center and corners for heterogeneous imagery.',
    tip: 'Use 5 windows for corridors or partially empty mosaics.'
  },
  advisor_rows: {
    title: 'Strip Height',
    body: 'Number of rows read per cold-disk speed test configuration (each config reads a fresh strip).',
    tip: 'Best run on a large (>500 MB) raster.'
  },
};

const ADVANCED_DEFAULTS = {
  multithread: true,
  files_at_once: 'auto',
  cache_mb: 0,
  sparse_tiles: false,
  keep_smaller: false,
  bigtiff: 'IF_SAFER',
  notify: 'both',
};

const DEFAULT_FORM = {
  mode: 'cog',
  auto_route: false,
  compression: 'DEFLATE',
  effort: 'balanced',
  zlevel: 6,
  zstd_level: 6,
  jpeg_quality: 80,
  max_z_error: 0,
  max_z_error_unit: 'cm',        // 'cm': converted to each raster's height unit; 'file': the raster's own numbers
  quality_mode: 'lossless',
  type_chosen: false,            // the codec list unlocks once Lossless or Lossy is chosen
  adv_codecs: false,
  keep_lossless_lerc: false,
  fourth_band: 'auto',
  nodata_mask: false,
  predictor: 'auto',
  tiled: true,
  blocksize: 512,
  overviews: true,
  resampling: 'AUTO',
  compress_tiled: false,
  compress_blocksize: 512,
  compress_overviews: false,
  compress_resampling: 'AUTO',
  mask_black: false,
  pixel_size_enabled: false,
  pixel_size: '',
  pixel_resampling: 'AUTO',
  clip_enabled: false,
  clip_path: '',
  clip_layer: '',
  clip_where: '',
  clip_mode: 'auto',
  clip_nodata: '',
  clip_crop: true,
  clip_all_touched: false,
  same_folder: false,
  output_folder: '',
  output_suffix: '_COG',
  if_exists: 'rename',
  ...ADVANCED_DEFAULTS,
  recursive: false,
  folder_filter: '*.tif;*.tiff;*.img;*.asc;*.jp2;*.vrt',
  _v5_notify: true,
  _v11_cog_ovr: true,
};

const PRESETS = {
  ortho:    { label: 'RGB Ortho',   cog: { compression: 'JPEG', jpeg_quality: 80, blocksize: 512, overviews: true, resampling: 'AUTO' },
                                    compress: { compression: 'JPEG', jpeg_quality: 85 } },
  dem:      { label: 'DEM',   cog: { compression: 'ZSTD', effort: 'balanced', blocksize: 512, overviews: true, resampling: 'AVERAGE' },
                                    compress: { compression: 'ZSTD', zstd_level: 6, predictor: 'auto' } },
  dem_lossy: { label: 'DEM', cog: { compression: 'LERC_DEFLATE', max_z_error: 1, max_z_error_unit: 'cm', effort: 'balanced', blocksize: 512, overviews: true, resampling: 'AVERAGE' },
                                    compress: { compression: 'LERC_DEFLATE', max_z_error: 1, max_z_error_unit: 'cm', zlevel: 6 } },
  thematic: { label: 'Thematic',    cog: { compression: 'DEFLATE', effort: 'max', blocksize: 256, overviews: true, resampling: 'NEAREST' },
                                    compress: { compression: 'DEFLATE', zlevel: 9, predictor: 'auto' } },
  archive:  { label: 'Max Archive', cog: { compression: 'DEFLATE', effort: 'max', blocksize: 512, overviews: true, resampling: 'AUTO' },
                                    compress: { compression: 'DEFLATE', zlevel: 9, predictor: 'auto' } },
};

// What each preset sets, per mode (the active one is shown under the preset tabs).
const PRESET_DESC = {
  cog: { ortho: 'JPEG · 512 px', dem_lossy: 'LERC ±1 cm', thematic: 'DEFLATE · 256 px', archive: 'DEFLATE 9 · 512 px' },
  compress: { ortho: 'JPEG · q85', dem_lossy: 'LERC ±1 cm', thematic: 'DEFLATE 9', archive: 'DEFLATE 9' },
};

const COMP_HINTS = {
  DEFLATE: 'Lossless · universal',
  ZSTD: 'Lossless · fast',
  LZW: 'Lossless · legacy',
  JPEG: 'Lossy · 8-bit RGB/RGBA',
  WEBP: 'Lossy · native alpha',
  LERC: 'Lossless at 0 · error-bounded',
  LERC_DEFLATE: 'LERC + DEFLATE · scientific/DEM',
  LERC_ZSTD: 'LERC + ZSTD · scientific/DEM',
};

const LOSSY = new Set(['JPEG', 'WEBP']);
// Compression level behind Fast / Balanced / Smallest (same as EFFORT_LEVELS in rasteropt/cog_base.py)
const EFFORT_LEVELS = { DEFLATE: { fast: 1, balanced: 6, max: 9 }, ZSTD: { fast: 1, balanced: 3, max: 9 },
  LERC_DEFLATE: { fast: 1, balanced: 6, max: 9 }, LERC_ZSTD: { fast: 1, balanced: 3, max: 9 } };
// Codecs shown for each choice of the Lossless / Lossy switch; 'adv' only with Advanced codecs on.
const CODEC_GROUPS = {
  lossless: { main: ['ZSTD', 'DEFLATE'], adv: ['LZW', 'LERC_DEFLATE', 'LERC', 'LERC_ZSTD'] },
  lossy:    { main: ['LERC_DEFLATE', 'JPEG', 'WEBP'], adv: ['LERC', 'LERC_ZSTD'] },
};
const LERC = new Set(['LERC', 'LERC_DEFLATE', 'LERC_ZSTD']);
const LERC_DTYPES = new Set(['Byte', 'Int8', 'UInt16', 'Int16', 'UInt32', 'Int32', 'Float32', 'Float64']);   // common.LERC_DTYPES
// Auto-route + Lossy writes float rasters with LERC within this error (engine: common.AUTO_LOSSY_MAX_Z_ERROR)
const AUTO_LOSSY_MZE = 1, AUTO_LOSSY_UNIT = 'cm';
// The max error as text: "1 cm", or the bare number in the raster's own units
const mzeText = f => `${Number(f.max_z_error || 0)}${f.max_z_error_unit === 'cm' ? ' cm' : ''}`;
// Settings saved before 1.3 have no unit: their number was in the raster's own units
const withMzeUnit = f => (f && Number(f.max_z_error) > 0 && !f.max_z_error_unit ? { ...f, max_z_error_unit: 'file' } : f);
const codecLabel = c => ({ WEBP: 'WebP', LERC_DEFLATE: 'LERC+DEFLATE', LERC_ZSTD: 'LERC+ZSTD' }[c] || c);
// '' is a max error that is still being typed: the raster stays lossy, and the run waits for the number (needsMaxError)
const isLercLossy = (comp, mze) => LERC.has(comp) && (mze === '' || Number(mze || 0) > 0);
const needsMaxError = f => !f.auto_route && LERC.has(f.compression) && f.max_z_error === '';
const qualityOf = (comp, mze) => (LOSSY.has(comp) || isLercLossy(comp, mze)) ? 'lossy' : 'lossless';

const RAMPS = {
  terrain: [[0,18,64,132],[.18,34,126,158],[.36,84,174,104],[.56,216,204,116],[.78,178,124,84],[1,248,248,252]],
  viridis: [[0,68,1,84],[.25,59,82,139],[.5,33,145,140],[.75,94,201,98],[1,253,231,37]],
  magma:   [[0,0,0,4],[.25,81,18,124],[.5,183,55,121],[.75,252,137,97],[1,252,253,191]],
  gray:    [[0,20,20,24],[1,245,245,248]],
};

const S = {
  view: 'optimize', wsTab: 'setup',
  version: '', urls: {}, dialogs: true, helpText: '',
  engine: null, engineChecked: false,
  form: { ...DEFAULT_FORM }, recipes: {}, lastPreset: null,
  files: [], finfo: {}, sourceMap: {},
  dryRun: null, dryByFile: {}, dryBusy: false, dryStale: false,
  clipCheck: null, clipByFile: {}, clipBusy: false,
  job: null, lastJobCfg: null, logSince: 0, runSet: new Set(), queueNext: false,
  bench: null, benchMode: 'trial', benchLogSince: 0,
  insp: [], inspSel: null, thumbs: {}, stats: {}, ramp: 'terrain',
  deps: null, depsLogSince: 0,
  pasteTarget: 'queue', disk: null,
  theme: 'auto', showHelp: false, queueRestored: false,
  // per-raster settings: S.edit is the raster (fkey) whose settings the panel shows, S.batchForm
  // the batch settings meanwhile, S.fileOwn the settings each raster has of its own
  edit: null, batchForm: null, fileOwn: {},
  // a run of several setting groups: the groups still to start, and the results of those done
  runPlan: [], chainResults: [], chainSecs: 0, runForms: {}, written: {},
};

// Settings a raster can have of its own; output folder, naming, clip and mode stay batch-wide.
const PER_FILE_KEYS = ['auto_route', 'quality_mode', 'compression', 'effort', 'zlevel', 'zstd_level', 'jpeg_quality',
  'max_z_error', 'max_z_error_unit', 'keep_lossless_lerc', 'adv_codecs', 'fourth_band', 'nodata_mask', 'predictor', 'blocksize', 'overviews', 'resampling',
  'compress_tiled', 'compress_blocksize', 'compress_overviews', 'compress_resampling', 'mask_black',
  'pixel_size_enabled', 'pixel_size', 'pixel_resampling', 'sparse_tiles'];

const fkey = p => String(p || '').toLowerCase().replace(/\//g, '\\');
