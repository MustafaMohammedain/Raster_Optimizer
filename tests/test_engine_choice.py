"""Which GDAL environment the app uses when a PC has several (rasteropt/engine.py, app.AppState).

The interpreters are stand-ins, so no GDAL is needed here. The write test inside the probe is
covered with a real GDAL at the end (skipped without one).
"""
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rasteropt import app, engine  # noqa: E402


def cand(name, gdal, **info):
    full = dict(gdal=gdal, gtiff=True, cog=True, zstd=True, cog_lerc_deflate=True, jpeg=True, cog_webp=True,
                self_test=True)
    full.update(info)
    return dict(python=os.path.join(os.sep, "py", name, "python.exe"), kind="python", info=full)


class TestRanking(unittest.TestCase):
    def best(self, *cands):
        return engine.best_candidate(list(cands))["info"]["gdal"]

    def test_newest_wins_whatever_the_folder_order(self):
        self.assertEqual(self.best(cand("QGIS 3.34", "3.8.5"), cand("QGIS 3.44", "3.13.4")), "3.13.4")
        self.assertEqual(self.best(cand("a", "3.13.4"), cand("b", "3.8.5")), "3.13.4")

    def test_versions_compare_as_numbers(self):
        self.assertEqual(self.best(cand("a", "3.9.3"), cand("b", "3.10.0")), "3.10.0")

    def test_a_normal_release_beats_a_development_build(self):
        for pre in ("3.14.0dev-abc123", "3.14.0beta1", "3.14.0RC1"):
            self.assertEqual(self.best(cand("a", pre), cand("b", "3.13.4")), "3.13.4", pre)
        self.assertEqual(self.best(cand("a", "3.14.0dev-abc123")), "3.14.0dev-abc123")

    def test_a_withdrawn_release_is_the_last_resort(self):
        self.assertEqual(self.best(cand("a", "3.6.0"), cand("b", "3.5.3")), "3.5.3")

    def test_codecs_the_presets_need_come_before_the_version(self):
        self.assertEqual(self.best(cand("a", "3.13.4", zstd=False), cand("b", "3.12.3")), "3.12.3")
        self.assertEqual(self.best(cand("a", "3.13.4", cog=False), cand("b", "3.8.5")), "3.8.5")

    def test_an_environment_that_cannot_write_is_not_used(self):
        broken = cand("a", "3.13.4", self_test=False, self_test_error="proj.db was not found")
        self.assertFalse(engine.candidate_ok(broken))
        self.assertEqual(self.best(broken, cand("b", "3.8.5")), "3.8.5")
        self.assertIsNone(engine.best_candidate([broken]))

    def test_newer_candidate(self):
        old, new = cand("a", "3.8.5"), cand("b", "3.13.4")
        self.assertIs(engine.newer_candidate(old, [old, new]), new)
        self.assertIsNone(engine.newer_candidate(new, [old, new]))
        self.assertIsNone(engine.newer_candidate(old, [old, cand("c", "3.13.4", zstd=False)]))


class TestStartUp(unittest.TestCase):
    """AppState at start: keep, replace or offer."""

    def start(self, saved, cands, busy=False):
        by_path = {c["python"]: c for c in cands}
        state = app.AppState.__new__(app.AppState)
        state.settings = {"engine": saved} if saved else {}
        state.engine, state.engine_checked, state.engine_chosen, state.newer_engine = None, False, "auto", None
        state.job = state.bench = None
        with mock.patch.object(engine, "discover_candidates", lambda: [dict(python=p, kind="python") for p in by_path]), \
                mock.patch.object(engine, "probe_candidate", lambda c: by_path[c["python"]]), \
                mock.patch.object(engine.os.path, "isfile", lambda p: p in by_path), \
                mock.patch.object(engine, "running_in_bundle", lambda: False), \
                mock.patch.object(app, "save_settings", lambda s: None), \
                mock.patch.object(app, "event_log", lambda t: None), \
                mock.patch.object(app.AppState, "_busy", lambda s: busy):
            state._init_engine()
        return state

    def setUp(self):
        self.old, self.new = cand("QGIS 3.34", "3.8.5"), cand("QGIS 3.44", "3.13.4")

    def saved(self, c, **extra):
        return dict(python=c["python"], kind="python", **extra)

    def test_first_start_takes_the_newest(self):
        st = self.start(None, [self.old, self.new])
        self.assertIs(st.engine, self.new)
        self.assertEqual(st.settings["engine"]["chosen"], "auto")

    def test_an_automatic_choice_moves_to_a_newer_gdal(self):
        st = self.start(self.saved(self.old, chosen="auto"), [self.old, self.new])
        self.assertIs(st.engine, self.new)
        self.assertIsNone(st.newer_engine)

    def test_a_running_batch_keeps_its_gdal(self):
        st = self.start(self.saved(self.old, chosen="auto"), [self.old, self.new], busy=True)
        self.assertIs(st.engine, self.old)
        self.assertIs(st.newer_engine, self.new)

    def test_a_choice_by_hand_is_kept_and_the_newer_one_offered(self):
        for saved in (self.saved(self.old, chosen="manual"), self.saved(self.old)):    # second: from an earlier version
            st = self.start(saved, [self.old, self.new])
            self.assertIs(st.engine, self.old)
            self.assertEqual(st.engine_public()["newer"], "3.13.4")
            self.assertEqual(st.settings["engine"]["chosen"], "manual")

    def test_a_saved_environment_that_is_gone_is_replaced(self):
        st = self.start(self.saved(cand("removed", "3.9.0"), chosen="manual"), [self.old, self.new])
        self.assertIs(st.engine, self.new)
        self.assertEqual(st.settings["engine"]["chosen"], "auto")


