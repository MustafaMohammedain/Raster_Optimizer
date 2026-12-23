"""Band tools (rasteropt/prepare.py): what the written file holds, pixel by pixel."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rasteropt import engine, prepare  # noqa: E402

MAKE = r"""
import array, math, os, random, sys
from osgeo import gdal, osr
gdal.UseExceptions()
out, N = sys.argv[1], 320
random.seed(5)
srs = osr.SpatialReference(); srs.ImportFromEPSG(32640)
def make(name, bands, dtype, code, nodata=None, alpha=False):
    ds = gdal.GetDriverByName('GTiff').Create(os.path.join(out, name + '.tif'), N, N, len(bands), dtype, ['ALPHA=' + ('YES' if alpha else 'NO')] if len(bands) in (2, 4) else [])
    ds.SetGeoTransform((600000, .5, 0, 2600000, 0, -.5)); ds.SetSpatialRef(srs); ds.SetMetadataItem('SITE', 'test')
    for i, v in enumerate(bands):
        b = ds.GetRasterBand(i + 1); b.WriteRaster(0, 0, N, N, array.array(code, v).tobytes()); b.SetDescription('b%d' % (i + 1))
        if nodata is not None: b.SetNoDataValue(nodata)
px = [(x, y) for y in range(N) for x in range(N)]
hole = [math.hypot(x - 160, y - 160) > 140 for x, y in px]
dem = [50 + x * .03 + random.gauss(0, .02) for x, y in px]
make('dem_9999', [[9999. if h else z for h, z in zip(hole, dem)]], gdal.GDT_Float32, 'f', 9999)
make('dem_nan', [[float('nan') if h else z for h, z in zip(hole, dem)]], gdal.GDT_Float32, 'f', float('nan'))
make('dem_none', [dem], gdal.GDT_Float32, 'f')
make('dem_i16', [[-32768 if h else int(z * 100) for h, z in zip(hole, dem)]], gdal.GDT_Int16, 'h', -32768)
rgb = [[int(min(254, max(1, 60 + 50 * b + 20 * math.sin(x / 7) + random.gauss(0, 5)))) for x, y in px] for b in range(3)]
make('rgba_opaque', rgb + [[255] * len(px)], gdal.GDT_Byte, 'B', alpha=True)
make('rgba_holes', rgb + [[0 if h else 255 for h in hole]], gdal.GDT_Byte, 'B', alpha=True)
make('ms16', [[0 if h else 300 + 2000 * b + (x * 7) % 900 for h, (x, y) in zip(hole, px)] for b in range(4)], gdal.GDT_UInt16, 'H', 0)
"""

READ = r"""
import array, json, math, sys
from osgeo import gdal
gdal.UseExceptions()
def load(path):
    ds = gdal.Open(path)
    n = ds.RasterXSize * ds.RasterYSize
    return ds, [array.array('d', ds.GetRasterBand(i + 1).ReadRaster(buf_type=gdal.GDT_Float64)) for i in range(ds.RasterCount)]
s, a = load(sys.argv[1]); d, b = load(sys.argv[2]); order = json.loads(sys.argv[3])
nd = lambda ds: ds.GetRasterBand(1).GetNoDataValue()
is_nd = lambda v, n: n is not None and (v == n or (v != v and n != n))
print(json.dumps(dict(
    bands=d.RasterCount, nodata=nd(d), type=gdal.GetDataTypeName(d.GetRasterBand(1).DataType), site=d.GetMetadataItem('SITE'),
    codec=d.GetMetadataItem('COMPRESSION', 'IMAGE_STRUCTURE'), names=[d.GetRasterBand(i + 1).GetDescription() for i in range(d.RasterCount)],
    colors=[gdal.GetColorInterpretationName(d.GetRasterBand(i + 1).GetColorInterpretation()) for i in range(d.RasterCount)],
    err=max([abs(p - q) for i, k in enumerate(order) for p, q in zip(a[k - 1], b[i]) if not is_nd(p, nd(s))] or [0]),
    mask_moved=sum(is_nd(p, nd(s)) != is_nd(q, nd(d)) for i, k in enumerate(order) for p, q in zip(a[k - 1], b[i])),
    ranks=all(q1 <= q2 for i, k in enumerate(order) for (p1, q1), (p2, q2) in
              (lambda z: zip(z, z[1:]))(sorted((p, q) for p, q in zip(a[k - 1], b[i]) if not is_nd(p, nd(s)))[::97])),
    low_high=[[min(v), max(v)] for v in b])))
