"""Temporary files are gone after every end of a run: done, cancelled, and stopped by force. A finished file is never lost."""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from rasteropt import compress, engine, leftovers  # noqa: E402

MAKE = r"""
import sys
from osgeo import gdal
gdal.UseExceptions()
d = gdal.GetDriverByName('GTiff').Create(sys.argv[1], 9000, 9000, 1, gdal.GDT_Float32, ['TILED=YES', 'COMPRESS=DEFLATE', 'ZLEVEL=1'])
d.SetGeoTransform((500000, .05, 0, 2600000, 0, -.05))
d.GetRasterBand(1).SetNoDataValue(-9999)
row = bytes(range(1, 121)) * 300
for y in range(9000):
    d.GetRasterBand(1).WriteRaster(0, y, 9000, 1, bytes((b * 7 + y) % 120 + 1 for b in row[:36000]))
"""


class NameTests(unittest.TestCase):
    def test_only_our_own_names(self):
        for name in ("~cog_clip_a8_k2jx9.tif", "~cog_clip_a8_k2jx9_level3.tif", "~cog_clip_a8_k2jx9_level.tiles", ".SITE 01_ORTHO.ro_tmp_123_456.tif",
                     ".SITE 01_ORTHO.ro_tmp_123_456.tif.msk.ovr.tmp", ".dem.rc_tmp_9_8.tif.aux.xml", "~rasteropt_speedtest.tif"):
            self.assertTrue(leftovers.NAME.fullmatch(name), name)
        for name in ("ortho.tif", "cog_clip.tif", "~cog_clip_mine.tif", "BP.ro_tmp_1_2.tif", "~$plan.docx", ".ro_tmp_old.tif", "~cog_clip_a8_k2jx9.gpkg"):
            self.assertFalse(leftovers.NAME.fullmatch(name), name)


class SweepTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ro_left_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.lists, self.out = os.path.join(self.tmp, "lists"), os.path.join(self.tmp, "out")
        os.makedirs(self.lists)
        os.makedirs(self.out)

    def make(self, name, size=1000, days=0):
        path = os.path.join(self.out, name)
        with open(path, "wb") as fh:
            fh.write(b"x" * size)
        os.utime(path, (time.time() - days * 86400,) * 2)
        return path

    def test_a_list_of_a_process_that_is_gone(self):
        ours, side, theirs = self.make("~cog_clip_abcd1234.tif"), self.make("~cog_clip_abcd1234.tif.aux.xml"), self.make("ortho.tif")
        away = os.path.join(self.tmp, "drive that is away", "~cog_clip_wxyz1234.tif")
        with open(os.path.join(self.lists, "1_a.txt"), "w", encoding="utf-8") as fh:
            fh.write("\n".join([ours, theirs, away, ours, ""]))          # a name that is not ours is left alone, even in a list
        self.assertEqual(leftovers.sweep(lists=self.lists), (2, 2000))
        self.assertEqual([os.path.exists(p) for p in (ours, side, theirs)], [False, False, True])
        with open(os.path.join(self.lists, "1_a.txt"), encoding="utf-8") as fh:
            self.assertEqual(fh.read().split("\n"), [away, ""])          # tried again the next time

    def test_a_list_in_use_is_left_alone(self):
        path = self.make("~cog_clip_abcd1234.tif")
        code = "import sys, time\nfrom rasteropt import leftovers as l\nl.start(sys.argv[1]); l.note(sys.argv[2]); print('go', flush=True); time.sleep(60)"
        run = subprocess.Popen([sys.executable, "-c", code, self.lists, path], stdout=subprocess.PIPE, cwd=str(PROJECT_DIR))
        self.addCleanup(run.stdout.close)
        try:
            self.assertEqual(run.stdout.readline().strip(), b"go")
            self.assertEqual(leftovers.sweep(lists=self.lists), (0, 0))
            self.assertTrue(os.path.exists(path))
        finally:
            run.kill()
            run.wait()
        self.assertEqual(leftovers.sweep(lists=self.lists), (1, 1000))
        self.assertEqual((os.listdir(self.out), os.listdir(self.lists)), ([], []))

    def test_old_files_without_a_list(self):
        old, new = self.make("~cog_clip_oldfile1.tif", days=3), self.make("~cog_clip_newfile1.tif", days=1)
        partial, theirs = self.make(".SITE 01.ro_tmp_12_34.tif", days=9), self.make("SITE 01.tif", days=9)
        self.assertEqual(leftovers.sweep([self.out, self.out + os.sep], lists=self.lists)[0], 2)
        self.assertEqual([os.path.exists(p) for p in (old, new, partial, theirs)], [False, True, False, True])

    def test_a_finished_file_is_kept_when_the_output_is_locked(self):
        tmp, out, said = self.make(".a.ro_tmp_1_2.tif", 50), self.make("a_COG.tif", 10), []
        real = os.replace

        def replace(a, b):                                               # Windows, while QGIS has the old output open
            if b == out:
                raise PermissionError(13, "Access is denied")
            real(a, b)
        with mock.patch.object(compress.os, "replace", replace):
            kept = compress.save_output(tmp, out, said.append)
        self.assertRegex(os.path.basename(kept), r"^a_COG \d{6}\.tif$")
        self.assertEqual((os.path.getsize(kept), os.path.getsize(out), os.path.exists(tmp)), (50, 10, False))
        self.assertIn("kept here: " + kept, said[0])


