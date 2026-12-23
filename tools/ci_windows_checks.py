"""Clean-Windows checks for the GDAL setup paths (run by .github/workflows/windows-checks.yml).

Each check drives the app's own code (rasteropt.engine and the GDAL dialog's DepsManager), the
way the desktop app does when a user presses its buttons, and prints PASS or FAIL.

  python tools/ci_windows_checks.py embed  <python.exe> <gdal.whl>
      C: an embeddable Python (no pip, no ensurepip). Install GDAL and Install from file must
         stop with a clear message, not crash.
  python tools/ci_windows_checks.py wheel  <python.exe> <gdal.whl>
      D: a python.org Python with pip. Install from file installs the GDAL wheel with no index
         (offline), the interpreter then counts as a working engine, and a raster converts.
  python tools/ci_windows_checks.py qgis
      B: with QGIS installed, discovery finds its Python and it has a working GDAL.
"""
import os
import subprocess
import sys
import tempfile
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from rasteropt import app, engine  # noqa: E402


def say(ok, what):
    print("{}  {}".format("PASS" if ok else "FAIL", what))
    return bool(ok)


def deps_for(python):
    """The GDAL dialog's DepsManager holding one interpreter, with a stand-in for the app."""
    state = types.SimpleNamespace(engine=None, set_engine=lambda c, chosen="auto": None)
    dm = app.DepsManager(state)
    dm.cands = [engine.probe_candidate(dict(python=python, kind="python"))]
    return dm


def wait(dm, limit=600):
    t0 = time.time()
    while dm.busy and time.time() - t0 < limit:
        time.sleep(0.5)
    return not dm.busy


def check_embed(python, wheel):
    ok = True
    dm = deps_for(python)
    info = dm.cands[0].get("info") or {}
    ok &= say(not info.get("pip"), "embeddable Python reports no pip ({})".format(info.get("version", "?")))
    for label, start in (("Install GDAL", lambda: dm.install_gdal(0)),
                         ("Install from file", lambda: dm.install_wheel_file(0, wheel))):
        dm.log = []
        start()
        ok &= say(wait(dm), label + " finished")
        text = "\n".join(dm.log)
        ok &= say("ensurepip could not add it" in text,
                  label + " stops with the clear no-pip message")
        ok &= say("Traceback" not in text, label + " shows no traceback")
    return ok


def check_wheel(python, wheel):
    ok = True
    dm = deps_for(python)
    ok &= say(not engine.candidate_ok(dm.cands[0]), "no GDAL before the install")
    dm.install_wheel_file(0, wheel)
    ok &= say(wait(dm), "Install from file finished")
    log = "\n".join(dm.log)
    print("\n".join("    " + ln for ln in log.splitlines()[-8:]))
    ok &= say("--no-index" in log, "pip ran with --no-index (works offline)")
    cand = dm.cands[0]
    ok &= say(engine.candidate_ok(cand), "the interpreter now has a usable GDAL ({})".format(
        (cand.get("info") or {}).get("gdal", "none")))
    # convert a small raster with the command line, using that interpreter
    tmp = tempfile.mkdtemp(prefix="ro_ci_")
    src = os.path.join(tmp, "sample.tif")
    make = ("from osgeo import gdal\n"
            "d = gdal.GetDriverByName('GTiff').Create(r'{}', 600, 400, 1, gdal.GDT_Float32)\n"
            "d.SetGeoTransform([500000, 1, 0, 2600000, 0, -1]); d.GetRasterBand(1).Fill(42.5); d = None\n").format(src)
    subprocess.run([python, "-c", make], check=True)
    res = subprocess.run([python, "-m", "rasteropt", "--cli", "cog", src, "-o", os.path.join(tmp, "out"),
                          "-c", "ZSTD"], cwd=ROOT, capture_output=True, text=True)
    outs = [f for f in os.listdir(os.path.join(tmp, "out"))] if os.path.isdir(os.path.join(tmp, "out")) else []
    ok &= say(res.returncode == 0 and outs, "command-line conversion wrote {}".format(outs or "nothing"))
    if res.returncode != 0:
        print(res.stdout[-1500:], res.stderr[-1500:])
    if outs:
        out = os.path.join(tmp, "out", outs[0])
        chk = subprocess.run([python, "-c", "from osgeo import gdal; d = gdal.Open(r'{}'); "
                              "print(d.GetMetadataItem('LAYOUT', 'IMAGE_STRUCTURE'))".format(out)],
                             capture_output=True, text=True)
        ok &= say(chk.stdout.strip() == "COG", "the output is a COG")
    return ok


def check_qgis():
    found = [c for c in engine.discover_candidates()
             if c["kind"] in ("osgeo4w", "conda") or "qgis" in c["python"].lower()]
    ok = say(bool(found), "discovery finds the QGIS Python ({})".format(found[0]["python"] if found else "none"))
    if found:
        c = engine.probe_candidate(found[0])
        ok &= say(engine.candidate_ok(c), "QGIS Python has a usable GDAL ({})".format(
            (c.get("info") or {}).get("gdal", "none")))
    return ok


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    what = argv[0]
    if what == "embed":
        ok = check_embed(argv[1], argv[2])
    elif what == "wheel":
        ok = check_wheel(argv[1], argv[2])
    elif what == "qgis":
        ok = check_qgis()
    else:
        print(__doc__)
        return 2
    print("ALL PASSED" if ok else "SOME CHECKS FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
