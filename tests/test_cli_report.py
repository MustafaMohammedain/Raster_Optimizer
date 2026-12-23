"""Command line: --dry-run and --report."""
import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rasteropt import cli, engine, report  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

MAKE = r"""
import array, math, os, random, sys
from osgeo import gdal
gdal.UseExceptions()
random.seed(1); N = 700
z = [57 + x * .01 + random.gauss(0, .01) for y in range(N) for x in range(N)]
for name, nodata in (('dem', -9999.), ('dem_9999', 9999.)):
    ds = gdal.GetDriverByName('GTiff').Create(os.path.join(sys.argv[1], name + '.tif'), N, N, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((600000, .05, 0, 2600000, 0, -.05))
    ds.GetRasterBand(1).SetNoDataValue(nodata); ds.GetRasterBand(1).SetUnitType('ft')
    ds.GetRasterBand(1).WriteRaster(0, 0, N, N, array.array('f', [nodata if (i // N) % 9 == 0 and random.random() < .3 else v for i, v in enumerate(z)]).tobytes())
    ds = None
open(os.path.join(sys.argv[1], 'broken.tif'), 'wb').write(b'II*\0nothing')
"""


class TestArguments(unittest.TestCase):
    def test_a_run_without_a_report_needs_no_path(self):
        args = cli.build_parser().parse_args(["cog", "a.tif"])
        self.assertIsNone(args.report)
        self.assertFalse(args.dry_run)

    def test_report_path_is_checked_before_the_run(self):
        for bad in ("result.txt", os.path.join("no", "such", "folder", "r.json")):
            with self.assertRaises(SystemExit):
                cli.build_parser().parse_args(["cog", "a.tif", "--report", bad])
        self.assertEqual(cli.build_parser().parse_args(["cog", "a.tif", "--report", "-"]).report, "-")

    def test_an_error_takes_one_line_of_the_csv(self):
        row = report.run_row(dict(input="a.tif", status="first line\nsecond line", elapsed=1))
        self.assertEqual((row["status"], row["error"], row["output"]), ("failed", "first line", None))


class TestReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = engine.find_best_engine()
        if not cls.eng or not cls.eng["info"].get("cog_lerc_deflate"):
            raise unittest.SkipTest("no GDAL with LERC")
        cls.tmp = tempfile.mkdtemp(prefix="ro_report_")
        subprocess.run([cls.eng["python"], "-c", MAKE, cls.tmp], check=True, env=cls.eng.get("env"), timeout=300)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _cli(self, *args):
        return subprocess.run([sys.executable, "-m", "rasteropt", "--cli", *args], cwd=ROOT, capture_output=True,
                              text=True, encoding="utf-8", timeout=300)

    def test_dry_run_says_what_the_run_then_does(self):
        lossless = "ZSTD" if self.eng["info"].get("zstd") else "DEFLATE"
        for mode in ("cog", "compress"):
            out = tempfile.mkdtemp(dir=self.tmp)
            base = [mode, os.path.join(self.tmp, "dem.tif"), os.path.join(self.tmp, "dem_9999.tif"),
                    os.path.join(self.tmp, "broken.tif"), "-c", "LERC_DEFLATE", "--max-z-error", "1cm", "-o", out,
                    "--report", "-"]
            dry = self._cli(*base, "--dry-run")
            self.assertEqual(os.listdir(out), [], "a dry run must not write")
            plan, ran = json.loads(dry.stdout), json.loads(self._cli(*base).stdout)
            self.assertEqual((plan["exit_code"], ran["exit_code"], dry.returncode), (3, 3, 3))
            self.assertEqual([r["status"] for r in plan["files"]], ["would write", "would write", "would fail"])
            self.assertEqual([r["status"] for r in ran["files"]], ["ok", "ok", "failed"])
            for a, b in zip(plan["files"][:2], ran["files"]):
                self.assertEqual((a["output"], a["codec"], a["max_error"]), (b["output"], b["codec"], b["max_error"]))
                self.assertLess(abs(a["output_bytes"] / b["output_bytes"] - 1), 0.15)
                self.assertTrue(b["checked"] and os.path.isfile(b["output"]))
            # NoData 9999 lies above the data: written lossless, and the dry run already says so
            self.assertEqual([r["codec"] for r in ran["files"][:2]], ["LERC_DEFLATE", lossless])
            self.assertAlmostEqual(ran["files"][0]["max_error"], 0.01 / 0.3048)
            self.assertEqual(ran["summary"]["done"], 2)
            self.assertTrue(ran["files"][2]["error"])

    def test_csv_and_skipped_files(self):
        out, path = tempfile.mkdtemp(dir=self.tmp), os.path.join(self.tmp, "r.csv")
        base = ["cog", os.path.join(self.tmp, "dem.tif"), "-c", "DEFLATE", "-o", out, "--if-exists", "skip", "--report", path]
        for want, dry in (("ok", ()), ("skipped", ()), ("skip", ("--dry-run",))):
            res = self._cli(*base, *dry)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("Report: ", res.stdout)
            with open(path, encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual([r["status"] for r in rows], [want])
            self.assertEqual(tuple(rows[0]), report.COLUMNS)


if __name__ == "__main__":
    unittest.main()