"""


class TestParse(unittest.TestCase):
    def test_bands(self):
        self.assertEqual(prepare.parse_bands(" 3, 2 ,1"), [3, 2, 1])
        self.assertEqual(prepare.parse_bands(None), [])
        for bad in ("0", "a", "1,-2"):
            with self.assertRaises(prepare.PrepareError):
                prepare.parse_bands(bad)

    def test_nothing_asked(self):
        self.assertFalse(prepare.wanted({}))
        self.assertTrue(prepare.wanted(dict(set_nodata=0)))
        self.assertFalse(prepare.wanted(dict(set_nodata="", bands="", to_8bit="")))


class TestPrepare(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = engine.find_best_engine()
        if not cls.eng or not cls.eng["info"].get("cog_lerc_deflate"):
            raise unittest.SkipTest("no GDAL with LERC")
        cls.tmp = tempfile.mkdtemp(prefix="ro_prepare_")
        cls._py(MAKE, cls.tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def _py(cls, code, *args):
        res = subprocess.run([cls.eng["python"], "-c", code, *args], capture_output=True, text=True, env=cls.eng.get("env"), timeout=300)
        if res.returncode:
            raise AssertionError(res.stderr)
        return res.stdout

    def _worker(self, flag, cfg):
        p = os.path.join(self.tmp, "cfg.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)
        cmd, env = engine.worker_cmd(self.eng, flag, p)
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env, timeout=300).stdout

    def _run(self, name, mode, order, **kw):
        cfg = dict(dict(mode=mode, input_files=[os.path.join(self.tmp, name + ".tif")], output_folder=os.path.join(self.tmp, "out"),
                        output_suffix="_o", if_exists="overwrite", compression="DEFLATE", tiled=True, blocksize=256,
                        overviews=True, files_at_once="1"), **kw)
        log = self._worker("--worker", cfg)
        row = [json.loads(ln[2:]) for ln in log.splitlines() if ln.startswith("R|")][0]
        if row["status"] != "OK":
            return row["status"], log
        est = [ln for ln in self._worker("--estimate", cfg).splitlines() if ln.startswith("@@ESTIMATE@@")][0]
        # these files are a few KB, where the estimate's fixed allowance for the TIFF header shows
        self.assertLess(abs(json.loads(est[len("@@ESTIMATE@@"):])["total_est_bytes"] - row["final_bytes"]), max(4096, 0.15 * row["final_bytes"]))
        return json.loads(self._py(READ, cfg["input_files"][0], row["output"], json.dumps(order))), log

    def test_one_nodata_value(self):
        for mode in ("cog", "compress"):
            for name in ("dem_9999", "dem_nan", "dem_i16"):
                with self.subTest(mode=mode, name=name):
                    got, _log = self._run(name, mode, [1], set_nodata=-9999)
                    self.assertEqual((got["nodata"], got["err"], got["mask_moved"]), (-9999, 0, 0))
                    self.assertEqual((got["site"], got["names"]), ("test", ["b1"]))

    def test_new_nodata_keeps_lossy_lerc(self):
        """9999 above the data makes lossy LERC unsafe, so the raster is written lossless; -9999 is safe."""
        got, _log = self._run("dem_9999", "cog", [1], compression="LERC_DEFLATE", max_z_error=0.01, set_nodata="-9999")
        self.assertEqual((got["codec"], got["mask_moved"]), ("LERC_DEFLATE", 0))
        self.assertLessEqual(got["err"], 0.0101)

    def test_nodata_that_cannot_be_used(self):
        status, _log = self._run("rgba_holes", "cog", [1, 2, 3, 4], set_nodata=-9999)
        self.assertNotIsInstance(status, str)                      # it has no NoData value: written unchanged
        status, _log = self._run("ms16", "cog", [1], set_nodata=-9999)
        self.assertIn("does not fit UInt16", status)
        status, _log = self._run("ms16", "cog", [1], set_nodata=1000)
        self.assertIn("is a real value", status)
        status, _log = self._run("dem_none", "cog", [1], set_nodata="abc")
        self.assertIn("must be a number", status)

    def test_bands(self):
        for mode in ("cog", "compress"):
            with self.subTest(mode=mode):
                got, _log = self._run("ms16", mode, [4, 3, 2], bands="4,3,2")
                self.assertEqual((got["bands"], got["err"], got["mask_moved"], got["names"]), (3, 0, 0, ["b4", "b3", "b2"]))
                self.assertEqual(got["colors"], ["Red", "Green", "Blue"])
        status, _log = self._run("dem_none", "cog", [1], bands="1,2")
        self.assertIn("Band 2 was asked for", status)

    def test_opaque_alpha(self):
        got, _log = self._run("rgba_opaque", "cog", [1, 2, 3], drop_opaque_alpha=True)
        self.assertEqual((got["bands"], got["err"]), (3, 0))
        got, log = self._run("rgba_holes", "cog", [1, 2, 3, 4], drop_opaque_alpha=True)
        self.assertEqual((got["bands"], got["err"]), (4, 0))
        self.assertIn("not fully opaque", log)

    def test_scaled_to_8_bit(self):
        for how in ("percent", "minmax"):
            with self.subTest(how=how):
                got, log = self._run("ms16", "cog", [3, 2, 1], bands="3,2,1", to_8bit=how, auto_route=True, quality_mode="lossless")
                self.assertEqual((got["type"], got["bands"], got["nodata"], got["mask_moved"]), ("Byte", 3, 0, 0))
                self.assertTrue(got["ranks"], "brighter in the source must not be darker in the output")
                self.assertEqual(got["low_high"], [[0, 255]] * 3)          # 0 only for NoData: no pixel moved into it
                self.assertIn("no longer measurements", log)
        for mode in ("cog", "compress"):        # JPEG would turn the darkest pixels into NoData: a mask keeps them
            got, _log = self._run("ms16", mode, [3, 2, 1], bands="3,2,1", to_8bit="percent", compression="JPEG")
            self.assertEqual((got["codec"].replace("YCbCr ", ""), got["nodata"]), ("JPEG", None))
        got, log = self._run("rgba_opaque", "cog", [1, 2, 3, 4], to_8bit="percent")
        self.assertEqual(got["err"], 0)
        self.assertIn("nothing to do", log)


if __name__ == "__main__":
    unittest.main()
