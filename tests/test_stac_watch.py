"""STAC items beside the outputs, and watched folders."""
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rasteropt import engine, stac, watch  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

MAKE = r"""
import array, sys
from osgeo import gdal, osr
gdal.UseExceptions()
for name, crs, date, step in (('utm', 'EPSG:32640', '2026:12:01 08:30:00', 1), ('feet', 'EPSG:2263+6360', None, 1), ('degrees', 'EPSG:4326', None, .0001), ('nocrs', None, None, 1)):
    ds = gdal.GetDriverByName('GTiff').Create('%s/%s.tif' % (sys.argv[1], name), 300, 200, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((57.5 if step < 1 else 600000, step, 0, 23.6 if step < 1 else 260000, 0, -step))
    if crs: s = osr.SpatialReference(); s.SetFromUserInput(crs); ds.SetSpatialRef(s)
    if date: ds.SetMetadataItem('TIFFTAG_DATETIME', date)
    b = ds.GetRasterBand(1); b.SetNoDataValue(-9999); b.WriteRaster(0, 0, 300, 200, array.array('f', [i % 977 * .1 for i in range(60000)]).tobytes()); ds = None
"""


class TestDates(unittest.TestCase):
    def test_dates(self):
        self.assertEqual(stac.parse_datetime("2026-12-22"), "2026-12-22T00:00:00Z")
        self.assertEqual(stac.parse_datetime("2026-12-22T10:30:00+04:00"), "2026-12-22T06:30:00Z")
        self.assertEqual(stac.parse_datetime("2026-12-22T10:30:00Z"), "2026-12-22T10:30:00Z")
        with self.assertRaises(stac.StacError):
            stac.parse_datetime("22/12/2026")


