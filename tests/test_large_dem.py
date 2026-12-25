"""Large DEMs and DSMs are read in parts, like large images, with the NoData value in the place of transparency. The COG
must be the one that the plain route gives: crop, mask, GDAL's own overviews.

Runs the real engine subprocess; skipped without GDAL or NumPy.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from rasteropt import engine  # noqa: E402

MAKE = r"""
import sys, json
import numpy as np
from osgeo import gdal, ogr, osr
gdal.UseExceptions(); ogr.UseExceptions()
D, W, H = sys.argv[1], 3089, 2571                       # odd sizes: windows of the overviews start between two pixels
s = osr.SpatialReference(); s.ImportFromEPSG(32640)
yy, xx = np.mgrid[:H, :W]
z = 120 + 30 * np.sin(xx / 97.) + 20 * np.cos(yy / 71.) + np.random.default_rng(5).normal(0, .4, (H, W))
seen = (abs(xx - yy * 1.1 - 100) < 330) & ~((xx // 90 % 7 == 3) & (yy // 60 % 5 == 2))
KINDS = {'Float32': 'f4', 'Float64': 'f8', 'Int16': 'i2', 'UInt16': 'u2'}
def dem(name, kind, nodata, options=('TILED=YES', 'BLOCKXSIZE=256', 'BLOCKYSIZE=256', 'COMPRESS=LZW'), tag=True, levels=()):
    d = gdal.GetDriverByName('GTiff').Create(D + '/' + name, W, H, 1, gdal.GetDataTypeByName(kind), list(options))
    d.SetProjection(s.ExportToWkt()); d.SetGeoTransform((500000, .05, 0, 2600000, 0, -.05))
    b = d.GetRasterBand(1)
    if tag: b.SetNoDataValue(nodata)
    b.SetUnitType('metre'); b.SetScale(2); b.SetOffset(-7); b.SetDescription('height')
    b.WriteArray((np.where(seen, z, nodata) if tag else z).astype(KINDS[kind]))
    b = None
    if levels: d.BuildOverviews('NEAREST', list(levels))        # poor ones: nothing may be taken from them
    d = None
dem('plain.tif', 'Float32', -32767)
dem('levels.tif', 'Float32', -32767, levels=(2, 4, 8))
dem('above.tif', 'Float32', 160)                                # a NoData value among the heights: LERC moves it
dem('nan.tif', 'Float32', float('nan'))
dem('double.tif', 'Float64', -9999.25)
dem('short.tif', 'Int16', -9999)
dem('none.tif', 'UInt16', 0, tag=False)
dem('odd.tif', 'Int16', -9999)
odd = gdal.Open(D + '/odd.tif', 1); odd.GetRasterBand(1).SetNoDataValue(-99999); odd = None     # does not exist in 16 bits
W, z, seen = 4200, np.tile(z, 2)[:, :4200], np.tile(seen, 2)[:, :4200]
dem('rows.tif', 'Float32', -32767, options=('COMPRESS=LZW',))
v = ogr.GetDriverByName('GPKG').CreateDataSource(D + '/two.gpkg'); l = v.CreateLayer('aoi', s, ogr.wkbPolygon)
for pts in (((90.3, 40.2), (1700.4, 60.7), (1650.6, 1300.1), (180.2, 1190.8)), ((1500.3, 1200.2), (3050.4, 1220.7), (3000.6, 2500.1), (1530.2, 2390.8))):
    f = ogr.Feature(l.GetLayerDefn())
    f.SetGeometry(ogr.CreateGeometryFromWkt('POLYGON((' + ','.join('%r %r' % (500000 + x * .05, 2600000 - y * .05) for x, y in pts + pts[:1]) + '))'))
    l.CreateFeature(f)
"""

COMPARE = r"""
import sys, json
import numpy as np
from osgeo import gdal
gdal.UseExceptions()
a, b = (gdal.Open(p) for p in sys.argv[1:3])
p, q = a.GetRasterBand(1), b.GetRasterBand(1)
facts = lambda d, r: [d.RasterXSize, d.RasterYSize, d.GetGeoTransform(), d.GetProjection(), str(r.GetNoDataValue()), r.GetUnitType(),
                      r.GetScale(), r.GetOffset(), r.GetDescription(), r.DataType, r.GetOverviewCount(), d.GetMetadataItem('COMPRESSION', 'IMAGE_STRUCTURE')]
rows, nodata, how = [], p.GetNoDataValue(), sys.argv[3]
hole = lambda v: np.isnan(v) if nodata != nodata else v == np.array([nodata]).astype(v.dtype)[0]
def average(f, h, w):
    # The exact one: with a size that is odd, two results share a pixel. GDAL's COG driver misses that share in one row out
    # of 256, up to 0.6 m on this ground.
    def shares(n, m):
        out, r = np.zeros((m, n)), n / m
        for i in range(m):
            for j in range(int(i * r + 1e-8), min(n, int(np.ceil((i + 1) * r - 1e-8)))):
                out[i, j] = min((i + 1) * r, j + 1) - max(i * r, j)
        return out
    there, down, across = (~hole(f)).astype('f8'), shares(f.shape[0], h), shares(f.shape[1], w).T
    total, share = down @ np.where(there > 0, f, 0).astype('f8') @ across, down @ there @ across
    got = np.full((h, w), nodata, 'f8')
    got[share > 1e-9] = total[share > 1e-9] / share[share > 1e-9]
    return (np.floor(got + .5) if f.dtype.kind in 'iu' else got).astype(f.dtype)
def nearest(f, h, w):
    pick = lambda n, m: np.minimum((.5 + np.arange(m) * (n / m)).astype(int), n - 1)
    return f[pick(f.shape[0], h)][:, pick(f.shape[1], w)]
below = None
for k in range(p.GetOverviewCount() + 1):
    u, v = (r.ReadAsArray() if not k else r.GetOverview(k - 1).ReadAsArray() for r in (p, q))
    if k and how in ('AVERAGE', 'NEAREST'):
        u = (average if how == 'AVERAGE' else nearest)(below, *v.shape)
    below = v
    both = ~hole(u) & ~hole(v)
    rows.append([int((hole(u) != hole(v)).sum()), float(np.abs(u[both].astype('f8') - v[both]).max()), int(both.sum())])
print(json.dumps(dict(facts=facts(a, p) == facts(b, q), names=[facts(a, p), facts(b, q)], rows=rows)))
"""

SAME_FILE = r"""
import sys, json
from osgeo import gdal
gdal.UseExceptions()
from rasteropt import cog_parts, image_clip, pyramid, verify
for m in (cog_parts, image_clip, pyramid, verify): m.gdal = gdal
cog_parts.SIDE = pyramid.WINDOW = 512                   # small, so that whole squares are empty
have, D = gdal.GetDriverByName('COG').GetMetadataItem('DMD_CREATIONOPTIONLIST'), sys.argv[1]
for name in ('plain.tif', 'short.tif'):
    src = gdal.Open(D + '/' + name)
    nodata, w, h, kind = image_clip.heights(src), src.RasterXSize, src.RasterYSize, src.GetRasterBand(1).DataType
    ds, facts = image_clip.clip(src, D + '/two.gpkg', 'aoi', None, (0, 0, w, h), D + '/line.tif', zstd=False,
                                filled=image_clip.Filled(src), nodata=nodata)
    xml, sizes = ds.GetMetadata('xml:VRT')[0], pyramid.level_sizes(w, h, 256)
    files = pyramid.build(xml, w, h, 1, kind, facts['rects'], 256, 'AVERAGE', D + '/level', zstd=False, nodata=nodata)
    view, _helpers = pyramid.attach(xml, files, sizes, 1, gdal.GetDataTypeName(kind), False, '/vsimem/same')
    for codec, more in (('DEFLATE', ['PREDICTOR=%d' % (3 if kind == 6 else 2)]), ('LZW', []), ('ZSTD', []),
                        ('LERC_DEFLATE', ['MAX_Z_ERROR=0.05']), ('LERC_ZSTD', ['MAX_Z_ERROR=0.05'])):
        if '<Value>%s</Value>' % codec not in have:
            continue
        options = ['COMPRESS=' + codec, 'BLOCKSIZE=256', 'BIGTIFF=YES', 'OVERVIEWS=FORCE_USE_EXISTING'] + more
        got = cog_parts.write(D + '/mine.tif', xml, files, 1, gdal.GetDataTypeName(kind), False, facts['rects'], 256, options,
                              nodata=nodata, exact=codec.startswith('LERC'))
        gdal.GetDriverByName('COG').CreateCopy(D + '/gdal.tif', gdal.Open(view), options=options)
        same = open(D + '/mine.tif', 'rb').read() == open(D + '/gdal.tif', 'rb').read()
        print(json.dumps(dict(name=name, codec=codec, same=same, encoded=got['encoded'], empty=got['empty'])))
"""


class LargeDemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        eng = engine.find_best_engine()
        if eng is None:
            raise unittest.SkipTest("No GDAL Python environment on this machine.")
        cls.eng, cls.env = eng, dict(eng.get("env") or os.environ, PYTHONPATH=str(PROJECT_DIR))
        cls.tmp = tempfile.mkdtemp(prefix="ro_large_dem_")
        run = subprocess.run([eng["python"], "-c", MAKE, cls.tmp], capture_output=True, text=True, env=cls.env, timeout=300)
        if run.returncode:
            shutil.rmtree(cls.tmp, ignore_errors=True)
            if "numpy" in run.stderr:
                raise unittest.SkipTest("no NumPy in the engine")
            raise RuntimeError(run.stderr)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def convert(self, name, *options, parts=True, **more):
        out = tempfile.mkdtemp(dir=self.tmp)
        run = subprocess.run(
            [sys.executable, "-m", "rasteropt", "--cli", "cog", os.path.join(self.tmp, name), "-o", out, *options],
            capture_output=True, text=True, cwd=str(PROJECT_DIR), timeout=600,
            env=dict(os.environ, RASTEROPT_PARTS_MIN_MP="0.5" if parts else "1e9", RASTEROPT_MASK_WIN="256", **more))
        self.assertEqual(run.returncode, 0, run.stdout[-3000:] + run.stderr[-3000:])
        made = os.listdir(out)
        self.assertEqual(len(made), 1, made)                    # the COG, and none of the temporary files
        return os.path.join(out, made[0]), run.stdout

    def look(self, a, b, how):
        run = subprocess.run([self.eng["python"], "-c", COMPARE, a, b, how], capture_output=True, text=True, env=self.env, timeout=300)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def check(self, name, *options, off=2e-5, **more):
        plain, _log = self.convert(name, *options, parts=False)
        made, log = self.convert(name, *options, **more)
        got = self.look(plain, made, options[options.index("--resampling") + 1] if "--resampling" in options else "AVERAGE")
        self.assertTrue(got["facts"], got["names"])
        self.assertGreater(len(got["rows"]), 2)
        for level, (holes, largest, count) in enumerate(got["rows"]):
            with self.subTest(name=name, options=options, level=level):
                self.assertEqual(holes, 0)
                self.assertLessEqual(largest, off)
                self.assertGreater(count, 0)
        return log

    def clip(self):
        return "--clip", os.path.join(self.tmp, "two.gpkg")

    def test_same_as_the_plain_route(self):
        for name, options, off in (
                ("plain.tif", ("-c", "DEFLATE"), 2e-5),
                ("levels.tif", ("-c", "DEFLATE"), 2e-5),
                ("nan.tif", ("-c", "DEFLATE"), 2e-5),
                ("double.tif", ("-c", "LZW"), 1e-10),
                ("short.tif", ("-c", "DEFLATE"), 1),            # a value on .5 may be rounded the other way
                ("short.tif", ("-c", "DEFLATE", "--resampling", "CUBIC"), 1),
                ("short.tif", ("-c", "DEFLATE", "--resampling", "NEAREST"), 0),
                ("plain.tif", ("-c", "DEFLATE", "--resampling", "BILINEAR"), 2e-5)):
            log = self.check(name, *options, *self.clip(), off=off)
            self.assertIn("(fast: only the clip line is rewritten)", log, name)
            self.assertIn("Pyramid   : ", log, name)
            self.assertIn(" with image, ", log, name)
            self.assertNotIn("Multi-threaded reading", log)
        self.assertIn("source tiles are empty", self.check("plain.tif", "-c", "DEFLATE"))

    def test_a_clip_gives_a_dem_its_nodata_value(self):
        self.assertIn("only the clip line", self.check("none.tif", "-c", "DEFLATE", *self.clip(), "--clip-mode", "nodata",
                                                       "--clip-nodata", "65535", off=1))

    def test_what_stays_on_the_plain_route(self):
        for name in ("odd.tif", "rows.tif"):                    # an impossible NoData value; stored in rows, not in tiles
            _made, log = self.convert(name, "-c", "DEFLATE", *self.clip())
            self.assertIn("then mask", log)
            self.assertNotIn("Pyramid   : ", log)

    def test_byte_for_byte_the_file_of_gdal(self):
        run = subprocess.run([self.eng["python"], "-c", SAME_FILE, self.tmp], capture_output=True, text=True, env=self.env, timeout=300)
        self.assertEqual(run.returncode, 0, run.stderr)
        rows = [json.loads(line) for line in run.stdout.splitlines() if line.startswith("{")]
        self.assertGreaterEqual(len(rows), 6, run.stdout)
        for row in rows:
            with self.subTest(**row):
                self.assertTrue(row["same"])
                self.assertGreater(row["encoded"], 0)
                self.assertGreater(row["empty"], 0)

    def test_lerc_keeps_nodata(self):
        lerc = ("-c", "LERC_DEFLATE", "--max-z-error", "0.1")
        self.assertNotIn("lossless instead", self.check("plain.tif", *lerc, *self.clip(), off=0.2001))
        # 160 lies among the heights. The first square that moves it ends the attempt, and the raster is written lossless.
        # GDAL also leaves the heights out of an average that are next to 160 in the last digits.
        log = self.check("above.tif", *lerc, *self.clip(), off=1)
        self.assertIn("Writing this raster lossless instead", log)
        self.assertLess(log.index("Writing this raster lossless"), log.index("Writing COG"))


if __name__ == "__main__":
    unittest.main()
