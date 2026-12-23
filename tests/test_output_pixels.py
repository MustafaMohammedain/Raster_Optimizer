"""An output that lost its pixels must never be reported as done.

GDAL cannot store complex, 64-bit integer or Float16 data with LERC: it prints an error, writes zeros and
returns a dataset. The engines refuse those types, and compare sample windows with the source in case
another codec fails the same way.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rasteropt import common, engine  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

MAKE = r"""
import array, math, os, random, sys
from osgeo import gdal
gdal.UseExceptions()
out, N, made = sys.argv[1], 300, []
random.seed(2)
z = [100 + x * .1 + random.gauss(0, 1) for y in range(N) for x in range(N)]
for t in ('Byte', 'UInt16', 'Int32', 'Int64', 'UInt64', 'Float16', 'Float32', 'Float64', 'CInt16', 'CFloat32', 'CFloat64'):
    code = getattr(gdal, 'GDT_' + t, None)
    if code is None: continue
    ds = gdal.GetDriverByName('GTiff').Create(os.path.join(out, t + '.tif'), N, N, 1, code)
    if t[0] == 'C':
        ds.GetRasterBand(1).WriteRaster(0, 0, N, N, array.array('d', [v for p in zip(z, reversed(z)) for v in p]).tobytes(), buf_type=gdal.GDT_CFloat64)
    else:
        ds.GetRasterBand(1).WriteRaster(0, 0, N, N, array.array('d', z).tobytes(), buf_type=gdal.GDT_Float64)
    ds = None; made.append(t)
for name, bits, dtype in (('bits1', 1, gdal.GDT_Byte), ('bits12', 12, gdal.GDT_UInt16)):
    ds = gdal.GetDriverByName('GTiff').Create(os.path.join(out, name + '.tif'), N, N, 1, dtype, ['NBITS=%d' % bits])
    ds.GetRasterBand(1).WriteRaster(0, 0, N, N, array.array('d', [v > 115 if bits == 1 else v for v in z]).tobytes(), buf_type=gdal.GDT_Float64)
    ds = None; made.append(name)
