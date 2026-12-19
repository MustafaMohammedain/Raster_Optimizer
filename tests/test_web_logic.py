"""Logic of the web interface that needs no browser, run with Node.js (skipped without it).

tests/js/per_raster_settings.js loads the interface scripts with stand-ins for the page and
checks the per-raster settings: editing one raster, the batch settings, grouping a run by
settings, and saving them in the browser.
"""
import shutil
import subprocess
import unittest
from pathlib import Path

JS = Path(__file__).resolve().parent / "js" / "per_raster_settings.js"


@unittest.skipIf(shutil.which("node") is None, "Node.js not installed")
class TestWebLogic(unittest.TestCase):
    def test_per_raster_settings(self):
        res = subprocess.run(["node", str(JS)], capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("FAIL", res.stdout)


if __name__ == "__main__":
    unittest.main()
