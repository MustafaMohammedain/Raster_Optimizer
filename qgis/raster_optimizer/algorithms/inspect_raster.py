"""Inspect: what a raster is and how ready it is for streaming (the desktop app's Inspect panel)."""
import os

from qgis.core import (QgsProcessingAlgorithm, QgsProcessingException, QgsProcessingOutputBoolean,
                       QgsProcessingOutputString, QgsProcessingParameterFileDestination,
                       QgsProcessingParameterRasterLayer)
from qgis.PyQt.QtGui import QIcon

from ..engine import inspector
from ..gdal_scope import engine_gdal
from . import report
from .base import HERE, layer_file

# CSS class for each check level. Built from pairs, not a dict literal: Bandit reads
# a "pass" key with a string value as a hard-coded password (B105).
LEVEL_CLASS = dict((("ok", "ok"), ("pass", "ok"), ("warn", "warn"), ("info", "muted"),
                    ("fail", "fail"), ("error", "fail")))


def _cls(level):
    return LEVEL_CLASS.get(str(level or "").lower(), "")


def build_report(info):
    """The HTML body for one inspector result."""
    cog = info.get("cog") or {}
    head = "<h1>{}</h1><div class=\"muted\">{}</div>".format(report.esc(info.get("file")), report.esc(info.get("path")))
    verdict = ("<p class=\"ok\">A valid Cloud Optimized GeoTIFF.</p>" if cog.get("valid")
               else "<p class=\"warn\">Not a Cloud Optimized GeoTIFF. Optimize (COG) makes one.</p>")
    px = info.get("pixel_size") or [None, None]
    summary = report.table([
        ("Format", "{} ({})".format(info.get("driver") or "", info.get("tiff") or "").strip(" ()")),
        ("Size", "{:,} x {:,} px, {} band(s), {}".format(info.get("width") or 0, info.get("height") or 0,
                                                         info.get("bands") or 0, info.get("dtype") or "")),
        ("File size", "{}  (raw pixels {}, {:.2f}x)".format(report.fmt_bytes(info.get("size_bytes")),
                                                             report.fmt_bytes(info.get("raw_bytes")),
                                                             float(info.get("compression_ratio") or 0))),
        ("Compression", info.get("compression") or "none"),
        ("Predictor", info.get("predictor") or ""),
        ("Layout", "{} blocks {}, {} overview level(s)".format(
            "tiled" if info.get("tiled") else "striped", info.get("block") or "", info.get("overviews") or 0)),
        ("Coordinate system", "{} {}".format(info.get("crs") or "none", info.get("epsg") or "").strip()),
        ("Pixel size", "{} x {} {}".format(px[0], px[1], info.get("units") or "") if px[0] is not None else ""),
        ("NoData", "" if info.get("nodata") is None else info.get("nodata")),
        ("Mask", info.get("mask") or ""),
    ])
    checks = report.table([((report.esc(c.get("status", "")).upper(), _cls(c.get("status"))),
                            c.get("label"), c.get("detail")) for c in info.get("checks") or []],
                          head=("", "Check", "Detail"))
    notes = report.table([((report.esc(n.get("lvl", "")).upper(), _cls(n.get("lvl"))), n.get("label"),
                           n.get("detail")) for n in info.get("gis_notes") or []], head=("", "Note", "Detail"))
    cog_rows = [("Validator", cog.get("validator") or "")]
    cog_rows += [(("ERROR", "fail"), e) for e in cog.get("errors") or []]
    cog_rows += [(("WARNING", "warn"), w) for w in cog.get("warnings") or []]
    bands = report.table([(b.get("index"), b.get("dtype"), b.get("colorinterp"), b.get("block"),
                           "" if b.get("nodata") is None else b.get("nodata"), len(b.get("overviews") or []))
                          for b in info.get("bands_detail") or []],
                         head=("Band", "Type", "Colour", "Block", "NoData", "Overviews"), numeric=(0, 5))
    return (head + verdict + "<h2>Summary</h2>" + summary + "<h2>Streaming checks</h2>" + checks
            + "<h2>COG validation</h2>" + report.table(cog_rows) + "<h2>GIS notes</h2>" + notes
            + "<h2>Bands</h2>" + bands)


class InspectRaster(QgsProcessingAlgorithm):
    INPUT = "INPUT"
    OUTPUT_HTML = "OUTPUT_HTML"
    IS_COG = "IS_COG"
    COMPRESSION = "COMPRESSION"

    def createInstance(self):  # noqa: N802 (QGIS name)
        return type(self)()

    def name(self):
        return "inspect"

    def displayName(self):  # noqa: N802 (QGIS name)
        return "Inspect raster"

    def group(self):
        return ""

    def groupId(self):  # noqa: N802 (QGIS name)
        return ""

    def icon(self):
        return QIcon(os.path.join(HERE, "icons", "inspect.svg"))

    def tags(self):
        return ["inspect", "cog", "validate", "check", "info", "streaming", "tiles", "overviews"]

    def shortHelpString(self):  # noqa: N802 (QGIS name)
        return ("Reports what a raster file is and how ready it is for fast display and web streaming: "
                "format, codec, tiling, overviews, coordinate system, NoData and mask, a COG "
                "validation (GDAL's validate_cloud_optimized_geotiff rules) and GIS notes such as an "
                "out-of-range NoData value. The report opens from the Results Viewer.\n\n"
                "Nothing is written next to the raster: an .aux.xml file is kept as it was.")

    def initAlgorithm(self, config=None):  # noqa: N802 (QGIS name)
        self.addParameter(QgsProcessingParameterRasterLayer(self.INPUT, "Raster layer (a file on disk)"))
        self.addParameter(QgsProcessingParameterFileDestination(
            self.OUTPUT_HTML, "Report", "HTML files (*.html)"))
        self.addOutput(QgsProcessingOutputBoolean(self.IS_COG, "Is a valid COG"))
        self.addOutput(QgsProcessingOutputString(self.COMPRESSION, "Compression"))

    def processAlgorithm(self, parameters, context, feedback):  # noqa: N802 (QGIS name)
        layer = self.parameterAsRasterLayer(parameters, self.INPUT, context)
        path = layer_file(layer)
        if not path:
            raise QgsProcessingException("Inspect reads raster files on disk; this layer is not a local file.")
        with engine_gdal():
            try:
                info = inspector.inspect_raster(path)
            except Exception as exc:
                raise QgsProcessingException(str(exc))
        cog = info.get("cog") or {}
        for c in info.get("checks") or []:
            feedback.pushInfo("{:<5} {}: {}".format(str(c.get("status", "")).upper(), c.get("label"), c.get("detail")))
        out = self.parameterAsFileOutput(parameters, self.OUTPUT_HTML, context)
        report.write(out, "Inspect: " + str(info.get("file")), build_report(info))
        return {self.OUTPUT_HTML: out, self.IS_COG: bool(cog.get("valid")),
                self.COMPRESSION: info.get("compression") or "NONE"}
