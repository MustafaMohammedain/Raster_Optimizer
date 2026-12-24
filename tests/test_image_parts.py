"""Large images are read in parts: only the clip line is rewritten, empty tiles are left out, and the pyramid is built
where there is image. The result must be the picture that the plain route (warp, GDAL's own pyramid) gives.

Runs the real engine subprocess; skipped without GDAL.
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
import sys, random
from osgeo import gdal, ogr, osr
gdal.UseExceptions(); ogr.UseExceptions()
D = sys.argv[1]
def srs(e):
    s = osr.SpatialReference(); s.ImportFromEPSG(e); s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER); return s
def image(name, bands, gt, epsg, options, N=2048, mask=False):
    d = gdal.GetDriverByName('GTiff').Create(D + name, N, N, bands, gdal.GDT_Byte, ['TILED=YES', 'BLOCKXSIZE=256',
                                             'BLOCKYSIZE=256', 'PHOTOMETRIC=RGB'] + (['ALPHA=YES'] if bands == 4 else []) + options)
    d.SetProjection(srs(epsg).ExportToWkt()); d.SetGeoTransform(gt)
    rnd = random.Random(4)
    # image along the diagonal only; every other tile is blank, white under full transparency
    for y in range(0, N, 256):
        for x in range(0, N, 256):
            blank = abs(x - y) > 512 and not mask
            for b in (1, 2, 3):
                base = rnd.randrange(40, 200)
                row = b'\xff' * 65536 if blank else bytes((base + (i % 256) // 8 + (i // 256) // 8 + b) % 256 for i in range(65536))
                d.GetRasterBand(b).WriteRaster(x, y, 256, 256, row)
            if bands == 4:
                d.GetRasterBand(4).WriteRaster(x, y, 256, 256, (b'\0' if blank else b'\xff') * 65536)
    if mask:
        gdal.SetConfigOption('GDAL_TIFF_INTERNAL_MASK', 'YES'); d.CreateMaskBand(gdal.GMF_PER_DATASET)
        d.GetRasterBand(1).GetMaskBand().Fill(255); d.GetRasterBand(1).GetMaskBand().WriteRaster(900, 900, 200, 200, b'\0' * 40000)
    d = None
def layer(name, epsg, polygons):
    v = ogr.GetDriverByName('GPKG').CreateDataSource(D + name); l = v.CreateLayer('aoi', srs(epsg), ogr.wkbPolygon)
    for pts in polygons:
        f = ogr.Feature(l.GetLayerDefn())
        f.SetGeometry(ogr.CreateGeometryFromWkt('POLYGON((' + ','.join('%r %r' % p for p in pts + pts[:1]) + '))')); l.CreateFeature(f)
    v = None
utm = (500000, .05, 0, 2600000, 0, -.05)
at = lambda x, y: (utm[0] + x * utm[1], utm[3] + y * utm[5])
image('/rgba.tif', 4, utm, 32640, ['COMPRESS=DEFLATE'])
image('/mask.tif', 3, utm, 32640, ['COMPRESS=DEFLATE'], mask=True)
layer('/two.gpkg', 32640, [[at(100.3, 150.2), at(1300.4, 90.7), at(1250.6, 1400.1), at(180.2, 1290.8)],
                           [at(900.3, 1000.2), at(1950.4, 1020.7), at(1900.6, 1980.1), at(930.2, 1890.8)]])
deg = (56.32, 2e-5, 0, 21.99, 0, -2e-5)                                 # 4 km wide: straight UTM edges are curves here
image('/deg.tif', 4, deg, 4326, ['COMPRESS=DEFLATE'])
ct = osr.CoordinateTransformation(srs(4326), srs(32640))
layer('/far.gpkg', 32640, [[ct.TransformPoint(deg[0] + x * deg[1], deg[3] + y * deg[5])[:2]
                            for x, y in ((90, 120), (1900, 200), (1850, 1930), (130, 1800))]])
"""

