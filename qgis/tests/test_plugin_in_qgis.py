"""Runs the plugin inside a real QGIS (headless) and checks what it promises.

    QT_QPA_PLATFORM=offscreen <QGIS Python> qgis/tests/test_plugin_in_qgis.py <folder with test rasters>

The folder needs terrain_dem.tif (Float32 DEM), shaded_relief.tif (8-bit RGB) and landcover.tif
(8-bit with a colour table), as made by tools/make_sample_rasters.py. Checks:
  * metadata.txt reads the way QGIS reads it (configparser with interpolation: a bare "%" would make
    QGIS show "__error__"), and offers QGIS 3.34 to 4.x;
  * the provider and its two algorithms register, and unload removes them;
  * the interface: one Raster Optimizer button in the Plugins toolbar whose menu lists Optimize (COG)
    then Compress (GeoTIFF), the same two entries under Raster > Raster Optimizer, icons that load,
    each entry opening its own tool's dialog, the Processing Toolbox names, and unload removing all
    of it (with a stand-in for QGIS's main window, since there is none in a headless run);
  * a folder scan finds the same file types as the desktop app (here .tif, .img and .asc);
  * Optimize with Auto-route writes three checked COGs (LAYOUT=COG) and loads nothing when asked not to;
  * a codec the data cannot take (JPEG on the DEM) is reported as a failed raster, not a crash;
  * Compress writes DEFLATE GeoTIFFs with the requested level;
  * the outputs match the desktop app's command line (rasteropt --cli, one file at a time), run by
    this test in its own process with this same Python and GDAL, on the same files: COGs byte for
    byte, Compress outputs by pixels and metadata;
  * QGIS's GDAL state is the same after each run: config options, block cache size, and the
    exception mode of gdal, ogr and osr;
  * a cancelled run leaves no output and no temporary file;
  * with GDAL bindings that lack ExceptionMgr (older GDAL), errors are still reported and the
    exception mode is restored.
"""
import glob
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "qgis"))
for p in ("/usr/share/qgis/python/plugins", os.path.join(sys.prefix, "share", "qgis", "python", "plugins"),
          os.path.join(os.environ.get("QGIS_PREFIX_PATH", ""), "python", "plugins")):   # OSGeo4W
    if os.path.isdir(p):
        sys.path.insert(0, p)

from qgis.core import QgsApplication, QgsProcessingFeedback  # noqa: E402
from qgis.PyQt.QtWidgets import QMainWindow, QToolBar  # noqa: E402

DATA = sys.argv[1]
ALG_IDS = ("codecadvisor", "compressgeotiff", "inspect", "optimizecog")
NAMES = ("terrain_dem.tif", "shaded_relief.tif", "landcover.tif")
checks = []


def check(name, ok, detail=""):
    checks.append(ok)
    print(("PASS  " if ok else "FAIL  ") + name + ("  - " + str(detail) if detail else ""))


def gdal_state():
    from osgeo import gdal, ogr, osr
    keys = ("GDAL_NUM_THREADS", "GDAL_TIFF_OVR_BLOCKSIZE", "INTERLEAVE_OVERVIEW", "COMPRESS_OVERVIEW",
            "GDAL_TIFF_INTERNAL_MASK")
    return dict(options={k: gdal.GetConfigOption(k) for k in keys},
                thread_options={k: gdal.GetThreadLocalConfigOption(k, None) for k in keys},
                cache=gdal.GetCacheMax(), exc=(gdal.GetUseExceptions(), ogr.GetUseExceptions(), osr.GetUseExceptions()))


class StandInIface:
    """The parts of QGIS's iface the plugin uses: the main window, the Plugins toolbar and the
    Raster menu."""

    def __init__(self):
        self.window = QMainWindow()
        self.toolbar = QToolBar("Plugins", self.window)
        self.raster_menu = []                       # (sub-menu name, action)

    def mainWindow(self):  # noqa: N802 (QGIS name)
        return self.window

    def addToolBarWidget(self, widget):  # noqa: N802 (QGIS name)
        return self.toolbar.addWidget(widget)

    def addToolBarIcon(self, action):  # noqa: N802 (QGIS name)
        self.toolbar.addAction(action)

    def addDockWidget(self, area, dock):  # noqa: N802 (QGIS name)
        self.window.addDockWidget(area, dock)

    def removeDockWidget(self, dock):  # noqa: N802 (QGIS name)
        self.window.removeDockWidget(dock)

    def removeToolBarIcon(self, action):  # noqa: N802 (QGIS name)
        self.toolbar.removeAction(action)

    def addPluginToRasterMenu(self, name, action):  # noqa: N802 (QGIS name)
        self.raster_menu.append((name, action))

    def removePluginRasterMenu(self, name, action):  # noqa: N802 (QGIS name)
        self.raster_menu.remove((name, action))


