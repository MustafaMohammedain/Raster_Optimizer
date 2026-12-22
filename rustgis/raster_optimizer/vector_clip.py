"""Clip a raster to the polygons of a vector file, before it is optimized.

The rules are those of the desktop app (rasteropt/cog_clip.py): which polygons count, the crop to whole
source pixels, what the outside becomes, and the choice of a NoData value. The pixels keep the source
grid. rasterio cannot read vector files, so they are read with pyogrio (GDAL's vector drivers).
"""
from __future__ import annotations

import math
import os
import struct
from typing import Any

import numpy as np
import rasterio
from rasterio.enums import ColorInterp
from rasterio.features import geometry_mask
from rasterio.warp import transform_geom
from rasterio.windows import Window

BLOCK = 512
MODES = ("auto", "alpha", "nodata")
_SIGNED_OR_FLOAT = ("int16", "int32", "int64", "float16", "float32", "float64")


class ClipError(Exception):
    """The clip cannot be made; the text says why."""


def _wkb_polygons(data: bytes) -> list[list]:
    """The polygons of a WKB geometry as GeoJSON coordinates; other geometry types give none."""
    pos = 0

    def take(fmt: str) -> tuple:
        nonlocal pos
        out = struct.unpack_from(fmt, data, pos)
        pos += struct.calcsize(fmt)
        return out

    def geometry() -> list[list]:
        order = "<" if take("B")[0] else ">"
        code = take(order + "I")[0]
        dims = 2 + bool(code & 0x80000000) + bool(code & 0x40000000)         # EWKB flags for Z and M
        code &= 0x0FFFFFFF
        dims += {0: 0, 1: 1, 2: 1, 3: 2}[code // 1000]                       # ISO: 1003 = Polygon Z
        kind = code % 1000
        if kind == 1:
            take(f"{order}{dims}d")
        elif kind == 2:
            take(f"{order}{take(order + 'I')[0] * dims}d")
        elif kind == 3:
            rings = []
            for _ in range(take(order + "I")[0]):
                n = take(order + "I")[0]
                values = take(f"{order}{n * dims}d")
                rings.append([(values[i], values[i + 1]) for i in range(0, n * dims, dims)])
            return [rings] if rings else []
        elif kind in (4, 5, 6, 7):
            return [poly for _ in range(take(order + "I")[0]) for poly in geometry()]
        else:
            raise ClipError("The clip layer has curved polygons. Convert them to straight segments first.")
        return []

    return geometry()


def read_polygons(path: str, layer: str = "", where: str = "") -> tuple[list[dict], str | None, str]:
    """(GeoJSON polygons, coordinate system, layer name) of a vector file."""
    try:
        import pyogrio
    except ImportError as exc:
        raise ClipError("Clipping needs the Python package pyogrio (see requirements.txt).") from exc
    if not os.path.isfile(path):
        raise ClipError(f"Clip file not found: {path}")
    try:
        names = [str(row[0]) for row in pyogrio.list_layers(path)]
    except Exception as exc:
        raise ClipError(f"Cannot open the clip file: {path} ({exc})") from exc
    if layer and layer not in names:
        raise ClipError(f'Layer "{layer}" not found in {os.path.basename(path)}')
    name = layer or (names[0] if names else "")
    try:
        meta, _fids, shapes, _fields = pyogrio.raw.read(path, layer=name, columns=[], where=where or None, force_2d=True)
    except Exception as exc:
        raise ClipError(f'Cannot read the clip layer "{name}"{" with this filter" if where else ""}: {exc}') from exc
    polygons = [{"type": "Polygon", "coordinates": rings}
                for wkb in (shapes if shapes is not None else []) if wkb is not None
                for rings in _wkb_polygons(bytes(wkb))]
    if not polygons:
        raise ClipError(f'No polygon features in clip layer "{name}"{" matching the filter" if where else ""}')
    return polygons, meta.get("crs"), name


def _bounds(polygons: list[dict]) -> tuple[float, float, float, float]:
    points = [p for poly in polygons for p in poly["coordinates"][0]]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _outside_nodata(src: rasterio.DatasetReader, asked: str) -> float | int:
    """The value written outside the polygons: the user's, else the raster's own, else a safe default."""
    dtype = src.dtypes[0]
    if str(asked or "").strip():
        try:
            value = float(asked)
        except ValueError as exc:
            raise ClipError(f"Invalid NoData value: {asked}") from exc
    elif src.nodata is not None:
        value = float(src.nodata)
    else:
        value = -128.0 if dtype == "int8" else -9999.0 if dtype in _SIGNED_OR_FLOAT else 0.0
    if not dtype.startswith("float"):
        info = np.iinfo(dtype) if not dtype.startswith("complex") else None
        if info and not (value == int(value) and info.min <= value <= info.max):
            raise ClipError(f"NoData {value:g} does not fit the data type {dtype}")
        return int(value)
    return value


def clip_raster(src_path: str, out_path: str, *, clip_path: str, layer: str = "", where: str = "", mode: str = "auto",
                nodata: str = "", crop: bool = True, all_touched: bool = False, codec: str = "AUTO") -> list[str]:
    """Write ``src_path``, masked and cropped, to the temporary GeoTIFF ``out_path``. Returns notes."""
    notes: list[str] = []
    if mode not in MODES:
        raise ClipError(f"Unknown clip mode: {mode}")
    polygons, crs, name = read_polygons(clip_path, layer, where)
    with rasterio.open(src_path) as src:
        t = src.transform
        if t.is_identity:
            raise ClipError("Clipping needs a georeferenced raster (no geotransform).")
        if t.b or t.d or t.a <= 0 or t.e >= 0:
            raise ClipError("Clipping needs a north-up raster. Use the desktop app for a rotated grid.")
        if crs and src.crs:
            if rasterio.crs.CRS.from_user_input(crs) != src.crs:
                polygons = [transform_geom(crs, src.crs, p) for p in polygons]
        else:
            notes.append(f"WARNING: the {'raster' if crs else 'clip file'} has no coordinate system; "
                         f"assumed to be that of the {'clip file' if crs else 'raster'}")
        west, south, east, north = _bounds(polygons)
        px, py = t.a, -t.e
        c0, c1 = max(0, math.floor((west - t.c) / px + 1e-9)), min(src.width, math.ceil((east - t.c) / px - 1e-9))
        r0, r1 = max(0, math.floor((t.f - north) / py + 1e-9)), min(src.height, math.ceil((t.f - south) / py - 1e-9))
        if c1 <= c0 or r1 <= r0:
            raise ClipError("The clip polygons do not overlap this raster.")
        if not crop:
            c0, r0, c1, r1 = 0, 0, src.width, src.height

        has_alpha = src.count > 1 and src.colorinterp[-1] == ColorInterp.alpha
        if mode == "auto":
            mode = "alpha" if has_alpha or (src.dtypes[0] == "uint8" and src.count in (3, 4)) else "nodata"
        if codec in ("JPEG", "WEBP") and mode == "nodata" and src.count == 3:
            notes.append(f"{codec} is lossy: outside the polygons becomes transparent instead of NoData")
            mode = "alpha"
        elif codec == "JPEG" and mode == "alpha" and src.count == 1:
            notes.append("JPEG cannot store gray + alpha: outside the polygons becomes NoData (lossy edges)")
            mode = "nodata"
        add_alpha = mode == "alpha" and not has_alpha
        window = Window(c0, r0, c1 - c0, r1 - r0)
        grid = src.window_transform(window)
        fill = 0 if mode == "alpha" else _outside_nodata(src, nodata)
        profile: dict[str, Any] = dict(
            driver="GTiff", width=c1 - c0, height=r1 - r0, count=src.count + add_alpha, dtype=src.dtypes[0], crs=src.crs,
            transform=grid, nodata=None if mode == "alpha" else fill, tiled=True, blockxsize=BLOCK, blockysize=BLOCK,
            compress="DEFLATE", zlevel=1, BIGTIFF="IF_SAFER")
        if profile["count"] in (2, 4) and not (add_alpha or has_alpha):
            profile["ALPHA"] = "NO"
        nbits = src.tags(1, ns="IMAGE_STRUCTURE").get("NBITS")
        if nbits:
            profile["NBITS"] = nbits
        own = [n for n in src.nodatavals if n is not None]
        with rasterio.open(out_path, "w", **profile) as dst:
            try:
                dst.write_colormap(1, src.colormap(1))
            except ValueError:                                              # no palette
                dst.colorinterp = tuple(src.colorinterp) + ((ColorInterp.alpha,) if add_alpha else ())
            dst.update_tags(**src.tags())
            for i in range(1, src.count + 1):
                if src.units[i - 1]:
                    dst.set_band_unit(i, src.units[i - 1])
                if src.descriptions[i - 1]:
                    dst.set_band_description(i, src.descriptions[i - 1])
            if any(s != 1 for s in src.scales) or any(src.offsets):
                dst.scales = src.scales + ((1.0,) if add_alpha else ())
                dst.offsets = src.offsets + ((0.0,) if add_alpha else ())
            for _, w in dst.block_windows(1):
                data = src.read(window=Window(c0 + w.col_off, r0 + w.row_off, w.width, w.height))
                outside = geometry_mask(polygons, (w.height, w.width), dst.window_transform(w), all_touched=all_touched)
                if add_alpha:
                    hidden = outside.copy()
                    if len(own) == src.count:                                # NoData pixels become transparent too
                        hidden |= np.all([data[i] == src.nodatavals[i] for i in range(src.count)], axis=0)
                    opaque = {"uint16": 65535, "int16": 32767, "int8": 127}.get(src.dtypes[0], 255)      # as GDAL's warper
                    alpha = np.where(hidden, 0, opaque)
                    data = np.concatenate([data, alpha[None].astype(data.dtype)])
                data[:, outside] = fill
                dst.write(data, window=w)
    notes.insert(0, f'Clipped to {len(polygons)} polygon(s) from "{name}" ({c1 - c0} x {r1 - r0} px), outside '
                    + ("transparent" if mode == "alpha" else f"NoData = {fill:g}"))
    return notes
