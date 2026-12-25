# -*- coding: utf-8 -*-
"""How large will the COG of a very large image be, and how much space do its temporary files take?

A grid of sample tiles (estimator.py) says little about an image that is 95 % empty: most samples are empty too. A test
file came out 40 % too small that way, and the clip made it take minutes. Here the parts that hold image are known, from
the tiles in the file and the clip polygons, so the samples all come from them; the empty tiles are counted.

Runs inside the GDAL engine subprocess; ``gdal`` is injected by ``rasteropt.worker``."""
import math
import os
import uuid
from concurrent.futures import ThreadPoolExecutor

from . import cog_parts, image_clip, pyramid

gdal = None             # injected by rasteropt.worker inside the engine subprocess

SAMPLES = 48


def _packed(mem, zstd):
    """Bytes of a window in the temporary files."""
    name = '/vsimem/ro_packed_{}.tif'.format(uuid.uuid4().hex)
    try:
        gdal.GetDriverByName('GTiff').CreateCopy(name, mem, options=['TILED=YES'] + (
            ['COMPRESS=ZSTD', 'ZSTD_LEVEL=1'] if zstd else ['COMPRESS=LZW']))
        return gdal.VSIStatL(name).size
    finally:
        gdal.Unlink(name)


def _spread(rects, step, count):
    """``count`` windows of at most step x step px, spread evenly over the area of ``rects`` (each with its own flag)."""
    total, out = float(sum((r[2] - r[0]) * (r[3] - r[1]) for r, _flag in rects)), []
    ordered = sorted(rects, key=lambda item: (item[0][1] // (64 * step), item[0][0], item[0][1]))
    at, targets = 0.0, [(i + 0.5) * total / count for i in range(count)]
    for (a, b, c, d), flag in ordered:
        area = (c - a) * (d - b)
        while targets and targets[0] < at + area:
            inside = (targets.pop(0) - at) / area                       # 0 to 1: how far into this rectangle
            across, down = max(1, (c - a) // step), max(1, (d - b) // step)
            n = min(across * down - 1, int(inside * across * down))
            x, y = a + n % across * step, b + n // across * step
            out.append((x, y, min(x + step, c), min(y + step, d), flag))
        at += area
    return out


def measure(cutter, rects, size, step, blocksize, options, as_mask, colors, overviews=True, sparse=False, clip_px=0,
            zstd=True, threads=None):
    """``rects``: [((x0, y0, x1, y1), on the clip line)] in pixels of the source; ``size``: of the output. Returns the bytes
    of the COG (with the 95 % range), of the temporary files, and of the full-size tiles that cog_parts.Ready may keep."""
    width, height = size
    image_px = sum((r[2] - r[0]) * (r[3] - r[1]) for r, _flag in rects)
    encoder = cog_parts._Encoder(cutter.bands, cutter.dtype, as_mask, colors, options, cutter.nodata)
    blank = len(cog_parts._tiles(encoder.encode(None, 0, 0, blocksize, blocksize))[0][0])
    tile_bytes = lambda data: sum(len(piece) for piece, _spots in cog_parts._tiles(data))

    def sample(spot):
        a, b, c, d, line = spot
        w, h = c - a, d - b
        mem = cutter.read(a, b, c, d, cut=line)
        half = (max(1, w // 2), max(1, h // 2))
        small = gdal.GetDriverByName('MEM').Create('', half[0], half[1], cutter.bands, cutter.dtype)
        small.WriteRaster(0, 0, half[0], half[1], mem.ReadRaster(0, 0, w, h, buf_xsize=half[0], buf_ysize=half[1],
                                                                 resample_alg=gdal.GRIORA_Average))
        if cutter.nodata is not None:
            small.GetRasterBand(1).SetNoDataValue(cutter.nodata)
        px, half_px = float(w * h), float(half[0] * half[1])
        return (tile_bytes(encoder.encode(mem, 0, 0, w, h)) / px, tile_bytes(encoder.encode(small, 0, 0, *half)) / half_px,
                _packed(mem, zstd) / px, _packed(small, zstd) / half_px)

    try:
        with ThreadPoolExecutor(max(1, min(8, threads or os.cpu_count() or 1)), initializer=image_clip.own_core) as pool:
            got = list(pool.map(sample, _spread(rects, step, SAMPLES))) if image_px else []
    finally:
        encoder.close()
    mean = lambda i: sum(g[i] for g in got) / len(got) if got else 0.0
    full, half, packed, packed_half = (mean(i) for i in range(4))
    spread = math.sqrt(sum((g[0] - full) ** 2 for g in got) / max(1, len(got) - 1)) if len(got) > 1 else 0.0

    # every level holds a quarter of the image pixels of the one before, at about the same bytes per pixel
    sizes = [(width, height)] + (pyramid.level_sizes(width, height, blocksize) if overviews else [])
    image, empty, tiles = full * image_px, 0, 0
    for k, (w, h) in enumerate(sizes):
        n = -(-w // blocksize) * -(-h // blocksize)
        with_image = min(n, image_px / 4.0 ** k / blocksize ** 2)
        tiles, empty = tiles + n, empty + n - with_image
        if k:
            image += half * image_px / 4.0 ** k
    table = (12 if not as_mask else 24) * tiles + 4096                  # offsets and sizes of the tiles
    blanks = 0 if sparse else empty * blank
    error = 1.96 * spread / math.sqrt(len(got)) * image_px * 1.33 if got else 0.0
    total = image + blanks + table
    return dict(bytes=int(total), low=int(max(blanks, total - error)), high=int(total + error), image_px=image_px, tiles=tiles,
                empty_tiles=int(empty), empty_bytes=int(blanks), samples=len(got), ready_bytes=int(full * image_px),
                temp_bytes=int(clip_px * packed + (packed_half * image_px / 3.0 if overviews else 0)))


def clip_window(src, path, layer, crop):
    """(x0, y0, x1, y1) of the clip in pixels; ``path`` holds the polygons in the CRS of the raster."""
    whole = (0, 0, src.RasterXSize, src.RasterYSize)
    if not path or not crop:
        return whole
    vector = gdal.OpenEx(path, gdal.OF_VECTOR)
    west, east, south, north = vector.GetLayerByName(layer).GetExtent()
    gt = src.GetGeoTransform()
    x0, x1 = (int(math.floor((west - gt[0]) / gt[1] + 1e-9)), int(math.ceil((east - gt[0]) / gt[1] - 1e-9)))
    y0, y1 = (int(math.floor((north - gt[3]) / gt[5] + 1e-9)), int(math.ceil((south - gt[3]) / gt[5] - 1e-9)))
    out = max(0, x0), max(0, y0), min(whole[2], x1), min(whole[3], y1)
    if out[2] <= out[0] or out[3] <= out[1]:
        raise ValueError('The clip polygons do not overlap this raster.')
    return out


def before_run(src, path, layer, where, crop, blocksize, options, as_mask, **more):
    """measure() for a source that has not been clipped yet. ``path`` as in clip_window, or None without a clip."""
    window = clip_window(src, path, layer, crop)
    nodata = image_clip.heights(src)
    grid, whole, step = image_clip.survey(src, path, layer, where, window, image_clip.Filled(src), nodata=nodata)
    colors = [src.GetRasterBand(i + 1).GetColorInterpretation() for i in range(src.RasterCount)]
    cutter = image_clip.Cutter(src, whole, nodata)
    try:
        return measure(cutter, [(r, False) for r in grid.inside] + [(r, True) for r in grid.crossed],
                       (window[2] - window[0], window[3] - window[1]), step, blocksize, options, as_mask, colors,
                       clip_px=sum((c - a) * (d - b) for a, b, c, d in grid.crossed), **more)
    finally:
        cutter.close()


def possible(src, nodata=None):
    """True for an image with an alpha band, or a DEM, that can be written in parts (cog_clip._large_image). ``nodata``:
    the value a clip gives to a DEM without one."""
    if image_clip.heights(src, nodata) is not None:
        # stored in rows across the whole raster, each window would decode them again; GDAL reads those from top to bottom
        return src.GetRasterBand(1).GetBlockSize()[0] <= 4096
    return image_clip.alpha_kind(src) == 'band' and src.RasterCount in (2, 4) and image_clip.blocker(src) is None
