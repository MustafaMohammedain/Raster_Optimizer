"""The text of the release page: its links must name the files that the builds really make."""
import importlib.util
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("release_page", ROOT / "tools" / "release_page.py")
release_page = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_page)


class ReleasePageTests(unittest.TestCase):
    def test_the_links_name_the_built_windows_files(self):
        build = (ROOT / "tools" / "build_windows.ps1").read_text(encoding="utf-8-sig")
        setup, portable = release_page.windows_files("9.9.9")
        for name in (setup, portable):
            self.assertIn(name.replace("9.9.9", "$version"), build)

    def test_windows_comes_first_then_the_notes_then_the_rustgis_details(self):
        text = release_page.page("9.9.9", "raster-optimizer-9.9.9.rgplugin", "ab" * 32, '{"id": 1}\n', "## Hand-written\n")
        order = [text.index(s) for s in ("download-windows.svg", "search for **Raster Optimizer**", "## Hand-written", "<details>", "ab" * 32)]
        self.assertEqual(order, sorted(order))
        for link in re.findall(r"releases/download/[^)\"]+", text):
            self.assertTrue(link.startswith("releases/download/v9.9.9/"), link)
        self.assertNotIn("raster_optimizer-9.9.9.zip", text)        # the QGIS plugin comes from inside QGIS

    def test_the_button_is_in_the_repository(self):
        self.assertTrue((ROOT / release_page.BUTTON.split("/main/")[1]).is_file())


if __name__ == "__main__":
    unittest.main()