class TestProbeWriteTest(unittest.TestCase):
    def test_a_missing_proj_database_is_reported(self):
        eng = engine.find_best_engine()
        if not eng:
            self.skipTest("no GDAL environment")
        self.assertTrue(eng["info"]["self_test"])
        env = dict(eng.get("env") or os.environ)
        with tempfile.TemporaryDirectory() as empty:
            env.update(PROJ_DATA=empty, PROJ_LIB=empty)
            env.pop("CONDA_PREFIX", None)
            res = subprocess.run([eng["python"], "-c", engine.PROBE_CODE], capture_output=True, env=env, timeout=90)
        info = engine._parse_probe_stdout(res.stdout.decode("utf-8", "replace"))
        if info.get("self_test"):
            self.skipTest("this GDAL finds its own PROJ database")
        self.assertFalse(engine.candidate_ok({"info": info}))
        self.assertIn("write test failed", info["self_test_error"])

    @unittest.skipIf(os.name == "nt", "the stand-in is a shell script; the Windows smoke test covers the real wheel")
    def test_another_programs_proj_lib_does_not_hide_a_working_gdal(self):
        """The Windows wheel uses its own PROJ database only when PROJ_LIB is not set at all. With a wrong
        or an empty PROJ_LIB the GDAL is still found, and conversions run without that variable."""
        eng = engine.find_best_engine()
        if not eng:
            self.skipTest("no GDAL environment")
        env = dict(eng.get("env") or os.environ)
        found = subprocess.run([eng["python"], "-c", "from osgeo import osr; print(osr.GetPROJSearchPaths()[-1])"],
                               capture_output=True, text=True, env=env, timeout=90).stdout.strip()
        proj = next((p for p in (found, os.path.join(os.path.dirname(os.path.dirname(eng["python"])), "share", "proj"))
                     if os.path.isfile(os.path.join(p, "proj.db"))), None)
        if not proj:
            self.skipTest("the PROJ database of this GDAL was not found")
        with tempfile.TemporaryDirectory() as tmp:
            python = os.path.join(tmp, "python")
            with open(python, "w", encoding="utf-8") as fh:
                fh.write('#!/bin/sh\nif [ -z "${PROJ_LIB+set}" ]; then PROJ_LIB="%s"; else PROJ_LIB="${PROJ_LIB:-/nowhere}"; fi\n'
                         'export PROJ_LIB; PROJ_DATA="$PROJ_LIB"; export PROJ_DATA\nexec "%s" "$@"\n' % (proj, eng["python"]))
            os.chmod(python, 0o755)
            for value in (tmp, ""):
                with self.subTest(PROJ_LIB=value), mock.patch.dict(os.environ, PROJ_LIB=value):
                    os.environ.pop("CONDA_PREFIX", None)
                    raw = subprocess.run([python, "-c", engine.PROBE_CODE], capture_output=True, timeout=90)
                    self.assertIs(engine._parse_probe_stdout(raw.stdout.decode("utf-8", "replace"))["self_test"], False)
                    c = engine.probe_candidate(dict(python=python, kind="python"))
                    self.assertTrue(engine.candidate_ok(c), c["info"])
                    self.assertNotIn("PROJ_LIB", engine.worker_cmd(c, "--worker", "x")[1])

    def test_the_python_of_another_download_is_not_used(self):
        """After an update into a new folder the saved engine is the old folder's Python, which runs the old engine."""
        with tempfile.TemporaryDirectory() as tmp:
            old = os.path.join(tmp, "Raster Optimizer 1.3.0", "python")
            os.makedirs(old)
            for name in ("python.exe", "python313._pth"):
                open(os.path.join(old, name), "w").close()
            saved = dict(python=os.path.join(old, "python.exe"), kind="python", chosen="manual")
            self.assertTrue(engine.another_copy(saved["python"]))
            self.assertFalse(engine.candidate_ok(engine.probe_candidate(dict(saved))))
            best = engine.find_best_engine(saved)
            self.assertNotEqual((best or {}).get("python"), saved["python"])
            with mock.patch.object(engine.sys, "executable", os.path.join(old, "pythonw.exe")):
                self.assertFalse(engine.another_copy(saved["python"]))          # its own copy is fine

    def test_a_good_environment_is_left_alone(self):
        self.assertIsNone(engine.own_data_env({"PATH": "x"}))
        self.assertEqual(engine.own_data_env({"PATH": "x", "PROJ_LIB": ""}), {"PATH": "x"})


if __name__ == "__main__":
    unittest.main()
