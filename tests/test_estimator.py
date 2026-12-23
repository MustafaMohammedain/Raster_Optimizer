"""Tests for the size estimate (rasteropt/estimator.py) and the shared option builder.

    python -m unittest discover -s tests -v

The GDAL tests run the real engine subprocess and are skipped without GDAL.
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

from rasteropt import cog_options, engine  # noqa: E402


class TestSharedOptions(unittest.TestCase):
    def test_writer_and_estimator_share_the_builder(self):
        cog_src = (PROJECT_DIR / "rasteropt" / "cog.py").read_text(encoding="utf-8")
        est_src = (PROJECT_DIR / "rasteropt" / "estimator.py").read_text(encoding="utf-8")
        self.assertIn("cog_creation_options(", cog_src)
        self.assertIn("cog_predictor(", cog_src)
        self.assertNotIn("'OVERVIEW_COMPRESS={}'", cog_src)   # no private copy of the option list
        self.assertIn("tile_encode_options(", est_src)
        self.assertIn("cog_predictor(", est_src)
        self.assertIn("effort_level(", est_src)

    def test_cog_options(self):
        o = cog_options.cog_creation_options("ZSTD", predictor="3", level=3, blocksize=512, threads="ALL_CPUS")
        self.assertIn("COMPRESS=ZSTD", o)
        self.assertIn("PREDICTOR=3", o)
        self.assertIn("LEVEL=3", o)
        self.assertIn("OVERVIEWS=IGNORE_EXISTING", o)
        self.assertIn("OVERVIEW_COMPRESS=ZSTD", o)
        force = cog_options.cog_creation_options("DEFLATE", overviews="force")
        self.assertIn("OVERVIEWS=FORCE_USE_EXISTING", force)
        self.assertFalse([x for x in force if x.startswith("OVERVIEW_COMPRESS")])
        self.assertIn("OVERVIEWS=NONE", cog_options.cog_creation_options("DEFLATE", overviews="none"))
        lerc = cog_options.cog_creation_options("LERC_ZSTD", level=3, max_z_error=0.01)
        self.assertIn("MAX_Z_ERROR=0.01", lerc)
        self.assertIn("MAX_Z_ERROR_OVERVIEW=0.01", lerc)
        self.assertIn("QUALITY=80", cog_options.cog_creation_options("JPEG", jpeg_quality=80))
        self.assertFalse([x for x in cog_options.cog_creation_options("JPEG") if x.startswith("QUALITY")])

    def test_predictor_rules(self):
        self.assertEqual(cog_options.cog_predictor("ZSTD", "Float32"), "3")
        self.assertEqual(cog_options.cog_predictor("DEFLATE", "Byte"), "2")
        self.assertIsNone(cog_options.cog_predictor("DEFLATE", "Byte", has_color_table=True))
        self.assertIsNone(cog_options.cog_predictor("JPEG", "Byte"))
        self.assertIsNone(cog_options.cog_predictor("LERC_ZSTD", "Float32"))

    def test_tile_options_match_writer_settings(self):
        opts, kw = cog_options.tile_encode_options("ZSTD", level=3, predictor="3", blocksize=512)
        for need in ("COMPRESS=ZSTD", "ZSTD_LEVEL=3", "PREDICTOR=3", "BLOCKXSIZE=512", "BLOCKYSIZE=512"):
            self.assertIn(need, opts)
        opts, kw = cog_options.tile_encode_options("JPEG", jpeg_quality=80, band_count=4, alpha_last=True)
        self.assertIn("PHOTOMETRIC=YCBCR", opts)
        self.assertEqual(kw.get("maskBand"), 4)
        opts, kw = cog_options.tile_encode_options("JPEG", band_count=4, alpha_last=False)
        self.assertIn("PHOTOMETRIC=MINISBLACK", opts)
        self.assertEqual(kw, {})
        self.assertEqual(cog_options.effort_level("DEFLATE", "balanced"), 6)
        self.assertEqual(cog_options.effort_level("ZSTD", "max"), 9)
        self.assertIsNone(cog_options.effort_level("JPEG", "fast"))


class TestEstimatorGDAL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = engine.find_best_engine()
        if cls.eng is None:
            raise unittest.SkipTest("No GDAL Python environment on this machine.")
        cls.tmp = tempfile.mkdtemp(prefix="ro_est_")
        cls.dem = os.path.join(cls.tmp, "dem.tif")
        cls.rgb = os.path.join(cls.tmp, "rgb.tif")
        code = r"""
