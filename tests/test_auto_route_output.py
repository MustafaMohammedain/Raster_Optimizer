"""What Auto-route and the presets write, read back from the files (GDAL integration)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rasteropt import common, compress, engine  # noqa: E402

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
# land cover in patches: codes 1..8 (consecutive, so an average is a wrong but valid-looking code)
patch = [[random.randint(1, 8) for _ in range(N // 16)] for _ in range(N // 16)]
make('classes.tif', [patch[y // 16][x // 16] for y in range(N) for x in range(N)], None, gdal.GDT_Byte, 'B')
make('classes_u16.tif', [patch[y // 16][x // 16] * 100 for y in range(N) for x in range(N)], None, gdal.GDT_UInt16, 'H')
make('gray.tif', rgb, None, gdal.GDT_Byte, 'B')
edge = [math.hypot(x - N / 2, y - N / 2) > N * .42 for y in range(N) for x in range(N)]
bands = [[0 if e else v if b < 2 or i % 50 else 0 for i, (e, v) in enumerate(zip(edge, rgb))] for b in range(3)]    # blue is 0 in some valid pixels
make('rgb_nodata0.tif', bands, 0, gdal.GDT_Byte, 'B', 3)
make('gray_nodata0.tif', bands[0], 0, gdal.GDT_Byte, 'B')
make('dem_i16.tif', [int(z * 40) for z in dem], None, gdal.GDT_Int16, 'h')
make('rgbx_binary.tif', [rgb, rgb, rgb, binary], None, gdal.GDT_Byte, 'B', 4)
make('rgba_binary.tif', [rgb, rgb, rgb, binary], None, gdal.GDT_Byte, 'B', 4, alpha=True)
make('rgba_soft.tif', [rgb, rgb, rgb, [v // 2 + 64 if v else 0 for v in binary]], None, gdal.GDT_Byte, 'B', 4, alpha=True)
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

    def test_estimate_of_jpeg_with_partial_transparency(self):
        """JPEG chosen by hand stores an alpha band as a mask even when it holds values between 0 and 255. The
        estimate encoded it as a 4th image band without YCbCr, about three times too large."""
        for mode in ("cog", "compress"):
            cfg = self._cfg("rgba_soft.tif", mode, auto_route=False, compression="JPEG")
            out = self._worker("--estimate", cfg)
            est = json.loads([ln for ln in out.splitlines() if ln.startswith("@@ESTIMATE@@")][0][len("@@ESTIMATE@@"):])
            _got, _log, row = self._run("rgba_soft.tif", mode, auto_route=False, compression="JPEG")
            self.assertLess(abs(est["total_est_bytes"] / row["final_bytes"] - 1), 0.15, mode)

    def test_exact_nodata_edges(self):
        """JPEG and WebP move NoData pixels at the edge; with nodata_mask the masked area is exact."""
        code = r"""
import json, sys
from osgeo import gdal
gdal.UseExceptions()
src, dst = gdal.Open(sys.argv[1]), gdal.Open(sys.argv[2])
w, h, n = src.RasterXSize, src.RasterYSize, src.RasterCount
bands = [src.GetRasterBand(i + 1).ReadRaster(0, 0, w, h) for i in range(n)]
want = [any(px) for px in zip(*bands)]
b = dst.GetRasterBand(1)
if b.GetNoDataValue() is None:
    got = [bool(v) for v in b.GetMaskBand().ReadRaster(0, 0, w, h)]
else:
    got = [any(px) for px in zip(*[dst.GetRasterBand(i + 1).ReadRaster(0, 0, w, h) for i in range(n)])]
print(json.dumps(dict(wrong=sum(p != q for p, q in zip(want, got)), nodata=b.GetNoDataValue(), bands=dst.RasterCount,
                      codec=dst.GetMetadataItem('COMPRESSION', 'IMAGE_STRUCTURE'))))
