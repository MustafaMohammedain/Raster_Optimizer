"""Smoke test for the Windows bundle. Run it with the bundled python\\python.exe and a clean
environment (tools/build_windows.ps1 -Test does this):

    "Raster Optimizer 1.4.0\\python\\python.exe" tools\\windows_bundle\\smoke_test.py <expected version>

Checks that everything the app needs comes from the bundle: GDAL (with the COG driver), Tk for the
file dialogs, numpy, the app itself, a real conversion through the command line, and that the app
picks the bundled Python as its GDAL engine.
"""
import os
import subprocess
import sys
import tempfile
import time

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
check("app picks the bundled GDAL engine", bool(picked) and inside(picked),
      picked or engine.probe_candidate(dict(python=sys.executable, kind="python"))["info"])

# The way for very large rasters, on a small one with a lower limit: clip, overviews and COG in parts, on all cores
from osgeo import ogr  # noqa: E402
big = os.path.join(tmp, "ortho.tif")
ds = gdal.GetDriverByName("GTiff").Create(big, 3000, 2600, 4, gdal.GDT_Byte, ["TILED=YES", "COMPRESS=DEFLATE", "ALPHA=YES", "PHOTOMETRIC=RGB"])
ds.SetGeoTransform((500000, 1, 0, 4000000, 0, -1))
pixels = numpy.random.default_rng(2).integers(1, 255, (2600, 3000), dtype="uint8")
alpha = numpy.zeros((2600, 3000), "uint8")
alpha[300:2300, 700:2500] = 255
for i in range(1, 5):
    ds.GetRasterBand(i).WriteArray(alpha if i == 4 else pixels * (alpha > 0))
ds = None
area = os.path.join(tmp, "area.gpkg")
v = ogr.GetDriverByName("GPKG").CreateDataSource(area)
layer = v.CreateLayer("area", None, ogr.wkbPolygon)
f = ogr.Feature(layer.GetLayerDefn())
f.SetGeometry(ogr.CreateGeometryFromWkt("POLYGON((500900 3999600,502300 3999500,502200 3997900,501000 3998000,500900 3999600))"))
layer.CreateFeature(f)
f = layer = v = None
sizes = []
for limit in ("0.5", "1000000"):
    out = os.path.join(tmp, "large" + limit)
    r = subprocess.run([sys.executable, "-m", "rasteropt", "--cli", "cog", big, "-o", out, "-c", "ZSTD", "--clip", area], capture_output=True, text=True,
                       timeout=600, cwd=tmp, env=dict(os.environ, RASTEROPT_PARTS_MIN_MP=limit))
    made = [f for f in os.listdir(out)] if os.path.isdir(out) else []
    if limit == "0.5":
        check("very large rasters: converted in parts", r.returncode == 0 and len(made) == 1 and "Pyramid   : " in r.stdout, (r.stdout + r.stderr)[-600:]
              if r.returncode or "Pyramid   : " not in r.stdout else ", ".join(made))
    o = gdal.Open(os.path.join(out, made[0])) if len(made) == 1 else None
    sizes.append(o and [(o.GetRasterBand(b).Checksum(), o.GetRasterBand(b).GetOverviewCount()) for b in range(1, 5)])
    o = None
check("very large rasters: same pixels as the plain way", bool(sizes[0]) and sizes[0] == sizes[1], sizes)

# A PC where another program has set PROJ_LIB: the bundled GDAL still works, on a raster with a coordinate system
from osgeo import osr  # noqa: E402
srs = osr.SpatialReference()
srs.ImportFromEPSG(32640)
src = os.path.join(tmp, "utm.tif")
ds = gdal.GetDriverByName("GTiff").Create(src, 512, 512, 1, gdal.GDT_Float32)
ds.SetGeoTransform((500000, 1, 0, 2600000, 0, -1))
ds.SetProjection(srs.ExportToWkt())
ds.GetRasterBand(1).Fill(42.5)
ds = None
for label, value in (("wrong", tmp), ("empty", "")):
    out = os.path.join(tmp, "out_" + label)
    r = subprocess.run([sys.executable, "-m", "rasteropt", "--cli", "cog", src, "-o", out, "-c", "ZSTD"],
                       capture_output=True, text=True, timeout=300, cwd=tmp,
                       env=dict(os.environ, PROJ_LIB=value, PROJ_DATA=value, GDAL_DATA=value))
    made = os.listdir(out) if os.path.isdir(out) else []
    o = gdal.Open(os.path.join(out, made[0])) if made else None
    check("conversion with a PROJ_LIB that is " + label,
          r.returncode == 0 and o is not None and o.GetSpatialRef() is not None and o.GetSpatialRef().GetAuthorityCode(None) == "32640",
          "" if r.returncode == 0 else (r.stdout + r.stderr)[-400:])
    o = None


def start_up(home):
    """Seconds until the app's server answers, and until it has found its GDAL engine."""
    import json
    import re
    import urllib.request
    t0 = time.perf_counter()
    app = subprocess.Popen([sys.executable, "-u", "-m", "rasteropt", "--no-browser", "--port", "0"], cwd=home,
                           env=dict(os.environ, APPDATA=home, HOME=home), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        found = next((m for m in (re.search(r"(http://127[.0-9:]+)/[?]t=(\S+)", ln) for ln in app.stdout) if m), None)
        if found is None:
            return None
        request = urllib.request.Request(found.group(1) + "/api/poll",
                                         headers={"X-Token": found.group(2)})
        served = None
        while time.perf_counter() - t0 < 120:
            with urllib.request.urlopen(request, timeout=60) as answer:
                state = json.load(answer)
            served = served or time.perf_counter() - t0
            if state.get("engine"):
                return served, time.perf_counter() - t0
            time.sleep(0.1)
    finally:
        app.terminate()
        app.wait(20)
        app.stdout.close()
    return None


home = tempfile.mkdtemp(prefix="ro_start_")
times = [start_up(home), start_up(home)]                # the first start probes GDAL, the second uses the saved engine
check("start-up: app answering / GDAL ready, first and second start", all(times),
      "; ".join("{:.1f} / {:.1f} s".format(*t) if t else "no answer" for t in times))

print()
print("FAILED: " + ", ".join(failures) if failures else "All checks passed.")
sys.exit(1 if failures else 0)
