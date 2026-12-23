"""Clipping a strip-organized source re-tiles it first and gives the same pixels.

gdal.Warp decodes every strip again for each chunk across the raster, so a large
strip source (one-row LZW strips, as LiDAR / Metashape exports often are) is copied
to temporary tiles before the clip. The size limit is lowered through
RASTEROPT_RETILE_MIN_MB so a small raster exercises the path.

Runs the real engine subprocess; skipped without GDAL.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from rasteropt import engine  # noqa: E402


class TestClipRetile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = engine.find_best_engine()
        if cls.eng is None:
            raise unittest.SkipTest("No GDAL Python environment on this machine.")
        cls.tmp = tempfile.mkdtemp(prefix="ro_retile_")
        cls.src = os.path.join(cls.tmp, "strips.tif")
        cls.aoi = os.path.join(cls.tmp, "aoi.gpkg")
        cls.src3d = os.path.join(cls.tmp, "strips3d.tif")
        code = r"""
from osgeo import gdal, ogr, osr
import array, math
gdal.UseExceptions()
N = 1200
ds = gdal.GetDriverByName('GTiff').Create(SRC, N, N, 1, gdal.GDT_Float32,
                                          ['COMPRESS=LZW', 'BLOCKYSIZE=1'])
ds.SetGeoTransform([500000, 0.05, 0, 2600000, 0, -0.05])
srs = osr.SpatialReference(); srs.ImportFromEPSG(32640)
ds.SetProjection(srs.ExportToWkt())
ds.GetRasterBand(1).SetNoDataValue(-99999)
ds.GetRasterBand(1).SetUnitType('ft')
buf = array.array('f', [10 + 3 * math.sin(x / 37.0) * math.cos(y / 53.0) for y in range(N) for x in range(N)])
ds.GetRasterBand(1).WriteRaster(0, 0, N, N, buf.tobytes(), buf_type=gdal.GDT_Float32)
ds = None
ring = ogr.Geometry(ogr.wkbLinearRing)
for fx, fy in ((0.1, 0.2), (0.7, 0.05), (0.9, 0.6), (0.4, 0.9), (0.1, 0.2)):
    ring.AddPoint_2D(500000 + fx * 60, 2600000 - fy * 60)
