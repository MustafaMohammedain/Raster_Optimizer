"""LERC at max error 0 on float data is written with a lossless float codec instead.

LERC lossless hardly compresses Float32 rasters (measured on a 5 cm LiDAR DSM:
64.3 MB against 64.0 MB uncompressed and 30.8 MB for DEFLATE + predictor 3),
so the engine swaps it for ZSTD (or DEFLATE) with predictor 3 and says so.
Integer rasters and LERC with a max error above 0 are left alone.

The engine tests run the real engine subprocess; skipped without GDAL.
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
from rasteropt.common import lossless_lerc_swap, route_codec  # noqa: E402


class TestAutoRouteFollowsTheType(unittest.TestCase):
    def test_lossy_sends_dems_to_lerc_and_keeps_classes_lossless(self):
        self.assertEqual(route_codec("Float32", 1, lossy=True), "LERC_DEFLATE")
        self.assertEqual(route_codec("Float32", 1), "ZSTD")
        self.assertEqual(route_codec("Float32", 1, lossless_only=True), "ZSTD")
        self.assertEqual(route_codec("Byte", 1, has_color_table=True, lossy=True), "DEFLATE")
        self.assertEqual(route_codec("Byte", 1, nbits=1, lossy=True), "DEFLATE")
        self.assertEqual(route_codec("Byte", 3, lossy=True), "JPEG")
        self.assertEqual(route_codec("Byte", 3, lossless_only=True), "ZSTD")
        self.assertEqual(route_codec("UInt16", 4, lossy=True), "ZSTD")


class TestSwapRule(unittest.TestCase):
    def test_float_lossless_lerc_is_swapped(self):
        for codec in ("LERC", "LERC_DEFLATE", "LERC_ZSTD", "lerc_zstd"):
            for dtype in ("Float16", "Float32", "Float64"):
                self.assertEqual(lossless_lerc_swap(codec, 0, dtype), "ZSTD")
                self.assertEqual(lossless_lerc_swap(codec, None, dtype, zstd_ok=False), "DEFLATE")

    def test_left_alone(self):
        self.assertIsNone(lossless_lerc_swap("LERC_ZSTD", 0.01, "Float32"))     # lossy LERC
        self.assertIsNone(lossless_lerc_swap("LERC_ZSTD", "0.001", "Float32"))
        self.assertIsNone(lossless_lerc_swap("LERC", 0, "Int16"))               # integer data
        self.assertIsNone(lossless_lerc_swap("LERC", 0, "Byte"))
        self.assertIsNone(lossless_lerc_swap("DEFLATE", 0, "Float32"))          # not LERC
        self.assertIsNone(lossless_lerc_swap("LERC", "bad", "Int32"))
        self.assertIsNone(lossless_lerc_swap("LERC_ZSTD", 0, "Float32", keep_lerc=True))   # "Keep LERC" on

    def test_auto_route_lossless_only(self):
        self.assertEqual(route_codec("Byte", 3), "JPEG")
        self.assertEqual(route_codec("Byte", 3, lossless_only=True), "ZSTD")
        self.assertEqual(route_codec("Byte", 4, alpha_last=True, lossless_only=True, zstd_ok=False), "DEFLATE")
        self.assertEqual(route_codec("Float32", 1, lossless_only=True), "ZSTD")


class TestEngineSwap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = engine.find_best_engine()
        if cls.eng is None:
            raise unittest.SkipTest("No GDAL Python environment on this machine.")
        cls.tmp = tempfile.mkdtemp(prefix="ro_lerc0_")
        cls.f32 = os.path.join(cls.tmp, "dsm_f32.tif")
        cls.i16 = os.path.join(cls.tmp, "dem_i16.tif")
        cls.rgb = os.path.join(cls.tmp, "rgb.tif")
        # array module, not numpy: the engine's Python may not have numpy
        code = r"""
from osgeo import gdal
import array, math
gdal.UseExceptions()
N = 600
f = array.array('f', [10 + 3 * math.sin(x / 37.0) * math.cos(y / 53.0) + 0.001 * ((x * 7 + y * 13) % 11)
                      for y in range(N) for x in range(N)])
i = array.array('h', [int(v * 100) for v in f])
for path, dt, buf in ((F32, gdal.GDT_Float32, f), (I16, gdal.GDT_Int16, i)):
    ds = gdal.GetDriverByName('GTiff').Create(path, N, N, 1, dt)
    ds.SetGeoTransform([500000, 0.05, 0, 2600000, 0, -0.05])
    ds.GetRasterBand(1).WriteRaster(0, 0, N, N, buf.tobytes(), buf_type=dt)
    ds = None