def run_app_cli(args, appdata):
    """The desktop app's command line, with its GDAL engine pinned to this Python (and so this GDAL)
    through a settings file in a scratch APPDATA folder."""
    settings = os.path.join(appdata, "Raster Optimizer")
    os.makedirs(settings, exist_ok=True)
    with open(os.path.join(settings, "settings.json"), "w", encoding="utf-8") as fh:
        json.dump({"engine": {"python": sys.executable}}, fh)
    env = dict(os.environ, APPDATA=appdata)
    return subprocess.run([sys.executable, "-m", "rasteropt", "--cli"] + args, cwd=ROOT, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)


def icon_loads(icon):
    return not icon.isNull() and not icon.pixmap(24, 24).isNull()


def check_interface(plugin, iface, processing):
    """The toolbar icon (the workspace), the Raster menu, the icons, the dialogs and the Toolbox names."""
    reg = QgsApplication.processingRegistry()
    order = ["Optimize (COG)", "Compress (GeoTIFF)", "Inspect raster", "Codec Advisor"]
    menu = [(n, a.text()) for n, a in iface.raster_menu]
    check("Raster menu: Raster Optimizer > the workspace, then the four tools",
          menu == [("Raster Optimizer", t) for t in ["Raster Optimizer…"] + order], menu)
    acts = iface.toolbar.actions()
    check("toolbar: one icon, with the logo, that opens the workspace",
          len(acts) == 1 and acts[0].text() == "Raster Optimizer…" and icon_loads(acts[0].icon()),
          [a.text() for a in acts])
    check("menu and toolbar icons load", all(icon_loads(a.icon()) for _, a in iface.raster_menu))

    opened = []
    real = processing.execAlgorithmDialog
    processing.execAlgorithmDialog = lambda alg_id, parameters={}: opened.append(alg_id)
    try:
        for _, action in iface.raster_menu[1:]:
            action.trigger()
    finally:
        processing.execAlgorithmDialog = real
    check("each tool entry opens its own tool",
          opened == ["rasteroptimizer:" + i for i in ("optimizecog", "compressgeotiff", "inspect", "codecadvisor")],
          opened)

    # The dialog itself (shown, not run: exec would wait for a user).
    import processing.tools.general as general
    general.iface = iface
    titles = []
    for alg_id in ["rasteroptimizer:" + i for i in ("optimizecog", "compressgeotiff", "inspect", "codecadvisor")]:
        dlg = processing.createAlgorithmDialog(alg_id)
        # QGIS 4.4 shows the tool in a widget without a window title of its own, so ask which tool it holds
        titles.append(dlg.algorithm().displayName() if dlg is not None else None)
        if dlg is not None:
            dlg.deleteLater()
    check("the tool dialogs open", titles == order, titles)

    from qgis.gui import QgsProcessingToolboxProxyModel
    proxy = QgsProcessingToolboxProxyModel(None, reg)
    root = proxy.parent(proxy.index(0, 0))
    listed = []
    for r in range(proxy.rowCount(root)):
        node = proxy.index(r, 0, root)
        if proxy.data(node) == "Raster Optimizer":
            listed = [proxy.data(proxy.index(i, 0, node)) for i in range(proxy.rowCount(node))]
    # The Toolbox sorts tools by name; a provider cannot set the order.
    toolbox = sorted(order)
    check("Processing Toolbox: Raster Optimizer > Codec Advisor, Compress (GeoTIFF), Inspect raster, Optimize (COG)",
          listed == toolbox, listed)
    check("tool icons load", all(icon_loads(reg.algorithmById("rasteroptimizer:" + i).icon()) for i in ALG_IDS))


