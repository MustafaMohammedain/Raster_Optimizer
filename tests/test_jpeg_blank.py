"""Blank JPEG tiles are told from almost blank ones by their size, start and end only."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))
from rasteropt import engine, jpeg_blank  # noqa: E402

TILES = r"""
import json, sys
import numpy as np
from osgeo import gdal
gdal.UseExceptions()
from rasteropt import jpeg_blank
name = '/vsimem/tile.tif'
def tile(a, quality, mode):
    bands, side = a.shape[:2]
    options = ['TILED=YES', 'BLOCKXSIZE=%d' % side, 'BLOCKYSIZE=%d' % side, 'COMPRESS=JPEG', 'JPEG_QUALITY=%d' % quality, 'JPEGTABLESMODE=%d' % mode]
    options += {4: ['ALPHA=YES', 'PHOTOMETRIC=RGB'], 3: ['PHOTOMETRIC=YCBCR']}[bands]
    ds = gdal.GetDriverByName('GTiff').Create(name, side, side, bands, 1, options)
    ds.WriteRaster(0, 0, side, side, a.tobytes())
    ds = None
    ds = gdal.Open(name)
    band = ds.GetRasterBand(1)
    at, size = (int(band.GetMetadataItem('BLOCK_%s_0_0' % k, 'TIFF')) for k in ('OFFSET', 'SIZE'))
    tables = band.GetMetadataItem('JPEGTABLES', 'TIFF')
    fh = gdal.VSIFOpenL(name, 'rb')
    gdal.VSIFSeekL(fh, at, 0)
    data = bytes(gdal.VSIFReadL(1, size, fh))
    gdal.VSIFCloseL(fh)
    return data, bytes.fromhex(tables or '')
random, out = np.random.default_rng(1), []
for bands in (4, 3):
    for mode in (0, 1, 3):
        blank, tables = tile(np.zeros((bands, 512, 512), 'u1'), 90, mode)
        ends = jpeg_blank.ends(blank, tables)
        alike = wrong = 0
        for k in range(70):
            a, b = np.zeros((bands, 512, 512), 'u1'), random.integers(bands)
            y, x = random.integers(0, 32, 2) * 16
            if k % 5 == 0: a[b] = random.integers(1, 256)
            elif k % 5 == 1: a[b, y, x] = random.integers(1, 256)
            elif k % 5 == 2: a[b, y:y + 8, x:x + 8] = random.integers(1, 40)
            elif k % 5 == 3: a[b, :, x + 1:] = random.integers(1, 20)
            else: a[:, -8:, -8:] = random.integers(1, 40)
            other, _ = tile(a, 90, mode)
            if len(other) == len(blank) and other != blank:
                alike += 1
                wrong += bool(ends) and other[:ends[0]] == blank[:ends[0]] and other[-ends[1]:] == blank[-ends[1]:]
        out.append(dict(bands=bands, mode=mode, usable=bool(ends), alike=alike, wrong=wrong))
print(json.dumps(out))
"""

SEARCH = r"""
import json, sys
import numpy as np
from osgeo import gdal
gdal.UseExceptions()
from rasteropt import image_clip, jpeg_blank
image_clip.gdal = gdal
name, side = sys.argv[1] + '/ortho.tif', 256
ds = gdal.GetDriverByName('GTiff').Create(name, 40 * side, 30 * side, 4, 1, ['TILED=YES', 'COMPRESS=JPEG', 'ALPHA=YES', 'PHOTOMETRIC=RGB', 'JPEGTABLESMODE=3'])
random, want = np.random.default_rng(2), np.zeros((30, 40), int)
for y in range(30):
    for x in range(40):
        a = np.zeros((4, side, side), 'u1')
        if abs(x - y - 3) < 3:
            a[:3], a[3], want[y, x] = random.integers(60, 200, (3, side, side)), 255, 1
        elif (x * 7 + y) % 53 == 0:                             # next to nothing: must not count as empty
            a[:, 80:88, 80:88], want[y, x] = random.integers(1, 30), 1
        ds.WriteRaster(x * side, y * side, side, side, a.tobytes())
ds = None
got = []
for ends in (jpeg_blank.ends, lambda blank, tables: None):
    jpeg_blank.ends = ends
    found = image_clip.Filled(gdal.Open(name))
    got.append(dict(right=found.sums[-1][-1] == want.sum() and all(found.count(x * side, y * side, (x + 1) * side, (y + 1) * side)[0] == want[y, x]
                                                                   for y in range(30) for x in range(40)), read=found.read))
print(json.dumps(got))
"""


class BlankTileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = engine.find_best_engine()
        if cls.eng is None:
            raise unittest.SkipTest("No GDAL Python environment on this machine.")

    def run_code(self, code, *args):
        env = dict(self.eng.get("env") or os.environ, PYTHONPATH=str(PROJECT_DIR))
        run = subprocess.run([self.eng["python"], "-c", code, *args], capture_output=True, text=True, env=env, timeout=300)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout.strip().splitlines()[-1])

    def test_almost_blank_tiles_are_told_apart(self):
        rows = self.run_code(TILES)
        self.assertGreater(sum(r["alike"] for r in rows), 20)           # the size alone would not do
        for row in rows:
            with self.subTest(**row):
                self.assertTrue(row["usable"])
                self.assertEqual(row["wrong"], 0)

    def test_search_finds_the_same_with_less_reading(self):
        with tempfile.TemporaryDirectory() as tmp:
            ends, full = self.run_code(SEARCH, tmp)
        self.assertTrue(ends["right"] and full["right"], (ends, full))
        self.assertLess(ends["read"], full["read"] / 5)

    def test_anything_unusual_is_compared_in_full(self):
        for data in (b"", b"\xff\xd8\xff\xd9", b"\x00" * 5000, b"\xff\xd8" + bytes(5000) + b"\xff\xd9"):
            self.assertIsNone(jpeg_blank.ends(data))


if __name__ == "__main__":
    unittest.main()