rgb = gdal.GetDriverByName('GTiff').Create(RGB, N, N, 3, gdal.GDT_Byte)
rgb.SetGeoTransform([500000, 0.05, 0, 2600000, 0, -0.05])
for b in range(3):
    px = array.array('B', [(x // 3 + y // 5 + b * 40) % 256 for y in range(N) for x in range(N)])
    rgb.GetRasterBand(b + 1).WriteRaster(0, 0, N, N, px.tobytes())
rgb = None
drv = gdal.GetDriverByName('GTiff').GetMetadataItem('DMD_CREATIONOPTIONLIST') or ''
print('CREATED_OK', 'LERC_OK' if 'LERC' in drv else 'NO_LERC')
"""
        code = "F32={!r}\nI16={!r}\nRGB={!r}\n".format(cls.f32, cls.i16, cls.rgb) + code
        res = subprocess.run([cls.eng["python"], "-c", code], capture_output=True, text=True,
                             env=dict(cls.eng.get("env") or os.environ), timeout=300)
        if "CREATED_OK" not in res.stdout:
            raise unittest.SkipTest("Could not create the test rasters: " + res.stderr[-200:])
        if "LERC_OK" not in res.stdout:
            raise unittest.SkipTest("This GDAL has no LERC.")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(getattr(cls, "tmp", ""), ignore_errors=True)

    def _run(self, src, mode, **cfg):
        out_dir = os.path.join(self.tmp, "o_%d" % time.time_ns())
        os.mkdir(out_dir)
        full = dict(mode=mode, input_files=[src], output_folder=out_dir, if_exists="overwrite",
                    blocksize=256, overviews=False, output_suffix="_o")
        full.update(cfg)
        p = os.path.join(self.tmp, "cfg_%d.json" % time.time_ns())
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(full, fh)
        cmd, env = engine.worker_cmd(self.eng, "--worker", p)
        res = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=600, encoding="utf-8")
        out = os.path.join(out_dir, Path(src).stem + "_o.tif")
        self.assertTrue(os.path.exists(out), res.stdout + res.stderr)
        return out, res.stdout

    def _structure(self, path):
        code = ("from osgeo import gdal\nmd = gdal.Open(PATH).GetMetadata('IMAGE_STRUCTURE') or {}\n"
                "print('INFO|{}|{}'.format(md.get('COMPRESSION'), md.get('PREDICTOR')))").replace("PATH", repr(path))
        res = subprocess.run([self.eng["python"], "-c", code], capture_output=True, text=True,
                             env=dict(self.eng.get("env") or os.environ), timeout=120)
        line = [ln for ln in res.stdout.splitlines() if ln.startswith("INFO|")][0].split("|")
        return line[1], line[2]

    def test_float_lossless_lerc_becomes_lossless_float_codec(self):
        for mode in ("cog", "compress"):
            for codec in ("LERC", "LERC_ZSTD"):
                with self.subTest(mode=mode, codec=codec):
                    out, log = self._run(self.f32, mode, compression=codec, max_z_error=0)
                    comp, pred = self._structure(out)
                    self.assertIn(comp, ("ZSTD", "DEFLATE"), log)
                    self.assertEqual(pred, "3", log)
                    self.assertIn("barely compresses", log)

    def test_lossy_lerc_and_integer_lerc_are_kept(self):
        out, log = self._run(self.f32, "cog", compression="LERC_DEFLATE", max_z_error=0.01)
        self.assertEqual(self._structure(out)[0], "LERC_DEFLATE")
        self.assertNotIn("barely compresses", log)
        out, log = self._run(self.i16, "compress", compression="LERC", max_z_error=0)
        self.assertEqual(self._structure(out)[0], "LERC")
        self.assertNotIn("barely compresses", log)

    def test_keep_lerc_writes_lossless_lerc(self):
        for mode in ("cog", "compress"):
            with self.subTest(mode=mode):
                out, log = self._run(self.f32, mode, compression="LERC_ZSTD", max_z_error=0, keep_lossless_lerc=True)
                self.assertEqual(self._structure(out)[0], "LERC_ZSTD")
                self.assertNotIn("barely compresses", log)

    def test_auto_route_follows_the_lossless_choice(self):
        for mode in ("cog", "compress"):
            with self.subTest(mode=mode):
                out, log = self._run(self.rgb, mode, auto_route=True, quality_mode="lossless")
                self.assertIn(self._structure(out)[0], ("ZSTD", "DEFLATE"), log)
                out, log = self._run(self.rgb, mode, auto_route=True, quality_mode="lossy")
                self.assertIn("JPEG", self._structure(out)[0], log)


if __name__ == "__main__":
    unittest.main()
