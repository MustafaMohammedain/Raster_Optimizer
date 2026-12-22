"""Mosaic many rasters into one output, or split a large raster into a grid of outputs.

Both only write small VRT files that point at the sources; the engines then treat each VRT as an ordinary
input, so every codec, check and option works on it. A mosaic is a plain one: rasters on the same pixel grid,
the last one on top, no colour matching and no blending.

Runs inside the GDAL engine subprocess (``gdal`` is injected by ``rasteropt.worker``).
"""
import math
import os
import re
import tempfile

from . import verify
from .common import DEFAULT_FILTER, file_size_bytes, gather_inputs, set_virtual_size

gdal = None     # injected by rasteropt.worker

MAX_TILES = 10000


class TilesError(Exception):
    """The rasters cannot be merged or split; the text says why."""


def _facts(path):
    ds = gdal.Open(path, gdal.GA_ReadOnly)
    b = ds.GetRasterBand(1)
    gt = ds.GetGeoTransform(can_return_null=True)
    if gt is None or gt[2] or gt[4] or gt[1] <= 0 or gt[5] >= 0:
        raise TilesError("{}: a mosaic needs north-up, georeferenced rasters.".format(os.path.basename(path)))
    ct = b.GetColorTable()
    return dict(
        path=path, w=ds.RasterXSize, h=ds.RasterYSize, gt=gt, bands=ds.RasterCount, srs=ds.GetSpatialRef(),
        types=[gdal.GetDataTypeName(ds.GetRasterBand(i + 1).DataType) for i in range(ds.RasterCount)],
        nodata=[ds.GetRasterBand(i + 1).GetNoDataValue() for i in range(ds.RasterCount)],
        palette=[ct.GetColorEntry(i) for i in range(ct.GetCount())] if ct is not None else None,
        alpha=ds.GetRasterBand(ds.RasterCount).GetColorInterpretation() == gdal.GCI_AlphaBand,
        units=b.GetUnitType() or "", scale=(b.GetScale(), b.GetOffset()))


def _same_nodata(a, b):
    return all(x == y or (x is not None and y is not None and x != x and y != y) for x, y in zip(a, b))


def _has_gaps(items):
    """Is some of the mosaic's rectangle covered by no raster?"""
    boxes = [(f["gt"][0], f["gt"][3] + f["h"] * f["gt"][5], f["gt"][0] + f["w"] * f["gt"][1], f["gt"][3]) for f in items]
    low, high = min(b[1] for b in boxes), max(b[3] for b in boxes)
    half = items[0]["gt"][1] / 2                             # joins closer than half a pixel are no gap
    xs = sorted({x for b in boxes for x in (b[0], b[2])})
    for x0, x1 in zip(xs, xs[1:]):
        if x1 - x0 <= half:
            continue
        top = low
        for y0, y1 in sorted((b[1], b[3]) for b in boxes if b[0] < x0 + half and b[2] > x1 - half):
            if y0 > top + half:
                return True
            top = max(top, y1)
        if top < high - half:
            return True
    return False


def _mosaic(paths, name, folder, log):
    items = [_facts(p) for p in paths]
    first = items[0]
    for f in items[1:]:
        label = os.path.basename(f["path"])
        if f["bands"] != first["bands"] or f["types"] != first["types"]:
            raise TilesError("{}: other bands or data type ({} x {}) than the first raster ({} x {}).".format(
                label, f["bands"], f["types"][0], first["bands"], first["types"][0]))
        if bool(f["srs"]) != bool(first["srs"]) or (f["srs"] and not f["srs"].IsSame(first["srs"])):
            raise TilesError("{}: another coordinate system than the first raster.".format(label))
        for k in (1, 5):
            if abs(f["gt"][k] - first["gt"][k]) * max(f["w"], f["h"]) > abs(first["gt"][k]) * 0.1:
                raise TilesError("{}: another pixel size ({:g}) than the first raster ({:g}).".format(label, f["gt"][1], first["gt"][1]))
        off = [(f["gt"][k] - first["gt"][k]) / first["gt"][k + 1 if k == 0 else 5] for k in (0, 3)]
        if any(abs(v - round(v)) > 0.05 for v in off):
            raise TilesError("{}: its pixels do not line up with the first raster (shifted by {:.2f} x {:.2f} pixel). Merging "
                             "them would move pixels.".format(label, off[0] - round(off[0]), off[1] - round(off[1])))
        if f["palette"] != first["palette"]:
            raise TilesError("{}: another colour table than the first raster.".format(label))
        if not _same_nodata(f["nodata"], first["nodata"]):
            raise TilesError("{}: another NoData value ({}) than the first raster ({}).".format(label, f["nodata"][0], first["nodata"][0]))
        if f["units"] != first["units"] or f["scale"] != first["scale"]:
            raise TilesError("{}: another unit or scale than the first raster.".format(label))
    kw = {}
    if None in first["nodata"] and not first["alpha"] and _has_gaps(items):
        dtype = first["types"][0]
        if dtype == "Byte" and first["bands"] == 3:
            kw["addAlpha"] = True
            log("Mosaic: the rasters leave gaps; they become transparent (alpha band)")
        elif dtype.startswith("Float") or dtype in ("Int16", "Int32"):
            kw["VRTNodata"] = -9999
            log("Mosaic: the rasters leave gaps and have no NoData value; the gaps get NoData -9999")
        else:
            raise TilesError("The rasters leave gaps and have no NoData value, so the gaps would look like real values of 0. "
                             "Give the rasters a NoData value first.")
    out = os.path.join(folder, name + ".vrt")
    vrt = gdal.BuildVRT(out, [f["path"] for f in items], options=gdal.BuildVRTOptions(resolution="highest", **kw))
    if vrt is None:
        raise TilesError("GDAL could not build the mosaic.")
    verify.keep_units(gdal.Open(first["path"]), vrt)
    size = (vrt.RasterXSize, vrt.RasterYSize)
    vrt = None
    set_virtual_size(out, sum(file_size_bytes(p) for p in paths))
    newest = max(os.path.getmtime(p) for p in paths)
    os.utime(out, (newest, newest))                             # the date a STAC item falls back to
    log("Mosaic: {} rasters -> {} x {} px".format(len(paths), *size))
    return out


