# -*- coding: utf-8 -*-
"""Output size estimate by grid sampling.

Instead of scaling one centre window, this encodes real-size tiles spread over
the whole raster (NoData margins included) with exactly the settings the writer
uses (``cog_options``), reads each tile's compressed bytes from GDAL's
``BLOCK_SIZE_x_y`` TIFF metadata, then measures the overview levels the same
way. The result carries a 95% confidence range.

Runs inside the GDAL engine subprocess (``gdal`` is injected by ``rasteropt.worker``).
"""
import array
import itertools
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from .cog_options import cog_predictor, effort_level, tile_encode_options

gdal = None     # injected by rasteropt.worker

GRID_STEPS = (4, 6, 8)          # 16, 36, 64 tiles
TARGET_REL_CI = 0.05            # stop when the 95% range is within +/-5%
OVR_SAMPLES = 12                # tiles measured per overview level
TIME_BUDGET_S = 2.5            # stop adding samples after this (the range then widens)
WORKERS = max(1, min(4, os.cpu_count() or 1))
HEADER_BYTES = 4096
TILE_ENTRY_BYTES = 16           # offset + byte count per tile (BigTIFF)
# GDAL direct reads make sampling 2-12x faster on large uncompressed, strip-organized
# sources. Set per thread and only here: in conversion they made writing ~50% slower.
DIRECT_IO = os.environ.get('RASTEROPT_EST_DIRECT_IO', '1') != '0'


_ids = itertools.count()


class EstimateError(Exception):
    pass


def _set_local(key, value):
    getattr(gdal, 'SetThreadLocalConfigOption', gdal.SetConfigOption)(key, value)


def _direct_io(fn):
    """Run ``fn`` with GTIFF_DIRECT_IO on for the calling thread only."""
    def wrapped(*args, **kwargs):
        if not DIRECT_IO:
            return fn(*args, **kwargs)
        _set_local('GTIFF_DIRECT_IO', 'YES')
        try:
            return fn(*args, **kwargs)
        finally:
            _set_local('GTIFF_DIRECT_IO', None)
    return wrapped


def _tile_payload(ds):
    """Compressed bytes of every tile of a small GTiff (image tiles + internal mask)."""
    bands = [ds.GetRasterBand(i) for i in range(1, ds.RasterCount + 1)]
    if (ds.GetMetadataItem('INTERLEAVE', 'IMAGE_STRUCTURE') or 'PIXEL') == 'PIXEL':
        bands = bands[:1]          # one block holds every band
    if ds.GetRasterBand(1).GetMaskFlags() == gdal.GMF_PER_DATASET:
        bands.append(ds.GetRasterBand(1).GetMaskBand())
    bx, by = bands[0].GetBlockSize()
    nx, ny = int(math.ceil(ds.RasterXSize / float(bx))), int(math.ceil(ds.RasterYSize / float(by)))
    total = 0
    for b in bands:
        for yy in range(ny):
            for xx in range(nx):
                total += int(b.GetMetadataItem('BLOCK_SIZE_%d_%d' % (xx, yy), 'TIFF') or 0)
    return total


def _describe(ds):
    b1 = ds.GetRasterBand(1)
    nb = ds.RasterCount
    nbits_md = (b1.GetMetadata('IMAGE_STRUCTURE') or {}).get('NBITS')
    return dict(
        w=ds.RasterXSize, h=ds.RasterYSize, nb=nb,
        dtype=gdal.GetDataTypeName(b1.DataType),
        has_ct=b1.GetColorTable() is not None or b1.GetColorInterpretation() == gdal.GCI_PaletteIndex,
        nbits=int(nbits_md) if nbits_md and str(nbits_md).isdigit() else None,
        alpha_last=ds.GetRasterBand(nb).GetColorInterpretation() == gdal.GCI_AlphaBand,
    )


def mode_is_cog(cfg):
    return (cfg.get('mode') or 'cog') == 'cog'