@unittest.skipIf(os.name == "nt", "signals")
class RunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = engine.find_best_engine()
        if cls.eng is None:
            raise unittest.SkipTest("No GDAL Python environment on this machine.")
        cls.tmp = tempfile.mkdtemp(prefix="ro_left_run_")
        cls.addClassCleanup(shutil.rmtree, cls.tmp, True)
        cls.source = os.path.join(cls.tmp, "dem.tif")
        subprocess.run([cls.eng["python"], "-c", MAKE, cls.source], check=True, env=cls.eng.get("env"), timeout=300)

    def test_after_a_forced_stop_the_next_run_cleans_up(self):
        out, home = tempfile.mkdtemp(dir=self.tmp), tempfile.mkdtemp(dir=self.tmp)
        cfg = os.path.join(home, "config.json")
        with open(cfg, "w", encoding="utf-8") as fh:
            json.dump(dict(mode="cog", input_files=[self.source], output_folder=out, output_suffix="_COG", compression="DEFLATE", overviews=True,
                           effort="max"), fh)
        cmd, env = engine.worker_cmd(self.eng, "--worker", cfg)
        env = dict(env, APPDATA=home, RASTEROPT_PARTS_MIN_MP="1")
        run = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, cwd=str(PROJECT_DIR))
        end = time.time() + 60
        while not any(n.startswith("~cog_clip_") for n in os.listdir(out)) and run.poll() is None and time.time() < end:
            time.sleep(0.02)
        run.send_signal(signal.SIGKILL)
        run.wait()
        self.assertTrue([n for n in os.listdir(out) if leftovers.NAME.fullmatch(n)], "stopped too early or too late")
        lists = os.path.join(home, "Raster Optimizer", "temporary files")
        self.assertEqual(len(os.listdir(lists)), 1)
        again = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=str(PROJECT_DIR), timeout=300)
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertTrue(re.search(r"Cleaned up: \d+ temporary files? of a run that was cut off removed \([\d.]+ [GM]B\)", again.stdout), again.stdout[:800])
        self.assertEqual(os.listdir(out), ["dem_COG.tif"])
        self.assertEqual(os.listdir(lists), [])

    def test_cancel_twice_in_the_app(self):
        out, home = tempfile.mkdtemp(dir=self.tmp), tempfile.mkdtemp(dir=self.tmp)
        code = """if 1:
            import os, sys, time, json
            from rasteropt import app, engine, leftovers
            source, out = sys.argv[1:]
            job = app.Job(engine.find_best_engine(), dict(mode='cog', input_files=[source], output_folder=out, output_suffix='_COG',
                                                          compression='DEFLATE', overviews=True, effort='max'))
            end = time.time() + 60
            while not any(n.startswith('~cog_clip_') for n in os.listdir(out)) and time.time() < end: time.sleep(.02)
            left = len(os.listdir(out))
            job.cancel(); job.cancel()
            while job.active and time.time() < end: time.sleep(.05)
            time.sleep(.3)
            print(json.dumps([left, job.state, os.listdir(out), [l for l in job.lines if 'Cleaned up' in l]]))"""
        run = subprocess.run([sys.executable, "-c", code, self.source, out], capture_output=True, text=True, timeout=200,
                             cwd=str(PROJECT_DIR), env=dict(os.environ, APPDATA=home, RASTEROPT_PARTS_MIN_MP="1"))
        self.assertEqual(run.returncode, 0, run.stderr)
        before, state, after, said = json.loads(run.stdout.splitlines()[-1])
        self.assertGreater(before, 0)
        self.assertEqual((state, after, len(said)), ("stopped", [], 1))


if __name__ == "__main__":
    unittest.main()
