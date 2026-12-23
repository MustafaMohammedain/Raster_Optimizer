"""The LERC max error follows each raster's own height unit (rules, engine, command line, size estimate)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rasteropt import cli, common, engine  # noqa: E402

US_FOOT = 1200 / 3937

MAKE = r"""
import array, math, os, random, sys
from osgeo import gdal, osr
gdal.UseExceptions(); osr.UseExceptions()
out, N = sys.argv[1], 600
random.seed(4)
metres = [57 + x * .004 + math.sin(x / 40) * 4 + math.cos(y / 33) * 3 + random.gauss(0, .02) for y in range(N) for x in range(N)]
# name, coordinate system, unit set on the band, metres in one stored unit, band scale
for name, crs, unit, size, scale in (
        ('metre_crs', 'EPSG:32640+5773', None, 1, None), ('usfoot_crs', 'EPSG:2263+6360', None, 1200 / 3937, None),
        ('foot_band', 'EPSG:32640', 'ft', .3048, None), ('cm_band', 'EPSG:32640', 'cm', .01, None),
        ('unnamed', 'EPSG:32640', None, 1, None), ('scaled', 'EPSG:32640', 'm', .01, .01)):
    srs = osr.SpatialReference(); srs.SetFromUserInput(crs)
    ds = gdal.GetDriverByName('GTiff').Create(os.path.join(out, name + '.tif'), N, N, 1, gdal.GDT_Float32)
    ds.SetSpatialRef(srs); ds.SetGeoTransform((600000, .05, 0, 260000, 0, -.05))
    b = ds.GetRasterBand(1)
    b.WriteRaster(0, 0, N, N, array.array('f', [z / size for z in metres]).tobytes())
    if unit: b.SetUnitType(unit)
    if scale: b.SetScale(scale)
    b = ds = None
# reflectance, 0.02 to 0.5, and a flat DEM (1 m of relief) with and without its unit
for name, values, unit in (('reflectance', [(z - 57) * .02 + .25 for z in metres], None), ('flat_m', [(z - 57) * .06 for z in metres], 'm'),
                           ('flat', [(z - 57) * .06 for z in metres], None)):
    ds = gdal.GetDriverByName('GTiff').Create(os.path.join(out, name + '.tif'), N, N, 1, gdal.GDT_Float32)
    b = ds.GetRasterBand(1)
    b.WriteRaster(0, 0, N, N, array.array('f', [-9999 if i % 7 == 0 else v for i, v in enumerate(values)]).tobytes())
    b.SetNoDataValue(-9999)
    if unit: b.SetUnitType(unit)
    b = ds = None
"""

READ = r"""
import array, json, sys
from osgeo import gdal
gdal.UseExceptions()
ds = [gdal.Open(p) for p in sys.argv[1:3]]
a, b = (array.array('d', d.GetRasterBand(1).ReadRaster(buf_type=gdal.GDT_Float64)) for d in ds)
print(json.dumps(dict(err=max(abs(x - y) for x, y in zip(a, b)), codec=ds[1].GetMetadataItem('COMPRESSION', 'IMAGE_STRUCTURE'),
                      unit=[d.GetRasterBand(1).GetUnitType() for d in ds])))