def _transformed(ds, cfg, notes):
    """Apply pixel size and clip through an in-memory VRT, like the writer would."""
    src = ds
    from . import reproject
    moved = mode_is_cog(cfg) and reproject.wanted(cfg)
    if cfg.get('pixel_size_enabled') and not moved:
        try:
            ps = float(cfg.get('pixel_size'))
        except (TypeError, ValueError):
            ps = 0.0
        if ps > 0:
            from . import verify
            from .cog_base import WARP_RESAMPLING_GDAL
            m = str(cfg.get('pixel_resampling') or 'AUTO').upper()
            alg = WARP_RESAMPLING_GDAL.get(m)
            if alg is None:                     # AUTO: the writer's rule (cog._process_one)
                gt = src.GetGeoTransform()
                finest = min(math.hypot(gt[1], gt[4]), math.hypot(gt[2], gt[5]))
                alg = 'near' if _describe(src)['has_ct'] or verify.class_like(src) else 'bilinear' if ps < finest else 'average'
            src = gdal.Warp('', src, format='VRT', xRes=ps, yRes=ps, resampleAlg=alg)
    if cfg.get('clip_enabled') and (cfg.get('clip_path') or '').strip():
        kw = dict(format='VRT', cutlineDSName=cfg['clip_path'].strip(),
                  cropToCutline=bool(cfg.get('clip_crop', True)),
                  cutlineLayer=(cfg.get('clip_layer') or '').strip() or None,
                  cutlineWhere=(cfg.get('clip_where') or '').strip() or None)
        nd = str(cfg.get('clip_nodata') or '').strip()
        if nd:
            try:
                kw['dstNodata'] = float(nd)
            except ValueError:
                pass
        src = gdal.Warp('', src, **{k: v for k, v in kw.items() if v is not None})
    if moved:
        from . import verify
        plan = reproject.options(src, cfg, classes=verify.class_like(src))
        src = plan.finish(gdal.Warp('', src, format='VRT', **plan.kw))
        notes.extend(plan.notes)
    if cfg.get('mask_black'):
        notes.append('Black-border mask not simulated: the estimate treats the border as pixel data.')
    return src


def _nodata_would_move(ds, max_z_error):
    """Would lossy LERC shift NoData pixels of ``ds``? Judged from a coarse read of up to 512 x 512 pixels:
    there are NoData pixels, and the value is not the lowest one (LERC stores the lowest exactly).
    Values too far apart for LERC's integers, such as 3.4e38, are stored as they are."""
    w, h = ds.RasterXSize, ds.RasterYSize
    for i in range(1, ds.RasterCount + 1):
        b = ds.GetRasterBand(i)
        nodata = b.GetNoDataValue()
        if nodata is None or nodata != nodata:
            continue
        values = array.array('d', b.ReadRaster(0, 0, w, h, min(w, 512), min(h, 512), buf_type=gdal.GDT_Float64))
        near = 1e-6 * max(1.0, abs(nodata))
        real = [v for v in values if abs(v - nodata) > near and v == v]
        if real and len(real) < len(values) and min(real) < nodata < min(real) + 2.0 * max_z_error * 2 ** 30:
            return True
    return False


def _positions(ntx, nty, n_side):
    """Tile indices of a stratified n_side x n_side grid (cell centres) over the tile grid."""
    out = []
    for gy in range(n_side):
        for gx in range(n_side):
            tx = min(ntx - 1, int((gx + 0.5) / n_side * ntx))
            ty = min(nty - 1, int((gy + 0.5) / n_side * nty))
            out.append((tx, ty))
    seen, uniq = set(), []
    for p in out:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq


def _in_memory(ds, win):
    """The window of ``ds`` as an in-memory dataset: pixels, NoData, colours, palette and a
    per-dataset mask, read through this handle (so its block cache is used)."""
    x, y, w, h = win
    nb = ds.RasterCount
    b1 = ds.GetRasterBand(1)
    m = gdal.GetDriverByName('MEM').Create('', w, h, nb, b1.DataType)
    gt = ds.GetGeoTransform(can_return_null=True)
    if gt:
        m.SetGeoTransform((gt[0] + x * gt[1] + y * gt[2], gt[1], gt[2], gt[3] + x * gt[4] + y * gt[5], gt[4], gt[5]))
    srs = ds.GetSpatialRef()
    if srs is not None:
        m.SetSpatialRef(srs)
    for i in range(1, nb + 1):
        sb, db = ds.GetRasterBand(i), m.GetRasterBand(i)
        db.WriteRaster(0, 0, w, h, sb.ReadRaster(x, y, w, h))
        nd = sb.GetNoDataValue()
        if nd is not None:
            db.SetNoDataValue(nd)
        db.SetColorInterpretation(sb.GetColorInterpretation())
        ct = sb.GetColorTable()
        if ct is not None:
            db.SetColorTable(ct)
    if b1.GetMaskFlags() == gdal.GMF_PER_DATASET:
        m.CreateMaskBand(gdal.GMF_PER_DATASET)
        m.GetRasterBand(1).GetMaskBand().WriteRaster(0, 0, w, h, b1.GetMaskBand().ReadRaster(x, y, w, h))
    return m


