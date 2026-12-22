"""A STAC item beside each output: what the raster shows, where, when, and how to read it.

STAC 1.1.0 (https://stacspec.org) with the projection 2.0.0, raster 2.0.0 and file 2.1.0 extensions. Runs inside
the GDAL engine subprocess (``gdal`` is injected by ``rasteropt.worker``).
"""
import datetime
import hashlib
import json
import math
import os
import re

from .reproject import horizontal

gdal = None     # injected by rasteropt.worker

PROJECTION = "https://stac-extensions.github.io/projection/v2.0.0/schema.json"
RASTER = "https://stac-extensions.github.io/raster/v2.0.0/schema.json"
FILE = "https://stac-extensions.github.io/file/v2.1.0/schema.json"
_TYPES = {"Byte": "uint8"}                      # the others are GDAL's names in lower case


class StacError(Exception):
    pass


def parse_datetime(text):
    """"2026-12-22", "2026-12-22T10:30:00+04:00" -> RFC 3339 in UTC. Without a time zone: UTC."""
    s = str(text).strip().replace("Z", "+00:00")
    try:
        t = datetime.datetime.fromisoformat(s)
    except ValueError:
        raise StacError("The date must look like 2026-12-22 or 2026-12-22T10:30:00+04:00: {}".format(text))
    if t.tzinfo is None:
        t = t.replace(tzinfo=datetime.timezone.utc)
    return t.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _when(ds, source):
    """(date, where it comes from): the TIFF date tag, else the date of the source file."""
    m = re.match(r"^(\d{4}):(\d{2}):(\d{2}) (\d{2}:\d{2}:\d{2})", ds.GetMetadataItem("TIFFTAG_DATETIME") or "")
    if m:
        try:
            return parse_datetime("{}-{}-{}T{}".format(*m.groups())), "the date in the file"
        except StacError:
            pass
    stamp = datetime.datetime.fromtimestamp(os.path.getmtime(source), datetime.timezone.utc)
    return stamp.strftime("%Y-%m-%dT%H:%M:%SZ"), "the date of the source file, which may not be the survey date"


def _number(v):
    if v is None:
        return None
    if math.isnan(v):
        return "nan"
    if math.isinf(v):
        return "inf" if v > 0 else "-inf"
    return int(v) if v == int(v) and abs(v) < 2 ** 53 else v


def _checksum(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(4 * 1024 * 1024), b""):
            h.update(block)
    return "1220" + h.hexdigest()               # multihash: sha2-256, 32 bytes


def _footprint(ds):
    """(ring in longitude and latitude, bbox): the raster's outline, with points along each side."""
    from osgeo import osr
    srs, gt = ds.GetSpatialRef(), ds.GetGeoTransform(can_return_null=True)
    if srs is None or gt is None:
        raise StacError("a STAC item needs a georeferenced raster")
    w, h, n = ds.RasterXSize, ds.RasterYSize, 20
    # counter-clockwise from the top left corner, as GeoJSON asks for
    px = ([(0, h * i / n) for i in range(n)] + [(w * i / n, h) for i in range(n)]
          + [(w, h - h * i / n) for i in range(n)] + [(w - w * i / n, 0) for i in range(n)])
    src, wgs = horizontal(srs), osr.SpatialReference()
    wgs.ImportFromEPSG(4326)
    for s in (src, wgs):
        s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    # an outline is fine to about a metre: never download a datum grid for it
    online = osr.GetPROJEnableNetwork()
    osr.SetPROJEnableNetwork(False)
    try:
        t = osr.CoordinateTransformation(src, wgs)
        points = [t.TransformPoint(gt[0] + c * gt[1] + r * gt[2], gt[3] + c * gt[4] + r * gt[5])[:2] for c, r in px]
    finally:
        osr.SetPROJEnableNetwork(online)
    ring = []
    for x, y in points:
        if not (math.isfinite(x) and math.isfinite(y)):
            raise StacError("the outline cannot be converted to longitude and latitude")
        ring.append([round(x, 8), round(max(-90.0, min(90.0, y)), 8)])
    lon, lat = [p[0] for p in ring], [p[1] for p in ring]
    if max(lon) - min(lon) > 180:
        raise StacError("rasters that cross the 180 degree meridian are not supported")
    return ring + ring[:1], [min(lon), min(lat), max(lon), max(lat)]


def item(path, source, when=None):
    """``(item, note)`` for the raster at ``path``, made from ``source``."""
    ds = gdal.Open(path, gdal.GA_ReadOnly)
    ring, bbox = _footprint(ds)
    date, origin = (parse_datetime(when), "as given") if when else _when(ds, source)
    srs, gt = ds.GetSpatialRef(), ds.GetGeoTransform()
    code = None
    if not srs.IsCompound() and srs.GetAuthorityName(None) and srs.GetAuthorityCode(None):
        code = "{}:{}".format(srs.GetAuthorityName(None), srs.GetAuthorityCode(None))
    props = {
        "datetime": date, "created": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "proj:code": code, "proj:shape": [ds.RasterYSize, ds.RasterXSize],
        "proj:transform": [gt[1], gt[2], gt[0], gt[4], gt[5], gt[3]]}
    if code is None:
        props["proj:wkt2"] = srs.ExportToWkt(["FORMAT=WKT2_2019"])
    bands = []
    for i in range(1, ds.RasterCount + 1):
        b = ds.GetRasterBand(i)
        name = gdal.GetDataTypeName(b.DataType)
        band = {"name": b.GetDescription() or "band {}".format(i), "data_type": _TYPES.get(name, name.lower())}
        for key, value in (("nodata", _number(b.GetNoDataValue())), ("unit", b.GetUnitType() or None),
                           ("raster:scale", b.GetScale() if b.GetScale() not in (None, 1.0) else None),
                           ("raster:offset", b.GetOffset() if b.GetOffset() not in (None, 0.0) else None)):
            if value is not None:
                band[key] = value
        bands.append(band)
    cog = ds.GetMetadataItem("LAYOUT", "IMAGE_STRUCTURE") == "COG"
    asset = {
        "href": "./" + os.path.basename(path), "roles": ["data"],
        "type": "image/tiff; application=geotiff" + ("; profile=cloud-optimized" if cog else ""),
        "bands": bands, "file:size": os.path.getsize(path), "file:checksum": _checksum(path)}
    if not srs.IsGeographic() and code != "EPSG:3857":      # there, a pixel has no single size on the ground
        asset["raster:spatial_resolution"] = abs(math.hypot(gt[1], gt[4])) * srs.GetLinearUnits()
    ds = None
    # an extension may only be listed when the item uses one of its fields
    raster = [RASTER] if any(k.startswith("raster:") for part in [asset] + bands for k in part) else []
    return {"type": "Feature", "stac_version": "1.1.0", "stac_extensions": [PROJECTION] + raster + [FILE],
            "id": os.path.splitext(os.path.basename(path))[0], "geometry": {"type": "Polygon", "coordinates": [ring]},
            "bbox": bbox, "properties": props, "links": [], "assets": {"data": asset}}, "date: " + origin


def write(path, source, when=None):
    """Write ``<output>.json`` beside the output. Returns (its path, note)."""
    out = os.path.splitext(path)[0] + ".json"
    data, note = item(path, source, when)
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, out)
    return out, note