READ = r"""
import sys, json
from osgeo import gdal
gdal.UseExceptions()
def look(ds, level):
    bands = [ds.GetRasterBand(i) for i in (1, 2, 3)]
    if level: bands = [b.GetOverview(level - 1) for b in bands]
    mask = bands[0].GetMaskBand().ReadRaster()
    return bands[0].XSize, bands[0].YSize, mask, [b.ReadRaster() for b in bands]
a, b = gdal.Open(sys.argv[1]), gdal.Open(sys.argv[2])
out = dict(grid=a.GetGeoTransform() == b.GetGeoTransform(), levels=[a.GetRasterBand(1).GetOverviewCount(),
           b.GetRasterBand(1).GetOverviewCount()], mask_levels=b.GetRasterBand(1).GetMaskBand().GetOverviewCount(), rows=[])
for level in range(out['levels'][0] + 1):
    (w, h, ma, ca), (w2, h2, mb, cb) = look(a, level), look(b, level)
    seen = [i for i in range(len(ma)) if ma[i] and mb[i]] if (w, h) == (w2, h2) else []
    out['rows'].append(dict(size=(w, h) == (w2, h2), seen=len(seen), mask=sum(1 for p, q in zip(ma, mb) if bool(p) != bool(q)),
                            colour=sum(sum(1 for i in seen if p[i] != q[i]) for p, q in zip(ca, cb)),
                            far=sum(sum(1 for i in seen if abs(p[i] - q[i]) > 24) for p, q in zip(ca, cb))))
out['gdal'] = int(gdal.VersionInfo())
print(json.dumps(out))
"""

SAME_FILE = r"""
import sys, json
from osgeo import gdal
gdal.UseExceptions()
from rasteropt import cog_parts, image_clip, pyramid
cog_parts.gdal = image_clip.gdal = pyramid.gdal = gdal
cog_parts.SIDE = pyramid.WINDOW = 512                   # small, so that whole squares are empty
have = gdal.GetDriverByName('COG').GetMetadataItem('DMD_CREATIONOPTIONLIST')
for source, clip in (('rgba.tif', 'two.gpkg'), ('deg.tif', None)):
    src = gdal.Open(sys.argv[1] + '/' + source)
    w, h, n = src.RasterXSize, src.RasterYSize, src.RasterCount
    ds, facts = image_clip.clip(src, clip and sys.argv[1] + '/' + clip, 'aoi', None, (0, 0, w, h), sys.argv[2] + '/line.tif',
                                zstd=False, filled=image_clip.Filled(src))
    xml = ds.GetMetadata('xml:VRT')[0]
    for size, codec, more in ((512, 'JPEG', ['QUALITY=80']), (256, 'WEBP', []), (512, 'DEFLATE', ['PREDICTOR=2']), (1024, 'ZSTD', [])):
        if '<Value>%s</Value>' % codec not in have:
            continue
        files = pyramid.build(xml, w, h, n, 1, facts['rects'], size, 'LANCZOS', sys.argv[2] + '/level', zstd=False)
        view, _ = pyramid.attach(xml, files, pyramid.level_sizes(w, h, size), n, 'Byte', codec == 'JPEG', '/vsimem/' + codec + source)
        options = ['COMPRESS=' + codec, 'BLOCKSIZE=%d' % size, 'BIGTIFF=YES', 'OVERVIEWS=FORCE_USE_EXISTING'] + more
        a, b = sys.argv[2] + '/a.tif', sys.argv[2] + '/b.tif'
        gdal.GetDriverByName('COG').CreateCopy(a, gdal.Open(view), options=options)
        got = cog_parts.write(b, xml, files, n, 'Byte', codec == 'JPEG', facts['rects'], size, options, threads=3)
        print(json.dumps(dict(source=source, codec=codec, same=open(a, 'rb').read() == open(b, 'rb').read(), empty=got['empty'])))
"""