print(' '.join(made))
"""

DIFF = r"""
import array, sys
from osgeo import gdal
gdal.UseExceptions()
ds = [gdal.Open(p) for p in sys.argv[1:3]]
a, b = (array.array('d', d.GetRasterBand(1).ReadRaster(0, 0, d.RasterXSize, d.RasterYSize, buf_type=gdal.GDT_CFloat64)) for d in ds)
print(max(abs(x - y) for x, y in zip(a, b)))
"""

# The engine with its refusal taken out: only the pixel comparison is left to notice the empty file
NO_REFUSAL = r"""
import sys
from rasteropt import cog, compress, worker
cog.lerc_refusal = compress.lerc_refusal = lambda *a: None
sys.exit(worker.run_worker(sys.argv[1]))
"""


LERC_FILES = common.LERC_DTYPES          # bits1 and bits12 are Byte and UInt16, but packed


class TestOutputPixels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = engine.find_best_engine()
        if not cls.eng or not cls.eng["info"].get("cog_lerc_deflate"):
            raise unittest.SkipTest("no GDAL with LERC")
        cls.tmp = tempfile.mkdtemp(prefix="ro_pixels_")
        cls.types = cls._py(MAKE, cls.tmp).split()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def _py(cls, code, *args, **kw):
        env = dict(cls.eng.get("env") or os.environ, PYTHONPATH=str(ROOT))
        res = subprocess.run([cls.eng["python"], "-c", code, *args], capture_output=True, text=True, env=env, timeout=300)
        if res.returncode and not kw.get("may_fail"):
            raise AssertionError(res.stderr)
        return res.stdout

    def _run(self, code=None, **kw):
        out = tempfile.mkdtemp(dir=self.tmp)
        cfg = dict(dict(mode="cog", input_files=[os.path.join(self.tmp, t + ".tif") for t in self.types], tiled=True,
                        output_folder=out, output_suffix="", if_exists="overwrite", overviews=True, blocksize=256,
                        files_at_once="1", keep_lossless_lerc=True), **kw)
        p = os.path.join(self.tmp, "cfg.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)
        if code:
            text = self._py(code, p, may_fail=True)
        else:
            cmd, env = engine.worker_cmd(self.eng, "--worker", p)
            text = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env, timeout=300).stdout
        rows = [json.loads(ln[2:]) for ln in text.splitlines() if ln.startswith("R|")]
        self.assertEqual(len(rows), len(self.types), text)
        return {os.path.basename(r["input"])[:-4]: r for r in rows}, out

    def test_reported_ok_means_equal(self):
        for mode in ("cog", "compress"):
            for codec, error, limit in (("DEFLATE", 0, 0), ("LERC", 0, 0), ("LERC_DEFLATE", 0.01, 0.01), ("AUTO", 0, 0.01)):
                rows, _out = self._run(mode=mode, compression="DEFLATE" if codec == "AUTO" else codec, max_z_error=error,
                                       auto_route=codec == "AUTO", quality_mode="lossy")
                for dtype, r in rows.items():
                    with self.subTest(mode=mode, codec=codec, dtype=dtype):
                        if codec.startswith("LERC") and dtype not in LERC_FILES:
                            self.assertIn("LERC cannot store", r["status"])
                            self.assertFalse(os.path.exists(r["output"]))
                            continue
                        self.assertEqual(r["status"], "OK")
                        self.assertLessEqual(float(self._py(DIFF, r["input"], r["output"])), limit * 1.001)

    def test_the_pixel_check_finds_an_empty_file_on_its_own(self):
        for mode in ("cog", "compress"):
            rows, out = self._run(NO_REFUSAL, mode=mode, compression="LERC", max_z_error=0)
            for dtype, r in rows.items():
                with self.subTest(mode=mode, dtype=dtype):
                    if dtype in LERC_FILES:
                        self.assertEqual(r["status"], "OK")
                    else:
                        self.assertIn("differs from the source", r["status"])
            self.assertEqual(sorted(f[:-4] for f in os.listdir(out)), sorted(t for t in rows if t in LERC_FILES))

    def test_transparent_pixels_are_not_a_difference(self):
        """LERC stores 0 under full transparency; the visible pixels still have to match."""
        code = r"""
import array, sys
from osgeo import gdal
gdal.UseExceptions()
ds = gdal.GetDriverByName('GTiff').Create(sys.argv[1], 300, 300, 4, gdal.GDT_Byte, ['ALPHA=YES', 'PHOTOMETRIC=RGB'])
for i in range(3): ds.GetRasterBand(i + 1).WriteRaster(0, 0, 300, 300, bytes(90 + (x * y) % 100 for y in range(300) for x in range(300)))
ds.GetRasterBand(4).WriteRaster(0, 0, 300, 300, bytes(0 if x < 100 else 255 for y in range(300) for x in range(300)))
"""
        src = os.path.join(self.tmp, "rgba.tif")
        self._py(code, src)
        types, self.types = self.types, ["rgba"]
        try:
            for mode in ("cog", "compress"):
                rows, _out = self._run(mode=mode, compression="LERC_DEFLATE", max_z_error=0)
                self.assertEqual(rows["rgba"]["status"], "OK")
        finally:
            self.types = types

    def test_float16_is_never_routed_to_lerc(self):
        self.assertEqual(common.route_codec("Float16", 1, lossy=True), "ZSTD")
        self.assertEqual(common.route_codec("Float32", 1, lossy=True), "LERC_DEFLATE")

    def test_the_interface_knows_the_same_types(self):
        js = (ROOT / "rasteropt" / "web" / "js" / "01-core.js").read_text(encoding="utf-8")
        listed = re.search(r"const LERC_DTYPES = new Set\(\[(.*?)\]\)", js).group(1)
        self.assertEqual(tuple(re.findall(r"'(\w+)'", listed)), common.LERC_DTYPES)


if __name__ == "__main__":
    unittest.main()
