"""Band tools: changes made to a raster on its way to the output, before any codec is chosen.

    drop_opaque_alpha   leave out an alpha band that is 255 everywhere
    bands               pick and reorder bands, "3,2,1"
    to_8bit             scale each band to 8 bits for viewing: "percent" (2nd to 98th percentile) or "minmax"
    set_nodata          one NoData value for every raster: the pixels that hold the old value are rewritten

Everything is described in a small VRT over the source file, so no temporary copy is written and the source is
only read. Runs inside the GDAL engine subprocess (``gdal`` is injected by ``rasteropt.worker``).
"""
import array
import itertools
import math
import os
import re
import xml.etree.ElementTree as ET  # nosec B405 - parses only the VRT that GDAL writes a line earlier

gdal = None     # injected by rasteropt.worker

SCALE_MODES = ("percent", "minmax")
_RANGES = {"Byte": (0, 255), "Int8": (-128, 127), "UInt16": (0, 65535), "Int16": (-32768, 32767),
           "UInt32": (0, 2 ** 32 - 1), "Int32": (-2 ** 31, 2 ** 31 - 1)}
_ids = itertools.count()


class PrepareError(Exception):
    """A band tool does not fit this raster; the text says why."""


def parse_bands(text):
    """"3,2,1" -> [3, 2, 1]; "" -> []. Raises PrepareError for anything else."""
    parts = [p for p in re.split(r"[\s,;]+", str(text or "").strip()) if p]
    if not all(p.isdigit() and int(p) > 0 for p in parts):
        raise PrepareError("Bands are given as numbers from 1, for example 3,2,1.")
    return [int(p) for p in parts]


def parse_nodata(text):
    """The new NoData value as a float, or None when it is not set."""
    s = str("" if text is None else text).strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        raise PrepareError("The new NoData value must be a number: {}".format(s))


def wanted(cfg):
    return bool(cfg.get("drop_opaque_alpha") or str(cfg.get("bands") or "").strip() or cfg.get("to_8bit")
                or str("" if cfg.get("set_nodata") is None else cfg.get("set_nodata")).strip())


def _is_nan(v):
    return isinstance(v, float) and math.isnan(v)


