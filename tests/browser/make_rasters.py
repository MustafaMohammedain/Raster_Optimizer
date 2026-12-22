"""Small rasters for the browser tests, one for each decision the interface shows. Run in a Python with GDAL:

    python make_rasters.py FOLDER
"""
import array
import math
import os
import random
import sys

from osgeo import gdal, osr

N = 600


def main(out):
    gdal.UseExceptions()
    random.seed(7)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32640)

    def make(name, bands, dtype=gdal.GDT_Byte, code="B", nodata=None, options=(), unit=None, palette=False):
        ds = gdal.GetDriverByName("GTiff").Create(os.path.join(out, name + ".tif"), N, N, len(bands), dtype, list(options))
        ds.SetGeoTransform((600000, 0.05, 0, 2600000, 0, -0.05))
        ds.SetSpatialRef(srs)
        for i, values in enumerate(bands):
            band = ds.GetRasterBand(i + 1)
            if nodata is not None:
                band.SetNoDataValue(nodata)
            if unit:
                band.SetUnitType(unit)
            if palette:
                table = gdal.ColorTable()
                for v in range(9):
                    table.SetColorEntry(v, (v * 28, 255 - v * 28, 90, 255))
                band.SetColorTable(table)
            band.WriteRaster(0, 0, N, N, array.array(code, values).tobytes())

    cells = [(x, y) for y in range(N) for x in range(N)]
    photo = [int(max(1, min(254, 120 + 40 * math.sin(x / 9) + random.gauss(0, 12)))) for x, _y in cells]
    height = [57 + x * 0.004 + math.sin(x / 40) * 4 + math.cos(y / 33) * 3 + random.gauss(0, 0.01) for x, y in cells]
    edge = [math.hypot(x - N / 2, y - N / 2) > N * 0.42 for x, y in cells]
    make("rgb", [photo] * 3)
    make("rgb_nodata", [[0 if e else v for e, v in zip(edge, photo)]] * 3, nodata=0)
    make("rgba", [photo] * 3 + [[0 if e else 255 for e in edge]], options=("ALPHA=YES", "PHOTOMETRIC=RGB"))
    make("rgb_nir", [photo] * 4, options=("ALPHA=NO", "PHOTOMETRIC=RGB"))
    make("dem_m", [[-9999 if e else z for e, z in zip(edge, height)]], gdal.GDT_Float32, "f", -9999, unit="metre")
    make("dem_ft", [[z / 0.3048 for z in height]], gdal.GDT_Float32, "f", unit="ft")
    make("classes", [[1 + (x // 40 * 3 + y // 40 * 5) % 8 for x, y in cells]], palette=True)
    make("mask", [[int(e) for e in edge]], options=("NBITS=1",))


if __name__ == "__main__":
    main(sys.argv[1])
