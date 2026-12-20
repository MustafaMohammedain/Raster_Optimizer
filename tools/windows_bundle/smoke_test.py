"""Smoke test for the Windows bundle. Run it with the bundled python\\python.exe and a clean
environment (tools/build_windows.ps1 -Test does this):

    "Raster Optimizer 1.2.0\\python\\python.exe" tools\\windows_bundle\\smoke_test.py <expected version>

Checks that everything the app needs comes from the bundle: GDAL (with the COG driver), Tk for the
file dialogs, numpy, the app itself, a real conversion through the command line, and that the app
picks the bundled Python as its GDAL engine.
"""
import os
import subprocess
import sys
import tempfile

BUNDLE = os.path.dirname(os.path.dirname(os.path.abspath(sys.executable)))
failures = []


def check(name, ok, info=""):
    print("{}  {}{}".format("PASS" if ok else "FAIL", name, (": " + str(info)) if info else ""))
    if not ok:
        failures.append(name)


def inside(path):
    return os.path.normcase(os.path.abspath(path)).startswith(os.path.normcase(BUNDLE) + os.sep)


expected = sys.argv[1] if len(sys.argv) > 1 else ""

from osgeo import gdal  # noqa: E402
check("GDAL from the bundle", inside(gdal.__file__), gdal.__version__)
check("COG driver", gdal.GetDriverByName("COG") is not None)

import numpy  # noqa: E402
check("numpy from the bundle", inside(numpy.__file__), numpy.__version__)

try:
    import tkinter
    check("Tk for the file dialogs", inside(tkinter.__file__), tkinter.Tcl().eval("info patchlevel"))
except Exception as exc:
    check("Tk for the file dialogs", False, exc)

try:
    import webview
    import clr  # pythonnet: pywebview's bridge to the Windows window and WebView2
    clr.AddReference("System.Drawing")
    from System.Drawing import Icon  # noqa: F401  (the window icon uses it)
    check("native window parts (pywebview, pythonnet)", inside(webview.__file__), getattr(webview, "__version__", ""))
except Exception as exc:
    check("native window parts (pywebview, pythonnet)", False, exc)

import rasteropt  # noqa: E402
check("app from the bundle", inside(rasteropt.__file__), rasteropt.__version__)
if expected:
    check("app version", rasteropt.__version__ == expected, rasteropt.__version__)

tmp = tempfile.mkdtemp(prefix="ro_smoke_")
src = os.path.join(tmp, "dem.tif")
ds = gdal.GetDriverByName("GTiff").Create(src, 512, 512, 1, gdal.GDT_Float32)
ds.SetGeoTransform((500000, 1, 0, 4000000, 0, -1))
ds.GetRasterBand(1).WriteArray(numpy.random.default_rng(1).random((512, 512), dtype="float32") * 100)
ds = None
out = os.path.join(tmp, "out")
r = subprocess.run([sys.executable, "-m", "rasteropt", "--cli", "cog", src, "-o", out, "-c", "ZSTD"],
                   capture_output=True, text=True, timeout=300, cwd=tmp)
made = [f for f in os.listdir(out)] if os.path.isdir(out) else []
check("command-line conversion", r.returncode == 0 and any(f.lower().endswith(".tif") for f in made),
      ", ".join(made) or (r.stdout + r.stderr)[-400:])
if made:
    o = gdal.Open(os.path.join(out, made[0]))
    check("output is a COG", (o.GetMetadata("IMAGE_STRUCTURE") or {}).get("LAYOUT") == "COG")
    o = None

from rasteropt import engine  # noqa: E402
eng = engine.find_best_engine()
picked = (eng or {}).get("python", "")
check("app picks the bundled GDAL engine", bool(picked) and inside(picked), picked)

print()
print("FAILED: " + ", ".join(failures) if failures else "All checks passed.")
sys.exit(1 if failures else 0)
