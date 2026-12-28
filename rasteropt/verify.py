"""Post-write checks: does the written file still describe the same data?

Runs inside the GDAL engine subprocess (``gdal`` is injected by
``rasteropt.worker``).  The engines take a ``snapshot`` of the dataset they
hand to GDAL and ``compare`` it with the file GDAL wrote, before that file
replaces an existing output.  A failed check fails the file instead of
silently delivering a raster that lost bands, georeferencing or NoData.
"""
import array
import logging
import math
import time

from .common import (AUTO_SMALL_MAX_Z_ERROR, AUTO_SMALL_SPAN, CLASS_DTYPES, FILE_UNITS, LERC_FAMILY, error_in_raster,
                     looks_like_classes, metres_per_unit)

gdal = None     # injected by rasteropt.worker

# Debug only: nothing is shown unless the host sets up logging.
_log = logging.getLogger(__name__)


def snapshot(ds):
    """Facts about ``ds`` that a compression / COG copy must keep."""
    nb = ds.RasterCount
    srs = ds.GetSpatialRef()
    gt = ds.GetGeoTransform(can_return_null=True)
    bands = [ds.GetRasterBand(i) for i in range(1, nb + 1)]
    return dict(
        width=ds.RasterXSize, height=ds.RasterYSize, bands=nb,
        dtype=gdal.GetDataTypeName(bands[0].DataType) if bands else None,
        srs_wkt=srs.ExportToWkt() if srs is not None else None,
        gt=tuple(gt) if gt else None,
        nodata=[b.GetNoDataValue() for b in bands],
        units=[b.GetUnitType() or '' for b in bands],
        alpha_last=bool(bands) and bands[-1].GetColorInterpretation() == gdal.GCI_AlphaBand,
    )


_ALPHA_SCAN_MAX_PIXELS = 32_000_000
_NIR_DESC_TOKENS = ("nir", "near_ir", "near-ir", "infrared", "swir", "rededge", "red_edge", "thermal")


def _binary(data):
    return bool(data) and len(data) == data.count(0) + data.count(255)


