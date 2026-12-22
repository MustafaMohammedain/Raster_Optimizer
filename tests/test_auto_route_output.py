"""What Auto-route and the presets write, read back from the files (GDAL integration)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rasteropt import compress, engine  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

MAKE = r"""
import math, os, struct, sys, array, random
from osgeo import gdal, osr
gdal.UseExceptions()
out, N = sys.argv[1], 640
random.seed(4)
srs = osr.SpatialReference(); srs.ImportFromEPSG(32640)
def make(name, values, nodata, dtype=gdal.GDT_Float32, code='f', bands=1, alpha=False):
    ds = gdal.GetDriverByName('GTiff').Create(os.path.join(out, name), N, N, bands, dtype,
                                              ['ALPHA=' + ('YES' if alpha else 'NO')] if bands == 4 else [])
    ds.SetGeoTransform((600000, .05, 0, 2600000, 0, -.05)); ds.SetSpatialRef(srs)
    for i in range(bands):
        b = ds.GetRasterBand(i + 1)
        b.WriteRaster(0, 0, N, N, array.array(code, values[i] if bands > 1 else values).tobytes())
        if nodata is not None: b.SetNoDataValue(nodata)
dem = [x * .004 + math.sin(x / 40) * 4 + math.cos(y / 33) * 3 + random.gauss(0, .004) for y in range(N) for x in range(N)]
hole = [math.hypot(x - N / 2, y - N / 2) > N * .42 or random.random() < .002 for y in range(N) for x in range(N)]
for tag, nd, shift in (('m9999', -9999., 57), ('p9999', 9999., 57), ('p32767', 32767., 57), ('nan', float('nan'), 57), ('zero', 0., 0)):
    make('dem_%s.tif' % tag, [nd if h else z + shift for z, h in zip(dem, hole)], nd)
rgb = [int(max(1, min(254, 120 + 40 * math.sin(x / 9) + random.gauss(0, 12)))) for y in range(N) for x in range(N)]
binary = [0 if h else 255 for h in hole]
make('rgbx_binary.tif', [rgb, rgb, rgb, binary], None, gdal.GDT_Byte, 'B', 4)
make('rgba_binary.tif', [rgb, rgb, rgb, binary], None, gdal.GDT_Byte, 'B', 4, alpha=True)
"""

READ = r"""
import array, json, math, sys
from osgeo import gdal
gdal.UseExceptions()
src, dst = gdal.Open(sys.argv[1]), gdal.Open(sys.argv[2])
b, o = src.GetRasterBand(1), dst.GetRasterBand(1)
nd = b.GetNoDataValue()
w, h = src.RasterXSize, src.RasterYSize
rd = lambda band: array.array('d', band.ReadRaster(0, 0, w, h, buf_type=gdal.GDT_Float64))
A, B = rd(b), rd(o)
isnd = (lambda v: math.isnan(v)) if nd is not None and math.isnan(nd) else (lambda v: v == nd)
print(json.dumps(dict(codec=dst.GetMetadataItem('COMPRESSION', 'IMAGE_STRUCTURE'), block=o.GetBlockSize(),
    moved=sum(isnd(x) != isnd(y) for x, y in zip(A, B)), nodata=sum(map(isnd, A)),
    err=max([abs(x - y) for x, y in zip(A, B) if not isnd(x) and not isnd(y)] or [0]))))
