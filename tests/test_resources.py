"""When memory or the space on a drive runs short, a large raster takes longer instead of failing."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from rasteropt import cog_helpers, cog_parts, engine, image_clip, parts_size  # noqa: E402

LOW_MEMORY = r"""
import sys, json, os, resource, hashlib
import numpy as np
from osgeo import gdal
import threading; threading.stack_size(1 << 20)
gdal.UseExceptions(); gdal.SetCacheMax(32 << 20)
from rasteropt import cog_parts, image_clip, pyramid, verify
for m in (cog_parts, image_clip, pyramid, verify): m.gdal = gdal
D, W, H = sys.argv[1], 16384, 12288
d = gdal.GetDriverByName('GTiff').Create(D + '/s.tif', W, H, 1, 6, ['TILED=YES', 'COMPRESS=DEFLATE', 'ZLEVEL=1'])
d.GetRasterBand(1).SetNoDataValue(-9999)
line = np.sin(np.arange(W) / 50.).astype('f4')
for y in range(0, H, 512): d.GetRasterBand(1).WriteArray(np.tile(line + y, (512, 1)), 0, y)
d = None
src = gdal.Open(D + '/s.tif')
ds, facts = image_clip.clip(src, None, None, None, (0, 0, W, H), None, filled=image_clip.Filled(src), nodata=-9999)
xml, short, real = ds.GetMetadata('xml:VRT')[0], [], image_clip.out_of_memory
def seen(exc):
    found = real(exc); short.append(str(exc)[:80] if found else 'OTHER ' + str(exc)[:200]); return found
image_clip.out_of_memory = cog_parts.out_of_memory = seen
def make(name, threads):
    files = pyramid.build(xml, W, H, 1, 6, facts['rects'], 512, 'AVERAGE', D + '/level', threads=threads, nodata=-9999)
    cog_parts.write(D + name, xml, files, 1, 'Float32', False, facts['rects'], 512, ['COMPRESS=DEFLATE', 'BLOCKSIZE=512', 'BIGTIFF=YES',
                    'OVERVIEWS=FORCE_USE_EXISTING'], threads=threads, nodata=-9999)
    return hashlib.md5(open(D + name, 'rb').read()).hexdigest()