def _sample_blocks(nx, ny, cap):
    """Block indices (ix, iy) spread over an nx x ny block grid: the four
    corners, the centre and an even grid between them, at most ``cap``."""
    picks = {(0, 0), (nx - 1, 0), (0, ny - 1), (nx - 1, ny - 1), (nx // 2, ny // 2)}
    side = max(2, int(math.sqrt(max(1, cap - len(picks)))))
    for j in range(side):
        for i in range(side):
            picks.add((round(i * (nx - 1) / (side - 1)), round(j * (ny - 1) / (side - 1))))
    return sorted(picks, key=lambda p: (p[1], p[0]))[:cap]


def alpha_check(ds, window=512, max_pixels=_ALPHA_SCAN_MAX_PIXELS, marked=True):
    """Is the last band, marked as alpha, data rather than strictly binary
    0/255 transparency (typical of RGB+NIR saved with GDAL defaults)?

    Returns ``(data_like, detail)``; ``detail`` says what was checked, for the
    log. Up to ``max_pixels`` every block is read; above that, a spread-out
    sample of whole blocks (corners, centre and an even grid) of about
    ``max_pixels`` pixels. Any value other than 0 or 255 means data. A read
    error fails safe to data so intermediate values are never lost.

    ``marked=False`` checks the last band even when it is not marked as alpha (for
    the "4th band: transparency" choice)."""
    nb = ds.RasterCount
    if nb < 2:
        return False, ""
    b = ds.GetRasterBand(nb)
    if marked and b.GetColorInterpretation() != gdal.GCI_AlphaBand:
        return False, ""
    if b.DataType != gdal.GDT_Byte:
        return True, "band {} is not 8-bit".format(nb)
    desc = (b.GetDescription() or "").strip().lower()
    for tok in _NIR_DESC_TOKENS:
        if tok in desc:
            return True, "band {} description says {!r}".format(nb, b.GetDescription().strip())
    w, h = ds.RasterXSize, ds.RasterYSize
    try:
        bx, by = b.GetBlockSize()
    except Exception:
        bx, by = window, window
    step_x = max(1, min(w, bx or window))
    step_y = max(1, min(h, by or window))
    if step_x == w and step_y < window:
        step_y = min(h, window)     # strip files: read a few rows at a time
    nx, ny = -(-w // step_x), -(-h // step_y)
    if w * h <= max_pixels:
        blocks = [(ix, iy) for iy in range(ny) for ix in range(nx)]
        detail = "all {:,} tiles read".format(len(blocks))
    else:
        cap = max(5, int(max_pixels // (step_x * step_y)))
        blocks = _sample_blocks(nx, ny, cap)
        detail = "a sample of {:,} tiles spread over the raster".format(len(blocks))
    try:
        for ix, iy in blocks:
            xoff, yoff = ix * step_x, iy * step_y
            if not _binary(b.ReadRaster(xoff, yoff, min(step_x, w - xoff), min(step_y, h - yoff))):
                return True, detail
    except Exception:
        return True, "band {} could not be read".format(nb)
    return False, detail


_CLASS_SCAN_MAX_PIXELS = 4_000_000


def class_like(ds):
    """True when ``ds`` is a single integer band that holds classes but has no palette
    (``common.looks_like_classes``). Reads rows of whole blocks spread over the raster, at most about
    4 million pixels; an image or DEM is recognised within the first rows. Unsure or unreadable: False,
    so the raster is treated as data, as before."""
    if ds.RasterCount != 1:
        return False
    b = ds.GetRasterBand(1)
    code = CLASS_DTYPES.get(gdal.GetDataTypeName(b.DataType))
    if code is None or b.GetColorTable() is not None or b.GetColorInterpretation() == gdal.GCI_PaletteIndex:
        return False
    w, h = ds.RasterXSize, ds.RasterYSize
    bx, by = b.GetBlockSize()
    step_x = max(1, min(w, max(bx, 256)))
    step_y = max(1, min(h, max(min(by, 1024), 64), _CLASS_SCAN_MAX_PIXELS // step_x))
    nx, ny = -(-w // step_x), -(-h // step_y)
    cap = max(5, _CLASS_SCAN_MAX_PIXELS // (step_x * step_y))
    blocks = ([(ix, iy) for iy in range(ny) for ix in range(nx)] if nx * ny <= cap
              else _sample_blocks(nx, ny, cap))

    def rows():
        for ix, iy in blocks:
            x, y = ix * step_x, iy * step_y
            cols, count = min(step_x, w - x), min(step_y, h - y)
            data = array.array(code, b.ReadRaster(x, y, cols, count))
            for r in range(0, count, max(1, count // 64)):         # up to 64-127 rows of each block
                yield data[r * cols:(r + 1) * cols]
    try:
        return looks_like_classes(rows())
    except Exception as exc:
        _log.debug('class check skipped: %s', exc)
        return False


def alpha_looks_like_data(ds, window=512, max_pixels=_ALPHA_SCAN_MAX_PIXELS):
    """True when the last band is marked as alpha but holds data (see alpha_check)."""
    return alpha_check(ds, window, max_pixels)[0]


def alpha_warning(nb, detail, codec='JPEG'):
    """Log line for a band marked alpha that is treated as data."""
    if codec in LERC_FAMILY:
        return ("  WARNING: band {} is marked as alpha, but it holds values other than 0 and 255 ({}). LERC sets the "
                "other bands to 0 wherever it is 0. If it is data (e.g. NIR), set the 4th band to data.".format(nb, detail))
    if "could not be read" in detail:
        return ("  WARNING: band {} is marked as alpha, but it could not be checked ({}) - "
                "JPEG keeps only an on/off mask from it. Use a lossless codec to keep it.".format(nb, detail))
    return ("  WARNING: band {} is marked as alpha, but it holds values other than 0 and 255 ({}) - "
            "if it is data (e.g. NIR) it will be lost: JPEG keeps only an on/off mask. "
            "Use a lossless codec to keep it.".format(nb, detail))


FOURTH_BAND_MODES = ('auto', 'data', 'alpha')


def apply_fourth_band(ds, mode):
    """Let the user decide what the last band of a 4-band 8-bit raster is.

    ``auto`` keeps the file's own marking (and the NIR-safe checks). ``data``
    makes a band marked alpha an ordinary data band (kept lossless). ``alpha``
    makes the 4th band transparency even when it is not marked; if it is not
    strictly 0/255 the usual guard then keeps the raster lossless.

    Returns ``(dataset, note, retagged)``. A retagged dataset is an in-memory
    VRT over the same file, so callers must not reopen the file from its path.
    """
    mode = str(mode or 'auto').lower()
    if mode not in FOURTH_BAND_MODES or mode == 'auto' or ds.RasterCount != 4:
        return ds, None, False
    last = ds.GetRasterBand(4)
    if last.DataType != gdal.GDT_Byte:
        return ds, 'Band 4 is not 8-bit: the 4th-band choice is ignored.', False
    tagged = last.GetColorInterpretation() == gdal.GCI_AlphaBand
    if mode == 'data' and not tagged:
        return ds, None, False
    if mode == 'alpha' and tagged:
        return ds, None, False
    vrt = gdal.Translate('', ds, format='VRT')
    vrt.GetRasterBand(4).SetColorInterpretation(gdal.GCI_Undefined if mode == 'data' else gdal.GCI_AlphaBand)
    if mode == 'data':
        return vrt, 'Band 4 is treated as data (4th band: data): it is kept as a band, lossless.', True
    note = 'Band 4 is treated as transparency (4th band: alpha).'
    if alpha_looks_like_data(vrt):
        note += ' It holds values other than 0 and 255, so the raster stays lossless.'
    return vrt, note, True


def _small_values(ds):
    """True when a band's values span less than AUTO_SMALL_SPAN (from a sample of the raster's blocks)."""
    for i in range(1, ds.RasterCount + 1):
        try:
            low, high = ds.GetRasterBand(i).ComputeRasterMinMax(True)
        except Exception as exc:                # no valid pixel in the sample
            _log.debug('range of band %d not read: %s', i, exc)
            continue
        if high - low < AUTO_SMALL_SPAN:
            return True
    return False


def lerc_limit(ds, value, unit, auto=False):
    """The LERC max error for ``ds`` in the numbers it stores, and a line for the log (or None).

    ``value`` with the unit "file" is used as it is. A length (1 cm) is converted with the band's own
    height unit and scale; GDAL takes that unit from the band or from the vertical coordinate system.
    When the bands differ, the smallest limit counts.

    ``auto`` (Auto-route chose the 1 cm): a raster with small values and no height unit, such as
    reflectance, gets a much tighter limit (see common.AUTO_SMALL_SPAN)."""
    if not value or str(unit).lower() == FILE_UNITS:
        return float(value or 0), None
    limits = []
    for i in range(1, ds.RasterCount + 1):
        b = ds.GetRasterBand(i)
        name = (b.GetUnitType() or '').strip()
        limits.append((error_in_raster(value, unit, name, b.GetScale()), name, b.GetScale()))
    limit, name, scale = min(limits, key=lambda t: t[0])
    if metres_per_unit(name) is None:
        if auto and all(metres_per_unit(n) is None for _l, n, _s in limits) and _small_values(ds):
            return AUTO_SMALL_MAX_Z_ERROR, (
                'Max error: {:g} instead of {:g} {}: the values span less than {:g} and no height unit is named, '
                'so this is probably not elevation (reflectance, an index). For a very flat DEM, choose LERC and '
                'set the max error yourself.'.format(AUTO_SMALL_MAX_Z_ERROR, value, unit, AUTO_SMALL_SPAN))
        return limit, ('Max error: {:g} {} = {:g} in this raster ({}, so metres are assumed)'.format(
            value, unit, limit, 'its unit {!r} is not a height unit we know'.format(name) if name else
            'it does not name a height unit'))
    return limit, 'Max error: {:g} {} = {:g} in this raster (height unit: {}{})'.format(
        value, unit, limit, name, ', scale {:g}'.format(scale) if scale not in (None, 0.0, 1.0) else '')


def nodata_as_mask(ds):
    """``ds`` with its NoData pixels as an on/off mask instead of a NoData value (for JPEG and WebP).

    Lossy image codecs change pixel values, so next to a NoData area some NoData pixels no longer hold the
    value and some image pixels do. A mask is stored losslessly beside the pixels. A pixel is masked when
    every band holds its NoData value, so a pure blue pixel (0, 0, 255) with NoData 0 stays visible.

    Returns ``(dataset, note)``: an in-memory VRT over the same data, or ``(ds, None)`` when there is
    nothing to convert (no NoData value on every band, an alpha band, or a mask already)."""
    bands = [ds.GetRasterBand(i) for i in range(1, ds.RasterCount + 1)]
    values = [b.GetNoDataValue() for b in bands]
    if any(v is None for v in values) or bands[0].GetMaskFlags() & (gdal.GMF_PER_DATASET | gdal.GMF_ALPHA):
        return ds, None
    tagged = gdal.Translate('', ds, format='VRT')
    # GDAL then masks a pixel only where all bands are NoData, not where any of them is
    tagged.SetMetadataItem('NODATA_VALUES', ' '.join('{:.17g}'.format(v) for v in values))
    masked = gdal.Translate('', tagged, format='VRT', maskBand='mask', noData='none')
    masked.SetMetadataItem('NODATA_VALUES', None)
    return masked, 'NoData {} is stored as an exact on/off mask instead of a pixel value.'.format(
        ' / '.join('{:g}'.format(v) for v in dict.fromkeys(values)))


def keep_units(src, dst):
    """Give the bands of ``dst`` the units and names of ``src`` (same bands). GDAL 3.8 and 3.13 drop the
    unit when Translate crops, and in BuildVRT; a DEM in feet would then be read as metres."""
    for i in range(1, min(src.RasterCount, dst.RasterCount) + 1):
        a, b = src.GetRasterBand(i), dst.GetRasterBand(i)
        if a.GetUnitType() and not b.GetUnitType():
            b.SetUnitType(a.GetUnitType())
        if a.GetDescription() and not b.GetDescription():
            b.SetDescription(a.GetDescription())


class NoDataChanged(Exception):
    """Lossy LERC moved NoData pixels off the NoData value (see ``nodata_changed``)."""


def needs_nodata_check(ds, codec, max_z_error):
    """True when lossy LERC could move NoData pixels of ``ds`` off the NoData value.

    LERC rounds every pixel to within the max error, NoData pixels included. A NoData value
    below all the data is stored exactly, and NaN is kept as a mask, but a value above the data
    (9999, 32767) or inside its range (0 on a coastal DEM, -9999 on deep bathymetry) can come
    back as 9998.99: no longer NoData, but an elevation."""
    if not str(codec).upper().startswith('LERC') or not (float(max_z_error or 0) > 0):
        return False
    values = [ds.GetRasterBand(i).GetNoDataValue() for i in range(1, ds.RasterCount + 1)]
    return any(v is not None and not (isinstance(v, float) and math.isnan(v)) for v in values)


def nodata_changed(src, path, cancelled=None):
    """Compare which pixels are NoData in ``src`` and in the written file, band by band.

    Returns None when they match, else a short message. Reads both rasters once, a row of
    output blocks at a time, and stops at the first window that differs. With NumPy the test is
    exact. Without it, GDAL's NoData masks are compared; those accept a float within a few
    rounding steps of the NoData value (32766.99 for 32767), which stricter readers do not."""
    try:
        import numpy as np
    except ImportError:
        np = None
    out = gdal.Open(path, gdal.GA_ReadOnly)
    if out is None:
        return 'the written file cannot be opened'
    try:
        w, h = src.RasterXSize, src.RasterYSize
        for i in range(1, min(src.RasterCount, out.RasterCount) + 1):
            sb, ob = src.GetRasterBand(i), out.GetRasterBand(i)
            nodata = sb.GetNoDataValue()
            if nodata is None or (isinstance(nodata, float) and math.isnan(nodata)):
                continue
            sm, om = sb.GetMaskBand(), ob.GetMaskBand()
            step = max(256, ob.GetBlockSize()[1])
            step = max(1, min(step, 16_000_000 // max(1, w)))     # at most 16 million pixels at once
            as_double = gdal.GDT_Float64
            exact = np is not None and not gdal.DataTypeIsComplex(sb.DataType)
            if exact and sb.DataType == gdal.GDT_Float32:
                nodata = float(np.float32(nodata))      # as stored: a tag of 9999.1 is 9999.0996 in the pixels
            for y in range(0, h, step):
                if cancelled is not None and cancelled():
                    return None                                    # the caller handles the cancel
                n = min(step, h - y)
                if exact:
                    a = np.frombuffer(sb.ReadRaster(0, y, w, n, buf_type=as_double), 'f8') == nodata
                    b = np.frombuffer(ob.ReadRaster(0, y, w, n, buf_type=as_double), 'f8') == nodata
                    same = np.array_equal(a, b)
                else:
                    same = sm.ReadRaster(0, y, w, n) == om.ReadRaster(0, y, w, n)
                if not same:
                    return 'NoData pixels of band {} no longer hold {:g}'.format(i, nodata)
    finally:
        out = None
    return None


_SAMPLE_SIZE = 256
_SAMPLE_SECONDS = 5.0


def _sample_windows(w, h, rects):
    """Up to 25 places to compare: a 5 x 5 grid over the raster, row by row so that strips are decoded once, or spread
    over ``rects``, the parts of a mostly empty raster that hold data."""
    size_x, size_y = min(_SAMPLE_SIZE, w), min(_SAMPLE_SIZE, h)
    if rects:
        squares = sorted({(y // 2048, x // 2048) for x0, y0, x1, y1 in rects for y in range(y0, y1, 2048) for x in range(x0, x1, 2048)})
        places = [squares[i * len(squares) // 25] for i in range(25)] if len(squares) > 25 else squares
        return [(min(x * 2048 + 896, w - size_x), min(y * 2048 + 896, h - size_y), size_x, size_y) for y, x in places]
    return [(x, y, size_x, size_y) for y in sorted({round(j * (h - size_y) / 4) for j in range(5)})
            for x in sorted({round(i * (w - size_x) / 4) for i in range(5)})]


def sample_differs(src, path, codec, max_z_error=0.0, cancelled=None, rects=None):
    """Compare up to 25 windows of the written file with ``src``, pixel by pixel.

    GDAL can fail to encode a tile, print an error and still return a dataset: the file then has the right
    size, bands and tags, and zeros for pixels. Lossless codecs must give the same bytes, LERC values within
    the max error. JPEG and WebP change every pixel, so there only a window that lost all its content
    counts. Returns None when the windows agree, else a short message."""
    out = gdal.Open(path, gdal.GA_ReadOnly)
    if out is None:
        return 'the written file cannot be opened'
    codec = str(codec).upper()
    w, h = src.RasterXSize, src.RasterYSize
    start = time.time()
    alone = getattr(gdal, 'SetThreadLocalConfigOption', lambda *_: None)
    alone('GDAL_NUM_THREADS', '1')                  # small windows; else GDAL warns once for each file it opens
    try:
        for window in _sample_windows(w, h, rects):
            if (cancelled is not None and cancelled()) or time.time() - start > _SAMPLE_SECONDS:
                return None
            for i in range(1, min(src.RasterCount, out.RasterCount) + 1):
                sb, ob = src.GetRasterBand(i), out.GetRasterBand(i)
                if codec in ('JPEG', 'WEBP'):
                    a, b = sb.ReadRaster(*window), ob.ReadRaster(*window)
                    mask = ob.GetMaskBand().ReadRaster(*window)
                    bad = max(a) - min(a) > 32 and max(b) == min(b) and min(mask) == 255
                elif codec in LERC_FAMILY:
                    a, b = (array.array('d', band.ReadRaster(*window, buf_type=gdal.GDT_Float64)) for band in (sb, ob))
                    slack = max_z_error * 1.001
                    # pixels outside the mask do not count: LERC stores 0 under full transparency, and
                    # NoData pixels have a check of their own
                    bad = any(m and abs(p - q) > slack + 1e-6 * abs(p)                            # NaN: never
                              for p, q, m in zip(a, b, sb.GetMaskBand().ReadRaster(*window)))
                else:
                    bad = sb.ReadRaster(*window) != ob.ReadRaster(*window)
                if bad:
                    return 'band {} differs from the source near column {}, row {}'.format(
                        i, window[0] + window[2] // 2, window[1] + window[3] // 2)
    finally:
        alone('GDAL_NUM_THREADS', None)
        out = None
    return None


def _same_number(a, b):
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, float) and math.isnan(a):
        return isinstance(b, float) and math.isnan(b)
    if isinstance(b, float) and math.isnan(b):
        return False
    return a == b or abs(a - b) <= 1e-6 * max(1.0, abs(a), abs(b))


def compare(expected, path, alpha_to_mask=False, mask_expected=False):
    """Compare the written file with ``expected`` (a ``snapshot``).

    ``alpha_to_mask``: the last (alpha) band was turned into an internal mask
    (JPEG), so the output has one band less and must carry a mask. ``mask_expected``: the NoData
    value was turned into a mask (``nodata_as_mask``).
    Returns ``(errors, warnings)``: lists of short messages."""
    errors, warnings = [], []
    ds = gdal.Open(path, gdal.GA_ReadOnly)
    if ds is None:
        return ["the written file cannot be opened"], warnings
    try:
        got = snapshot(ds)
        want_bands = expected["bands"] - (1 if alpha_to_mask else 0)
        if got["alpha_last"] and not expected["alpha_last"] and not alpha_to_mask:
            errors.append("band {} became an alpha (transparency) band".format(got["bands"]))
        if (got["width"], got["height"]) != (expected["width"], expected["height"]):
            errors.append("size changed: {}x{} -> {}x{}".format(
                expected["width"], expected["height"], got["width"], got["height"]))
        if got["bands"] != want_bands:
            errors.append("band count changed: expected {}, written {}".format(want_bands, got["bands"]))
        if got["dtype"] != expected["dtype"]:
            errors.append("data type changed: {} -> {}".format(expected["dtype"], got["dtype"]))
        if expected["srs_wkt"] and not got["srs_wkt"]:
            errors.append("coordinate system was lost")
        elif expected["srs_wkt"] and got["srs_wkt"]:
            try:
                from osgeo import osr
                a, b = osr.SpatialReference(), osr.SpatialReference()
                a.ImportFromWkt(expected["srs_wkt"])
                b.ImportFromWkt(got["srs_wkt"])
                if not a.IsSame(b, ["IGNORE_DATA_AXIS_TO_SRS_AXIS_MAPPING=YES",
                                    "CRITERION=EQUIVALENT_EXCEPT_AXIS_ORDER_GEOGCRS"]):
                    warnings.append("coordinate system is written differently - check it")
            except Exception as exc:
                _log.debug('coordinate systems not compared: %s', exc)
        if expected["gt"] and not got["gt"]:
            errors.append("georeferencing (geotransform) was lost")
        elif expected["gt"] and got["gt"] and not all(
                _same_number(float(x), float(y)) for x, y in zip(expected["gt"], got["gt"])):
            errors.append("georeferencing (geotransform) changed")
        for i in range(min(want_bands, got["bands"])):
            want_nd, got_nd = expected["nodata"][i], got["nodata"][i]
            if want_nd is not None and got_nd is None:
                errors.append("NoData value of band {} was lost".format(i + 1))
                break
            if want_nd is not None and not _same_number(float(want_nd), float(got_nd)):
                errors.append("NoData value of band {} changed: {} -> {}".format(i + 1, want_nd, got_nd))
                break
        if any(a and not b for a, b in zip(expected["units"], got["units"])):
            warnings.append("the unit of the values ({}) was lost".format(next(u for u in expected["units"] if u)))
        if (alpha_to_mask or mask_expected) and got["bands"]:
            if not ds.GetRasterBand(1).GetMaskFlags() & gdal.GMF_PER_DATASET:
                errors.append("transparency mask is missing ({} was not converted)".format(
                    "alpha band" if alpha_to_mask else "NoData"))
    finally:
        ds = None
    return errors, warnings