"""
SIZE = dict(metre_crs=1, usfoot_crs=US_FOOT, foot_band=.3048, cm_band=.01, unnamed=1, scaled=.01)


class TestRules(unittest.TestCase):
    def test_unit_names(self):
        for name, metres in (("metre", 1), ("m", 1), ("US survey foot", US_FOOT), ("US  Survey Feet", US_FOOT),
                             ("ftUS", US_FOOT), ("foot", .3048), ("ft", .3048), ("cm", .01)):
            self.assertEqual(common.metres_per_unit(name), metres, name)
        for name in ("", None, "degC", "dB", "mol"):
            self.assertIsNone(common.metres_per_unit(name), name)

    def test_max_error_text(self):
        for text, want in (("0.01", (0.01, "file")), ("1cm", (1, "cm")), ("0.05 ft", (0.05, "ft")), (0, (0, "file")),
                           (None, (0, "file")), ("", (0, "file")), ("1e-3", (0.001, "file"))):
            self.assertEqual(common.parse_max_error(text), want, text)
        for text in ("-1", "abc", "1 degC", "nan", "inf", "1e999"):
            with self.assertRaises(ValueError, msg=text):
                common.parse_max_error(text)

    def test_conversion(self):
        self.assertAlmostEqual(common.error_in_raster(1, "cm", "US survey foot"), 0.01 / US_FOOT)
        self.assertEqual(common.error_in_raster(1, "cm", "metre"), 0.01)
        self.assertEqual(common.error_in_raster(1, "cm", ""), 0.01)            # unknown: metres, the stricter side
        self.assertAlmostEqual(common.error_in_raster(1, "cm", "m", 0.01), 1)  # stored in centimetres by its scale
        self.assertEqual(common.error_in_raster(0.5, "file", "US survey foot"), 0.5)

    def test_setting(self):
        auto = dict(auto_route=True, quality_mode="lossy")
        self.assertEqual(common.max_error_setting(auto), (1.0, "cm"))
        self.assertEqual(common.max_error_setting(dict(max_z_error=0.02)), (0.02, "file"))    # as before
        self.assertEqual(common.max_error_setting(dict(max_z_error=2, max_z_error_unit="cm")), (2, "cm"))
        self.assertEqual(common.max_error_setting(dict(max_z_error="x")), (0.0, "file"))

    def test_command_line(self):
        args = cli.build_parser().parse_args(["cog", "a.tif", "--max-z-error", "1cm"])
        self.assertEqual(args.max_z_error, (1, "cm"))
        self.assertEqual(cli.build_parser().parse_args(["compress", "a.tif"]).max_z_error, (0, "file"))


class TestHeightUnits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = engine.find_best_engine()
        if not cls.eng or not cls.eng["info"].get("cog_lerc_deflate"):
            raise unittest.SkipTest("no GDAL with LERC")
        cls.tmp = tempfile.mkdtemp(prefix="ro_units_")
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
        return dict(dict(mode=mode, input_files=[os.path.join(self.tmp, name + ".tif")], tiled=True, blocksize=256,
                         output_folder=os.path.join(self.tmp, "out"), output_suffix="_o", if_exists="overwrite",
                         auto_route=False, compression="LERC_DEFLATE", effort="balanced", zlevel=6, overviews=True,
                         files_at_once="1"), **kw)

    def _run(self, name, mode, **kw):
        cfg = self._cfg(name, mode, **kw)
        log = self._worker("--worker", cfg)
        rows = [json.loads(ln[2:]) for ln in log.splitlines() if ln.startswith("R|")]
        self.assertEqual([r["status"] for r in rows], ["OK"], log)
        return json.loads(self._py(READ, cfg["input_files"][0], rows[0]["output"])), log, rows[0]

    def test_one_centimetre_is_one_centimetre_in_every_unit(self):
        for mode in ("cog", "compress"):
            for kw in (dict(max_z_error=1, max_z_error_unit="cm"), dict(auto_route=True, quality_mode="lossy")):
                for name, size in SIZE.items():
                    with self.subTest(mode=mode, raster=name, auto=bool(kw.get("auto_route"))):
                        got, log, _row = self._run(name, mode, **kw)
                        self.assertEqual(got["codec"], "LERC_DEFLATE")
                        self.assertLessEqual(got["err"] * size, 0.01 + 1e-5)
                        self.assertGreater(got["err"] * size, 0.008)        # the whole centimetre is used
                        self.assertEqual(got["unit"][0], got["unit"][1])
                        self.assertIn("metres are assumed" if name == "unnamed" else "height unit:", log)

    def test_auto_route_is_gentle_with_small_values(self):
        for mode in ("cog", "compress"):
            for name, limit in (("reflectance", 0.0001), ("flat", 0.0001), ("flat_m", 0.01)):
                with self.subTest(mode=mode, raster=name):
                    got, log, _row = self._run(name, mode, auto_route=True, quality_mode="lossy")
                    self.assertEqual(got["codec"], "LERC_DEFLATE")
                    self.assertTrue(limit * 0.8 < got["err"] <= limit * 1.001, got["err"])
                    self.assertEqual("probably not elevation" in log, limit == 0.0001)
        got, _log, _row = self._run("reflectance", "cog", max_z_error=1, max_z_error_unit="cm")   # chosen by hand
        self.assertGreater(got["err"], 0.008)

    def test_a_plain_number_stays_in_the_rasters_units(self):
        got, _log, _row = self._run("usfoot_crs", "cog", max_z_error=0.01)
        self.assertLessEqual(got["err"], 0.01 + 1e-5)
        self.assertGreater(got["err"], 0.008)

    def test_estimate_uses_the_same_limit(self):
        for name in ("usfoot_crs", "cm_band"):
            cfg = self._cfg(name, "cog", max_z_error=1, max_z_error_unit="cm")
            out = [ln for ln in self._worker("--estimate", cfg).splitlines() if ln.startswith("@@ESTIMATE@@")][0]
            est = json.loads(out[len("@@ESTIMATE@@"):])["total_est_bytes"]
            _got, _log, row = self._run(name, "cog", max_z_error=1, max_z_error_unit="cm")
            self.assertLess(abs(est / row["final_bytes"] - 1), 0.1, name)

    def test_inspect_reports_the_unit(self):
        p = os.path.join(self.tmp, "ins.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(dict(paths=[os.path.join(self.tmp, n + ".tif") for n in ("usfoot_crs", "unnamed")]), fh)
        cmd, env = engine.worker_cmd(self.eng, "--inspect", p)
        out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env, timeout=300).stdout
        rows = json.loads([ln for ln in out.splitlines() if ln.startswith("@@INSPECT@@")][0][len("@@INSPECT@@"):])
        self.assertEqual([r["unit"] for r in rows], ["US survey foot", None])
        self.assertAlmostEqual(rows[0]["unit_metres"], US_FOOT)
        self.assertIsNone(rows[1]["unit_metres"])


if __name__ == "__main__":
    unittest.main()