plenty = make('/a.tif', 2)
used = int(open('/proc/self/statm').read().split()[0]) * 4096
resource.setrlimit(resource.RLIMIT_AS, (used + int(sys.argv[2]) * 2 ** 20, resource.RLIM_INFINITY))
print(json.dumps(dict(same=make('/b.tif', 12) == plenty, short=short)))
"""


class Order(unittest.TestCase):
    def test_a_piece_without_memory_is_done_alone(self):
        for error in (MemoryError(), RuntimeError("cannot allocate 68161536 bytes"), RuntimeError("bad allocation")):
            busy, most, failed, alone, lock = [0], [0], set(), [], threading.Lock()

            def work(i):
                with lock:
                    busy[0] += 1
                    most[0] = max(most[0], busy[0])
                time.sleep(.004)
                with lock:
                    others, first = busy[0] - 1, i not in failed
                    busy[0] -= 1
                    if i % 7 == 3 and first:
                        failed.add(i)
                        raise error
                    if i % 7 == 3:
                        alone.append(others)
                return i
            self.assertEqual(sorted(image_clip.several(work, range(40), 8)), list(range(40)))
            self.assertEqual(alone, [0] * 6)
            failed.clear()
            alone.clear()
            with ThreadPoolExecutor(8) as pool:
                got = list(cog_parts._in_order(pool, work, range(40), 16, lambda: False))
            self.assertEqual(got, [(i, i) for i in range(40)])
            self.assertEqual(alone, [0] * 6)

    def test_no_memory_for_another_thread(self):
        start, begun = threading.Thread.start, []

        def limited(thread):
            if len(begun) >= most:
                raise RuntimeError("can't start new thread")
            begun.append(thread)
            start(thread)
        for most in (1, 3):
            begun.clear()
            with mock.patch.object(threading.Thread, "start", limited):
                self.assertEqual(sorted(image_clip.several(lambda i: i, range(40), 8)), list(range(40)))
                begun.clear()
                with image_clip.Pool(8) as pool:
                    got = list(cog_parts._in_order(pool, lambda i: i, range(40), 16, lambda: False))
            self.assertEqual(got, [(i, i) for i in range(40)])
        most = 0
        begun.clear()
        with mock.patch.object(threading.Thread, "start", limited), self.assertRaisesRegex(RuntimeError, "new thread"):
            list(image_clip.several(lambda i: i, range(4), 4))

    def test_other_errors_and_a_second_failure_are_errors(self):
        def broken(i):
            raise RuntimeError("tile cannot be read" if i == 3 else "x") if i == 3 else None if i < 3 else ValueError(i)
        with self.assertRaisesRegex(RuntimeError, "tile cannot be read"):
            list(image_clip.several(broken, [3], 2))

        def never(i):
            raise MemoryError("still too little")
        with self.assertRaises(MemoryError):
            list(image_clip.several(never, range(4), 4))

    @unittest.skipUnless(sys.platform.startswith("linux"), "a limit for one process")
    def test_with_a_real_shortage(self):
        eng = engine.find_best_engine()
        if eng is None:
            raise unittest.SkipTest("No GDAL Python environment on this machine.")
        with tempfile.TemporaryDirectory() as tmp:
            run = subprocess.run([eng["python"], "-c", LOW_MEMORY, tmp, "600"], capture_output=True, text=True, timeout=300,
                                 env=dict(eng.get("env") or os.environ, PYTHONPATH=str(PROJECT_DIR), MALLOC_ARENA_MAX="2",
                                          OPENBLAS_NUM_THREADS="1"))
        self.assertEqual(run.returncode, 0, run.stderr[-3000:])
        got = json.loads(run.stdout.splitlines()[-1])
        self.assertTrue(got["same"])
        self.assertGreater(len(got["short"]), 0)                         # it did run short, and nobody could tell


class Drives(unittest.TestCase):
    def ask(self, free):
        """Where the temporary files go. ``free``: GB for each drive; the output lies on E:, the original on D:, Windows' folder on C:."""
        said, helper = [], cog_helpers.HelperMixin()
        helper._zstd_available = lambda: False
        helper._free_disk_mb = lambda path: free.get(path[:2]) and free[path[:2]] * 1024.0
        band = mock.Mock()
        ds = mock.Mock(RasterCount=1, RasterXSize=9, RasterYSize=9, GetRasterBand=lambda i: band)
        with mock.patch.object(parts_size, "measure", lambda *a, **k: dict(bytes=100 << 30, empty_bytes=0, temp_bytes=50 << 30, ready_bytes=1 << 30)), \
                mock.patch.object(image_clip, "heights", lambda ds: None), mock.patch.object(image_clip, "Cutter", mock.Mock()), \
                mock.patch.object(cog_helpers.os, "makedirs", lambda *a, **k: None), \
                mock.patch.object(cog_helpers.tempfile, "gettempdir", lambda: "C:/temp"), \
                mock.patch.object(cog_helpers.os.path, "abspath", lambda p: p), \
                mock.patch.object(cog_helpers.os.path, "splitdrive", lambda p: (p[:2], p[2:])), \
                mock.patch.object(cog_helpers, "drive_kind", lambda p: "network" if p[:2] == "N:" else "ssd"):
            parts = dict(rects=[])
            folder = helper._check_space(ds, parts, [], "JPEG", 512, False, "D:/in/a.tif", "E:/out", "E:/out", mock.Mock(pushInfo=said.append))
        return folder.replace("\\", "/"), "\n".join(said)

    def test_another_local_drive_when_the_output_drive_is_too_full(self):
        self.assertEqual(self.ask({"C:": 900, "D:": 900, "E:": 900})[0], "E:/out")
        folder, log = self.ask({"C:": 900, "D:": 900, "E:": 120})
        self.assertEqual(folder, "C:/temp/raster_optimizer")
        self.assertIn("E:/out is too full for them", log)
        self.assertEqual(self.ask({"C:": 20, "D:": 900, "E:": 120})[0], "D:/in")
        with self.assertRaisesRegex(Exception, "Not enough free space in E:/out"):
            self.ask({"C:": 20, "D:": 30, "E:": 120})
        with self.assertRaisesRegex(Exception, "Not enough free space in E:/out"):
            self.ask({"C:": 900, "D:": 900, "E:": 60})                   # not even the output itself fits


if __name__ == "__main__":
    unittest.main()
