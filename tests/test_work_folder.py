"""Where the temporary rasters go: next to the output, or on a local drive when the output is on a network drive."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from rasteropt import cog_helpers  # noqa: E402


class Notes:
    def __init__(self):
        self.lines = []

    def pushInfo(self, text):
        self.lines.append(text)


class WorkFolderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = os.path.join(self.tmp.name, "share")
        self.local = os.path.join(self.tmp.name, "local")
        os.makedirs(self.out)
        os.makedirs(self.local)

    def choose(self, network, chosen="", free=1e6, need=1000):
        helper = cog_helpers.HelperMixin()
        helper._cfg = dict(temp_folder=chosen)
        helper._free_disk_mb = lambda folder: free
        notes = Notes()
        kind = lambda path: "network" if any(str(path).startswith(n) for n in network) else "ssd"
        with mock.patch.object(cog_helpers, "drive_kind", kind), \
                mock.patch.object(cog_helpers.tempfile, "gettempdir", lambda: self.local):
            return helper._work_folder(self.out, need, notes), notes.lines

    def test_next_to_the_output_on_a_local_drive(self):
        self.assertEqual(self.choose([]), (self.out, []))
        self.assertEqual(os.listdir(self.local), [])

    def test_local_when_the_output_is_on_a_network_drive(self):
        folder, lines = self.choose([self.out])
        self.assertEqual(folder, os.path.join(self.local, "raster_optimizer"))
        self.assertTrue(os.path.isdir(folder))
        self.assertIn("network drive", lines[0])

    def test_no_room_on_the_local_drive(self):
        folder, lines = self.choose([self.out], free=4000)
        self.assertEqual(folder, self.out)
        self.assertIn("4000 MB free", lines[0])

    def test_the_local_drive_is_a_network_drive_too(self):
        self.assertEqual(self.choose([self.out, self.local])[0], self.out)

    def test_chosen_folder(self):
        chosen = os.path.join(self.tmp.name, "mine", "temp")
        self.assertEqual(self.choose([], chosen=chosen)[0], chosen)
        self.assertTrue(os.path.isdir(chosen))

    def test_only_old_leftovers_of_the_app_are_deleted(self):
        folder = os.path.join(self.local, "raster_optimizer")
        os.makedirs(folder)
        old = time.time() - 3 * 86400
        for name, stamp in (("~cog_clip_old.tif", old), ("~cog_clip_new.tif", None), ("report.tif", old)):
            path = os.path.join(folder, name)
            Path(path).touch()
            if stamp:
                os.utime(path, (stamp, stamp))
        self.choose([self.out])
        self.assertEqual(sorted(os.listdir(folder)), ["report.tif", "~cog_clip_new.tif"])


if __name__ == "__main__":
    unittest.main()