READ_ONCE = r"""
import sys, json, os
import numpy as np
from osgeo import gdal
gdal.UseExceptions()
from rasteropt import cog_parts, image_clip, pyramid
cog_parts.gdal = image_clip.gdal = pyramid.gdal = gdal
folder, have = sys.argv[1], gdal.GetDriverByName('COG').GetMetadataItem('DMD_CREATIONOPTIONLIST')
w, h = 8193, 2101                                               # a last square of one pixel, under no window of level 1
yy, xx = np.mgrid[:h, :w]
seen = (xx * .9 + yy > 900) & (abs(xx - 4100) > 90) | (xx > 8150)
image = np.stack([(xx * 3 + yy * k) % 211 + 20 for k in (1, 2, 5)] + [np.full((h, w), 255)]).astype('u1') * seen
ds = gdal.GetDriverByName('GTiff').Create(folder + '/s.tif', w, h, 4, 1, ['TILED=YES', 'COMPRESS=DEFLATE', 'SPARSE_OK=TRUE', 'ALPHA=YES'])
ds.SetGeoTransform((0, 1, 0, 0, 0, -1))
ds.WriteArray(image)
ds = None
src = gdal.Open(folder + '/s.tif')
ds, facts = image_clip.clip(src, None, 'aoi', None, (0, 0, w, h), folder + '/line.tif', zstd=False, filled=image_clip.Filled(src))
xml, rects = ds.GetMetadata('xml:VRT')[0], facts['rects']

class Full:                                                     # a drive with no space left after the first squares
    def __init__(self, file): self.file, self.left = file, 2
    def write(self, data):
        self.left -= 1
        if self.left < 0: raise OSError('No space left on device')
        self.file.write(data)
    def close(self): self.file.close()

for size, codec, more in ((512, 'JPEG', ['QUALITY=80']), (1024, 'DEFLATE', ['PREDICTOR=2']), (4096, 'LZW', []), (256, 'WEBP', [])):
    if '<Value>%s</Value>' % codec not in have:
        continue
    jpeg, options = codec == 'JPEG', ['COMPRESS=' + codec, 'BLOCKSIZE=%d' % size, 'BIGTIFF=YES', 'OVERVIEWS=FORCE_USE_EXISTING'] + more
    build = lambda seen=None: pyramid.build(xml, w, h, 4, 1, rects, size, 'LANCZOS', folder + '/level', zstd=False, on_off=jpeg, seen=seen)
    write = lambda name, files, ready=None: cog_parts.write(folder + name, xml, files, 4, 'Byte', jpeg, rects, size, options, threads=3, ready=ready)
    levels = build()
    write('/twice.tif', levels)
    twice = open(folder + '/twice.tif', 'rb').read()
    if codec == 'DEFLATE' and int(gdal.VersionInfo()) >= 3130000:       # 8193 px: a window that GDAL rounds past the edge
        gdal.GetDriverByName('COG').CreateCopy(folder + '/gdal.tif', gdal.GetDriverByName('MEM').CreateCopy('', src),
                                               options=options[:2] + ['OVERVIEW_RESAMPLING=LANCZOS'])
        a, b = (gdal.Open(folder + name) for name in ('/gdal.tif', '/twice.tif'))
        n = a.GetRasterBand(1).GetOverviewCount()
        same = n == b.GetRasterBand(1).GetOverviewCount()               # numbers may be rounded one step the other way
        for i, k in [(i, k) for i in (1, 2, 3, 4) for k in range(n)]:
            off = abs(a.GetRasterBand(i).GetOverview(k).ReadAsArray().astype(int) - b.GetRasterBand(i).GetOverview(k).ReadAsArray())
            same = same and bool(off.max() <= 1 and (off > 0).mean() < 0.0001)
        print(json.dumps(dict(case='as GDAL', same=same, left=False, levels=n)))
    for case in ('good', 'damaged', 'full', 'other options')[:4 if jpeg else 1]:
        given = options[:2] + ['QUALITY=60'] if case == 'other options' else options
        ready = cog_parts.Ready(folder + '/tiles', xml, 4, 'Byte', jpeg, rects, size, given)
        if case == 'full':
            ready.file = Full(ready.file)
        levels = build(ready.take)
        ready.done()
        if case == 'damaged':
            with open(folder + '/tiles', 'r+b') as f:
                f.truncate(ready.end // 2)
        got = write('/once.tif', levels, ready)
        kept = os.path.exists(folder + '/tiles')
        ready.remove()
        print(json.dumps(dict(codec=codec, size=size, case=case, same=open(folder + '/once.tif', 'rb').read() == twice, squares=got['squares'],
                              again=got['again'], index=len(ready.index), kept=kept, problem=ready.problem, left=os.path.exists(folder + '/tiles'))))
"""

