"""Logic of the web interface that needs no browser, run with Node.js (skipped without it).

tests/js/per_raster_settings.js loads the interface scripts with stand-ins for the page and
checks the per-raster settings: editing one raster, the batch settings, grouping a run by
settings, and saving them in the browser. tests/js/auto_route.js checks that Auto-route, the 4th-band
choice and the presets show and send what the engine writes.
"""
import shutil
import subprocess
import unittest
from pathlib import Path

JS = Path(__file__).resolve().parent / "js"


@unittest.skipIf(shutil.which("node") is None, "Node.js not installed")
class TestWebLogic(unittest.TestCase):
    def _node(self, name):
        res = subprocess.run(["node", str(JS / name)], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("FAIL", res.stdout)

    def test_per_raster_settings(self):
        self._node("per_raster_settings.js")

    def test_auto_route_and_presets(self):
        self._node("auto_route.js")


if __name__ == "__main__":
    unittest.main()