def _windows(band, rows=1024):
    w, h = band.XSize, band.YSize
    step = max(rows, band.GetBlockSize()[1])
    step = max(1, min(step, 16_000_000 // max(1, w)))
    for y in range(0, h, step):
        yield 0, y, w, min(step, h - y)


def _opaque(band):
    """True when every pixel of an 8-bit band is 255. Stops at the first row that is not."""
    if band.DataType != gdal.GDT_Byte:
        return False
    return all(data.count(255) == len(data) for data in (band.ReadRaster(*win) for win in _windows(band)))


def _holds(band, value, old):
    """Does a valid pixel already hold ``value``? It would turn into NoData."""
    if band.DataType == gdal.GDT_Float32:
        value = array.array("f", [value])[0]
    for win in _windows(band):
        data = array.array("d", band.ReadRaster(*win, buf_type=gdal.GDT_Float64))
        if value in data and value != old:
            return True
    return False


def _view_range(band, mode, nodata):
    """The values shown as darkest and brightest, from a sample of up to 1024 x 1024 pixels."""
    if mode == "minmax":
        low, high = band.ComputeRasterMinMax(False)
        return low, high
    w, h = band.XSize, band.YSize
    data = array.array("d", band.ReadRaster(0, 0, w, h, min(w, 1024), min(h, 1024), buf_type=gdal.GDT_Float64))
    values = sorted(v for v in data if v == v and v != nodata)
    if not values:
        return 0.0, 1.0
    return values[int(0.02 * (len(values) - 1))], values[int(math.ceil(0.98 * (len(values) - 1)))]


def _text(value):
    return "nan" if _is_nan(value) else "{:.17g}".format(value)


def apply(ds, cfg):
    """``(dataset, notes)``: ``ds`` itself when nothing changes, else a VRT over the same file."""
    if not wanted(cfg):
        return ds, []
    notes = []
    count = ds.RasterCount
    last_alpha = count > 1 and ds.GetRasterBand(count).GetColorInterpretation() == gdal.GCI_AlphaBand
    bands = parse_bands(cfg.get("bands"))
    if bands and max(bands) > count:
        raise PrepareError("Band {} was asked for, but this raster has {}.".format(max(bands), count))
    picked = bool(bands) and bands != list(range(1, count + 1))
    bands = bands or list(range(1, count + 1))
    if picked:
        notes.append("Bands: {} of {}".format(", ".join(map(str, bands)), count))
    if cfg.get("drop_opaque_alpha") and last_alpha and count in bands and len(bands) > 1:
        if _opaque(ds.GetRasterBand(count)):
            bands = [b for b in bands if b != count]
            notes.append("Alpha band {} left out: it is 255 everywhere".format(count))
        else:
            notes.append("Alpha band {} kept: it is not fully opaque".format(count))
    alpha = last_alpha and bands[-1] == count

    dtype = gdal.GetDataTypeName(ds.GetRasterBand(bands[0]).DataType)
    mode = str(cfg.get("to_8bit") or "").lower()
    if mode and mode not in SCALE_MODES:
        raise PrepareError("Unknown 8-bit scaling: {} (use percent or minmax)".format(mode))
    has_palette = ds.GetRasterBand(bands[0]).GetColorTable() is not None
    if mode and (dtype == "Byte" or dtype.startswith("C") or has_palette):
        notes.append("8-bit scaling: nothing to do ({})".format("palette" if has_palette else dtype))
        mode = ""
    new = parse_nodata(cfg.get("set_nodata"))
    if mode and new is not None:
        notes.append("NoData is 0 in the 8-bit output; the value {:g} is not used".format(new))
        new = None
    if new is not None and all(ds.GetRasterBand(b).GetNoDataValue() is None for b in bands):
        notes.append("NoData value unchanged: this raster has none, so there is nothing to convert")
        new = None
    if new is not None:
        if dtype in _RANGES and not (_RANGES[dtype][0] <= new <= _RANGES[dtype][1] and new == int(new)):
            raise PrepareError("NoData {:g} does not fit {} data ({} to {}).".format(new, dtype, *_RANGES[dtype]))
        olds = {_text(ds.GetRasterBand(b).GetNoDataValue()) for b in bands if ds.GetRasterBand(b).GetNoDataValue() is not None}
        if olds == {_text(new)}:
            new = None                                                  # already the wanted value
        else:
            for b in bands:
                if _holds(ds.GetRasterBand(b), new, ds.GetRasterBand(b).GetNoDataValue()):
                    raise PrepareError("NoData {:g} is a real value in band {}: those pixels would be lost. "
                                       "Choose a value outside the data.".format(new, b))
            notes.append("NoData {} -> {:g} (value and pixels)".format(" / ".join(sorted(olds)), new))
    if not picked and len(bands) == count and not mode and new is None:
        return ds, notes

    mem = "/vsimem/ro_prepare_{}_{}.vrt".format(os.getpid(), next(_ids))
    kw = dict(format="VRT", bandList=bands)
    if mode:
        kw["outputType"] = gdal.GDT_Byte
    out = gdal.Translate(mem, ds, **kw)
    if picked and len(bands) - alpha == 3 and not has_palette:
        for i, ci in enumerate((gdal.GCI_RedBand, gdal.GCI_GreenBand, gdal.GCI_BlueBand)):       # shown as RGB
            out.GetRasterBand(i + 1).SetColorInterpretation(ci)
    out.FlushCache()
    out = None
    if mode or new is not None:
        _rewrite(mem, ds, bands, mode, new, alpha, notes)
    try:
        prepared = gdal.Open(mem)
    finally:
        gdal.Unlink(mem)                    # read into memory by now; its source is the file itself
    if prepared is None:
        raise PrepareError("The band settings could not be applied to this raster.")
    return prepared, notes


def _rewrite(path, ds, bands, mode, new, alpha, notes):
    """Give each band of the VRT its new NoData value and, for 8-bit scaling, a value table."""
    f = gdal.VSIFOpenL(path, "rb")
    try:
        root = ET.fromstring(gdal.VSIFReadL(1, gdal.VSIStatL(path).size, f).decode("utf-8"))  # nosec B314
    finally:
        gdal.VSIFCloseL(f)
    ranges = []
    for i, (el, number) in enumerate(zip(root.findall("VRTRasterBand"), bands)):
        band = ds.GetRasterBand(number)
        old = band.GetNoDataValue()
        is_alpha = alpha and i == len(bands) - 1
        src = el.find("SimpleSource")
        if src is None:
            src = el.find("ComplexSource")
        src.tag = "ComplexSource"
        for name in ("NODATA", "LUT", "ScaleOffset", "ScaleRatio"):
            for child in src.findall(name):
                src.remove(child)
        value = 0 if mode else new
        if old is not None and value is not None and not is_alpha:
            tag = el.find("NoDataValue")
            if tag is None:
                tag = ET.Element("NoDataValue")
                el.insert(0, tag)
            tag.text = _text(value)
            # pixels that hold NODATA are skipped, so they keep the band's own NoData value
            ET.SubElement(src, "NODATA").text = _text(old)
        if mode:
            for name in ("Scale", "Offset", "UnitType", "Metadata", "Histograms"):
                for child in el.findall(name):
                    el.remove(child)
            if is_alpha:
                low, high = 0, _RANGES.get(gdal.GetDataTypeName(band.DataType), (0, 255))[1]
                first = 0
            else:
                low, high = _view_range(band, mode, old)
                first = 0 if old is None else 1             # 0 is kept for NoData
                ranges.append("{:g} to {:g}".format(low, high))
            if high <= low:
                high = low + 1
            ET.SubElement(src, "LUT").text = "{}:{},{}:255".format(_text(float(low)), first, _text(float(high)))
    if mode:
        notes.append("Scaled to 8 bits for viewing ({}): {}. The values are no longer measurements".format(
            "2nd to 98th percentile" if mode == "percent" else "minimum to maximum", "; ".join(ranges)))
    gdal.FileFromMemBuffer(path, ET.tostring(root))