def check_new_options(processing, tmp, ins, before):
    """Pixel size, clip (a memory layer, so QGIS writes it to a temporary GeoPackage), the 4th band,
    sparse tiles, codec availability, Inspect and the Codec Advisor."""
    from osgeo import gdal
    from qgis.core import QgsFeature, QgsGeometry, QgsProject, QgsVectorLayer
    dem, rgb = ins[0], ins[1]

    # pixel size: 5 m -> 20 m, average
    out = os.path.join(tmp, "px")
    res = processing.run("rasteroptimizer:optimizecog", {
        "INPUT": [dem], "PIXEL_SIZE": 20.0, "PIXEL_RESAMPLING": 1, "OUTPUT": out, "LOAD": False},
        feedback=QgsProcessingFeedback())
    ds = gdal.Open(res["OUTPUT_FILES"][0]) if res["OUTPUT_FILES"] else None
    gt = ds.GetGeoTransform() if ds else None
    check("pixel size: 5 m DEM written at 20 m", gt is not None and abs(gt[1] - 20.0) < 1e-9
          and ds.RasterXSize == 1536 // 4, (res["DONE"], gt))
    ds = None

    # clip to a polygon from a memory layer, cropped, outside transparent (RGB) / NoData (DEM)
    ref = gdal.Open(rgb)
    x0, px, _, y0, _, py = ref.GetGeoTransform()
    ref = None
    wkt = "POLYGON(({a} {b},{c} {b},{c} {d},{a} {d},{a} {b}))".format(
        a=x0 + 100 * px, b=y0 + 100 * py, c=x0 + 612 * px, d=y0 + 612 * py)
    layer = QgsVectorLayer("Polygon?crs=EPSG:32640&field=name:string", "aoi", "memory")
    feat = QgsFeature(layer.fields())
    feat.setAttributes(["A"])
    feat.setGeometry(QgsGeometry.fromWkt(wkt))
    layer.dataProvider().addFeatures([feat])
    QgsProject.instance().addMapLayer(layer)
    out = os.path.join(tmp, "clip")
    res = processing.run("rasteroptimizer:optimizecog", {
        "INPUT": [rgb, dem], "CLIP": layer.id(), "CLIP_WHERE": "name = 'A'", "OUTPUT": out, "LOAD": False},
        feedback=QgsProcessingFeedback())
    sizes = {}
    for f in res["OUTPUT_FILES"]:
        ds = gdal.Open(f)
        sizes[os.path.basename(f)] = (ds.RasterXSize, ds.RasterYSize, ds.RasterCount,
                                      ds.GetRasterBand(1).GetMaskFlags())
        ds = None
    check("clip: a memory layer with a SQL filter crops both rasters to the polygon",
          res["DONE"] == 2 and all(v[:2] == (512, 512) for v in sizes.values()), (res["DONE"], sizes))
    QgsProject.instance().removeMapLayer(layer.id())
    check("clip: QGIS GDAL state unchanged", gdal_state() == before, gdal_state())

    # 4th band as data, and sparse tiles
    rgba = os.path.join(tmp, "rgba.tif")
    src = gdal.Open(rgb)
    mem = gdal.GetDriverByName("MEM").Create("", 512, 512, 4, gdal.GDT_Byte)
    for i in range(3):
        mem.GetRasterBand(i + 1).WriteRaster(0, 0, 512, 512, src.GetRasterBand(i + 1).ReadRaster(0, 0, 512, 512))
    mem.GetRasterBand(4).Fill(255)
    mem.GetRasterBand(4).SetColorInterpretation(gdal.GCI_AlphaBand)
    mem.SetGeoTransform(src.GetGeoTransform())
    mem.SetProjection(src.GetProjection())
    gdal.GetDriverByName("GTiff").CreateCopy(rgba, mem)
    mem = src = None
    out = os.path.join(tmp, "fourth")
    res = processing.run("rasteroptimizer:optimizecog", {
        "INPUT": [rgba], "FOURTH_BAND": 1, "SPARSE_TILES": True, "OUTPUT": out, "LOAD": False},
        feedback=QgsProcessingFeedback())
    ds = gdal.Open(res["OUTPUT_FILES"][0]) if res["OUTPUT_FILES"] else None
    got = (ds.RasterCount, ds.GetMetadataItem("COMPRESSION", "IMAGE_STRUCTURE")) if ds else None
    check("4th band 'data': a marked alpha band is kept as a 4th lossless band", got == (4, "ZSTD"), got)
    ds = None
    res = processing.run("rasteroptimizer:compressgeotiff", {
        "INPUT": [rgba], "FOURTH_BAND": 2, "CODEC": 0, "OUTPUT": os.path.join(tmp, "fourth_c"), "LOAD": False},
        feedback=QgsProcessingFeedback())
    ds = gdal.Open(res["OUTPUT_FILES"][0]) if res["OUTPUT_FILES"] else None
    got = (ds.RasterCount, ds.GetRasterBand(1).GetMaskFlags()) if ds else None
    check("4th band 'transparency' in Compress: 3 bands and a mask", got == (3, gdal.GMF_PER_DATASET), got)

    # LERC max error in cm on a DEM in feet, and exact NoData edges in JPEG
    feet = os.path.join(tmp, "feet.tif")
    drv = gdal.GetDriverByName("GTiff")
    ds = drv.Create(feet, 300, 300, 1, gdal.GDT_Float32)
    ds.GetRasterBand(1).SetUnitType("ft")
    ds.GetRasterBand(1).WriteRaster(0, 0, 300, 300, struct.pack("90000f", *(200 + (i * 7919 % 1000) / 50 for i in range(90000))))
    ds = None
    holed = os.path.join(tmp, "holed.tif")
    ds = drv.Create(holed, 300, 300, 3, gdal.GDT_Byte)
    for i in range(1, 4):
        ds.GetRasterBand(i).SetNoDataValue(0)
        ds.GetRasterBand(i).WriteRaster(0, 0, 300, 300, bytes(0 if x < 77 + y // 3 else 90 + x * y % 100
                                                              for y in range(300) for x in range(300)))
    ds = None
    units, masks = [], []
    for alg, codec in (("optimizecog", 7), ("compressgeotiff", 7)):
        res = processing.run("rasteroptimizer:" + alg, {"INPUT": [feet], "CODEC": codec, "MAX_Z_ERROR": 1, "MAX_Z_ERROR_UNIT": 1,
                                                        "OUTPUT": os.path.join(tmp, "u_" + alg), "LOAD": False})
        units.append(gdal.Open(res["OUTPUT_FILES"][0]).GetMetadataItem("MAX_Z_ERROR", "IMAGE_STRUCTURE"))
    check("LERC max error: 1 cm is 0.0328 on a DEM in feet", [round(float(u or 0), 4) for u in units] == [0.0328] * 2, units)
    for alg in ("optimizecog", "compressgeotiff"):
        res = processing.run("rasteroptimizer:" + alg, {"INPUT": [holed], "CODEC": 4, "NODATA_MASK": True,
                                                        "OUTPUT": os.path.join(tmp, "m_" + alg), "LOAD": False})
        ds = gdal.Open(res["OUTPUT_FILES"][0])
        mask = ds.GetRasterBand(1).GetMaskBand().ReadRaster(0, 0, 300, 300)
        masks.append(ds.GetRasterBand(1).GetNoDataValue() is None and all(
            (mask[y * 300 + x] == 0) == (x < 77 + y // 3) for y in range(300) for x in range(300)))
        ds = None
    check("exact NoData edges: the JPEG mask is the NoData area, pixel for pixel", masks == [True, True], masks)
    ds = None

    # codec availability: the menu keeps its order; a missing codec is marked and refused
    import raster_optimizer.algorithms.base as base
    real = base.gtiff_codecs
    base.gtiff_codecs = lambda: real() - {"WEBP"}
    try:
        alg = QgsApplication.processingRegistry().createAlgorithmById("rasteroptimizer:optimizecog")
        labels = alg.parameterDefinition("CODEC").options()
        fb = QgsProcessingFeedback()
        try:
            processing.run(alg, {"INPUT": [rgb], "CODEC": 5, "OUTPUT": os.path.join(tmp, "nowebp"), "LOAD": False},
                           feedback=fb)
            refused = None
        except Exception as exc:
            refused = str(exc)
    finally:
        base.gtiff_codecs = real
    check("codecs: one this GDAL lacks is marked, keeps its place and is refused with the reason",
          "not in this QGIS" in labels[5] and labels[1].startswith("DEFLATE") and refused is not None
          and "WEBP" in refused, (labels[5], refused))

    # Inspect
    out_html = os.path.join(tmp, "inspect.html")
    res = processing.run("rasteroptimizer:inspect", {"INPUT": rgb, "OUTPUT_HTML": out_html},
                         feedback=QgsProcessingFeedback())
    with open(out_html, encoding="utf-8") as fh:
        page = fh.read()
    check("inspect: report written; a raw strip TIFF is not a COG", res["IS_COG"] is False
          and "Streaming checks" in page and "shaded_relief.tif" in page, (res["IS_COG"], res["COMPRESSION"]))
    cog_out = glob.glob(os.path.join(tmp, "cog", "shaded_relief_COG.tif"))[0]
    # QGIS itself saves approximate statistics in an .aux.xml when it opens a raster as a layer;
    # Inspect must leave that file exactly as QGIS left it.
    from qgis.core import QgsRasterLayer
    lyr = QgsRasterLayer(cog_out, "c")
    del lyr

    def aux():
        if not os.path.exists(cog_out + ".aux.xml"):
            return None
        with open(cog_out + ".aux.xml", "rb") as fh:
            return fh.read()
    aux_before = aux()
    res = processing.run("rasteroptimizer:inspect", {"INPUT": cog_out, "OUTPUT_HTML": out_html},
                         feedback=QgsProcessingFeedback())
    check("inspect: an Optimize output is a valid COG", res["IS_COG"] is True, res)
    check("inspect: the .aux.xml next to the raster is as QGIS left it", aux() == aux_before)

    # Codec Advisor
    out_html = os.path.join(tmp, "advisor.html")
    res = processing.run("rasteroptimizer:codecadvisor", {"INPUT": dem, "SAMPLE": 0, "OUTPUT_HTML": out_html},
                         feedback=QgsProcessingFeedback())
    with open(out_html, encoding="utf-8") as fh:
        page = fh.read()
    check("codec advisor: lossless pick for the DEM and a report", bool(res["BEST_LOSSLESS"])
          and "Estimated COG size" in page, (res["BEST_LOSSLESS"], res["BEST_LOSSY"]))
    check("inspect / advisor: QGIS GDAL state unchanged", gdal_state() == before, gdal_state())


def wait_for(ws, timeout=300):
    """Runs the event loop until the workspace's background task reports back."""
    import time
    from qgis.PyQt.QtCore import QCoreApplication
    got = []
    ws.finishedRun.connect(lambda ok, res: got.append((ok, res)))
    end = time.time() + timeout
    while not got and time.time() < end:
        QCoreApplication.processEvents()
        time.sleep(0.02)
    return got[0] if got else (None, None)


def check_workspace(plugin, iface, tmp, ins, before):
    """The toolbar icon opens the workspace; it docks and floats; it runs the tools in a QGIS task."""
    from qgis.core import QgsProject, QgsSettings
    QgsSettings().setValue("raster_optimizer/docked", False)
    iface.toolbar.actions()[0].trigger()
    ws = plugin.workspace
    check("workspace: the toolbar icon opens it, floating", ws is not None and ws.isVisible() and not ws.is_docked())
    check("workspace: a tab per tool, built from the algorithms' parameters",
          [ws.tabs.tabText(i) for i in range(ws.tabs.count())]
          == ["Optimize (COG)", "Compress (GeoTIFF)", "Report", "Log"]
          and {"CODEC", "PIXEL_SIZE", "CLIP", "FOURTH_BAND", "SPARSE_TILES"} <= set(ws.forms["optimizecog"].getters),
          sorted(ws.forms["optimizecog"].getters))
    ws.set_docked(True)
    docked_ok = ws.is_docked() and ws._dock is not None and ws._dock.widget() is ws._body and not ws.isVisible()
    ws.set_docked(False)
    check("workspace: Dock moves it into a QGIS dock, Float brings it back",
          docked_ok and not ws.is_docked() and ws._body.parent() is ws and ws.isVisible())
    check("workspace: remembers docked / floating", str(QgsSettings().value("raster_optimizer/docked")).lower() == "false")

    ws.set_files([])
    ws.add_files(ins)
    ws.outEdit.setText(os.path.join(tmp, "ws_cog"))
    ws.loadChk.setChecked(True)
    ws.tabs.setCurrentIndex(0)
    params = ws.parameters()
    check("workspace: parameters for Processing (inputs, output, suffix, the form)",
          params["INPUT"] == ins and params["SUFFIX"] == "_COG" and params["CODEC"] == 0 and params["CLIP"] is None,
          {k: params[k] for k in ("SUFFIX", "CODEC", "IF_EXISTS")})
    n_layers = len(QgsProject.instance().mapLayers())
    ws.run_tool()
    ok, res = wait_for(ws)
    check("workspace: Optimize runs in a background task and loads the outputs",
          ok is True and res.get("DONE") == 3 and len(QgsProject.instance().mapLayers()) == n_layers + 3,
          (ok, res and res.get("DONE")))
    check("workspace: QGIS GDAL state unchanged after a background run", gdal_state()["options"] == before["options"]
          and gdal_state()["cache"] == before["cache"], gdal_state())
    # clip with "Selected features only", from the workspace (a background task): two polygons, one selected
    from osgeo import gdal
    from qgis.core import QgsFeature, QgsGeometry, QgsVectorLayer
    ref = gdal.Open(ins[1])
    x0, px, _, y0, _, py = ref.GetGeoTransform()
    ref = None

    def square(c0, c1):
        return QgsGeometry.fromWkt("POLYGON(({a} {b},{c} {b},{c} {d},{a} {d},{a} {b}))".format(
            a=x0 + c0 * px, b=y0 + c0 * py, c=x0 + c1 * px, d=y0 + c1 * py))
    aoi = QgsVectorLayer("Polygon?crs=EPSG:32640&field=name:string", "aoi_sel", "memory")
    feats = []
    for name, (c0, c1) in (("small", (100, 356)), ("large", (0, 1536))):
        f = QgsFeature(aoi.fields())
        f.setAttributes([name])
        f.setGeometry(square(c0, c1))
        feats.append(f)
    aoi.dataProvider().addFeatures(feats)
    QgsProject.instance().addMapLayer(aoi)
    aoi.selectByExpression("name = 'small'")
    clip_box = ws.forms["optimizecog"].widgets["CLIP"]
    clip_box.combo.setLayer(aoi)
    clip_box.selected.setChecked(True)
    ws.set_files([ins[1]])
    ws.outEdit.setText(os.path.join(tmp, "ws_clip_sel"))
    ws.loadChk.setChecked(False)
    ws.run_tool()
    ok, res = wait_for(ws)
    ds = gdal.Open(res["OUTPUT_FILES"][0]) if ok and res.get("OUTPUT_FILES") else None
    got = (ds.RasterXSize, ds.RasterYSize) if ds else None
    ds = None
    check("workspace: clip with 'Selected features only' uses just the selected polygon", got == (256, 256),
          (ok, got))
    clip_box.combo.setLayer(None)
    clip_box.selected.setChecked(False)
    QgsProject.instance().removeMapLayer(aoi.id())
    ws.set_files(ins)

    ws.table.selectRow(1)
    ws.run_report("inspect")
    ok, res = wait_for(ws)
    check("workspace: Inspect shows its report in the Report tab",
          ok is True and ws.tabs.currentWidget() is ws.report and "Streaming checks" in ws.report.toHtml(), ok)
    QgsProject.instance().removeAllMapLayers()
    ws.set_docked(True)                      # unload must take a docked workspace down too


def main():
    QgsApplication.setPrefixPath("/usr", True)
    # A throwaway profile, so that the QgsSettings the workspace saves (docked, output folder) never
    # reach a real profile. QGIS reads the variable when the application is created.
    profile = tempfile.mkdtemp(prefix="ro_qgis_profile_")
    os.environ["QGIS_CUSTOM_CONFIG_PATH"] = profile
    app = QgsApplication([], True)          # with widgets, for the toolbar and menu checks
    app.initQgis()
    from processing.core.Processing import Processing
    import processing
    Processing.initialize()
    from osgeo import gdal

    import build_plugin
    build_plugin.build(keep_folder=True)
    sys.path.insert(0, os.path.join(ROOT, "dist"))
    import configparser
    meta = configparser.ConfigParser()
    meta.read(os.path.join(ROOT, "dist", "raster_optimizer", "metadata.txt"), encoding="utf-8")
    try:
        values = {k: meta.get("general", k) for k in meta["general"]}
    except configparser.Error as exc:
        values = {"error": str(exc)}
    check("metadata.txt reads as QGIS reads it; QGIS 3.34 to 4.x",
          "error" not in values
          and (values.get("qgisminimumversion"), values.get("qgismaximumversion")) == ("3.34", "4.99"),
          {k: values.get(k) for k in ("qgisminimumversion", "qgismaximumversion", "version", "error")})

    import raster_optimizer as plug
    iface = StandInIface()
    plugin = plug.classFactory(iface)
    plugin.initGui()
    reg = QgsApplication.processingRegistry()
    ids = sorted(a.id() for a in reg.algorithms() if a.provider() and a.provider().id() == "rasteroptimizer")
    check("provider and algorithms registered", ids == ["rasteroptimizer:" + i for i in ALG_IDS], ids)
    print("QGIS", app.applicationVersion() if hasattr(app, "applicationVersion") else "", "GDAL", gdal.__version__)
    check_interface(plugin, iface, processing)

    tmp = tempfile.mkdtemp(prefix="ro_qgis_")
    src = os.path.join(tmp, "src")
    os.makedirs(src)
    for f in NAMES:
        shutil.copy2(os.path.join(DATA, f), src)
    ins = [os.path.join(src, f) for f in NAMES]
    before = gdal_state()

    # 1. Optimize, Auto-route
    out1 = os.path.join(tmp, "cog")
    res = processing.run("rasteroptimizer:optimizecog", {
        "INPUT": ins, "CODEC": 0, "OUTPUT": out1, "LOAD": False}, feedback=QgsProcessingFeedback())
    check("optimize: 3 written, 0 failed", (res["DONE"], res["FAILED"]) == (3, 0), res)
    layouts = []
    for f in sorted(res["OUTPUT_FILES"]):
        ds = gdal.Open(f)
        layouts.append((os.path.basename(f), ds.GetMetadataItem("LAYOUT", "IMAGE_STRUCTURE"),
                        ds.GetMetadataItem("COMPRESSION", "IMAGE_STRUCTURE")))
        ds = None
    check("optimize: outputs are COGs, codec per raster",
          all(lay[1] == "COG" for lay in layouts) and len(layouts) == 3, layouts)
    check("optimize: QGIS GDAL state unchanged", gdal_state() == before, gdal_state())
    check("optimize: no temporary files left", not glob.glob(os.path.join(out1, ".*")), os.listdir(out1))

    # 2. JPEG on a Float32 DEM: reported, not a crash
    out2 = os.path.join(tmp, "jpeg")
    fb = QgsProcessingFeedback()
    errors = []
    fb.reportError = lambda text, fatal=False: errors.append(text)
    res = processing.run("rasteroptimizer:optimizecog", {
        "INPUT": [ins[0], ins[1]], "CODEC": 4, "OUTPUT": out2, "LOAD": False}, feedback=fb)
    check("JPEG on the DEM: 1 written, 1 failed", (res["DONE"], res["FAILED"]) == (1, 1), res)
    check("JPEG on the DEM: the reason is reported", any("terrain_dem" in e and "JPEG" in e for e in errors), errors)

    # 3. Compress, DEFLATE 9
    out3 = os.path.join(tmp, "deflate")
    res = processing.run("rasteroptimizer:compressgeotiff", {
        "INPUT": ins, "CODEC": 1, "ZLEVEL": 9, "OUTPUT": out3, "LOAD": False}, feedback=QgsProcessingFeedback())
    check("compress: 3 written", (res["DONE"], res["FAILED"]) == (3, 0), res)
    comp = []
    for f in sorted(res["OUTPUT_FILES"]):
        ds = gdal.Open(f)
        comp.append(ds.GetMetadataItem("COMPRESSION", "IMAGE_STRUCTURE"))
        ds = None
    check("compress: DEFLATE", comp == ["DEFLATE"] * 3, comp)
    check("compress: QGIS GDAL state unchanged", gdal_state() == before, gdal_state())

    # 4. Same result as the desktop app. Both read a folder of plain copies: a raster opened as a QGIS
    #    layer can get a .aux.xml with statistics from QGIS (GDAL's PAM), which the engine then
    #    carries into the output, so layer inputs are not compared. COGs must be byte-identical.
    #    Multi-threaded GTiff writes put tiles in the order they finish, so two runs of the app
    #    itself can differ in byte order: Compress outputs are compared by pixels and metadata.
    import numpy as np
    same_src = os.path.join(tmp, "same")
    os.makedirs(same_src)
    for f in NAMES:
        shutil.copy2(os.path.join(DATA, f), same_src)
    app_files = [os.path.join(same_src, f) for f in NAMES]
    app_out = os.path.join(tmp, "app")
    cog_args = ["cog"] + app_files + ["-o", os.path.join(app_out, "cog"), "--auto-route", "-q", "80",
                                      "--files-at-once", "1"]
    deflate_args = ["compress"] + app_files + ["-o", os.path.join(app_out, "deflate"), "-c", "DEFLATE", "-l", "9",
                                               "--files-at-once", "1"]
    appdata = os.path.join(tmp, "appdata")
    runs = [run_app_cli(cog_args, appdata), run_app_cli(deflate_args, appdata)]
    used = [ln.strip() for ln in runs[0].stdout.splitlines() if ln.strip().startswith(("GDAL ", "Python "))]
    check("desktop app ran with this Python and GDAL", all(r.returncode == 0 for r in runs)
          and any(gdal.__version__ in ln for ln in used), (used, [r.returncode for r in runs]))
    plug_out = os.path.join(tmp, "plugin")
    processing.run("rasteroptimizer:optimizecog", {
        "INPUT_FOLDER": same_src, "CODEC": 0, "QUALITY": 80, "OUTPUT": os.path.join(plug_out, "cog"),
        "LOAD": False}, feedback=QgsProcessingFeedback())
    processing.run("rasteroptimizer:compressgeotiff", {
        "INPUT_FOLDER": same_src, "CODEC": 1, "ZLEVEL": 9, "OUTPUT": os.path.join(plug_out, "deflate"),
        "LOAD": False}, feedback=QgsProcessingFeedback())
    same = []
    for f in sorted(glob.glob(os.path.join(app_out, "cog", "*.tif"))):
        with open(f, "rb") as a, open(os.path.join(plug_out, "cog", os.path.basename(f)), "rb") as b:
            same.append((os.path.basename(f), a.read() == b.read()))
    check("COG: same bytes as the desktop app", len(same) == 3 and all(s for _, s in same), same)
    same = []
    for f in sorted(glob.glob(os.path.join(app_out, "deflate", "*.tif"))):
        a, b = gdal.Open(f), gdal.Open(os.path.join(plug_out, "deflate", os.path.basename(f)))
        same.append((os.path.basename(f), np.array_equal(a.ReadAsArray(), b.ReadAsArray())
                     and a.GetMetadata("IMAGE_STRUCTURE") == b.GetMetadata("IMAGE_STRUCTURE")
                     and a.GetGeoTransform() == b.GetGeoTransform()
                     and a.GetProjection() == b.GetProjection()))
        a = b = None
    check("Compress: same pixels and metadata as the desktop app", len(same) == 3 and all(s for _, s in same), same)

    # 5. A folder: the same file types as the desktop app's scan (.img and .asc as well as .tif)
    folder = os.path.join(tmp, "folder")
    os.makedirs(folder)
    shutil.copy2(ins[2], folder)
    gdal.Translate(os.path.join(folder, "landcover_hfa.img"), ins[2], format="HFA")
    gdal.Translate(os.path.join(folder, "dem_grid.asc"), ins[0], format="AAIGrid", srcWin=[0, 0, 200, 200])
    out5 = os.path.join(tmp, "from_folder")
    res = processing.run("rasteroptimizer:optimizecog", {
        "INPUT_FOLDER": folder, "CODEC": 0, "OUTPUT": out5, "LOAD": False}, feedback=QgsProcessingFeedback())
    written = sorted(f for f in os.listdir(out5) if f.endswith(".tif")) if os.path.isdir(out5) else []
    check("folder scan: .tif, .img and .asc all optimized", (res["DONE"], res["FAILED"]) == (3, 0)
          and written == ["dem_grid_COG.tif", "landcover_COG.tif", "landcover_hfa_COG.tif"]
          and not [f for f in os.listdir(out5) if f.startswith(".")], (res, sorted(os.listdir(out5))))

    # 6. Cancel at the first progress: nothing written, nothing left behind
    out4 = os.path.join(tmp, "cancel")

    class Cancel(QgsProcessingFeedback):
        def setProgress(self, p):  # noqa: N802
            super().setProgress(p)
            if p > 0:
                self.cancel()
    res = processing.run("rasteroptimizer:optimizecog", {
        "INPUT": ins, "CODEC": 0, "OUTPUT": out4, "LOAD": False}, feedback=Cancel())
    left = os.listdir(out4) if os.path.isdir(out4) else []
    check("cancel: no file written or left behind", res["DONE"] == 0 and not left, (res, left))
    check("cancel: QGIS GDAL state unchanged", gdal_state() == before, gdal_state())

    # 7. GDAL bindings without ExceptionMgr: exceptions are switched on and off by hand
    from osgeo import ogr, osr
    managers = {m: m.ExceptionMgr for m in (gdal, ogr, osr) if hasattr(m, "ExceptionMgr")}
    for m in managers:
        del m.ExceptionMgr
    try:
        fb = QgsProcessingFeedback()
        errors = []
        fb.reportError = lambda text, fatal=False: errors.append(text)
        res = processing.run("rasteroptimizer:optimizecog", {
            "INPUT": [ins[0], ins[1]], "CODEC": 4, "OUTPUT": os.path.join(tmp, "no_mgr"), "LOAD": False}, feedback=fb)
        check("without ExceptionMgr: the DEM is reported, the RGB written, the mode restored",
              (res["DONE"], res["FAILED"]) == (1, 1) and any("JPEG" in e for e in errors)
              and gdal_state() == before, (res["DONE"], res["FAILED"], errors, gdal_state()["exc"]))
    finally:
        for m, mgr in managers.items():
            m.ExceptionMgr = mgr

    check_new_options(processing, tmp, ins, before)
    check_workspace(plugin, iface, tmp, ins, before)

    plugin.unload()
    ids = [a.id() for a in reg.algorithms() if a.provider() and a.provider().id() == "rasteroptimizer"]
    check("unload removes the provider", not ids, ids)
    check("unload removes the toolbar button and the Raster menu entries",
          not iface.toolbar.actions() and not iface.raster_menu, (iface.toolbar.actions(), iface.raster_menu))
    from qgis.PyQt.QtCore import QCoreApplication
    from qgis.PyQt.QtWidgets import QDockWidget
    QCoreApplication.processEvents()
    docks = [d for d in iface.window.findChildren(QDockWidget) if d.objectName() == "RasterOptimizerDock" and d.isVisible()]
    check("unload removes a docked workspace", plugin.workspace is None and not docks, docks)
    shutil.rmtree(tmp, ignore_errors=True)
    print("\n{}/{} checks passed".format(sum(checks), len(checks)))
    app.exitQgis()
    shutil.rmtree(profile, ignore_errors=True)
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
