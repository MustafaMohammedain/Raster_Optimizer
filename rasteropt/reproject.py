"""A new coordinate system for the output, or the tile grid of web maps (EPSG:3857, 256-pixel tiles).

``options`` plans one ``gdal.Warp``; the COG writer and the size estimate both use it.
The corners that a turned raster leaves empty never look like data: they get the raster's own NoData value,
an alpha band, or a value the raster does not use. Runs inside the GDAL engine subprocess (``gdal`` is
injected by ``rasteropt.worker``).
"""
import math

from .cog_base import WARP_RESAMPLING_GDAL

gdal = None     # injected by rasteropt.worker

WEB_CRS = "EPSG:3857"
WEB_TILE = 256
WEB_HALF = math.pi * 6378137.0          # half the side of the web map, in metres
MAX_ZOOM = 24


class ReprojectError(Exception):
    """The raster cannot be put into this coordinate system; the text says why."""


def wanted(cfg):
    return bool(cfg.get("web_tiles") or str(cfg.get("target_crs") or "").strip())


def target(cfg):
    """The coordinate system asked for, as an osr object."""
    from osgeo import osr
    text = WEB_CRS if cfg.get("web_tiles") else str(cfg["target_crs"]).strip()
    if text.isdigit():
        text = "EPSG:" + text
    srs = osr.SpatialReference()
    try:
        ok = srs.SetFromUserInput(text) == 0
    except Exception:
        ok = False
    if not ok:
        raise ReprojectError("Unknown coordinate system: {}. Use a code such as EPSG:32640.".format(text))
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return srs