"""
        for mode in ("cog", "compress"):
            for name, kw in (("rgb_nodata0.tif", dict(auto_route=True)), ("gray_nodata0.tif", dict(auto_route=False, compression="JPEG")),
                             ("rgb_nodata0.tif", dict(auto_route=False, compression="WEBP"))):
                if kw.get("compression") == "WEBP" and not self.eng["info"].get("cog_webp"):
                    continue
                for mask in (False, True):
                    with self.subTest(mode=mode, name=name, mask=mask, **kw):
                        cfg = self._cfg(name, mode, nodata_mask=mask, **kw)
                        log = self._worker("--worker", cfg)
                        row = [json.loads(ln[2:]) for ln in log.splitlines() if ln.startswith("R|")][0]
                        self.assertEqual(row["status"], "OK", log)
                        got = json.loads(self._py(code, cfg["input_files"][0], row["output"]))
                        self.assertEqual(got["codec"].replace("YCbCr ", ""), kw.get("compression", "JPEG"))
                        self.assertEqual(got["nodata"], None if mask else 0)
                        (self.assertEqual if mask else self.assertGreater)(got["wrong"], 0)
                        est = [ln for ln in self._worker("--estimate", cfg).splitlines() if ln.startswith("@@ESTIMATE@@")][0]
                        self.assertLess(abs(json.loads(est[len("@@ESTIMATE@@"):])["total_est_bytes"] / row["final_bytes"] - 1), 0.15)

    def test_log_header_names_auto_route(self):
        _got, log, _row = self._run("dem_m9999.tif", "cog")
        self.assertIn("Compression  : Auto-route", log)
        self.assertNotIn("Compression  : DEFLATE", log)

    def test_compress_writes_64_row_strips(self):
        got, _log, _row = self._run("dem_m9999.tif", "compress")
        self.assertEqual(got["block"], [640, 64])


    def test_class_maps_without_a_palette_keep_their_codes(self):
        for name, codes in (("classes.tif", 1), ("classes_u16.tif", 100)):
            for mode in ("cog", "compress"):
                with self.subTest(name=name, mode=mode):
                    _got, log, row = self._run(name, mode, tiled=True, overviews=True, quality_mode="lossless")
                    self.assertEqual(self._wrong_overview_codes(row), 0)
                    self.assertIn("class map without a palette", log)

    def test_a_new_pixel_size_keeps_class_codes(self):
        cfg = self._cfg("classes.tif", "cog", pixel_size_enabled=True, pixel_size=0.15, pixel_resampling="AUTO")
        log = self._worker("--worker", cfg)
        row = [json.loads(ln[2:]) for ln in log.splitlines() if ln.startswith("R|")][0]
        self.assertEqual(row["status"], "OK", log)
        # each output pixel must hold a code found in the 3 x 3 source pixels around its centre
        wrong = self._py(r"""
import sys
from osgeo import gdal
gdal.UseExceptions()
s, o = gdal.Open(sys.argv[1]), gdal.Open(sys.argv[2])
W, H, w, h = s.RasterXSize, s.RasterYSize, o.RasterXSize, o.RasterYSize
A, V = s.ReadRaster(0, 0, W, H), o.ReadRaster(0, 0, w, h)
print(w, sum(V[y * w + x] not in {A[min(H - 1, 3 * y + j) * W + min(W - 1, 3 * x + i)] for i in range(3) for j in range(3)}
             for y in range(h) for x in range(w)))
""", row["input"], row["output"]).split()
        self.assertEqual(wrong, ["213", "0"])

    def test_images_and_dems_are_still_averaged(self):
        for name in ("gray.tif", "dem_i16.tif", "dem_m9999.tif"):
            with self.subTest(name=name):
                _got, log, _row = self._run(name, "cog", quality_mode="lossless")
                self.assertIn("Resampling: AVERAGE", log)

    def _wrong_overview_codes(self, row):
        """Overview pixels whose code does not occur in the source pixels they stand for."""
        code = r"""
import sys
from osgeo import gdal
gdal.UseExceptions()
s, o = gdal.Open(sys.argv[1]), gdal.Open(sys.argv[2])
b, v = s.GetRasterBand(1), o.GetRasterBand(1).GetOverview(0)
import array
W, H, w, h = s.RasterXSize, s.RasterYSize, v.XSize, v.YSize
A = array.array('d', b.ReadRaster(0, 0, W, H, buf_type=gdal.GDT_Float64))
V = array.array('d', v.ReadRaster(0, 0, w, h, buf_type=gdal.GDT_Float64))
print(sum(V[y * w + x] not in {A[(2 * y + j) * W + 2 * x + i] for i in (0, 1) for j in (0, 1)} for y in range(h) for x in range(w)))
"""
        return int(self._py(code, row["input"], row["output"]))


class TestLooksLikeClasses(unittest.TestCase):
    def test_patches_noise_and_many_values(self):
        import random
        rnd = random.Random(2)
        patches = [bytes(10 * (1 + (x // 12 + y // 12) % 7) for x in range(240)) for y in range(60)]
        self.assertTrue(common.looks_like_classes(patches))
        self.assertTrue(common.looks_like_classes([bytes(240)] * 4))                                    # an empty mask
        self.assertFalse(common.looks_like_classes([bytes(rnd.randrange(31) for _ in range(240))] * 9))  # a dark image
        self.assertFalse(common.looks_like_classes([bytes(range(240))] * 3))                            # a smooth ramp
        self.assertFalse(common.looks_like_classes([]))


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