def _encode(ds, opts, kw, win, scale, resample, tag, in_memory=False):
    """Encode one sample window (shrunk ``scale`` times) to a tiled GTiff in memory.

    ``in_memory``: read the window through ``ds`` into memory first. For sources stored in
    strips this is much faster: gdal.Translate otherwise reads through a new handle each time,
    so the strips are decoded again for every sample (0.16 s against about 0.01 s per 512 px tile
    on a 16004 x 16004 Float32 LZW strip raster).

    Returns (payload bytes, pixels of the encoded window).
    """
    if in_memory:
        ds = _in_memory(ds, win)
        win = [0, 0, win[2], win[3]]
    xoff, yoff, xsize, ysize = win
    mem = '/vsimem/ro_est_{}_{}_{}.tif'.format(os.getpid(), tag, next(_ids))
    set_local = getattr(gdal, 'SetThreadLocalConfigOption', gdal.SetConfigOption)
    set_local('GDAL_TIFF_INTERNAL_MASK', 'YES')
    try:
        out_w = max(1, int(round(xsize / scale)))
        out_h = max(1, int(round(ysize / scale)))
        kwargs = dict(format='GTiff', srcWin=[xoff, yoff, xsize, ysize], creationOptions=opts, **kw)
        if scale != 1.0:
            kwargs.update(width=out_w, height=out_h, resampleAlg=resample)
        out = gdal.Translate(mem, ds, **kwargs)
        out.FlushCache()
        payload = _tile_payload(out)
        out = None
    finally:
        set_local('GDAL_TIFF_INTERNAL_MASK', None)
        try:
            gdal.Unlink(mem)
        except Exception:
            pass
    return payload, out_w * out_h