poly = ogr.Geometry(ogr.wkbPolygon); poly.AddGeometry(ring)
v = ogr.GetDriverByName('GPKG').CreateDataSource(AOI)
lyr = v.CreateLayer('aoi', srs, ogr.wkbPolygon)
f = ogr.Feature(lyr.GetLayerDefn()); f.SetGeometry(poly); lyr.CreateFeature(f)
v = None
# the same raster with a compound CRS (UTM 40N + EGM2008 height), as some LiDAR deliveries have
gdal.Translate(SRC3D, SRC, options=gdal.TranslateOptions(creationOptions=['COMPRESS=LZW', 'BLOCKYSIZE=1']))
c = osr.SpatialReference(); c.SetFromUserInput('EPSG:32640+3855')
d = gdal.Open(SRC3D, gdal.GA_Update); d.SetSpatialRef(c); d = None
print('CREATED_OK')
"""
        code = "SRC={!r}\nAOI={!r}\nSRC3D={!r}\n".format(cls.src, cls.aoi, cls.src3d) + code
        res = subprocess.run([cls.eng["python"], "-c", code], capture_output=True, text=True,
                             env=dict(cls.eng.get("env") or os.environ), timeout=300)
        if "CREATED_OK" not in res.stdout:
            raise unittest.SkipTest("Could not create the test raster: " + res.stderr[-300:])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(getattr(cls, "tmp", ""), ignore_errors=True)

    def _run(self, suffix, retile_min_mb, fast="0", src=None, mask_win=None):
        out_dir = os.path.join(self.tmp, "out")
        os.makedirs(out_dir, exist_ok=True)
        cfg = dict(mode="cog", input_files=[src or self.src], output_folder=out_dir, if_exists="overwrite",
                   compression="ZSTD", overviews=False, output_suffix=suffix,
                   clip_enabled=True, clip_path=self.aoi)
        p = os.path.join(self.tmp, "cfg_%d.json" % time.time_ns())
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)
        cmd, env = engine.worker_cmd(self.eng, "--worker", p)
        env = dict(env)
        env["RASTEROPT_RETILE_MIN_MB"] = str(retile_min_mb)
        env["RASTEROPT_WARP_MEM_MB"] = "1"          # many warp chunks, as on a large raster
        env["RASTEROPT_FAST_CLIP"] = fast
        if mask_win:
            env["RASTEROPT_MASK_WIN"] = str(mask_win)
        res = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=600, encoding="utf-8")
        out = os.path.join(out_dir, os.path.splitext(os.path.basename(src or self.src))[0] + suffix + ".tif")
        self.assertTrue(os.path.exists(out), res.stdout + res.stderr)
        return out, res.stdout, out_dir

    def test_retile_gives_identical_pixels_and_no_leftovers(self):
        direct, log_d, _ = self._run("_direct", 1e9)
        retiled, log_r, out_dir = self._run("_retiled", 0)
        self.assertNotIn("Re-tiling", log_d)
        self.assertIn("Re-tiling", log_r)
        code = ("from osgeo import gdal\na = gdal.Open(A); b = gdal.Open(B)\n"
                "grid = lambda d: (d.RasterXSize, d.RasterYSize, d.GetGeoTransform())\n"
                "same = grid(a) == grid(b)\n"
                "print('SAME|{}|{}'.format(same, a.GetRasterBand(1).ReadRaster() == b.GetRasterBand(1).ReadRaster()))")
        code = "A={!r}\nB={!r}\n".format(direct, retiled) + code
        res = subprocess.run([self.eng["python"], "-c", code], capture_output=True, text=True,
                             env=dict(self.eng.get("env") or os.environ), timeout=120)
        self.assertIn("SAME|True|True", res.stdout, res.stderr)
        self.assertFalse([f for f in os.listdir(out_dir) if f.startswith("~cog_clip_")])

    def test_the_height_unit_survives_the_clip(self):
        """GDAL drops the unit when it crops; without it, 1 cm of LERC error would be taken as metres."""
        for name, mb, fast in (("_u1", 1e9, "0"), ("_u2", 0, "0"), ("_u3", 1e9, "1")):
            with self.subTest(retile=mb == 0, fast=fast):
                out, log, _dir = self._run(name, mb, fast)
                self.assertNotIn("was lost", log)
                code = "from osgeo import gdal\nd = gdal.Open({!r})\nprint(d.GetRasterBand(1).GetUnitType())".format(out)
                res = subprocess.run([self.eng["python"], "-c", code], capture_output=True, text=True,
                                     env=dict(self.eng.get("env") or os.environ), timeout=120)
                self.assertEqual(res.stdout.strip(), "ft")

    def test_fast_clip_matches_the_warp(self):
        warped, _log_w, _ = self._run("_warp", 1e9)
        fast, log_f, out_dir = self._run("_fast", 1e9, fast="1")
        self.assertIn("fast: crop", log_f)
        code = ("from osgeo import gdal\nimport array\na = gdal.Open(A); b = gdal.Open(B)\n"
                "grid = lambda d: (d.RasterXSize, d.RasterYSize, d.GetGeoTransform())\n"
                "x = array.array('f', a.GetRasterBand(1).ReadRaster()); y = array.array('f', b.GetRasterBand(1).ReadRaster())\n"
                "n = sum(1 for i in range(len(x)) if x[i] != y[i])\n"
                "print('CMP|{}|{}|{}|{}'.format(grid(a) == grid(b), n, len(x), b.GetRasterBand(1).GetNoDataValue()))")
        code = "A={!r}\nB={!r}\n".format(warped, fast) + code
        res = subprocess.run([self.eng["python"], "-c", code], capture_output=True, text=True,
                             env=dict(self.eng.get("env") or os.environ), timeout=120)
        line = [ln for ln in res.stdout.splitlines() if ln.startswith("CMP|")][0].split("|")
        self.assertEqual(line[1], "True", res.stdout)
        # only pixels whose centre lies on the clip line may differ
        self.assertLess(int(line[2]), int(line[3]) * 0.001, res.stdout)
        self.assertEqual(float(line[4]), -99999.0)
        self.assertFalse([f for f in os.listdir(out_dir) if f.startswith("~cog_clip_")])

        self.assertIn("Time      : Clip took", log_f)
        self.assertIn("Share    :", log_f)

    def test_fast_clip_with_a_compound_crs_raster(self):
        # raster UTM 40N + EGM2008 height, clip layer plain UTM 40N: the CRSs are not "the same",
        # which used to send the clip to the slow warp without saying so
        out, log, out_dir = self._run("_fast3d", 1e9, fast="1", src=self.src3d)
        self.assertIn("copied into the raster CRS", log)
        self.assertIn("fast: crop", log)
        self.assertNotIn("Clip way  : standard warp", log)
        self.assertFalse([f for f in os.listdir(out_dir) if f.startswith("~cog_clip_")])

    def test_windowed_mask_gives_the_same_pixels(self):
        # 256-px windows: some inside, some outside, some on the clip line; one 100000-px window: all at once
        small, log_s, _ = self._run("_win256", 1e9, fast="1", mask_win=256)
        whole, _log, _ = self._run("_winall", 1e9, fast="1", mask_win=100000)
        self.assertRegex(log_s, r"\((\d+) of 16 windows on the clip line rasterized, \d+ outside filled, [1-9]\d* inside untouched\)")
        # Pixels whose centre lies exactly on the clip line can go either way (this test polygon puts
        # its corners on the pixel grid, so there are ~120 of them, as between the warp and one rasterize)
        code = ("from osgeo import gdal\nimport array\na = gdal.Open(A); b = gdal.Open(B)\n"
                "x = array.array('f', a.GetRasterBand(1).ReadRaster()); y = array.array('f', b.GetRasterBand(1).ReadRaster())\n"
                "print('CMP|{}|{}'.format(sum(1 for i in range(len(x)) if x[i] != y[i]), len(x)))")
        code = "A={!r}\nB={!r}\n".format(small, whole) + code
        res = subprocess.run([self.eng["python"], "-c", code], capture_output=True, text=True,
                             env=dict(self.eng.get("env") or os.environ), timeout=120)
        line = [ln for ln in res.stdout.splitlines() if ln.startswith("CMP|")][0].split("|")
        self.assertLess(int(line[1]), int(line[2]) * 0.0002, res.stdout)

    def test_slow_clip_says_why(self):
        _out, log, _ = self._run("_slowwhy", 1e9, fast="0")
        self.assertIn("Clip way  : standard warp, because RASTEROPT_FAST_CLIP=0", log)


if __name__ == "__main__":
    unittest.main()
