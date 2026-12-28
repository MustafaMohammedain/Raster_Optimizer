# -*- coding: utf-8 -*-
"""Build the pyramid of a large image only where it holds image, on all processor cores.

GDAL's COG driver computes every zoom level over the whole raster, one after the other and largely on one core. For
an orthomosaic that is 95 % empty that is where the time goes: 390 of 470 s in a test with 10 gigapixels. Here each
level is a sparse temporary file, made from the level below in windows, several at a time, and windows without
image are left out. The COG driver then only copies the levels (OVERVIEWS=FORCE_USE_EXISTING).

Runs inside the GDAL engine subprocess; ``gdal`` is injected by ``rasteropt.worker``."""
import math
import os
import threading
import xml.etree.ElementTree as ET  # nosec B405 - parses only VRT text that GDAL or this module wrote

from .image_clip import empty_pixel, several

gdal = None             # injected by rasteropt.worker inside the engine subprocess

WINDOW = 2048           # px of a level that one task writes; it reads twice as many each way
LATER = 0.25            # time for a window of the later levels, which read small temporary files; the first level is 1 (measured: 0.02 to 0.37)
MARGIN = 16             # px read around a window, more than the widest filter needs (Lanczos: 6)
ON_OFF = bytes([0]) + bytes([255]) * 255
RESAMPLE = {'NEAREST': 'near', 'BILINEAR': 'bilinear', 'CUBIC': 'cubic', 'CUBICSPLINE': 'cubicspline', 'LANCZOS': 'lanczos',
            'AVERAGE': 'average', 'MODE': 'mode'}


NUMPY = {1: 'u1', 2: 'u2', 3: 'i2', 4: 'u4', 5: 'i4', 6: 'f4', 7: 'f8', 15: 'f2'}


def possible(resampling):
    return str(resampling).upper() in RESAMPLE