def _free_value(band):
    """A value of an unsigned band that no pixel uses (0 if possible), or None."""
    top = 255 if band.DataType == gdal.GDT_Byte else 65535
    used = set()
    step = max(1, min(1024, 16_000_000 // max(1, band.XSize)))
    for y in range(0, band.YSize, step):
        data = band.ReadRaster(0, y, band.XSize, min(step, band.YSize - y), buf_type=gdal.GDT_UInt16)
        used.update(memoryview(data).cast("H"))
        if len(used) > top:
            return None
    return next((v for v in [0, top] + list(range(1, top)) if v not in used), None)


def _part(srs, names):
    """The first of ``names`` ("PROJCRS", "VERTCRS" ...) inside a compound coordinate system, or None."""
    from osgeo import osr
    wkt = srs.ExportToWkt(["FORMAT=WKT2_2019"])
    start = min([i for i in (wkt.find(n + "[") for n in names) if i >= 0], default=-1)
    if start < 0:
        return None
    depth, quoted = 0, False
    for i in range(start, len(wkt)):
        c = wkt[i]
        if c == '"':
            quoted = not quoted
        elif not quoted and c in "[]":
            depth += 1 if c == "[" else -1
            if depth == 0:
                out = osr.SpatialReference()
                if out.ImportFromWkt(wkt[start:i + 1]) != 0:
                    return None
                out.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                return out
    return None


def horizontal(srs):
    """The horizontal part of a coordinate system: enough to move a point on the map, and no geoid grid needed."""
    return (_part(srs, ("PROJCRS", "GEOGCRS", "GEODCRS")) if srs.IsCompound() else None) or srs.Clone()


class Plan:
    """How to warp one raster: ``kw`` for gdal.Warp, ``notes`` for the log, and what ``finish`` still does."""

    def __init__(self, kw, notes, srs, bands_to_mask):
        self.kw, self.notes, self.srs, self.bands_to_mask = kw, notes, srs, bands_to_mask

    def finish(self, ds):
        """The warped dataset with its full coordinate system, and its alpha band as a mask where that is needed."""
        if self.srs is not None:
            ds.SetSpatialRef(self.srs)
        if not self.bands_to_mask:
            return ds
        # GDAL reads an alpha band as transparency only in 2 or 4 bands, so RGB + NIR gets a mask instead
        return gdal.Translate("", ds, format="VRT", bandList=list(range(1, self.bands_to_mask + 1)),
                              maskBand=self.bands_to_mask + 1)


def options(ds, cfg, classes=False):
    """The ``Plan`` for one raster. ``classes``: keep the codes of a class map."""
    from osgeo import osr
    src_srs = ds.GetSpatialRef()
    if src_srs is None or ds.GetGeoTransform(can_return_null=True) is None:
        raise ReprojectError("This raster has no coordinate system, so it cannot be converted to another one.")
    web, dst = bool(cfg.get("web_tiles")), target(cfg)
    notes = []
    whole_srs, src_flat = None, None
    if src_srs.IsCompound():
        # Heights stay as they are, so only the horizontal parts are transformed. Otherwise PROJ may look for a
        # geoid grid, and the warp fails when that grid is not installed.
        src_flat = horizontal(src_srs)
        vertical = _part(src_srs, ("VERTCRS",))
        if dst.IsCompound():
            raise ReprojectError("Converting heights to another height system is not supported. Give a horizontal coordinate system.")
        if web:
            notes.append("The height system is not kept: web tiles use {} alone. The heights do not change".format(WEB_CRS))
        elif vertical is not None:
            whole_srs = osr.SpatialReference()
            if whole_srs.SetCompoundCS("{} + {}".format(dst.GetName(), vertical.GetName()), dst, vertical) != 0:
                whole_srs = None

    b1, count = ds.GetRasterBand(1), ds.RasterCount
    dtype = gdal.GetDataTypeName(b1.DataType)
    palette = b1.GetColorTable() is not None or b1.GetColorInterpretation() == gdal.GCI_PaletteIndex
    codes = palette or classes or b1.GetMetadataItem("NBITS", "IMAGE_STRUCTURE") == "1"
    method = str(cfg.get("pixel_resampling") or "AUTO").upper()
    if codes:
        method = method if method in ("NEAREST", "MODE") else "NEAREST"
    alg = WARP_RESAMPLING_GDAL.get(method if method != "AUTO" else "") or ("cubic" if dtype == "Byte" and count in (3, 4) else "bilinear")
    kw = dict(dstSRS=dst.ExportToWkt(["FORMAT=WKT2_2019"]), resampleAlg=alg, errorThreshold=0.0)
    if src_flat is not None:
        kw["srcSRS"] = src_flat.ExportToWkt(["FORMAT=WKT2_2019"])

    has_alpha = ds.GetRasterBand(count).GetColorInterpretation() == gdal.GCI_AlphaBand
    masked = b1.GetMaskFlags() & gdal.GMF_PER_DATASET and not has_alpha
    if not has_alpha and not masked and any(ds.GetRasterBand(i + 1).GetNoDataValue() is None for i in range(count)):
        if dtype in ("Byte", "UInt16") and count == 1:
            value = _free_value(b1)
            if value is None:
                raise ReprojectError("The empty corners need a NoData value, but this raster uses every value of its data type.")
            kw["dstNodata"] = value
        elif dtype.startswith("Float") or dtype in ("Int16", "Int32"):
            kw["dstNodata"] = -9999
        else:
            kw["dstAlpha"] = True
        notes.append("The empty corners become {}".format(
            "transparent" if kw.get("dstAlpha") else "NoData {}".format(kw["dstNodata"])))
    if masked and not has_alpha:
        kw["dstAlpha"] = True

    if web:
        plan = gdal.Warp("", ds, format="VRT", dstSRS=kw["dstSRS"], srcSRS=kw.get("srcSRS"))
        gt, w, h = plan.GetGeoTransform(), plan.RasterXSize, plan.RasterYSize
        plan = None
        whole = 2 * WEB_HALF / WEB_TILE                                 # metres per pixel at zoom 0
        zoom = max(0, min(MAX_ZOOM, int(round(math.log(whole / gt[1], 2)))))
        res = whole / 2 ** zoom
        side = res * WEB_TILE
        last = 2 ** zoom
        c0 = max(0, int(math.floor((gt[0] + WEB_HALF) / side + 1e-9)))
        c1 = min(last, int(math.ceil((gt[0] + w * gt[1] + WEB_HALF) / side - 1e-9)))
        r0 = max(0, int(math.floor((WEB_HALF - gt[3]) / side + 1e-9)))
        r1 = min(last, int(math.ceil((WEB_HALF - gt[3] - h * gt[5]) / side - 1e-9)))
        kw.update(xRes=res, yRes=res, outputBounds=(c0 * side - WEB_HALF, WEB_HALF - r1 * side, c1 * side - WEB_HALF, WEB_HALF - r0 * side))
        notes.append("Web tiles: zoom {}, {:.4g} m per pixel (source about {:.4g})".format(zoom, res, gt[1]))
    elif cfg.get("pixel_size_enabled"):
        kw.update(xRes=float(cfg["pixel_size"]), yRes=float(cfg["pixel_size"]))
    notes.insert(0, "New coordinate system: {} ({} resampling)".format(dst.GetName(), alg))
    return Plan(kw, notes, whole_srs, count if kw.get("dstAlpha") and (masked or count > 3) else 0)
