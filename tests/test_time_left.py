"""The time left that the app shows: for the step at work of a large raster, and only when it can be told."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from rasteropt import app, common, engine  # noqa: E402


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def said(speed, seconds=1.0, until=1.0):
    """[(what TimeLeft says, what is true)] for a step that does ``speed(part done)`` of itself per second."""
    clock, rows, part = Clock(), [], 0.0
    left = common.TimeLeft(clock)
    while part < until and len(rows) < 100000:
        clock.now += seconds
        part = min(1.0, part + speed(part) * seconds)
        rows.append((left.feed(part), clock.now))
    return [(guess, rows[-1][1] - at) for guess, at in rows], left


class Estimate(unittest.TestCase):
    def test_an_even_step_is_told_exactly(self):
        for length, seconds in ((120, .5), (1200, 1), (30000, 10)):
            rows, left = said(lambda part: 1.0 / length, seconds)
            told = [(guess, true) for guess, true in rows if guess is not None]
            self.assertGreater(len(told), len(rows) * .75)
            for guess, true in told:
                self.assertAlmostEqual(guess, true, delta=max(1, length * .01))
            self.assertLessEqual(len(left.seen), 601)

    def test_nothing_is_said_at_the_start(self):
        rows, _left = said(lambda part: 1.0 / 5000)
        self.assertEqual({guess for guess, _true in rows[:99]}, {None})             # 2 % of it take 100 s
        rows, _left = said(lambda part: 1.0 / 40)
        self.assertEqual({guess for guess, _true in rows[:19]}, {None})

    def test_it_follows_a_new_speed(self):
        rows, _left = said(lambda part: 1.0 / 400 if part < .5 else 1.0 / 1600)     # the drive gets slower half way
        guess, true = rows[200 + 250]
        self.assertAlmostEqual(guess, true, delta=true * .1)

    def test_no_progress_and_odd_numbers(self):
        clock = Clock()
        left = common.TimeLeft(clock)
        clock.now += 50
        first = left.feed(.5)
        self.assertAlmostEqual(first, 50, delta=1)
        clock.now += 50
        self.assertAlmostEqual(left.feed(.5), 100, delta=1)                         # a pause makes it longer
        self.assertEqual(left.feed(7), 0)
        self.assertGreater(left.feed(-1) or 1, 0)


class Messages(unittest.TestCase):
    def test_from_the_engine_to_the_app(self):
        clock, out = Clock(), io.StringIO()
        with mock.patch.object(common.time, "monotonic", clock), mock.patch.object(common.TimeLeft.__init__, "__defaults__", (clock,)), \
                contextlib.redirect_stdout(out):
            fb = common.PipeFeedback()
            fb.set_file(0, 1, "a.tif", 0)
            fb.set_stage("Reading source")
            fb.set_part(.5)                                                         # not a large raster yet: no step, no time
            fb.set_stage("Building overviews")
            fb.set_step(3, 5)
            for i in range(1, 61):
                clock.now += 1
                fb.set_part(i / 600.0)
            fb.set_stage("Writing COG")
            fb.set_part(.5)
        lines = [line for line in out.getvalue().splitlines() if line.startswith("T|")]
        self.assertEqual(lines[0], "T|3|5|")
        self.assertIn(len(lines), range(8, 11))                                     # every 5 seconds, once it can be told
        self.assertEqual(lines[-1], "T|3|5|540")

        job = app.Job.__new__(app.Job)
        job.lock, job.lines, job.results, job.kind, job.mode = mock.MagicMock(), [], [], "batch", "cog"
        seen = []
        for line in out.getvalue().splitlines() + ["T|x|5|1", "T|1", "S|Checking output"]:
            job._handle(line)
            seen.append((getattr(job, "stage", ""), getattr(job, "step", 0), getattr(job, "steps", 0), getattr(job, "left", None)))
        self.assertIn(("Building overviews", 3, 5, None), seen)
        self.assertIn(("Building overviews", 3, 5, 540), seen)
        self.assertEqual(seen[-3:], [("Writing COG", 0, 0, None)] * 2 + [("Checking output", 0, 0, None)])
        self.assertEqual(job.lines, [])                                             # none of it in the log

    def test_the_steps_of_real_runs(self):
        eng = engine.find_best_engine()
        if eng is None:
            raise unittest.SkipTest("No GDAL Python environment on this machine.")
        tmp = tempfile.mkdtemp(prefix="ro_time_left_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        src, area = os.path.join(tmp, "dem.tif"), os.path.join(tmp, "area.geojson")
        make = ("import sys\nfrom osgeo import gdal, osr\ngdal.UseExceptions()\ns = osr.SpatialReference(); s.ImportFromEPSG(4326)\n"
                "d = gdal.GetDriverByName('GTiff').Create(sys.argv[1], 2048, 2048, 1, 6, ['TILED=YES', 'COMPRESS=LZW'])\n"
                "d.SetProjection(s.ExportToWkt()); d.SetGeoTransform((58, 1e-4, 0, 23, 0, -1e-4)); d.GetRasterBand(1).SetNoDataValue(-9999)\n"
                "d.GetRasterBand(1).Fill(5); d = None\n")
        subprocess.run([eng["python"], "-c", make, src], check=True, env=eng.get("env"), timeout=120)
        with open(area, "w", encoding="utf-8") as fh:
            json.dump(dict(type="Polygon", coordinates=[[[58.01, 22.99], [58.19, 22.98], [58.17, 22.81], [58.02, 22.82], [58.01, 22.99]]]), fh)
        clip = dict(clip_enabled=True, clip_path=area)
        large = ["Looking for empty tiles", "Clipping to polygons", "Building overviews", "Writing COG", "Checking output"]
        for name, more, least, steps in (("clip", clip, "0.5", large), ("no clip", {}, "0.5", large[:1] + large[2:]), ("small", clip, "500", []),
                                         ("no overviews", dict(clip, overviews=False), "0.5", [])):
            with self.subTest(name):
                out = tempfile.mkdtemp(dir=tmp)
                cfg = os.path.join(out, "cfg.json")
                with open(cfg, "w", encoding="utf-8") as fh:
                    json.dump(dict(dict(mode="cog", input_files=[src], output_folder=out, compression="DEFLATE"), **more), fh)
                cmd, env = engine.worker_cmd(eng, "--worker", cfg)
                run = subprocess.run(cmd, capture_output=True, text=True, timeout=300, env=dict(env or os.environ, RASTEROPT_PARTS_MIN_MP=least))
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                stage, got = "", {}
                for line in run.stdout.splitlines():
                    if line.startswith("S|"):
                        stage = line[2:]
                    elif line.startswith("T|"):
                        got.setdefault(stage, line)
                for at, stage in enumerate(steps, 1):
                    self.assertEqual(got.get(stage), "T|{}|{}|".format(at, len(steps)), got)
                self.assertEqual(bool(got), bool(steps), got)


if __name__ == "__main__":
    unittest.main()
