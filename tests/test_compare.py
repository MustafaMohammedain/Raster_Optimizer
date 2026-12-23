"""The compare command against differences that are known exactly."""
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
import os, sys
import numpy as np
from osgeo import gdal
gdal.UseExceptions()
rng = np.random.default_rng(1)
a = rng.normal(50, 5, (700, 900)).astype('f4'); a[:60] = -9999
b = a.copy(); b[100, 200] += 2.5; b[300:310, 400:410] += 0.25; b[10, 5] = 40; b[650, 3] = -9999
def save(name, data, nodata=-9999, origin=600000):
    data = data if data.ndim == 3 else data[None]
    ds = gdal.GetDriverByName('GTiff').Create(os.path.join(sys.argv[1], name), data.shape[2], data.shape[1], len(data), gdal.GDT_Float32 if data.dtype == 'f4' else gdal.GDT_Byte)
    ds.SetGeoTransform((origin, .5, 0, 2600000, 0, -.5))
    for i, d in enumerate(data):
        ds.GetRasterBand(i + 1).WriteArray(d)
        if nodata is not None: ds.GetRasterBand(i + 1).SetNoDataValue(nodata)
save('a.tif', a); save('b.tif', b); save('moved.tif', a, origin=600000.5); save('small.tif', a[:, :800])
save('rgb.tif', rng.integers(60, 200, (3, 700, 900)).astype('u1'), None)
"""


class TestCompare(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = engine.find_best_engine()
        if not cls.eng:
            raise unittest.SkipTest("no GDAL environment")
        cls.tmp = tempfile.mkdtemp(prefix="ro_compare_")
        res = subprocess.run([cls.eng["python"], "-c", MAKE, cls.tmp], capture_output=True, text=True, env=cls.eng.get("env"), timeout=300)
        if res.returncode:
            raise unittest.SkipTest("no NumPy in the GDAL environment: " + res.stderr[-200:])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _cli(self, first, second, *args):
        return subprocess.run([sys.executable, "-m", "rasteropt", "--cli", "compare", os.path.join(self.tmp, first),
                               os.path.join(self.tmp, second), *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=300)

    def test_known_differences(self):
        diff = os.path.join(self.tmp, "diff.tif")
        res = self._cli("a.tif", "b.tif", "--json", "--difference", diff)
        self.assertEqual(res.returncode, 1, res.stderr)
        band = json.loads(res.stdout)["bands"][0]
        self.assertEqual((band["changed"], band["max_at"]), (101, [200, 100]))
        self.assertAlmostEqual(band["max_difference"], 2.5, places=4)
        self.assertEqual((band["only_in_first"], band["only_in_second"]), (1, 1))
        self.assertAlmostEqual(band["mean_difference"], (2.5 + 100 * 0.25) / band["compared"], places=8)
        code = ("from osgeo import gdal\nimport numpy as np\nd = gdal.Open({!r})\nb = d.GetRasterBand(1)\nv = b.ReadAsArray()\nn = v == b.GetNoDataValue()\n"
                "print(int(n.sum()), int(((v != 0) & ~n).sum()), round(float(v[100, 200]), 3), d.GetGeoTransform()[0])").format(diff)
        out = subprocess.run([self.eng["python"], "-c", code], capture_output=True, text=True, env=self.eng.get("env"), timeout=60).stdout.split()
        self.assertEqual(out, [str(60 * 900 + 1), "101", "2.5", "600000.0"])
        self.assertFalse([f for f in os.listdir(self.tmp) if ".tmp" in f])

    def test_identical_and_not_comparable(self):
        self.assertEqual(self._cli("a.tif", "a.tif").returncode, 0)
        for other, message in (("small.tif", "Different sizes"), ("moved.tif", "not in the same places"), ("none.tif", "not found")):
            res = self._cli("a.tif", other)
            self.assertEqual(res.returncode, 2)
            self.assertIn(message, res.stderr)
        res = self._cli("a.tif", "b.tif", "--difference", os.path.join(self.tmp, "a.tif"))
        self.assertIn("would overwrite", res.stderr)

    def test_a_lossless_output_is_identical(self):
        out = os.path.join(self.tmp, "out")
        for name, codec, same in (("a.tif", "ZSTD", True), ("a.tif", "LERC_DEFLATE", False), ("rgb.tif", "JPEG", False)):
            if not self.eng["info"].get("zstd") and codec == "ZSTD":
                codec = "DEFLATE"
            subprocess.run([sys.executable, "-m", "rasteropt", "--cli", "cog", os.path.join(self.tmp, name), "-c", codec, "--max-z-error",
                            "0.01", "-o", out, "--if-exists", "overwrite"], cwd=ROOT, capture_output=True, timeout=300)
            res = self._cli(name, os.path.join("out", name.replace(".tif", "_COG.tif")), "--json")
            self.assertEqual(json.loads(res.stdout)["identical"], same, codec)
            if codec == "LERC_DEFLATE":
                self.assertLessEqual(json.loads(res.stdout)["bands"][0]["max_difference"], 0.0101)


if __name__ == "__main__":
    unittest.main()