"""


class TestAutoRouteOutput(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = engine.find_best_engine()
        if not cls.eng:
            raise unittest.SkipTest("no GDAL environment")
        if not cls.eng["info"].get("cog_lerc_deflate"):
            raise unittest.SkipTest("this GDAL has no LERC")
        cls.tmp = tempfile.mkdtemp(prefix="ro_auto_")
        cls._py(MAKE, cls.tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def _py(cls, code, *args):
        res = subprocess.run([cls.eng["python"], "-c", code, *args], capture_output=True, text=True,
                             env=cls.eng.get("env"), timeout=300)
        if res.returncode:
            raise AssertionError(res.stderr)
        return res.stdout

    def _worker(self, flag, cfg):
        p = os.path.join(self.tmp, "cfg.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)
        cmd, env = engine.worker_cmd(self.eng, flag, p)
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env, timeout=300).stdout

    def _cfg(self, name, mode, **kw):
        cfg = dict(mode=mode, input_files=[os.path.join(self.tmp, name)], output_folder=os.path.join(self.tmp, "out"),
                   output_suffix="_o", if_exists="overwrite", auto_route=True, quality_mode="lossy", compression="DEFLATE",
                   effort="balanced", zlevel=6, zstd_level=6, jpeg_quality=80, max_z_error=0, tiled=mode == "cog",
                   blocksize=256, overviews=mode == "cog", resampling="AUTO", ovr_resampling="AUTO", files_at_once="1")
        cfg.update(kw)
        return cfg

    def _run(self, name, mode, **kw):
        cfg = self._cfg(name, mode, **kw)
        out = self._worker("--worker", cfg)
        rows = [json.loads(ln[2:]) for ln in out.splitlines() if ln.startswith("R|")]
        self.assertEqual([r["status"] for r in rows], ["OK"], out)
        got = json.loads(self._py(READ, cfg["input_files"][0], rows[0]["output"]))
        self.assertFalse([f for f in os.listdir(cfg["output_folder"]) if "_tmp_" in f], "temporary files left behind")
        return got, out, rows[0]

    def test_lossy_lerc_never_moves_nodata(self):
        lossless = "ZSTD" if self.eng["info"].get("zstd") else "DEFLATE"
        for mode in ("cog", "compress"):
            for tag, codec in (("m9999", "LERC_DEFLATE"), ("nan", "LERC_DEFLATE"),
                               ("p9999", lossless), ("p32767", lossless), ("zero", lossless)):
                with self.subTest(mode=mode, nodata=tag):
                    got, log, row = self._run("dem_%s.tif" % tag, mode)
                    self.assertGreater(got["nodata"], 1000)
                    self.assertEqual(got["moved"], 0)
                    self.assertEqual((got["codec"], row["compression"]), (codec, codec))
                    self.assertLessEqual(got["err"], 0.01 + 4e-6)      # one Float32 step at 57 m
                    self.assertEqual("Writing this raster lossless instead" in log, codec == lossless)

    def test_the_dem_1cm_preset_keeps_nodata_too(self):
        got, _log, _row = self._run("dem_p9999.tif", "cog", auto_route=False, compression="LERC_DEFLATE", max_z_error=0.01)
        self.assertEqual(got["moved"], 0)

    def test_estimate_follows_the_fourth_band_choice(self):
        for name, choice, codec in (("rgba_binary.tif", "auto", "JPEG"), ("rgbx_binary.tif", "alpha", "JPEG"),
                                    ("rgba_binary.tif", "data", "ZSTD"), ("rgbx_binary.tif", "auto", "ZSTD")):
            if codec == "ZSTD" and not self.eng["info"].get("zstd"):
                codec = "DEFLATE"
            with self.subTest(name=name, choice=choice):
                cfg = self._cfg(name, "cog", fourth_band=choice)
                out = self._worker("--estimate", cfg)
                est = json.loads([ln for ln in out.splitlines() if ln.startswith("@@ESTIMATE@@")][0][len("@@ESTIMATE@@"):])
                _got, _log, row = self._run(name, "cog", fourth_band=choice)
                self.assertEqual((est["files"][0]["codec"], row["compression"]), (codec, codec))
                self.assertLess(abs(est["total_est_bytes"] / row["final_bytes"] - 1), 0.15)

    def test_log_header_names_auto_route(self):
        _got, log, _row = self._run("dem_m9999.tif", "cog")
        self.assertIn("Compression  : Auto-route", log)
        self.assertNotIn("Compression  : DEFLATE", log)

    def test_compress_writes_64_row_strips(self):
        got, _log, _row = self._run("dem_m9999.tif", "compress")
        self.assertEqual(got["block"], [640, 64])


class TestStripRows(unittest.TestCase):
    def test_rows(self):
        self.assertEqual(compress.strip_rows(3612, 1, "Float32"), 64)
        self.assertEqual(compress.strip_rows(100_000, 1, "Float32"), 8)       # under 4 MB per strip
        self.assertIsNone(compress.strip_rows(200_000, 4, "Float32"))         # GDAL's default
        self.assertIsNone(compress.strip_rows(None, 1, "Float32"))

    def test_options(self):
        opts, _, _ = compress.build_creation_options("LERC_DEFLATE", tiled=False, dtype_name="Float32", max_z_error=.01, width=3612)
        self.assertIn("BLOCKYSIZE=64", opts)
        for kw in (dict(compression="JPEG", dtype_name="Byte", band_count=3), dict(compression="ZSTD", tiled=True)):
            opts, _, _ = compress.build_creation_options(**dict(dict(tiled=False, width=3612), **kw))
            self.assertNotIn("BLOCKYSIZE=64", opts)


if __name__ == "__main__":
    unittest.main()
