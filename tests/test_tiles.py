"""Mosaic and split (rasteropt/tiles.py): the pixels of the outputs, put back together, are the sources."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rasteropt import engine  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

MAKE = r"""
import array, os, random, sys
from osgeo import gdal, osr
gdal.UseExceptions()
out, W, H = sys.argv[1], 900, 700
random.seed(3)
srs = osr.SpatialReference(); srs.ImportFromEPSG(32640)
z = [50 + x * .01 + y * .02 + random.gauss(0, .05) for y in range(H) for x in range(W)]
def save(name, x0, y0, w, h, nodata=None, dtype=gdal.GDT_Float32, bands=1, shift=0.0):
    folder = os.path.join(out, name.split('/')[0]); os.makedirs(folder, exist_ok=True)
    ds = gdal.GetDriverByName('GTiff').Create(os.path.join(folder, name.split('/')[1] + '.tif'), w, h, bands, dtype)
    ds.SetGeoTransform((600000 + (x0 + shift) * .5, .5, 0, 2600000 - y0 * .5, 0, -.5)); ds.SetSpatialRef(srs)
    rows = array.array('f', [z[(y0 + r) * W + x0 + c] for r in range(h) for c in range(w)])
    for i in range(bands):
        b = ds.GetRasterBand(i + 1); b.WriteRaster(0, 0, w, h, rows.tobytes(), buf_type=gdal.GDT_Float32)
        if nodata is not None: b.SetNoDataValue(nodata)
        b.SetUnitType('ft')
save('whole/dem', 0, 0, W, H, -9999)
for n, (x, y, w, h) in enumerate(((0, 0, 500, 700), (450, 0, 450, 400), (450, 380, 450, 320))): save('full/part%d' % n, x, y, w, h, -9999)
for nd, name in ((-9999, 'gaps_nd'), (None, 'gaps')):
    for n, (x, y, w, h) in enumerate(((0, 0, 400, 300), (500, 350, 400, 350))): save('%s/part%d' % (name, n), x, y, w, h, nd)
    for n, (x, y, w, h) in enumerate(((0, 0, 400, 300), (500, 350, 400, 350))): save('%s_u8/part%d' % (name, n), x, y, w, h, 0 if nd else None, gdal.GDT_Byte)
    for n, (x, y, w, h) in enumerate(((0, 0, 400, 300), (500, 350, 400, 350))): save('%s_rgb/part%d' % (name, n), x, y, w, h, 0 if nd else None, gdal.GDT_Byte, 3)
