"""The GDAL engine (rasteropt) and the rasterio engine (RustGIS plugin) must agree.

For the same raster and the same Auto-route settings both engines must pick the same codec,
write a file that passes their own verification, and land within 2% of each other in size.

Needs a GDAL engine (found like the app does) and rasterio in the Python running the tests;
skipped otherwise. The RustGIS engine lives in rustgis/raster_optimizer.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))
sys.path.insert(0, str(PROJECT_DIR / "rustgis" / "raster_optimizer"))

from rasteropt import engine  # noqa: E402

try:
    import numpy as np
    import rasterio
    from affine import Affine
    from rasterio.crs import CRS
    from rasterio.enums import ColorInterp
    import rio_engine
except Exception:       # pragma: no cover - rasterio is optional
    rasterio = None

SIZE_TOLERANCE = 0.02
# DEFLATE output depends on the zlib build inside each GDAL (here the two engines run on different
# GDAL builds: 3.13 from the engine Python, 3.12 inside rasterio's wheel), so it gets a wider bound.
CODEC_TOLERANCE = {"DEFLATE": 0.05}


def _write(path, arr, nodata=None, colorinterp=None, palette=None):
    count = arr.shape[0]
    with rasterio.open(
        path, "w", driver="GTiff", width=arr.shape[2], height=arr.shape[1], count=count, dtype=str(arr.dtype),
        crs=CRS.from_epsg(32610), transform=Affine(1.0, 0.0, 500000.0, 0.0, -1.0, 4200000.0), nodata=nodata,
    ) as dst:
        dst.write(arr)
        if colorinterp:
            dst.colorinterp = colorinterp
        if palette:
            dst.write_colormap(1, palette)
    return path


@unittest.skipUnless(rasterio is not None, "rasterio is not installed")
class TestEnginesAgree(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = engine.find_best_engine()
        if cls.eng is None:
            raise unittest.SkipTest("No GDAL Python environment on this machine.")
        cls.tmp = tempfile.mkdtemp(prefix="ro_cross_")
        rng = np.random.default_rng(11)
        n = 1024
        yy, xx = np.mgrid[0:n, 0:n]
        rgb = np.stack([((xx // 3 + yy // 5 + b * 40) % 256 + rng.integers(0, 10, (n, n))).clip(0, 255)
                        for b in range(3)]).astype("uint8")
        dem = (100 + 10 * np.sin(xx * 0.01) + 5 * np.cos(yy * 0.013) + rng.normal(0, 0.05, (n, n))).astype("float32")[None]
        # class map with real noise: a perfectly regular pattern compresses 2x differently
        # between GDAL builds (zlib vs libdeflate), which says nothing about the engines
        pal = (((xx // 64 + yy // 64) % 6 + (rng.random((n, n)) < 0.15) * rng.integers(1, 6, (n, n))) % 6)
        pal = pal.astype("uint8")[None]
        rgba = np.concatenate([rgb, np.full((1, n, n), 255, "uint8")])
        rgba[3, :40, :40] = 0
        cls.cases = {
            "rgb": _write(os.path.join(cls.tmp, "rgb.tif"), rgb),
            "dem": _write(os.path.join(cls.tmp, "dem.tif"), dem, nodata=-9999.0),
            "palette": _write(os.path.join(cls.tmp, "pal.tif"), pal,
                              palette={i: (i * 40, 255 - i * 30, 90, 255) for i in range(6)}),
            "rgba": _write(os.path.join(cls.tmp, "rgba.tif"), rgba,
                           colorinterp=(ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha)),
        }

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(getattr(cls, "tmp", ""), ignore_errors=True)

    def _gdal_engine(self, src, **settings):
        out_dir = os.path.join(self.tmp, "gdal_%d" % time.time_ns())
        os.mkdir(out_dir)
        cfg = dict(mode="cog", input_files=[src], output_folder=out_dir, if_exists="overwrite", auto_route=True,
                   effort="balanced", blocksize=512, overviews=True, jpeg_quality=80, output_suffix="_G")
        cfg.update(settings)
        p = os.path.join(self.tmp, "cfg_%d.json" % time.time_ns())
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)
        cmd, env = engine.worker_cmd(self.eng, "--worker", p)
        res = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=600, encoding="utf-8")
        rows = [json.loads(ln[2:]) for ln in res.stdout.splitlines() if ln.startswith("R|")]
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(len(rows), 1, res.stdout)
        return rows[0], os.path.join(out_dir, os.path.basename(src)[:-4] + "_G.tif")

    def _clip_layer(self):
        """Two features in degrees, on a raster in UTM: a square with a hole plus an island, and a far-off one."""
        from rasterio.warp import transform
        def ring(*xy):
            lon, lat = transform("EPSG:32610", "EPSG:4326", [500000 + x for x, _ in xy], [4200000 - y for _, y in xy])
            return [list(p) for p in zip(lon, lat)]
        def box(a, b, c, d):
            return ring((a, b), (a, d), (c, d), (c, b), (a, b))
        site = [[box(200.3, 150.2, 720.4, 640.7), box(300.1, 300.2, 420.6, 400.3)],
                [ring((800.2, 700.3), (780.5, 900.1), (950.7, 860.4), (800.2, 700.3))]]
        path = os.path.join(self.tmp, "clip.geojson")
        features = [dict(type="Feature", properties=dict(name=n), geometry=dict(type="MultiPolygon", coordinates=g))
                    for n, g in (("site", site), ("other", [[box(10.2, 10.3, 60.1, 90.4)]]))]
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(dict(type="FeatureCollection", features=features), fh)
        return path

    def test_clip(self):
        try:
            import pyogrio  # noqa: F401
        except ImportError:
            self.skipTest("pyogrio is not installed")
        clip = self._clip_layer()
        for name, kw in (("dem", {}), ("dem", dict(clip_nodata="-32768")), ("dem", dict(clip_where="name = 'site'")),
                         ("dem", dict(clip_crop=False)), ("dem", dict(clip_all_touched=True)), ("palette", {}),
                         ("rgb", {}), ("rgba", {}), ("rgb", dict(clip_mode="nodata"))):
            with self.subTest(name=name, **kw):
                row, g_out = self._gdal_engine(self.cases[name], auto_route=False, compression="DEFLATE", clip_enabled=True,
                                               clip_path=clip, **kw)
                self.assertEqual(row["status"], "OK", row)
                r_out = os.path.join(self.tmp, "clip_rio.tif")
                res = rio_engine.optimize_one_cog(self.cases[name], r_out, codec="DEFLATE", clip_path=clip, **kw)
                self.assertEqual((res["status"], res["input"]), ("OK", self.cases[name]))
                self.assertIn("Clipped to", res["notes"][0])
                with rasterio.open(g_out) as g, rasterio.open(r_out) as r:
                    self.assertEqual((g.shape, g.count, g.nodata, g.dtypes), (r.shape, r.count, r.nodata, r.dtypes))
                    self.assertTrue(g.transform.almost_equals(r.transform, 1e-6))
                    self.assertEqual(g.colorinterp, r.colorinterp)
                    a, b, ma, mb = g.read(), r.read(), g.dataset_mask(), r.dataset_mask()
                # only pixels whose centre lies on the clip line (to rounding) may go either way
                self.assertLess(np.count_nonzero(ma != mb), 0.0002 * ma.size)
                both = (ma > 0) & (mb > 0)
                self.assertGreater(both.sum(), 1000)
                self.assertTrue(np.array_equal(a[:, both], b[:, both]))
        self.assertFalse([f for f in os.listdir(self.tmp) if f.startswith(".ro_clip_")])

    def test_clip_says_what_is_wrong(self):
        try:
            import pyogrio  # noqa: F401
        except ImportError:
            self.skipTest("pyogrio is not installed")
        clip, out = self._clip_layer(), os.path.join(self.tmp, "clip_bad.tif")
        line = os.path.join(self.tmp, "line.geojson")
        with open(line, "w", encoding="utf-8") as fh:
            json.dump(dict(type="Feature", properties={}, geometry=dict(type="LineString", coordinates=[[0, 0], [1, 1]])), fh)
        far = os.path.join(self.tmp, "far.geojson")
        with open(far, "w", encoding="utf-8") as fh:
            json.dump(dict(type="Feature", properties={}, geometry=dict(type="Polygon", coordinates=[[[0, 0], [0, 1], [1, 1], [0, 0]]])), fh)
        for kw, message in ((dict(clip_path=os.path.join(self.tmp, "none.gpkg")), "not found"),
                            (dict(clip_path=clip, clip_layer="x"), "not found"), (dict(clip_path=line), "No polygon"),
                            (dict(clip_path=clip, clip_where="name = 'nobody'"), "matching the filter"),
                            (dict(clip_path=far), "do not overlap"), (dict(clip_path=clip, clip_nodata="abc"), "Invalid NoData")):
            with self.assertRaisesRegex(rio_engine.OptimizerError, message):
                rio_engine.optimize_one_cog(self.cases["dem"], out, codec="DEFLATE", **kw)
            self.assertFalse(os.path.exists(out))

    def _rasterio_engine(self, src):
        out = os.path.join(self.tmp, "rio_" + os.path.basename(src))
        res = rio_engine.optimize_one_cog(src, out, codec="AUTO", effort="balanced", quality=80, blocksize=512,
                                          overviews=True)
        return res, out

    @staticmethod
    def _codec_of(path):
        with rasterio.open(path) as ds:
            return str(ds.compression.name if ds.compression is not None else "NONE").upper()

    def _compare(self, name):
        src = self.cases[name]
        g_row, g_out = self._gdal_engine(src)
        r_res, r_out = self._rasterio_engine(src)
        self.assertEqual(g_row["status"], "OK", g_row)
        self.assertTrue(g_row.get("verified"), g_row)                    # the GDAL engine's own checks
        self.assertEqual(r_res["status"], "OK", r_res)                   # the rasterio engine verifies itself
        g_codec, r_codec = self._codec_of(g_out), self._codec_of(r_out)     # what was really written
        self.assertEqual(g_codec, r_codec, "codec differs for " + name)
        self.assertEqual(r_codec, str(r_res["codec"]).upper())
        g_size, r_size = os.path.getsize(g_out), os.path.getsize(r_out)
        diff = abs(g_size - r_size) / float(min(g_size, r_size))
        print("\n  cross-engine {:<8} {:<8} gdal {:>9,} B  rasterio {:>9,} B  ({:+.2%})".format(
            name, g_codec, g_size, r_size, (r_size - g_size) / float(g_size)))
        self.assertLessEqual(diff, CODEC_TOLERANCE.get(g_codec, SIZE_TOLERANCE),
                             "{}: {} vs {} bytes".format(name, g_size, r_size))

    def test_rgb(self):
        self._compare("rgb")

    def test_dem(self):
        self._compare("dem")

    def test_palette(self):
        self._compare("palette")

    def test_rgba(self):
        self._compare("rgba")


if __name__ == "__main__":
    unittest.main()
