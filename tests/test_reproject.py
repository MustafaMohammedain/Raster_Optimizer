"""A new coordinate system and the web tile grid (rasteropt/reproject.py)."""
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rasteropt import engine  # noqa: E402

MAKE = r"""
import array, json, math, os, random, sys
from osgeo import gdal, osr
gdal.UseExceptions(); osr.UseExceptions()
out, N = sys.argv[1], 500
random.seed(2)
def make(name, bands, dtype, code, crs='EPSG:32640', nodata=None, unit=None):
    ds = gdal.GetDriverByName('GTiff').Create(os.path.join(out, name + '.tif'), N, N, len(bands), dtype, ['ALPHA=NO', 'PHOTOMETRIC=RGB'] if len(bands) == 4 else [])
    ds.SetGeoTransform((660000, .5, 0, 2610000, 0, -.5))
    if crs: s = osr.SpatialReference(); s.SetFromUserInput(crs); ds.SetSpatialRef(s)
    for i, v in enumerate(bands):
        b = ds.GetRasterBand(i + 1); b.WriteRaster(0, 0, N, N, array.array(code, v).tobytes())
        if nodata is not None: b.SetNoDataValue(nodata)
        if unit: b.SetUnitType(unit)
px = [(x, y) for y in range(N) for x in range(N)]
dem = [120 + 20 * math.sin(x / 60) + 15 * math.cos(y / 45) for x, y in px]
make('dem', [dem], gdal.GDT_Float32, 'f', 'EPSG:32640+3855')
make('dem_ft', [[z / .3048 for z in dem]], gdal.GDT_Float32, 'f', unit='ft')
make('classes', [[1 + (x // 50 + 3 * (y // 50)) % 7 for x, y in px]], gdal.GDT_Byte, 'B')
make('full', [[(x * 7 + y * 3) % 256 for x, y in px]], gdal.GDT_Byte, 'B')
rgb = [[int(90 + 40 * b + 30 * math.sin(x / 8)) for x, y in px] for b in range(3)]
make('rgb', rgb, gdal.GDT_Byte, 'B')
make('rgbn', rgb + [[(x // 10 * 9) % 200 for x, y in px]], gdal.GDT_Byte, 'B')
make('nocrs', [dem], gdal.GDT_Float32, 'f', None)
s = osr.SpatialReference(); s.ImportFromEPSG(32640); s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
g = [[660040, 2609960], [660200, 2609950], [660190, 2609800], [660050, 2609810], [660040, 2609960]]
json.dump(dict(type='FeatureCollection', crs=dict(type='name', properties=dict(name='EPSG:32640')), features=[dict(type='Feature', properties={},
          geometry=dict(type='Polygon', coordinates=[g]))]), open(os.path.join(out, 'site.geojson'), 'w'))
"""

READ = r"""
import array, json, math, sys
from osgeo import gdal, osr
gdal.UseExceptions(); osr.UseExceptions()
src, ds = gdal.Open(sys.argv[1]), gdal.Open(sys.argv[2])
w, h, n = ds.RasterXSize, ds.RasterYSize, ds.RasterCount
gt, b, srs = ds.GetGeoTransform(), ds.GetRasterBand(1), ds.GetSpatialRef()
read = lambda d, i: array.array('d', d.GetRasterBand(i).ReadRaster(buf_type=gdal.GDT_Float64))
mask = b.GetMaskBand().ReadRaster()
a, s = srs.Clone(), src.GetSpatialRef()
ss = osr.SpatialReference(); ss.ImportFromEPSG(32640)
for r in (a, ss): r.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
a.DemoteTo2D() if hasattr(a, 'DemoteTo2D') else None
t, sg, nb = osr.CoordinateTransformation(a, ss), src.GetGeoTransform(), min(n, src.RasterCount)
S, D = [read(src, i + 1) for i in range(nb)], [read(ds, i + 1) for i in range(nb)]
W, H = src.RasterXSize, src.RasterYSize
err, inside, outside_valid, missing, values = [0] * nb, 0, 0, 0, set()
for i in range(0, w * h, 37):                       # each sampled output pixel, taken back to the source
    x, y, _z = t.TransformPoint(gt[0] + (i % w + .5) * gt[1], gt[3] + (i // w + .5) * gt[5])
    c, r = (x - sg[0]) / sg[1], (y - sg[3]) / sg[5]
    if 2 < c < W - 2 and 2 < r < H - 2:
        inside += 1; missing += not mask[i]
        for k in range(nb): err[k] = max(err[k], abs(D[k][i] - S[k][int(r) * W + int(c)]))
        values.add(D[0][i])
    elif not (-2 < c < W + 2 and -2 < r < H + 2): outside_valid += bool(mask[i])
lat = src.GetSpatialRef()
print(json.dumps(dict(size=[w, h], bands=n, gt=gt, epsg=a.GetAuthorityCode('PROJCS') or a.GetAuthorityCode(None), compound=bool(srs.IsCompound()),
    unit=b.GetUnitType(), nodata=b.GetNoDataValue(), err=err, inside=inside, missing=missing, outside_valid=outside_valid, values=sorted(values)[:20],
    colors=[gdal.GetColorInterpretationName(ds.GetRasterBand(i + 1).GetColorInterpretation()) for i in range(n)],
    scheme=ds.GetMetadata('TILING_SCHEME'), max_error=float(ds.GetMetadataItem('MAX_Z_ERROR', 'IMAGE_STRUCTURE') or 0))))
"""