import math, random
from osgeo import gdal
import numpy
gdal.UseExceptions()
rng = numpy.random.default_rng(7)
N = 3000
drv = gdal.GetDriverByName('GTiff')
yy, xx = numpy.mgrid[0:N, 0:N]
dem = (100 + 10*numpy.sin(xx*0.01) + 5*numpy.cos(yy*0.013) + rng.normal(0, 0.05, (N, N))).astype('float32')
dem[:, :N//5] = -9999            # a blank margin: the centre is not representative
ds = drv.Create(DEM, N, N, 1, gdal.GDT_Float32); ds.GetRasterBand(1).SetNoDataValue(-9999)
ds.GetRasterBand(1).WriteArray(dem); ds = None
ds = drv.Create(RGB, N, N, 3, gdal.GDT_Byte)
for b in range(3):
    img = ((xx//3 + yy//5 + b*40) % 256 + rng.integers(0, 12, (N, N))).clip(0, 255).astype('uint8')
    img[:, :N//5] = 0
    ds.GetRasterBand(b+1).WriteArray(img)
ds = None
print('CREATED_OK')
"""
        code = "DEM={!r}\nRGB={!r}\n".format(cls.dem, cls.rgb) + code
        res = subprocess.run([cls.eng["python"], "-c", code], capture_output=True, text=True,
                             env=dict(cls.eng.get("env") or os.environ), timeout=300)
        if "CREATED_OK" not in res.stdout:
            raise unittest.SkipTest("Engine has no numpy for the synthetic rasters: " + res.stderr[-200:])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(getattr(cls, "tmp", ""), ignore_errors=True)

    def _run(self, flag, cfg):
        p = os.path.join(self.tmp, "cfg_{}.json".format(time.time_ns()))
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)
        cmd, env = engine.worker_cmd(self.eng, flag, p)
        res = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=600, encoding="utf-8")
        return res

    def _estimate(self, cfg):
        res = self._run("--estimate", cfg)
        for ln in res.stdout.splitlines():
            if ln.startswith("@@ESTIMATE@@"):
                out = json.loads(ln[len("@@ESTIMATE@@"):])
                self.assertNotIn("error", out, out)
                return out["files"][0]
        self.fail(res.stdout + res.stderr)

    def _actual(self, cfg, src):
        out_dir = os.path.join(self.tmp, "out_%d" % time.time_ns())
        os.mkdir(out_dir)
        cfg = dict(cfg, output_folder=out_dir, if_exists="overwrite", input_files=[src])
        res = self._run("--worker", cfg)
        outs = [f for f in os.listdir(out_dir) if f.lower().endswith(".tif")]
        self.assertTrue(outs, res.stdout + res.stderr)
        return os.path.getsize(os.path.join(out_dir, outs[0]))

    def _check(self, src, extra, limit=0.15):
        cfg = dict(mode="cog", input_files=[src], blocksize=512, overviews=True, effort="balanced")
        cfg.update(extra)
        est = self._estimate(cfg)
        self.assertEqual(est["status"], "ok", est)
        actual = self._actual(cfg, src)
        err = est["est_bytes"] / float(actual) - 1
        self.assertLessEqual(abs(err), limit, "estimate {} vs actual {} ({:+.1%})".format(est["est_bytes"], actual, err))
        self.assertLessEqual(est["low_bytes"], est["est_bytes"])
        self.assertGreaterEqual(est["high_bytes"], est["est_bytes"])
        return est

    def test_dem_zstd_with_blank_margin(self):
        self._check(self.dem, dict(auto_route=True))

    def test_dem_lerc(self):
        if not self.eng["info"].get("cog_lerc_zstd"):
            self.skipTest("GDAL without LERC_ZSTD")
        self._check(self.dem, dict(compression="LERC_ZSTD", max_z_error=0.01))

    def test_rgb_jpeg(self):
        self._check(self.rgb, dict(auto_route=True))

    def test_rgb_deflate_without_overviews(self):
        est = self._check(self.rgb, dict(compression="DEFLATE", overviews=False))
        self.assertEqual(est["overview_bytes"], 0)

    def test_compress_mode(self):
        cfg = dict(mode="compress", input_files=[self.dem], compression="ZSTD", zstd_level=9, blocksize=512,
                   overviews=False)
        est = self._estimate(cfg)
        actual = self._actual(cfg, self.dem)
        self.assertLessEqual(abs(est["est_bytes"] / float(actual) - 1), 0.15, (est["est_bytes"], actual))

    def test_lossy_settings_reach_the_estimate(self):
        lo = self._estimate(dict(mode="cog", input_files=[self.rgb], compression="JPEG", jpeg_quality=40,
                                 blocksize=512, overviews=False))
        hi = self._estimate(dict(mode="cog", input_files=[self.rgb], compression="JPEG", jpeg_quality=95,
                                 blocksize=512, overviews=False))
        self.assertLess(lo["est_bytes"], hi["est_bytes"])

    def test_incompatible_codec_is_reported(self):
        res = self._run("--estimate", dict(mode="cog", input_files=[self.dem], compression="JPEG"))
        out = [json.loads(l[len("@@ESTIMATE@@"):]) for l in res.stdout.splitlines() if l.startswith("@@ESTIMATE@@")][0]
        self.assertEqual(out["files"][0]["status"], "err")

    def test_estimate_is_fast(self):
        t0 = time.time()
        self._estimate(dict(mode="cog", input_files=[self.dem], auto_route=True, blocksize=512, overviews=True))
        self.assertLess(time.time() - t0, 20)   # includes starting the engine process


if __name__ == "__main__":
    unittest.main()


try:
    from osgeo import gdal as _gdal
except ImportError:  # pragma: no cover
    _gdal = None


@unittest.skipIf(_gdal is None, "GDAL Python bindings not installed")
class TestEstimatorDirectIO(unittest.TestCase):
    """GTIFF_DIRECT_IO is on only while the estimate runs, and does not change the result."""

    @classmethod
    def setUpClass(cls):
        import numpy as np
        from rasteropt import estimator, verify
        estimator.gdal = verify.gdal = _gdal          # as rasteropt.worker does
        cls.est = estimator
        cls.tmp = tempfile.mkdtemp()
        cls.path = os.path.join(cls.tmp, "strips_f32.tif")
        ds = _gdal.GetDriverByName("GTiff").Create(cls.path, 1500, 1200, 1, _gdal.GDT_Float32,
                                                   ["TILED=NO", "BLOCKYSIZE=1", "COMPRESS=NONE"])
        yy, xx = np.mgrid[0:1200, 0:1500]
        data = (np.sin(xx / 40.0) * np.cos(yy / 55.0) * 30 + yy * 0.01).astype("float32")
        # raw bytes, not WriteArray: works even when GDAL's numpy bridge doesn't match numpy
        ds.GetRasterBand(1).WriteRaster(0, 0, 1500, 1200, data.tobytes(), buf_type=_gdal.GDT_Float32)
        ds = None

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _run(self, on):
        old = self.est.DIRECT_IO
        self.est.DIRECT_IO = on
        try:
            return self.est.estimate_raster(self.path, {"mode": "cog", "compression": "ZSTD"})
        finally:
            self.est.DIRECT_IO = old

    def test_option_is_cleared_after_estimate(self):
        self._run(True)
        self.assertIsNone(_gdal.GetConfigOption("GTIFF_DIRECT_IO"))

    def test_same_estimate_with_and_without(self):
        self.assertEqual(self._run(True)["est_bytes"], self._run(False)["est_bytes"])