save('shifted/a', 0, 0, 400, 300, -9999); save('shifted/b', 400, 0, 400, 300, -9999, shift=0.4)
save('types/a', 0, 0, 400, 300, -9999); save('types/b', 400, 0, 400, 300, -9999, gdal.GDT_Float64)
save('nodata/a', 0, 0, 400, 300, -9999); save('nodata/b', 400, 0, 400, 300, -32768)
"""

COMPARE = r"""
import array, glob, json, os, sys
from osgeo import gdal
gdal.UseExceptions()
# every output against the full raster, by position; which pixels of the full raster are covered
full = gdal.Open(sys.argv[1]); fg = full.GetGeoTransform(); W, H = full.RasterXSize, full.RasterYSize
seen, wrong, nodata, sizes, unit, bands = bytearray(W * H), 0, set(), [], set(), set()
for p in sorted(glob.glob(os.path.join(sys.argv[2], '*.tif'))):
    ds = gdal.Open(p); g = ds.GetGeoTransform(); w, h = ds.RasterXSize, ds.RasterYSize; b = ds.GetRasterBand(1)
    x0, y0 = round((g[0] - fg[0]) / .5), round((fg[3] - g[3]) / .5)
    a = array.array('f', b.ReadRaster(buf_type=gdal.GDT_Float32)); f = array.array('f', full.GetRasterBand(1).ReadRaster(x0, y0, w, h, buf_type=gdal.GDT_Float32))
    m = b.GetMaskBand().ReadRaster()
    if b.DataType == gdal.GDT_Byte: f = array.array('f', [int(v + .5) for v in f])
    for i in range(w * h):
        if m[i]:
            seen[(y0 + i // w) * W + x0 + i % w] = 1
            wrong += a[i] != f[i]
    nodata.add(b.GetNoDataValue()); sizes.append([w, h]); unit.add(b.GetUnitType()); bands.add(ds.RasterCount)
print(json.dumps(dict(covered=sum(seen), total=W * H, wrong=wrong, nodata=list(nodata), sizes=sizes, unit=list(unit), bands=list(bands))))
"""


class TestTiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = engine.find_best_engine()
        if not cls.eng:
            raise unittest.SkipTest("no GDAL environment")
        cls.tmp = tempfile.mkdtemp(prefix="ro_tiles_")
        subprocess.run([cls.eng["python"], "-c", MAKE, cls.tmp], check=True, env=cls.eng.get("env"), timeout=300)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _cli(self, mode, folder, *args):
        out = tempfile.mkdtemp(dir=self.tmp)
        res = subprocess.run([sys.executable, "-m", "rasteropt", "--cli", mode, os.path.join(self.tmp, folder), "-c", "DEFLATE",
                              "-o", out, "--suffix", "", "--report", "-", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=300)
        return out, res

    def _compare(self, out):
        res = subprocess.run([self.eng["python"], "-c", COMPARE, os.path.join(self.tmp, "whole", "dem.tif"), out],
                             capture_output=True, text=True, env=self.eng.get("env"), timeout=300)
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def test_mosaic_and_split_give_the_same_pixels(self):
        for mode in ("cog", "compress"):
            for folder, args, files in (("full", ["--mosaic", "site"], 1), ("whole", ["--split", "300"], 9),
                                        ("full", ["--mosaic", "site", "--split", "512"], 4)):
                with self.subTest(mode=mode, args=args):
                    out, res = self._cli(mode, folder, *args)
                    rep = json.loads(res.stdout)
                    self.assertEqual((rep["summary"]["done"], rep["summary"]["failed"]), (files, 0), res.stderr)
                    got = self._compare(out)
                    self.assertEqual((got["covered"], got["wrong"]), (got["total"], 0))
                    self.assertEqual((got["nodata"], got["unit"]), ([-9999], ["ft"]))
                    source = sum(os.path.getsize(os.path.join(self.tmp, folder, f)) for f in os.listdir(os.path.join(self.tmp, folder)))
                    self.assertLess(abs(rep["summary"]["source_bytes"] / source - 1), 0.001)     # sizes of the real files

    def test_names_of_the_tiles(self):
        out, _res = self._cli("cog", "whole", "--split", "512")
        self.assertEqual(sorted(os.listdir(out)), ["dem_r01_c01.tif", "dem_r01_c02.tif", "dem_r02_c01.tif", "dem_r02_c02.tif"])

    def test_gaps_never_look_like_data(self):
        for folder, nodata, bands in (("gaps_nd", -9999, 1), ("gaps", -9999, 1), ("gaps_nd_u8", 0, 1), ("gaps_rgb", None, 4), ("gaps_nd_rgb", 0, 3)):
            with self.subTest(folder=folder):
                out, res = self._cli("cog", folder, "--mosaic", "m")
                self.assertEqual(json.loads(res.stdout)["summary"]["done"], 1, res.stderr)
                got = self._compare(out)
                self.assertEqual((got["wrong"], got["covered"]), (0, 400 * 300 + 400 * 350))
                self.assertEqual((got["nodata"], got["bands"]), ([nodata], [bands]))
        _out, res = self._cli("cog", "gaps_u8", "--mosaic", "m")
        self.assertEqual(res.returncode, 2)
        self.assertIn("would look like real values of 0", res.stderr)

    def test_rasters_that_do_not_fit_together(self):
        for folder, message in (("shifted", "do not line up"), ("types", "data type"), ("nodata", "another NoData value")):
            out, res = self._cli("cog", folder, "--mosaic", "m")
            self.assertEqual(res.returncode, 2, res.stdout)
            self.assertIn(message, res.stderr)
            self.assertEqual(os.listdir(out), [])

    def test_dry_run(self):
        out, res = self._cli("cog", "full", "--mosaic", "site", "--split", "512", "--dry-run")
        rep = json.loads(res.stdout)
        self.assertEqual([os.path.basename(r["output"]) for r in rep["files"]][:2], ["site_r01_c01.tif", "site_r01_c02.tif"])
        self.assertEqual(os.listdir(out), [])


if __name__ == "__main__":
    unittest.main()