class TestReproject(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = engine.find_best_engine()
        if not cls.eng or not cls.eng["info"].get("cog_lerc_deflate"):
            raise unittest.SkipTest("no GDAL with LERC")
        cls.tmp = tempfile.mkdtemp(prefix="ro_crs_")
        cls._py(MAKE, cls.tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def _py(cls, code, *args):
        res = subprocess.run([cls.eng["python"], "-c", code, *args], capture_output=True, text=True, env=cls.eng.get("env"), timeout=300)
        if res.returncode:
            raise AssertionError(res.stderr)
        return res.stdout

    def _run(self, name, **kw):
        out = tempfile.mkdtemp(dir=self.tmp)
        cfg = dict(dict(mode="cog", input_files=[os.path.join(self.tmp, name + ".tif")], output_folder=out, output_suffix="",
                        if_exists="overwrite", compression="DEFLATE", blocksize=512, overviews=True, files_at_once="1"), **kw)
        p = os.path.join(self.tmp, "cfg.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)
        cmd, env = engine.worker_cmd(self.eng, "--worker", p)
        log = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env, timeout=300).stdout
        row = [json.loads(ln[2:]) for ln in log.splitlines() if ln.startswith("R|")][0]
        if row["status"] != "OK":
            self.assertEqual(os.listdir(out), [])
            return row["status"], log
        self.assertEqual(len(os.listdir(out)), 1, "temporary files left behind")
        return json.loads(self._py(READ, cfg["input_files"][0], row["output"])), log

    def test_pixels_land_where_they_belong(self):
        for kw in (dict(target_crs="EPSG:4326"), dict(target_crs="32639"), dict(web_tiles=True)):
            for name, limit, bands in (("dem", 1.0, 1), ("classes", 6, 1), ("rgb", 12, 4), ("rgbn", 200, 4)):
                with self.subTest(name=name, **kw):
                    got, log = self._run(name, **kw)
                    self.assertNotIsInstance(got, str)
                    self.assertGreater(got["inside"], 1000)
                    self.assertEqual((got["missing"], got["outside_valid"]), (0, 0), "corners must not look like data")
                    self.assertLessEqual(got["err"][0], limit)
                    self.assertEqual(got["bands"], bands)
                    if name == "classes":
                        self.assertLessEqual(set(got["values"]), set(range(1, 8)))
                    if name == "rgbn":
                        self.assertNotIn("Alpha", got["colors"])        # NIR stays a band; the corners are a mask
                    self.assertNotIn("was lost", log)

    def test_the_web_grid(self):
        got, _log = self._run("rgb", web_tiles=True)
        half = math.pi * 6378137
        zoom = int(got["scheme"]["ZOOM_LEVEL"])
        side = 2 * half / 2 ** zoom
        self.assertAlmostEqual(got["gt"][1] * 256, side, places=6)
        for v in ((got["gt"][0] + half) / side, (half - got["gt"][3]) / side):
            self.assertAlmostEqual(v, round(v), places=4)
        self.assertEqual((got["size"][0] % 256, got["size"][1] % 256, got["epsg"], got["scheme"]["NAME"]), (0, 0, "3857", "GoogleMapsCompatible"))

    def test_heights_keep_their_system_and_unit(self):
        got, _log = self._run("dem", target_crs="EPSG:32639")
        self.assertEqual((got["compound"], got["epsg"], got["unit"]), (True, "32639", "metre"))
        got, _log = self._run("dem_ft", target_crs="EPSG:32639", compression="LERC_DEFLATE", max_z_error=1, max_z_error_unit="cm")
        self.assertEqual(got["unit"], "ft")
        self.assertAlmostEqual(got["max_error"], 0.0328084, places=6)

    def test_with_a_clip_and_a_pixel_size(self):
        got, _log = self._run("dem", target_crs="EPSG:32639", pixel_size_enabled=True, pixel_size=2, clip_enabled=True,
                              clip_path=os.path.join(self.tmp, "site.geojson"), clip_mode="auto")
        self.assertAlmostEqual(got["gt"][1], 2)
        self.assertGreater(got["missing"], 0)                       # clipped away
        self.assertLess(got["size"][0], 125)

    def test_errors(self):
        for name, kw, message in (("nocrs", dict(target_crs="EPSG:4326"), "no coordinate system"), ("dem", dict(target_crs="EPSG:99999999"), "Unknown coordinate system"),
                                  ("full", dict(target_crs="EPSG:4326"), "uses every value")):
            status, _log = self._run(name, **kw)
            self.assertIsInstance(status, str)
            self.assertIn(message, status)


if __name__ == "__main__":
    unittest.main()