def _split(path, size, folder, log, stem):
    ds = gdal.Open(path, gdal.GA_ReadOnly)
    w, h = ds.RasterXSize, ds.RasterYSize
    nx, ny = int(math.ceil(w / float(size))), int(math.ceil(h / float(size)))
    if nx * ny == 1:
        return [path]
    if nx * ny > MAX_TILES:
        raise TilesError("{}: {} tiles would be written. Choose a larger tile size.".format(os.path.basename(path), nx * ny))
    digits = max(2, len(str(max(nx, ny))))
    outs, total = [], file_size_bytes(path)
    for r in range(ny):
        for c in range(nx):
            win = [c * size, r * size, min(size, w - c * size), min(size, h - r * size)]
            out = os.path.join(folder, "{}_r{:0{d}}_c{:0{d}}.vrt".format(stem, r + 1, c + 1, d=digits))
            tile = gdal.Translate(out, ds, format="VRT", srcWin=win)
            verify.keep_units(ds, tile)
            tile = None
            os.utime(out, (os.path.getmtime(path), os.path.getmtime(path)))
            set_virtual_size(out, int(total * win[2] * win[3] / float(w * h)))
            outs.append(out)
    log("Split: {} -> {} x {} tiles of up to {} px".format(os.path.basename(path), nx, ny, size))
    return outs


def wanted(cfg):
    return bool(str(cfg.get("mosaic_name") or "").strip() or int(cfg.get("split_px") or 0))


def expand(cfg, log):
    """``(cfg, temporary folder)`` with the inputs replaced by VRT files; ``(cfg, None)`` when not asked for."""
    if not wanted(cfg):
        return cfg, None
    if cfg.get("same_folder") or not (cfg.get("output_folder") or "").strip():
        raise TilesError("Choose an output folder: a mosaic or a grid of tiles has no single source folder.")
    size = int(cfg.get("split_px") or 0)
    if size and size < 256:
        raise TilesError("Tiles must be at least 256 pixels wide.")
    paths = [os.path.abspath(p) for p in gather_inputs(
        cfg.get("input_files") or [], [f for f in (cfg.get("input_folders") or []) if f],
        cfg.get("folder_filter") or DEFAULT_FILTER, bool(cfg.get("recursive")), exclude_suffix=cfg.get("output_suffix"))]
    if not paths:
        raise TilesError("No input rasters found.")
    folder = tempfile.mkdtemp(prefix="rasteropt_tiles_")
    try:
        name = re.sub(r'[<>:"/\\|?*]+', "_", str(cfg.get("mosaic_name") or "").strip())
        if name:
            paths = [_mosaic(paths, name, folder, log)]
        if size:
            taken, tiles = set(), []
            for p in paths:
                stem = base = os.path.splitext(os.path.basename(p))[0]
                n = 1
                while stem.lower() in taken:                    # two inputs with the same name
                    n += 1
                    stem = "{}_{}".format(base, n)
                taken.add(stem.lower())
                tiles += _split(p, size, folder, log, stem)
            paths = tiles
    except Exception as exc:
        import shutil
        shutil.rmtree(folder, ignore_errors=True)
        raise exc if isinstance(exc, TilesError) else TilesError(str(exc))
    return dict(cfg, input_files=paths, input_folders=[]), folder