class TestWatch(unittest.TestCase):
    """The loop without GDAL: ``wait`` changes the folder the way another program would."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ro_watch_")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.said, self.worked = [], []

    def _write(self, name, data):
        with open(os.path.join(self.dir, name), "ab") as fh:
            fh.write(data)

    def _run(self, steps, code=lambda name: 0, **cfg):
        steps = iter(steps)

        def wait(_seconds):
            step = next(steps, None)
            if step is None:
                raise KeyboardInterrupt
            step()

        def work(c):
            self.assertEqual((len(c["input_files"]), c["input_folders"]), (1, []))
            self.worked.append(os.path.basename(c["input_files"][0]))
            self.if_exists = c.get("if_exists")
            return code(self.worked[-1])
        full = dict(dict(input_folders=[self.dir], output_folder="", output_suffix="_COG", folder_filter="*.tif"), **cfg)
        return watch.run(full, 5, work, wait=wait, say=self.said.append)

    def test_waits_until_a_raster_is_complete(self):
        nothing = lambda: None  # noqa: E731
        self._write("a.tif", b"x")
        code = self._run([lambda: self._write("a.tif", b"more"), lambda: self.assertEqual(self.worked, []), nothing, nothing,
                          lambda: self._write("b.tif", b"y"), nothing, nothing])
        self.assertEqual((code, self.worked, self.if_exists), (0, ["a.tif", "b.tif"], "skip"))

    def test_a_changed_or_failed_raster_is_done_again(self):
        nothing = lambda: None  # noqa: E731
        self._write("a.tif", b"x")
        codes = iter([1, 0])
        code = self._run([nothing, nothing, lambda: self._write("a.tif", b"fixed"), nothing, nothing], code=lambda _n: next(codes))
        self.assertEqual((code, self.worked), (0, ["a.tif", "a.tif"]))

    def test_outputs_are_not_inputs(self):
        self._write("a.tif", b"x")
        self._run([lambda: self._write("a_COG.tif", b"z"), lambda: None, lambda: None])
        self.assertEqual(self.worked, ["a.tif"])
        out = os.path.join(self.dir, "out")
        os.mkdir(out)
        self.assertEqual(self._run([], output_folder=out, output_suffix=""), 2)
        self.assertIn("inside a watched folder", self.said[-1])


class TestFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = engine.find_best_engine()
        if not cls.eng:
            raise unittest.SkipTest("no GDAL environment")
        cls.tmp = tempfile.mkdtemp(prefix="ro_stac_")
        cls.src = os.path.join(cls.tmp, "in")
        os.mkdir(cls.src)
        subprocess.run([cls.eng["python"], "-c", MAKE, cls.src], check=True, env=cls.eng.get("env"), timeout=300)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_items(self):
        out = os.path.join(self.tmp, "out")
        res = subprocess.run([sys.executable, "-m", "rasteropt", "--cli", "cog", self.src, "-c", "DEFLATE", "-o", out, "--suffix", "", "--stac"],
                             cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=300)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("no STAC item for nocrs.tif", res.stdout)
        self.assertEqual(sorted(os.listdir(out)), ["degrees.json", "degrees.tif", "feet.json", "feet.tif", "nocrs.tif", "utm.json", "utm.tif"])
        items = {}
        for name in ("utm", "feet", "degrees"):
            with open(os.path.join(out, name + ".json"), encoding="utf-8") as fh:
                items[name] = it = json.load(fh)
            asset, props = it["assets"]["data"], it["properties"]
            with open(os.path.join(out, name + ".tif"), "rb") as fh:
                data = fh.read()
            self.assertEqual((asset["file:size"], asset["file:checksum"]), (len(data), "1220" + hashlib.sha256(data).hexdigest()))
            self.assertEqual((it["id"], asset["href"], props["proj:shape"], len(props["proj:transform"])), (name, "./" + name + ".tif", [200, 300], 6))
            self.assertIn("cloud-optimized", asset["type"])
            ring = it["geometry"]["coordinates"][0]
            self.assertEqual(ring[0], ring[-1])
            self.assertGreater(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:])), 0, "counter-clockwise")
            self.assertEqual(it["bbox"], [min(p[0] for p in ring), min(p[1] for p in ring), max(p[0] for p in ring), max(p[1] for p in ring)])
            uses_raster = any("raster" in k for k in asset) or any("raster:" in k for b in asset["bands"] for k in b)
            self.assertEqual(any("/raster/" in e for e in it["stac_extensions"]), uses_raster)
        self.assertEqual(items["utm"]["properties"]["datetime"], "2026-12-01T08:30:00Z")
        self.assertEqual(items["utm"]["properties"]["proj:code"], "EPSG:32640")
        self.assertIsNone(items["feet"]["properties"]["proj:code"])
        self.assertIn("COMPOUNDCRS", items["feet"]["properties"]["proj:wkt2"])
        self.assertAlmostEqual(items["feet"]["assets"]["data"]["raster:spatial_resolution"], 1200 / 3937)
        self.assertEqual(items["feet"]["assets"]["data"]["bands"][0]["unit"], "US survey foot")
        self.assertNotIn("raster:spatial_resolution", items["degrees"]["assets"]["data"])
        made = datetime.datetime.fromtimestamp(os.path.getmtime(os.path.join(self.src, "degrees.tif")), datetime.timezone.utc)
        self.assertEqual(items["degrees"]["properties"]["datetime"], made.strftime("%Y-%m-%dT%H:%M:%SZ"))

    @unittest.skipIf(os.name == "nt", "stops the process with a signal")
    def test_watching_a_real_folder(self):
        import signal
        inbox, out = os.path.join(self.tmp, "inbox"), os.path.join(self.tmp, "watched")
        os.mkdir(inbox)
        env = dict(os.environ, PYTHONUNBUFFERED="1")
        proc = subprocess.Popen([sys.executable, "-m", "rasteropt", "--cli", "cog", inbox, "-c", "DEFLATE", "-o", out, "--watch", "2"],
                                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        killer = threading.Timer(90, proc.kill)
        killer.start()
        try:
            time.sleep(1)
            with open(os.path.join(self.src, "utm.tif"), "rb") as fh:
                data = fh.read()
            with open(os.path.join(inbox, "slow.tif"), "wb") as fh:         # written in pieces, slower than the looks
                for i in range(4):
                    fh.write(data[len(data) * i // 4:len(data) * (i + 1) // 4])
                    fh.flush()
                    time.sleep(1.2)
            target, end = os.path.join(out, "slow_COG.tif"), time.time() + 40
            while not os.path.exists(target) and time.time() < end:
                time.sleep(0.3)
            time.sleep(1)
            proc.send_signal(signal.SIGINT)
            text = proc.communicate(timeout=30)[0]
        finally:
            killer.cancel()
            if proc.poll() is None:
                proc.kill()
        self.assertTrue(os.path.exists(target), text)
        self.assertNotIn("ERROR", text)
        self.assertIn("1 rasters done", text)
        self.assertEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