OVERVIEWS = r"""
import sys, json, os
import numpy as np
from osgeo import gdal, ogr
gdal.UseExceptions()
from rasteropt import image_clip, pyramid
image_clip.gdal = pyramid.gdal = gdal
folder, side = sys.argv[1], 4097
yy, xx = np.mgrid[:side, :side]
noise = np.random.default_rng(3).normal(0, 14, (side, side))
image = np.stack([(110 + 30 * np.sin(xx / 37.0) + noise + k).clip(60, 235) for k in (15, 8, -20)]).astype('u1')
seen = (xx * .93 + yy * .37 > 900) & ~((abs(xx - 2600 - .4 * (yy - 1900)) < 330) & (abs(yy - 1900 + .3 * (xx - 2600)) < 210))
image *= seen
def source(name, overviews):
    ds = gdal.GetDriverByName('GTiff').Create(name, side, side, 4, 1, ['TILED=YES', 'COMPRESS=DEFLATE', 'ALPHA=YES', 'PHOTOMETRIC=RGB'])
    ds.SetGeoTransform((0, 1, 0, 0, 0, -1))
    ds.WriteArray(np.concatenate([image, (seen * 255).astype('u1')[None]]))
    ds = None
    if overviews:
        gdal.Open(name, gdal.GA_Update).BuildOverviews('AVERAGE', [2, 4, 8])
corners = [(1500, 90), (3900, 700), (3300, 3950), (1200, 3600), (1500, 90)]
polygon = 'POLYGON((' + ','.join('%d %d' % (x, -y) for x, y in corners) + '))'
out = {}
for flat in (1, 10 ** 9):
    image_clip.FLAT, image_clip.ROOT = flat, 8                   # grouped, and all parts in one list
    levels = {}
    for overviews in (False, True):                             # GDAL reads a source with overviews in another way
        name = folder + '/own%d.tif' % overviews
        source(name, overviews)
        src = gdal.Open(name)
        clip = folder + '/line.gpkg'
        if not os.path.exists(clip):
            v = gdal.GetDriverByName('GPKG').Create(clip, 0, 0, 0, gdal.GDT_Unknown)
            layer = v.CreateLayer('clip', src.GetSpatialRef(), ogr.wkbPolygon)
            f = ogr.Feature(layer.GetLayerDefn())
            f.SetGeometry(ogr.CreateGeometryFromWkt(polygon))
            layer.CreateFeature(f)
            f = layer = v = None
        ds, facts = image_clip.clip(src, clip, 'clip', None, (1200, 90, 3900, 3950), folder + '/cut.tif', zstd=False)
        w, h = ds.RasterXSize, ds.RasterYSize
        files = pyramid.build(ds.GetMetadata('xml:VRT')[0], w, h, 4, 1, facts['rects'], 256, 'LANCZOS', folder + '/v', zstd=False)
        levels[overviews] = [gdal.Open(f).ReadAsArray() for f in files]
    out['same with and without overviews %d' % flat] = all((a == b).all() for a, b in zip(levels[False], levels[True]))
    checked = levels[True] if flat == 1 else checked + levels[True]
shape = ogr.CreateGeometryFromWkt(polygon)
stray = dark = edge = 0
for a in checked:
    size = w / a.shape[2]
    m = gdal.GetDriverByName('MEM').Create('', a.shape[2], a.shape[1], 1)
    m.SetGeoTransform((1200, w / a.shape[2], 0, -90, 0, -h / a.shape[1]))
    grown = image_clip._vector_of(shape.Buffer(3 * size), '')
    gdal.Rasterize(m, grown, options=gdal.RasterizeOptions(burnValues=[1], layers=['clip'], allTouched=True))
    visible = a[3] > 0
    stray += int((visible & (m.ReadAsArray() == 0)).sum())
    inner = visible.copy()
    for shift in (1, -1):
        for axis in (0, 1):
            inner &= np.roll(visible, shift, axis)
    edge += int((visible & ~inner).sum())
    dark += int((a[0][visible & ~inner] < 40).sum())
out.update(stray=stray, dark=dark, edge=edge)
if int(gdal.VersionInfo()) >= 3130000:                          # older ones make dark edges themselves
    gdal.GetDriverByName('COG').CreateCopy(folder + '/gdal.tif', gdal.GetDriverByName('MEM').CreateCopy('', ds),
                                           options=['COMPRESS=DEFLATE', 'BLOCKSIZE=256', 'OVERVIEW_RESAMPLING=LANCZOS'])
    theirs = gdal.Open(folder + '/gdal.tif')
    out['as GDAL makes them'] = all((np.stack([theirs.GetRasterBand(b).GetOverview(k).ReadAsArray() for b in (1, 2, 3, 4)]) == a).all()
                                    for k, a in enumerate(levels[True]))
print(json.dumps(out))
"""