def _banded_sites(ordered, n_sites, n_bands):
    """Overview sites in a few horizontal bands of sampled tiles (spread over the rows),
    spread across the columns within each band. ``ordered`` is sorted by (row, column).

    Measured on a 16004 x 16004 Float32 LZW raster in 1-row strips: the overview part of the
    estimate fell from 6.7 s with sites on separate rows to the figure in the changelog."""
    rows = sorted({t[1] for t in ordered})
    if len(rows) <= n_bands:
        picked = rows
    else:
        picked = [rows[min(len(rows) - 1, int((i + 0.5) * len(rows) / n_bands))] for i in range(n_bands)]
    per = max(1, int(math.ceil(n_sites / float(len(picked)))))
    sites = []
    for r in picked:
        row = [t for t in ordered if t[1] == r]
        step = max(1, len(row) // per)
        sites.extend(row[step // 2::step][:per])
    return sites[:n_sites]


def _window(cx, cy, size, w, h):
    """A size x size window centred on (cx, cy), moved inside the raster; cropped if larger."""
    size_x, size_y = min(size, w), min(size, h)
    x = int(round(cx - size_x / 2.0))
    y = int(round(cy - size_y / 2.0))
    x = max(0, min(x, w - size_x))
    y = max(0, min(y, h - size_y))
    return [x, y, size_x, size_y]


def _in_parts(ds, cfg):
    """True when the writer puts the COG together from the parts that hold image (cog_parts.py)."""
    from . import cog_clip, parts_size, reproject
    return (mode_is_cog(cfg) and not cfg.get('pixel_size_enabled') and not cfg.get('mask_black') and not cfg.get('web_tiles')
            and not reproject.wanted(cfg) and not (cfg.get('clip_enabled') and cfg.get('clip_all_touched'))
            and ds.RasterXSize * ds.RasterYSize >= cog_clip.ClipMixin.PARTS_MIN_MP * 1e6 and parts_size.possible(ds))


def _estimate_parts(path, ds, cfg, comp, blocksize, options, notes, t0):
    """The estimate for an image that is written in parts, or None when the grid of samples has to do."""
    from . import cog_clip, parts_size
    vector = name = None
    if cfg.get('clip_enabled') and (cfg.get('clip_path') or '').strip():
        where, layer = (cfg.get('clip_where') or '').strip() or None, (cfg.get('clip_layer') or '').strip()
        if not layer:
            layers = gdal.OpenEx(cfg['clip_path'].strip(), gdal.OF_VECTOR)
            layer = layers.GetLayer(0).GetName()
            layers = None
        vector = cog_clip.ClipMixin._vector_in_raster_crs(cfg['clip_path'].strip(), layer, where, ds.GetSpatialRef())
        if vector is None:
            return None
        name = 'clip'
    drv = gdal.GetDriverByName('GTiff').GetMetadataItem('DMD_CREATIONOPTIONLIST') or ''
    try:
        got = parts_size.before_run(ds, vector, name, None, bool(cfg.get('clip_crop', True)), blocksize, options, comp == 'JPEG',
                                    overviews=bool(cfg.get('overviews', True)), sparse=bool(cfg.get('sparse_tiles')), zstd='ZSTD' in drv)
    except ValueError as exc:
        raise EstimateError(str(exc))
    except Exception:
        return None                     # the grid of samples still works
    finally:
        if vector:
            gdal.Unlink(vector)
    notes.append('{:.1f}% of the area holds data'.format(100.0 * got['image_px'] / float(ds.RasterXSize * ds.RasterYSize)))
    est = got['bytes']
    return dict(path=path, file=os.path.basename(path), codec=comp, est_bytes=est, max_z_error=None, low_bytes=got['low'],
                high_bytes=got['high'], rel_range=round((got['high'] - est) / float(est), 4) if est else 0.0,
                samples=got['samples'], tiles=got['tiles'], exact=False, full_bytes=est, overview_bytes=0,
                empty_bytes=got['empty_bytes'], temp_bytes=got['temp_bytes'], seconds=round(time.time() - t0, 2), notes=notes)


def estimate_raster(path, cfg):
    """Estimate the output size of one raster for the settings in ``cfg``."""
    return _direct_io(_estimate_raster)(path, cfg)


def _estimate_raster(path, cfg):
    t0 = time.time()
    mode = cfg.get('mode') or 'cog'
    ds0 = gdal.Open(path, gdal.GA_ReadOnly)
    if ds0 is None or ds0.RasterCount <= 0:
        raise EstimateError('Cannot open raster')
    notes = []
    from . import prepare, verify
    # the user's 4th-band choice comes first, as in the writer
    try:
        ready, prepared = prepare.apply(ds0, cfg)
    except prepare.PrepareError as exc:
        raise EstimateError(str(exc))
    notes.extend(prepared)
    ds4, _note, _retagged = verify.apply_fourth_band(ready, cfg.get('fourth_band'))
    in_parts = _in_parts(ds4, cfg)      # then the clip is not simulated with a warp, which takes minutes
    ds = ds4 if in_parts else _transformed(ds4, cfg, notes)
    info = _describe(ds)
    w, h, nb, dtype = info['w'], info['h'], info['nb'], info['dtype']
    from .common import LERC_FAMILY, lerc_refusal, auto_overview_resampling, lossless_lerc_swap, max_error_setting, route_codec

    drv = gdal.GetDriverByName('GTiff')
    drv_opts = (drv.GetMetadataItem('DMD_CREATIONOPTIONLIST') or '') if drv else ''
    comp = str(cfg.get('compression') or 'DEFLATE').upper()
    if cfg.get('auto_route'):
        comp = route_codec(dtype, nb, has_color_table=info['has_ct'], nbits=info['nbits'],
                           alpha_last=info['alpha_last'] and not verify.alpha_looks_like_data(ds),
                           zstd_ok='ZSTD' in drv_opts,
                           lossless_only=str(cfg.get('quality_mode') or '').lower() == 'lossless',
                           lossy=str(cfg.get('quality_mode') or '').lower() == 'lossy')
    mze = verify.lerc_limit(ds4, *max_error_setting(cfg), auto=bool(cfg.get('auto_route')))[0] if comp in LERC_FAMILY else 0.0
    swap = lossless_lerc_swap(comp, mze, dtype, zstd_ok='ZSTD' in drv_opts,
                              keep_lerc=bool(cfg.get('keep_lossless_lerc')))
    if swap:
        notes.append('{} with max error 0 is written as {} (float data)'.format(comp, swap))
        comp = swap
    if lerc_refusal(comp, dtype, info['nbits']):
        raise EstimateError(lerc_refusal(comp, dtype, info['nbits']))
    if comp in LERC_FAMILY and mze > 0 and _nodata_would_move(ds, mze):
        # the writers find this after writing, and then write the raster lossless (verify.nodata_changed)
        comp, mze = ('ZSTD' if 'ZSTD' in drv_opts else 'DEFLATE'), 0.0
        notes.append('Written lossless ({}): lossy LERC would move the NoData value, which is not below the '
                     'data.'.format(comp))
    bs = 256 if cfg.get('web_tiles') and mode_is_cog(cfg) else int(cfg.get('blocksize') or 512)
    jq = int(cfg.get('jpeg_quality') or (75 if mode == 'cog' else 85))
    if comp == 'JPEG' and (dtype != 'Byte' or info['has_ct'] or info['nbits'] == 1 or nb not in (1, 3, 4)):
        raise EstimateError('Incompatible with JPEG ({}, {} band(s))'.format(dtype, nb))
    if comp == 'WEBP' and (dtype != 'Byte' or info['has_ct'] or nb not in (3, 4)
                           or (nb == 4 and not info['alpha_last'])):
        raise EstimateError('Incompatible with WebP ({}, {} band(s))'.format(dtype, nb))

    # As the writers do: a last band marked alpha becomes the mask. Auto-route has already kept JPEG
    # away from an alpha band that holds data; a codec picked by hand uses it as marked.
    alpha = info['alpha_last']
    if (cfg.get('nodata_mask') or cfg.get('to_8bit')) and comp in ('JPEG', 'WEBP') and not alpha:
        ds, _note = verify.nodata_as_mask(ds)
    if mode == 'cog':
        level = effort_level(comp, str(cfg.get('effort') or 'balanced'))
        pred = cog_predictor(comp, dtype, has_color_table=info['has_ct'], nbits=info['nbits'])
        opts, kw = tile_encode_options(comp, level=level, predictor=pred, jpeg_quality=jq,
                                       max_z_error=mze, blocksize=bs, band_count=nb, alpha_last=alpha)
        overviews = bool(cfg.get('overviews', True))
        if in_parts:
            from .cog_options import cog_creation_options
            got = _estimate_parts(path, ds4, cfg, comp, bs, cog_creation_options(
                comp, predictor=pred, level=level, jpeg_quality=jq, max_z_error=mze, blocksize=bs, overviews='none'), notes, t0)
            if got:
                return got
            ds = _transformed(ds4, cfg, notes)
            w, h = ds.RasterXSize, ds.RasterYSize
    else:
        from .compress import build_creation_options
        opts, kw, _n = build_creation_options(
            compression=comp, zlevel=int(cfg.get('zlevel') or 6), zstd_level=int(cfg.get('zstd_level') or 9),
            jpeg_quality=jq, predictor=str(cfg.get('predictor') or 'auto'), tiled=True, blocksize=bs,
            multithread=False, dtype_name=dtype, band_count=nb, has_color_table=info['has_ct'],
            has_alpha=alpha, nbits=info['nbits'], max_z_error=mze)
        kw = {k: v for k, v in kw.items() if k in ('bandList', 'maskBand')}
        opts = [o for o in opts if not o.startswith(('BIGTIFF=', 'SPARSE_OK=', 'NUM_THREADS='))]
        overviews = bool(cfg.get('overviews', False))
    rs = str(cfg.get('resampling') or 'AUTO').upper()
    if rs == 'AUTO':
        rs = auto_overview_resampling(dtype, nb, has_color_table=info['has_ct'], nbits=info['nbits'],
                                      class_like=info['nbits'] != 1 and verify.class_like(ds4))
    resample = {'AVERAGE': 'average', 'NEAREST': 'nearest', 'BILINEAR': 'bilinear',
                'CUBIC': 'cubic', 'LANCZOS': 'lanczos'}.get(rs, 'average')

    # A source stored in strips (blocks as wide as the raster) decodes whole rows for any window,
    # so the overview sites are put in a few horizontal bands that share their reads.
    sbx = ds0.GetRasterBand(1).GetBlockSize()[0]
    strips = sbx >= min(ds0.RasterXSize, 2048)

    # ── full resolution: grid of real tiles ────────────────────────────────
    ntx, nty = int(math.ceil(w / float(bs))), int(math.ceil(h / float(bs)))
    ntiles = ntx * nty
    samples = {}                      # (tx, ty) -> (payload, pixels)

    # Plain files: one handle per worker thread (GDAL datasets are not thread-safe).
    # A transformed source is an in-memory VRT that cannot be reopened: run serially.
    transformed = ds is not ds0
    pool = ThreadPoolExecutor(max_workers=1 if transformed else WORKERS)
    local = threading.local()

    def handle():
        if transformed:
            return ds
        if getattr(local, 'ds', None) is None:
            local.ds = gdal.Open(path, gdal.GA_ReadOnly)
        return local.ds

    def measure(tx, ty):
        win = [tx * bs, ty * bs, min(bs, w - tx * bs), min(bs, h - ty * bs)]
        # each task opens its own handle: GDAL datasets are not thread-safe
        return (tx, ty), _encode(handle(), opts, kw, win, 1, resample, 'a', in_memory=strips)

    def measure_all(positions):
        # One task per row of tiles: a source stored in strips (one row per
        # block) is then read once per tile row instead of once per tile.
        rows = {}
        for p in positions:
            if p not in samples:
                rows.setdefault(p[1], []).append(p)
        for result in pool.map(_direct_io(lambda row: [measure(*p) for p in sorted(row)]), list(rows.values())):
            for key, val in result:
                samples[key] = val

    if ntiles <= GRID_STEPS[-1] ** 2:
        measure_all([(tx, ty) for ty in range(nty) for tx in range(ntx)])
        exact = True
    else:
        exact = False
        for i, side in enumerate(GRID_STEPS):
            t_step = time.time()
            before = len(samples)
            measure_all(_positions(ntx, nty, side))
            if _rel_ci(samples, w, h, ntiles) <= TARGET_REL_CI:
                break
            # skip the next, larger grid if it would not fit in the time budget
            per_tile = (time.time() - t_step) / max(1, len(samples) - before)
            if i + 1 < len(GRID_STEPS):
                nxt = GRID_STEPS[i + 1] ** 2 - len(samples) * 0.3
                if time.time() - t0 + per_tile * nxt > TIME_BUDGET_S:
                    break
    pay = sum(v[0] for v in samples.values())
    pxs = sum(v[1] for v in samples.values())
    full = pay / float(max(1, pxs)) * w * h
    var_half = 0.0 if exact else _rel_ci(samples, w, h, ntiles) * full

    # ── overview levels ───────────────────────────────────────────────────
    # For a spread of sites, the same area is encoded at full resolution and
    # shrunk 2x / 4x. The byte ratio between the two is applied to the full-
    # resolution estimate, so blank margins and busy areas weigh the same in
    # both and cancel out. Levels beyond 4x keep the 4x bytes-per-pixel rate.
    ovr_bytes, ovr_tiles = 0.0, 0
    if overviews:
        factors, f = [], 2
        while max(w, h) / float(f) > bs / 2.0 and f <= 4096:
            factors.append(f)
            f *= 2
        ordered = sorted(samples.keys(), key=lambda t: (t[1], t[0]))
        ratio = {}
        for f, n_sites in ((2, OVR_SAMPLES), (4, OVR_SAMPLES * 2 // 3)):
            if f not in factors or not ordered:
                continue
            if strips:
                sites = _banded_sites(ordered, n_sites, n_bands=3 if f == 2 else 2)
            else:
                step = max(1, len(ordered) // n_sites)
                sites = ordered[step // 2::step][:n_sites]
            def site(t, f=f):
                win = _window((t[0] + 0.5) * bs, (t[1] + 0.5) * bs, bs * f, w, h)
                if strips:            # one read of the window serves both encodes
                    mem_src = _in_memory(handle(), win)
                    mwin = [0, 0, win[2], win[3]]
                    return (_encode(mem_src, opts, kw, mwin, 1, resample, 'f%d' % f)[0],
                            _encode(mem_src, opts, kw, mwin, f, resample, 's%d' % f)[0])
                return (_encode(handle(), opts, kw, win, 1, resample, 'f%d' % f)[0],
                        _encode(handle(), opts, kw, win, f, resample, 's%d' % f)[0])
            if time.time() - t0 > TIME_BUDGET_S * 2:
                sites = sites[:max(2, len(sites) // 3)]
            by_row = {}
            for t in sites:
                by_row.setdefault(t[1], []).append(t)
            run_rows = _direct_io(lambda row: [site(t) for t in row])
            pairs = [x for grp in pool.map(run_rows, list(by_row.values())) for x in grp]
            p_full = sum(a for a, _b in pairs)
            p_small = sum(b for _a, b in pairs)
            if p_full > 0:
                ratio[f] = p_small / float(p_full)
        for f in factors:
            if f in ratio:
                bytes_f = full * ratio[f]
            elif 4 in ratio and f > 4:
                bytes_f = full * ratio[4] / (f / 4.0) ** 2
            elif ratio:
                bytes_f = full * min(ratio.values()) / (f / 2.0) ** 2
            else:
                bytes_f = full / (f * f)
            ovr_bytes += bytes_f
            lw, lh = int(math.ceil(w / float(f))), int(math.ceil(h / float(f)))
            ovr_tiles += int(math.ceil(lw / float(bs))) * int(math.ceil(lh / float(bs)))

    ifds_tiles = ntiles + ovr_tiles
    masks = 1 if kw.get('maskBand') else 0
    overhead = HEADER_BYTES + TILE_ENTRY_BYTES * ifds_tiles * (1 + masks) * 1.0
    est = full + ovr_bytes + overhead
    half = var_half * (1 + (ovr_bytes / full if full else 0))
    return dict(
        path=path, file=os.path.basename(path), codec=comp, est_bytes=int(round(est)),
        max_z_error=mze if comp in LERC_FAMILY else None,
        low_bytes=int(round(max(0, est - half))), high_bytes=int(round(est + half)),
        rel_range=round(half / est, 4) if est else 0.0, samples=len(samples), tiles=ntiles,
        exact=exact, full_bytes=int(round(full)), overview_bytes=int(round(ovr_bytes)),
        seconds=round(time.time() - t0, 2), notes=notes)


def _rel_ci(samples, w, h, ntiles):
    """Half-width of the 95% range of the full-resolution total, as a fraction of it.

    The tiles form a spread (stratified) sample, so the variance comes from the
    differences between neighbouring tiles in a snake order over the raster
    rather than from the spread of all tiles, which would overstate the range
    on rasters with large blank margins.
    """
    items = sorted(samples.items(), key=lambda kv: (kv[0][1], kv[0][0] if kv[0][1] % 2 == 0 else -kv[0][0]))
    vals = [p / float(max(1, n)) for _k, (p, n) in items]
    k = len(vals)
    if k < 3:
        return 1.0
    mean = sum(vals) / k
    if mean <= 0:
        return 0.0
    msd = sum((vals[i] - vals[i - 1]) ** 2 for i in range(1, k)) / (2.0 * (k - 1))
    fpc = max(0.0, 1.0 - k / float(max(ntiles, k)))
    return 1.96 * math.sqrt(msd * fpc / k) / mean


def estimate_output(cfg):
    """Estimate every raster of a job. ``cfg`` is the same dict the batch gets."""
    from .common import gather_inputs
    t0 = time.time()
    mode = cfg.get('mode') or 'cog'
    sfx = cfg.get('output_suffix')
    if sfx is None:
        sfx = '_COG' if mode == 'cog' else '_compressed'
    filt = cfg.get('folder_filter') or '*.tif;*.tiff;*.img;*.asc;*.jp2;*.vrt'
    own = []
    paths = gather_inputs([p for p in (cfg.get('input_files') or []) if p and os.path.isfile(p)],
                          cfg.get('input_folders') or [], filt, bool(cfg.get('recursive')),
                          exclude_suffix=sfx, excluded=own, leave_out=cfg.get('leave_out'))
    if not paths:
        raise EstimateError('Add at least one raster file or folder to estimate the output size.')
    rows, total = [], 0
    for p in paths:
        try:
            r = estimate_raster(p, cfg)
            total += r['est_bytes']
            r['status'] = 'ok'
        except Exception as exc:
            r = dict(path=p, file=os.path.basename(p), status='err', error=str(exc))
        rows.append(r)
    if cfg.get('plan_outputs'):             # --dry-run: also the output names, as the writers choose them
        from .compress import RasterCompressor, plan_outputs
        outs, skipped, errors = plan_outputs(
            paths, cfg.get('output_folder') or '', suffix=sfx, if_exists=cfg.get('if_exists') or 'rename',
            same_folder=bool(cfg.get('same_folder')), valid_fn=RasterCompressor._output_valid,
            protected_paths=own)
        for i, r in enumerate(rows):
            r['output'] = outs[i]
            if i in errors:
                r.update(status='err', error=errors[i])
            elif i in skipped:
                r['skip'] = True
    return dict(ok=True, count=len(rows), total_est_bytes=total, files=rows,
                seconds=round(time.time() - t0, 2))