def level_sizes(width, height, blocksize):
    """Sizes of the levels, halving until one fits in a tile, rounded down: the same as in the COG driver."""
    out, w, h = [], width, height
    while max(w, h) > blocksize:
        w, h = max(1, w // 2), max(1, h // 2)
        out.append((w, h))
    return out


def _windows(rects, window):
    """The windows of the first level that ``rects`` (in full-size pixels) touch."""
    size, out = window * 2, set()
    for x0, y0, x1, y1 in rects:
        for y in range(y0 // size, -(-y1 // size)):
            for x in range(x0 // size, -(-x1 // size)):
                out.add((x, y))
    return out


def _shrunk(mem, area, width, height, how):
    """``area`` (x, y, width, height, in fractions of pixels) of ``mem`` as a virtual raster of width x height px.

    Not ReadRaster() with a smaller buffer: from Python that rounds the start to the nearest whole pixel. From 16.6 on it
    starts at 17, and the averages in one row out of every few hundred miss a part of a pixel, 0.1 m on rough ground. A
    virtual raster rounds down."""
    return gdal.Translate('', mem, options=gdal.TranslateOptions(format='VRT', srcWin=area, width=width, height=height, resampleAlg=how))


def _nearest(mem, left, top, spots, dtype):
    """The pixels that GDAL's overviews take for NEAREST, the first of each pair, as (bands, rows, columns). A virtual
    raster takes the second. ``spots``: (first, count, pixels per pixel, size of the level below) across and down."""
    import numpy as np
    across, down = (np.minimum((0.5 + np.arange(a, a + n) * r).astype(int), limit - 1) for a, n, r, limit in spots)
    all_of_it = np.frombuffer(mem.ReadRaster(), NUMPY[dtype]).reshape(mem.RasterCount, mem.RasterYSize, mem.RasterXSize)
    return all_of_it[:, down - top][:, :, across - left]


def build(xml, width, height, bands, dtype, rects, blocksize, resampling, prefix, threads=None, zstd=True, on_off=False,
          cancelled=lambda: False, progress=lambda part: None, seen=None, nodata=None):
    """Write the levels of the VRT ``xml`` to ``prefix``1.tif, 2.tif, ... Its last band is the alpha band, or it is a DEM
    with the NoData value ``nodata``. ``rects`` are the parts of it that hold image, ``on_off``: transparency ends up as a mask (JPEG), so the levels
    get no half-transparent pixels. ``seen(mem, left, top, window)`` gets the full-size pixels that a window of the
    first level is made of, before anything is changed (cog_parts.Ready). Returns the file names, or None after a cancel."""
    how = RESAMPLE[str(resampling).upper()]
    threads = max(1, threads or os.cpu_count() or 1)
    sizes = level_sizes(width, height, blocksize)
    todo, colors = _windows(rects, WINDOW), list(range(1, bands if nodata is None else bands + 1))
    nothing = empty_pixel(nodata, dtype) if nodata is not None else None
    source, files, total = xml, [], 0
    counts, each = [], set(todo)
    for _ in sizes:
        counts.append(len(each))
        each = {(x // 2, y // 2) for x, y in each}
    before = (width, height)
    for (w, h), _n in zip(sizes, counts):
        name = '{}{}.tif'.format(prefix, len(files) + 1)
        files.append(name)
        out = gdal.GetDriverByName('GTiff').Create(
            name, w, h, bands, dtype,
            ['TILED=YES', 'BLOCKXSIZE=512', 'BLOCKYSIZE=512', 'SPARSE_OK=TRUE', 'BIGTIFF=IF_SAFER',
             'NUM_THREADS={}'.format(threads)] + (['COMPRESS=ZSTD', 'ZSTD_LEVEL=1'] if zstd else ['COMPRESS=LZW']))
        if nodata is not None:
            out.GetRasterBand(1).SetNoDataValue(nodata)
        local, opened, lock = threading.local(), [], threading.Lock()

        def shrink(spot, source=source, before=before, w=w, h=h, local=local, opened=opened, lock=lock):
            ds = getattr(local, 'ds', None)
            if ds is None:                                              # one handle per thread
                ds = local.ds = gdal.Open(source)
                with lock:
                    opened.append(ds)
            x, y = spot[0] * WINDOW, spot[1] * WINDOW
            nw, nh = min(WINDOW, w - x), min(WINDOW, h - y)
            if nw <= 0 or nh <= 0:
                return None
            # sizes are rounded down, so a pixel can cover slightly more than two; spread evenly, as in the COG driver
            rx, ry = before[0] / float(w), before[1] / float(h)
            area = (x * rx, y * ry, nw * rx, nh * ry)
            # Read at full resolution, then shrink in one piece. Asked for a smaller size directly, GDAL shrinks each
            # part of a virtual raster on its own when the source has overviews, with a pixel of whatever lies next to
            # it in the file: black dashes along the clip line.
            left, top = max(0, int(area[0]) - MARGIN), max(0, int(area[1]) - MARGIN)
            right = min(before[0], int(math.ceil(area[0] + area[2])) + MARGIN)
            bottom = min(before[1], int(math.ceil(area[1] + area[3])) + MARGIN)
            mem = gdal.GetDriverByName('MEM').Create('', right - left, bottom - top, bands, dtype)
            if nodata is not None:
                mem.GetRasterBand(1).SetNoDataValue(nodata)
            else:                       # transparent pixels then have no part in the colours, which would be dark at every edge
                mem.GetRasterBand(bands).SetColorInterpretation(gdal.GCI_AlphaBand)
            mem.WriteRaster(0, 0, right - left, bottom - top, ds.ReadRaster(left, top, right - left, bottom - top))
            if seen and source == xml:
                seen(mem, left, top, spot)
            area = area[0] - left, area[1] - top, area[2], area[3]
            if how == 'near':
                taken = _nearest(mem, left, top, ((x, nw, rx, before[0]), (y, nh, ry, before[1])), dtype)
                data, alpha = taken[:len(colors)].tobytes(), taken[-1].tobytes()
            else:
                data, alpha = _shrunk(mem, area, nw, nh, how).ReadRaster(band_list=colors), None
            if nodata is not None:
                return None if data == nothing * (nw * nh) else (x, y, nw, nh, data, None)
            # The transparency goes through the same filter, as band 1 so that it leaves out its own empty pixels too. It
            # is 0 where the filter found too little image for a colour: those pixels came out black before.
            if alpha is None:
                mem.GetRasterBand(1).WriteRaster(0, 0, right - left, bottom - top, mem.GetRasterBand(bands).ReadRaster())
                alpha = _shrunk(mem, area, nw, nh, how).ReadRaster(band_list=[1])
            if not any(alpha):
                return None                                             # nothing to see: stays out of the file
            if on_off:
                alpha = alpha.translate(ON_OFF)
            return x, y, nw, nh, data, alpha

        for got in several(shrink, sorted(todo, key=lambda s: (s[1], s[0])), threads, cancelled):
            total += 1 if source == xml else LATER
            if got and not cancelled():
                x, y, nw, nh, data, alpha = got
                out.WriteRaster(x, y, nw, nh, data, band_list=colors)
                if alpha is not None:
                    out.GetRasterBand(bands).WriteRaster(x, y, nw, nh, alpha)
            progress(total / (counts[0] + LATER * sum(counts[1:])))
        out.FlushCache()
        out = None
        opened.clear()
        local = None
        if cancelled():
            return None
        todo = {(x // 2, y // 2) for x, y in todo}
        source, before = name, (w, h)
    return files


def attach(xml, files, sizes, bands, dtype_name, as_mask, folder):
    """The VRT ``xml`` with ``files`` as its levels. ``as_mask``: the last band becomes an internal mask, which is
    how JPEG keeps transparency. Returns the new XML and the small helper files it needs in /vsimem/."""
    root, helpers = ET.fromstring(xml), []  # nosec B314
    names = list(files)
    if as_mask:
        # GDAL takes the mask of a level from the level itself, so each one gets a view with a mask
        for i, (name, (w, h)) in enumerate(zip(files, sizes)):
            view = ET.Element('VRTDataset', rasterXSize=str(w), rasterYSize=str(h))
            for b in range(1, bands + 1):
                holder = view if b < bands else ET.SubElement(view, 'MaskBand')
                el = ET.SubElement(holder, 'VRTRasterBand', dataType=dtype_name, **({'band': str(b)} if b < bands else {}))
                if b < bands and bands == 4:
                    ET.SubElement(el, 'ColorInterp').text = ('Red', 'Green', 'Blue')[b - 1]
                src = ET.SubElement(el, 'SimpleSource')
                ET.SubElement(src, 'SourceFilename', relativeToVRT='0').text = name
                ET.SubElement(src, 'SourceBand').text = str(b)
            helper = '{}/level{}.vrt'.format(folder, i + 1)
            gdal.FileFromMemBuffer(helper, ET.tostring(view))
            helpers.append(helper)
        names = helpers
    elements = root.findall('VRTRasterBand')
    for b, el in enumerate(elements, 1):
        for name in names:
            level = ET.SubElement(el, 'Overview')
            ET.SubElement(level, 'SourceFilename', relativeToVRT='0').text = name
            ET.SubElement(level, 'SourceBand').text = 'mask,1' if as_mask and b == bands else str(b)
    if as_mask:
        mask = elements[-1]
        root.remove(mask)
        mask.attrib.pop('band', None)
        for el in mask.findall('ColorInterp'):
            mask.remove(el)
        ET.SubElement(root, 'MaskBand').append(mask)
    return ET.tostring(root, encoding='unicode'), helpers