DARK = r"""
import sys
import numpy as np
from osgeo import gdal
gdal.UseExceptions()
ds = gdal.Open(sys.argv[1])
dark = edge = 0
for k in range(ds.GetRasterBand(1).GetOverviewCount()):
    band = ds.GetRasterBand(1).GetOverview(k)
    visible, red = band.GetMaskBand().ReadAsArray() > 0, band.ReadAsArray()
    inner = visible.copy()
    for shift in (1, -1):
        for axis in (0, 1):
            inner &= np.roll(visible, shift, axis)
    edge += int((visible & ~inner).sum())
    dark += int((red[visible & ~inner] < 40).sum())
print(dark, edge)
"""


class ImagePartsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = engine.find_best_engine()
        if cls.eng is None:
            raise unittest.SkipTest("No GDAL Python environment on this machine.")
        cls.env = dict(cls.eng.get("env") or os.environ)
        cls.tmp = tempfile.mkdtemp(prefix="ro_parts_")
        subprocess.run([cls.eng["python"], "-c", MAKE, cls.tmp], check=True, env=cls.env, timeout=300)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def convert(self, source, *args, plain=False):
        """Returns (output, log). ``plain``: the route without parts, to compare with."""
        out = tempfile.mkdtemp(dir=self.tmp)
        env = dict(os.environ, RASTEROPT_FAST_CLIP="0" if plain else "1", RASTEROPT_MASK_WIN="256",
                   RASTEROPT_PARTS_MIN_MP="1e9" if plain else "0")
        run = subprocess.run([sys.executable, "-m", "rasteropt", "--cli", "cog", os.path.join(self.tmp, source), "-o", out, *args],
                             capture_output=True, text=True, cwd=str(PROJECT_DIR), env=env, timeout=300)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        files = os.listdir(out)
        self.assertEqual(len(files), 1, files)                          # no temporary file is left behind
        return os.path.join(out, files[0]), run.stdout

    def compare(self, a, b):
        run = subprocess.run([self.eng["python"], "-c", READ, a, b], capture_output=True, text=True, env=self.env, timeout=300)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout.strip().splitlines()[-1])

    def assert_same_picture(self, source, *args, edge=0):
        plain, log = self.convert(source, *args, plain=True)
        self.assertNotIn("Pyramid   :", log)
        parts, log = self.convert(source, *args)
        self.assertIn("Pyramid   : ", log)
        self.assertRegex(log, r"Tiles     : [\d,]+ with image, [\d,]+ empty ones copied")
        self.assertNotIn("left to GDAL", log)
        got = self.compare(plain, parts)
        self.assertTrue(got["grid"])
        self.assertEqual(got["levels"][0], got["levels"][1])
        self.assertEqual(got["mask_levels"], got["levels"][1])
        full = got["rows"][0]
        self.assertGreater(full["seen"], 100000)
        self.assertLessEqual(full["mask"], edge)
        self.assertEqual(full["colour"], 0)
        for row in got["rows"][1:3]:
            self.assertTrue(row["size"])
            # the same overviews as GDAL's, except that before 3.13 GDAL makes a dark edge that is one pixel too wide
            new = got["gdal"] >= 3130000
            self.assertLess(row["mask"], row["seen"] * (0.0005 if new else 0.03), got)
            self.assertLess(row["far"], row["seen"] * (0.0005 if new else 0.04), got)
        return log

    def test_clip_gives_the_same_picture(self):
        log = self.assert_same_picture("rgba.tif", "-c", "DEFLATE", "--clip", os.path.join(self.tmp, "two.gpkg"))
        self.assertIn("only the clip line is rewritten", log)
        self.assertNotIn("standard warp", log)

    def test_clip_to_jpeg_keeps_the_transparency_in_every_level(self):
        self.assert_same_picture("rgba.tif", "-c", "JPEG", "--clip", os.path.join(self.tmp, "two.gpkg"))

    def test_clip_layer_in_another_crs_follows_the_curve(self):
        # 1.8e6 visible pixels; a handful lie exactly on the clip line
        self.assert_same_picture("deg.tif", "-c", "DEFLATE", "--clip", os.path.join(self.tmp, "far.gpkg"), edge=20)

    def test_empty_tiles_are_skipped_without_a_clip(self):
        log = self.assert_same_picture("rgba.tif", "-c", "JPEG")
        self.assertRegex(log, r"Empty     : 4\d\.\d% of the image is empty and skipped")

    def test_the_file_is_the_one_gdal_writes(self):
        """cog_parts.py puts the COG together itself: every byte must be what the COG driver writes."""
        run = subprocess.run([self.eng["python"], "-c", SAME_FILE, self.tmp, tempfile.mkdtemp(dir=self.tmp)], capture_output=True,
                             text=True, env=dict(self.env, PYTHONPATH=str(PROJECT_DIR), RASTEROPT_MASK_WIN="256"), timeout=300)
        self.assertEqual(run.returncode, 0, run.stderr)
        rows = [json.loads(line) for line in run.stdout.splitlines() if line.startswith("{")]
        self.assertGreaterEqual(len(rows), 6, run.stdout)
        for row in rows:
            with self.subTest(**row):
                self.assertTrue(row["same"])
                if row["source"] == "rgba.tif" and row["codec"] != "ZSTD":      # its tiles are the largest
                    self.assertGreater(row["empty"], 0)

    def test_reading_once_gives_the_same_file(self):
        """The full-size tiles are encoded while the overviews are made (cog_parts.Ready). Every byte stays the same, and
        whatever goes wrong with the tiles kept aside only means that the source is read again."""
        run = subprocess.run([self.eng["python"], "-c", READ_ONCE, tempfile.mkdtemp(dir=self.tmp)], capture_output=True, text=True,
                             env=dict(self.env, PYTHONPATH=str(PROJECT_DIR)), timeout=300)
        self.assertEqual(run.returncode, 0, run.stderr)
        rows = [json.loads(line) for line in run.stdout.splitlines() if line.startswith("{")]
        self.assertGreaterEqual(len(rows), 6, run.stdout)
        for row in rows:
            with self.subTest(**row):
                self.assertTrue(row["same"])
                self.assertFalse(row["left"])
                if row["case"] == "good":
                    self.assertIsNone(row["problem"])
                    self.assertGreater(row["index"], 0)
                    self.assertLessEqual(row["again"], 3)               # the squares of one pixel at the right edge
                elif row["case"] == "damaged":
                    self.assertGreater(row["again"], 0)
                elif row["case"] == "full":
                    self.assertIn("No space left", row["problem"])
                    self.assertEqual((row["index"], row["kept"]), (0, False))   # its space is free again at once

    def test_when_the_source_is_read_once(self):
        clip = ("--clip", os.path.join(self.tmp, "two.gpkg"))
        _made, log = self.convert("rgba.tif", "-c", "JPEG", *clip)
        self.assertRegex(log, r"Reading   : once, the finished tiles \(about [\d.]+ [GM]B\) wait in the temporary folder")
        self.assertRegex(log, r"Pyramid   : .* MB temporary and [\d.]+ MB of finished tiles")
        code = ("import json, sys\nfrom osgeo import gdal\ngdal.UseExceptions()\n"
                "from rasteropt import cog_helpers, cog_parts, image_clip, parts_size, pyramid\n"
                "for m in (cog_parts, image_clip, parts_size, pyramid): m.gdal = gdal\n"
                "h = cog_helpers.HelperMixin(); h._zstd_available = lambda: False\nds = gdal.Open(sys.argv[1])\n"
                "real, large, small = parts_size.measure, sys.argv[1], sys.argv[1] + '.small'\nopen(small, 'w').close()\n"
                "def ask(free, kind='fixed', codec='JPEG', source=large):\n"
                "    parts_size.measure = lambda *a, **k: dict(bytes=1000 << 20, empty_bytes=0, temp_bytes=300 << 20, ready_bytes=700 << 20)\n"
                "    h._free_disk_mb, cog_helpers.drive_kind, said = (lambda f: free), (lambda f: kind), []\n"
                "    parts, note = dict(rects=[]), type('N', (), dict(pushInfo=lambda s, t: said.append(t)))()\n"
                "    h._check_space(ds, parts, [], codec, 512, False, source, sys.argv[2], sys.argv[2], note)\n"
                "    return bool(parts.get('once')), sum('Reading' in s for s in said)\n"
                "print(json.dumps(dict(room=ask(9000), tight=ask(2000), unknown=ask(None), network=ask(9000, 'network'), "
                "lossless=ask(9000, codec='LZW', source=small))))")
        run = subprocess.run([self.eng["python"], "-c", code, os.path.join(self.tmp, "rgba.tif"), self.tmp], capture_output=True, text=True,
                             env=dict(self.env, PYTHONPATH=str(PROJECT_DIR)), timeout=300)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout.strip().splitlines()[-1]), dict(
            room=[True, 1], tight=[False, 1], unknown=[False, 1], network=[False, 0], lossless=[False, 0]))

    def test_overviews_at_the_edges(self):
        """No black dashes next to the clip line and no black edge, also when the source has overviews of its own."""
        folder = tempfile.mkdtemp(dir=self.tmp)
        run = subprocess.run([self.eng["python"], "-c", OVERVIEWS, folder], capture_output=True, text=True,
                             env=dict(self.env, PYTHONPATH=str(PROJECT_DIR), RASTEROPT_MASK_WIN="256"), timeout=300)
        self.assertEqual(run.returncode, 0, run.stderr)
        got = json.loads(run.stdout.strip().splitlines()[-1])
        self.assertGreater(got["edge"], 5000)
        self.assertEqual(got["stray"], 0, "opaque pixels outside the clip")
        self.assertLess(got["dark"], got["edge"] * 0.005, "dark pixels along the edge")
        for name, value in got.items():
            if isinstance(value, bool):
                self.assertTrue(value, name)
        if "as GDAL makes them" not in got:
            return                                              # before 3.13, GDAL itself makes dark edges in JPEG overviews
        # a small one, which the COG driver writes: its temporary overviews must not be uncompressed
        made, log = self.convert(os.path.join(folder, "own0.tif"), "-c", "JPEG", "--clip", os.path.join(folder, "line.gpkg"), plain=True)
        self.assertIn("LZW (transparency mask)", log)
        run = subprocess.run([self.eng["python"], "-c", DARK, made], capture_output=True, text=True, env=self.env, timeout=120)
        dark, edge = map(int, run.stdout.split())
        self.assertLess(dark, edge * 0.005)

    def test_size_and_space_are_known_before_the_long_steps(self):
        clip = ("--clip", os.path.join(self.tmp, "two.gpkg"))
        made, log = self.convert("rgba.tif", "-c", "DEFLATE", *clip)
        self.assertRegex(log, r"Space     : the output takes about [\d.]+ [GM]B \([\d.]+ [GM]B of it empty tiles\)")
        self.assertLess(log.index("Space     : "), log.index("Pyramid   : "))
        code = ("import json, sys\nfrom osgeo import gdal\ngdal.UseExceptions()\n"
                "from rasteropt import cog_clip, cog_parts, estimator, image_clip, parts_size, pyramid, verify, prepare, cog_plan, cog_helpers\n"
                "for m in (cog_clip, cog_parts, estimator, image_clip, parts_size, pyramid, verify, prepare, cog_plan, cog_helpers): m.gdal = gdal\n"
                "cog_clip.ClipMixin.PARTS_MIN_MP = 0\n"
                "print(json.dumps(estimator.estimate_raster(sys.argv[1], dict(mode='cog', compression='DEFLATE', clip_enabled=True, "
                "clip_path=sys.argv[2]))))")
        run = subprocess.run([self.eng["python"], "-c", code, os.path.join(self.tmp, "rgba.tif"), clip[1]], capture_output=True, text=True,
                             env=dict(self.env, PYTHONPATH=str(PROJECT_DIR)), timeout=300)
        self.assertEqual(run.returncode, 0, run.stderr)
        got = json.loads(run.stdout.strip().splitlines()[-1])
        real = os.path.getsize(made)
        self.assertLess(abs(got["est_bytes"] - real), real * 0.25, (got, real))     # 5 % on a real one
        self.assertGreater(got["temp_bytes"], 0)

    def test_a_full_drive_stops_the_run_early(self):
        code = ("from rasteropt import cog_helpers\nfrom rasteropt.cog_base import COGError\nimport sys\n"
                "from osgeo import gdal\ngdal.UseExceptions()\n"
                "from rasteropt import cog_parts, image_clip, parts_size, pyramid\n"
                "for m in (cog_parts, image_clip, parts_size, pyramid): m.gdal = gdal\n"
                "h = cog_helpers.HelperMixin(); h._free_disk_mb = lambda f: 0.1; h._zstd_available = lambda: False\n"
                "said = []; note = type('N', (), dict(pushInfo=lambda s, t: said.append(t)))()\nds = gdal.Open(sys.argv[1])\n"
                "rects = [(0, 0, ds.RasterXSize, ds.RasterYSize)]\n"
                "try: h._check_space(ds, dict(rects=rects), ['COMPRESS=DEFLATE', 'BLOCKSIZE=512'], 'DEFLATE', 512, False, sys.argv[1], sys.argv[2], sys.argv[2], note)\n"
                "except COGError as exc: print('stopped:', exc)")
        run = subprocess.run([self.eng["python"], "-c", code, os.path.join(self.tmp, "rgba.tif"), self.tmp], capture_output=True, text=True,
                             env=dict(self.env, PYTHONPATH=str(PROJECT_DIR)), timeout=300)
        self.assertIn("stopped: Not enough free space in", run.stdout, run.stderr)

    def test_empty_tiles_left_out(self):
        clip = ("--clip", os.path.join(self.tmp, "two.gpkg"))
        full, _log = self.convert("rgba.tif", "-c", "JPEG", *clip)
        sparse, log = self.convert("rgba.tif", "-c", "JPEG", "--sparse", *clip)
        self.assertIn("empty ones left out", log)
        self.assertLess(os.path.getsize(sparse), os.path.getsize(full))
        got = self.compare(full, sparse)
        self.assertEqual([(r["mask"], r["colour"]) for r in got["rows"]], [(0, 0)] * len(got["rows"]))

    def test_many_parts_are_grouped(self):
        """GDAL goes through all parts of a virtual raster for every tile, so there must not be thousands in one list."""
        code = ("import sys\nfrom osgeo import gdal\ngdal.UseExceptions()\nfrom rasteropt import image_clip\nimage_clip.gdal = gdal\n"
                "image_clip.ROOT, image_clip.FLAT = 2, 1\nsrc = gdal.Open(sys.argv[1])\n"
                "ds, facts = image_clip.clip(src, sys.argv[2], sys.argv[3], None, (0, 0, src.RasterXSize, src.RasterYSize), sys.argv[4], zstd=False)\n"
                "flat, _ = (setattr(image_clip, 'FLAT', 10**9), image_clip.clip(src, sys.argv[2], sys.argv[3], None, "
                "(0, 0, src.RasterXSize, src.RasterYSize), sys.argv[5], zstd=False))[1]\n"
                "n = lambda d: d.GetMetadata('xml:VRT')[0].count('<SourceBand>1</SourceBand>')\n"
                "assert n(ds) < n(flat), (n(ds), n(flat))\nassert ds.ReadRaster() == flat.ReadRaster()\nprint('same', n(ds), n(flat))")
        out = tempfile.mkdtemp(dir=self.tmp)
        run = subprocess.run([self.eng["python"], "-c", code, os.path.join(self.tmp, "rgba.tif"), os.path.join(self.tmp, "two.gpkg"),
                              "aoi", os.path.join(out, "a.tif"), os.path.join(out, "b.tif")], capture_output=True, text=True,
                             env=dict(self.env, PYTHONPATH=str(PROJECT_DIR), RASTEROPT_MASK_WIN="256"), timeout=300)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("same", run.stdout)

    def test_clip_keeps_holes_of_an_internal_mask(self):
        out, log = self.convert("mask.tif", "-c", "DEFLATE", "--clip", os.path.join(self.tmp, "two.gpkg"))
        self.assertIn("only the clip line is rewritten", log)
        code = ("import sys\nfrom osgeo import gdal\nd = gdal.Open(sys.argv[1]); s = gdal.Open(sys.argv[2])\n"
                "g, t = d.GetGeoTransform(), s.GetGeoTransform()\nm = d.GetRasterBand(1).GetMaskBand()\n"
                "at = lambda x, y: m.ReadRaster(round((t[0] + x * t[1] - g[0]) / g[1]), round((t[3] + y * t[5] - g[3]) / g[5]), 1, 1)[0]\n"
                "print(at(1000, 1000), at(700, 700))")
        run = subprocess.run([self.eng["python"], "-c", code, out, os.path.join(self.tmp, "mask.tif")], capture_output=True, text=True,
                             env=self.env, timeout=60)
        self.assertEqual(run.stdout.split(), ["0", "255"], run.stderr)


if __name__ == "__main__":
    unittest.main()
