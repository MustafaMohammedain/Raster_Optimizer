"""Compare two rasters on the same grid, pixel by pixel: a source and its optimized output, for example.

Reads both rasters once, in full, and gives for each band the largest, mean and root-mean-square difference,
the share of pixels that changed, and how many pixels are NoData in one and not in the other. Can also write
the difference (second minus first) as a raster. Runs inside the GDAL engine subprocess (``gdal`` is injected
by ``rasteropt.worker``); needs NumPy, which every QGIS and OSGeo4W installation has.
"""
import math
import os

gdal = None     # injected by rasteropt.worker

DIFF_NODATA = -3.4028234663852886e38


class CompareError(Exception):
    """The two rasters cannot be compared; the text says why."""


def _valid(band, win, np):
    """Pixels that are not NoData, transparent or NaN."""
    return np.frombuffer(band.GetMaskBand().ReadRaster(*win), "u1") != 0


def compare(path_a, path_b, diff_path=None, progress=None):
    try:
        import numpy as np
    except ImportError:
        raise CompareError("Comparing needs NumPy in the selected GDAL environment.")
    a, b = gdal.Open(path_a, gdal.GA_ReadOnly), gdal.Open(path_b, gdal.GA_ReadOnly)
    if a is None or b is None:
        raise CompareError("Cannot open {}".format(path_a if a is None else path_b))
    w, h = a.RasterXSize, a.RasterYSize
    if (w, h) != (b.RasterXSize, b.RasterYSize):
        raise CompareError("Different sizes: {} x {} and {} x {} pixels.".format(w, h, b.RasterXSize, b.RasterYSize))
    ga, gb = a.GetGeoTransform(can_return_null=True), b.GetGeoTransform(can_return_null=True)
    if ga and gb and any(abs(p - q) * n > abs(ga[1]) * 0.01 for p, q, n in zip(ga, gb, (1, w, h, 1, w, h))):
        raise CompareError("The pixels of the two rasters are not in the same places.")
    # an RGBA source becomes RGB + mask in JPEG: compare the bands both have
    bands = min(a.RasterCount, b.RasterCount)
    if any(gdal.DataTypeIsComplex(ds.GetRasterBand(1).DataType) for ds in (a, b)):
        raise CompareError("Complex rasters are not supported.")
    out = tmp = None
    if diff_path:
        if any(os.path.exists(p) and os.path.exists(diff_path) and os.path.samefile(p, diff_path) for p in (path_a, path_b)):
            raise CompareError("The difference would overwrite one of the rasters.")
        tmp = diff_path + ".tmp.tif"
        out = gdal.GetDriverByName("GTiff").Create(tmp, w, h, bands, gdal.GDT_Float32, [
            "TILED=YES", "BLOCKXSIZE=512", "BLOCKYSIZE=512", "COMPRESS=DEFLATE", "PREDICTOR=3", "BIGTIFF=IF_SAFER"])
        if ga:
            out.SetGeoTransform(ga)
        if a.GetSpatialRef() is not None:
            out.SetSpatialRef(a.GetSpatialRef())
        for i in range(1, bands + 1):
            out.GetRasterBand(i).SetNoDataValue(DIFF_NODATA)
    rows = []
    try:
        for i in range(1, bands + 1):
            ba, bb = a.GetRasterBand(i), b.GetRasterBand(i)
            step = max(1, min(max(512, bb.GetBlockSize()[1]), 16_000_000 // max(1, w)))
            step = max(512, step // 512 * 512) if step >= 512 else step
            compared = changed = only_a = only_b = 0
            largest = total = squares = 0.0
            where = None
            for y in range(0, h, step):
                win = (0, y, w, min(step, h - y))
                va, vb = _valid(ba, win, np), _valid(bb, win, np)
                pa, pb = (np.frombuffer(band.ReadRaster(*win, buf_type=gdal.GDT_Float64), "f8") for band in (ba, bb))
                va, vb = va & ~np.isnan(pa), vb & ~np.isnan(pb)
                both = va & vb
                only_a += int(np.count_nonzero(va & ~vb))
                only_b += int(np.count_nonzero(vb & ~va))
                diff = np.where(both, pb - pa, 0.0)
                size = np.abs(diff)
                compared += int(np.count_nonzero(both))
                changed += int(np.count_nonzero(size))
                total += float(size.sum())
                squares += float((size * size).sum())
                top = int(size.argmax())
                if size[top] > largest:
                    largest, where = float(size[top]), (top % w, y + top // w)
                if out is not None:
                    data = np.where(both, diff, DIFF_NODATA).astype("f4")
                    out.GetRasterBand(i).WriteRaster(*win, data.tobytes(), buf_type=gdal.GDT_Float32)
                if progress:
                    progress(100.0 * ((i - 1) + (y + win[3]) / float(h)) / bands)
            rows.append(dict(
                band=i, unit=ba.GetUnitType() or None, compared=compared, changed=changed,
                changed_percent=round(100.0 * changed / compared, 4) if compared else 0.0, max_difference=largest,
                max_at=where, mean_difference=total / compared if compared else 0.0,
                rmse=math.sqrt(squares / compared) if compared else 0.0, only_in_first=only_a, only_in_second=only_b))
        if out is not None:
            out.FlushCache()
            out = None
            os.replace(tmp, diff_path)
    finally:
        out = None
        if tmp and os.path.exists(tmp):
            os.remove(tmp)
    return dict(first=path_a, second=path_b, width=w, height=h, bands_first=a.RasterCount, bands_second=b.RasterCount,
                identical=all(not (r["changed"] or r["only_in_first"] or r["only_in_second"]) for r in rows)
                and a.RasterCount == b.RasterCount, difference_raster=diff_path or None, bands=rows)
