"""The warning "Non-square pixels" goes by the size on the ground: in degrees, square pixels have two different numbers."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))
from rasteropt import engine  # noqa: E402

CODE = r"""
import json
from osgeo import gdal, osr
gdal.UseExceptions()
from rasteropt import inspector, verify
inspector.gdal = verify.gdal = gdal
inspector.osr = osr
out = {}
for name, epsg, gt in (('ortho in degrees', 4326, (56.323142, 1.38760340e-7, 0, 21.995584, 0, -1.29499233e-7)),
                       ('same degrees', 4326, (56.0, 1 / 3600, 0, 22.0, 0, -1 / 3600)),
                       ('stretched, in degrees', 4326, (56.0, 3e-7, 0, 22.0, 0, -1.29499233e-7)),
                       ('metres', 32640, (450000, 0.02, 0, 2420000, 0, -0.02)),
                       ('stretched, in metres', 32640, (450000, 0.03, 0, 2420000, 0, -0.02))):
    ds = gdal.GetDriverByName('GTiff').Create('/vsimem/%d.tif' % len(out), 64, 64)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    ds.SetProjection(srs.ExportToWkt())
    ds.SetGeoTransform(gt)
    ds = None
    info = inspector.inspect_raster('/vsimem/%d.tif' % len(out))
    out[name] = [n['detail'] for n in info['gis_notes'] if n['label'] == 'Non-square pixels']
print(json.dumps(out))
"""


class PixelShapeTests(unittest.TestCase):
    def test_warning_goes_by_the_size_on_the_ground(self):
        eng = engine.find_best_engine()
        if eng is None:
            self.skipTest("No GDAL Python environment on this machine.")
        run = subprocess.run([eng["python"], "-c", CODE], capture_output=True, text=True, timeout=120,
                             env=dict(eng.get("env") or os.environ, PYTHONPATH=str(PROJECT_DIR)))
        self.assertEqual(run.returncode, 0, run.stderr)
        got = json.loads(run.stdout.strip().splitlines()[-1])
        for name in ("ortho in degrees", "same degrees", "metres"):
            self.assertEqual(got[name], [], name)
        self.assertIn("on the ground: 0.03098 x 0.01434 m", got["stretched, in degrees"][0])
        self.assertEqual(len(got["stretched, in metres"]), 1)


if __name__ == "__main__":
    unittest.main()
