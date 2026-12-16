"""The 4th-band choice (auto / data / alpha) in the GDAL engine, for COG and Compress.

Runs the real engine subprocess; skipped without a GDAL Python that has numpy.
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

from rasteropt import cli, engine  # noqa: E402


class TestFourthBand(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = engine.find_best_engine()
        if cls.eng is None:
            raise unittest.SkipTest("No GDAL Python environment on this machine.")
        cls.tmp = tempfile.mkdtemp(prefix="ro_4b_")
        cls.tagged = os.path.join(cls.tmp, "rgba_tagged.tif")       # band 4 marked alpha, strictly 0/255
        cls.untagged = os.path.join(cls.tmp, "rgb_plus4.tif")       # band 4 not marked, strictly 0/255
        code = r"""
from osgeo import gdal
import numpy
gdal.UseExceptions()
rng = numpy.random.default_rng(3)
N = 512
yy, xx = numpy.mgrid[0:N, 0:N]
band4 = numpy.where((xx < 40) & (yy < 40), 0, 255).astype('uint8')
for path, tag in ((TAGGED, True), (UNTAGGED, False)):
    ds = gdal.GetDriverByName('GTiff').Create(path, N, N, 4, gdal.GDT_Byte)
    for b in range(3):
        ds.GetRasterBand(b + 1).WriteArray(((xx // 3 + yy // 5 + b * 40) % 256 + rng.integers(0, 8, (N, N))).clip(0, 255).astype('uint8'))
    ds.GetRasterBand(4).WriteArray(band4)
    ds.GetRasterBand(4).SetColorInterpretation(gdal.GCI_AlphaBand if tag else gdal.GCI_Undefined)
    ds = None
print('CREATED_OK')
"""
        code = "TAGGED={!r}\nUNTAGGED={!r}\n".format(cls.tagged, cls.untagged) + code
        res = subprocess.run([cls.eng["python"], "-c", code], capture_output=True, text=True,
                             env=dict(cls.eng.get("env") or os.environ), timeout=300)
        if "CREATED_OK" not in res.stdout:
            raise unittest.SkipTest("Engine has no numpy: " + res.stderr[-200:])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(getattr(cls, "tmp", ""), ignore_errors=True)

    def _run(self, src, mode, **cfg):
        out_dir = os.path.join(self.tmp, "o_%d" % time.time_ns())
        os.mkdir(out_dir)
        full = dict(mode=mode, input_files=[src], output_folder=out_dir, if_exists="overwrite",
                    blocksize=512, overviews=False, output_suffix="_o")
        full.update(cfg)
        p = os.path.join(self.tmp, "cfg_%d.json" % time.time_ns())
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(full, fh)
        cmd, env = engine.worker_cmd(self.eng, "--worker", p)
        res = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=600, encoding="utf-8")
        rows = [json.loads(ln[2:]) for ln in res.stdout.splitlines() if ln.startswith("R|")]
        self.assertEqual(len(rows), 1, res.stdout + res.stderr)
        out = os.path.join(out_dir, Path(src).stem + "_o.tif")
        return rows[0], out, res.stdout

    def _info(self, path):
        code = ("from osgeo import gdal\nds = gdal.Open(PATH)\nb = ds.GetRasterBand(1)\n"
                "print('INFO|{}|{}|{}|{}'.format(ds.RasterCount, ds.GetMetadataItem('COMPRESSION', 'IMAGE_STRUCTURE'), "
                "b.GetMaskFlags(), ds.GetRasterBand(ds.RasterCount).GetColorInterpretation()))").replace("PATH", repr(path))
        res = subprocess.run([self.eng["python"], "-c", code], capture_output=True, text=True,
                             env=dict(self.eng.get("env") or os.environ), timeout=120)
        line = [ln for ln in res.stdout.splitlines() if ln.startswith("INFO|")][0].split("|")
        comp = "JPEG" if "JPEG" in line[2] else line[2]            # "YCbCr JPEG" for RGB
        return int(line[1]), comp, int(line[3]), int(line[4])

    def test_auto_follows_the_marking(self):
        row, out, _ = self._run(self.tagged, "cog", auto_route=True)
        self.assertEqual(row["status"], "OK")
        bands, comp, mask_flags, _ci = self._info(out)
        self.assertEqual((bands, comp), (3, "JPEG"))             # binary alpha -> JPEG + internal mask
        self.assertEqual(mask_flags & 2, 2)                        # GMF_PER_DATASET
        row, out, _ = self._run(self.untagged, "cog", auto_route=True)
        self.assertEqual(self._info(out)[:2], (4, "ZSTD"))         # unmarked 4th band is data

    def test_data_keeps_a_marked_alpha_band_lossless(self):
        row, out, log = self._run(self.tagged, "cog", auto_route=True, fourth_band="data")
        self.assertEqual(row["status"], "OK")
        self.assertIn("treated as data", log)
        bands, comp, _mask, last = self._info(out)
        self.assertEqual((bands, comp), (4, "ZSTD"))
        self.assertNotEqual(last, 6)                                # GCI_AlphaBand == 6

    def test_alpha_turns_an_unmarked_band_into_a_mask(self):
        row, out, log = self._run(self.untagged, "cog", auto_route=True, fourth_band="alpha")
        self.assertEqual(row["status"], "OK")
        self.assertIn("treated as transparency", log)
        bands, comp, mask_flags, _ci = self._info(out)
        self.assertEqual((bands, comp), (3, "JPEG"))
        self.assertEqual(mask_flags & 2, 2)

    def test_compress_mode_honours_it(self):
        row, out, _ = self._run(self.tagged, "compress", compression="DEFLATE", fourth_band="data")
        self.assertEqual(row["status"], "OK")
        self.assertEqual(self._info(out)[0], 4)

    def test_cli_flag(self):
        for sub in ("cog", "compress"):
            args = cli.build_parser().parse_args([sub, "x.tif", "--fourth-band", "alpha"]) if hasattr(cli, "build_parser") else None
            if args is not None:
                self.assertEqual(args.fourth_band, "alpha")


if __name__ == "__main__":
    unittest.main()
