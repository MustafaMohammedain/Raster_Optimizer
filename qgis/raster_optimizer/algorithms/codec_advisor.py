"""Codec Advisor: encodes sample windows of a raster with each codec that fits it and reports size,
speed and (for lossy codecs) error, with an estimate for the whole raster as a COG (the desktop
app's Codec Advisor, compression trial). The speed test of the desktop app is left out: it changes
GDAL's cache and thread settings for the whole process, which would be QGIS's."""
import os

from qgis.core import (QgsProcessingAlgorithm, QgsProcessingException, QgsProcessingOutputString,
                       QgsProcessingParameterBoolean, QgsProcessingParameterEnum,
                       QgsProcessingParameterFileDestination, QgsProcessingParameterRasterLayer)
from qgis.PyQt.QtGui import QIcon

from ..engine import bench
from ..gdal_scope import engine_gdal
from . import report
from .base import HERE, layer_file

SAMPLES = [1024, 2048, 4096]


class TrialFeedback:
    """The engine's feedback calls for one trial: rows are kept for the report (they are codec
    candidates, not files, so they carry no status), messages go to the log."""

    def __init__(self, qgs_feedback):
        self.fb = qgs_feedback
        self.meta = None
        self.rows = []
        self._i, self._n = 0, 0

    def push_info(self, text):
        for line in str(text).splitlines() or [""]:
            self.fb.pushInfo(line)

    def file_result(self, row):
        if isinstance(row, dict) and row.get("kind") == "meta":
            self.meta = row
        elif isinstance(row, dict):
            self.rows.append(row)

    def set_file(self, i, n, name="", index=None):
        self._i, self._n = int(i or 0), int(n or 0)
        if self._n:
            self.fb.setProgress(100.0 * self._i / self._n)

    def set_progress(self, pct):
        if self._n:
            self.fb.setProgress(100.0 * (self._i + float(pct) / 100.0) / self._n)

    def set_stage(self, text):
        self.fb.setProgressText(str(text))

    def is_canceled(self):
        return self.fb.isCanceled()


def best_rows(rows):
    """Smallest lossless and smallest lossy candidate."""
    ok = [r for r in rows if r.get("ok")]
    lossless = sorted((r for r in ok if not r.get("lossy")), key=lambda r: r.get("est_bytes") or 0)
    lossy = sorted((r for r in ok if r.get("lossy")), key=lambda r: r.get("est_bytes") or 0)
    return (lossless[0] if lossless else None), (lossy[0] if lossy else None)


def build_report(meta, rows):
    meta = meta or {}
    lossless, lossy = best_rows(rows)
    body = ["<h1>Codec Advisor: {}</h1>".format(report.esc(meta.get("file"))),
            "<div class=\"muted\">{} x {} px, {} band(s), {}{}; source {} ({}). Sample: {} window(s), {:,} px.</div>"
            .format(meta.get("width"), meta.get("height"), meta.get("bands"), report.esc(meta.get("dtype")),
                    " palette" if meta.get("palette") else "", report.esc(meta.get("src_compression") or "uncompressed"),
                    report.fmt_bytes(meta.get("src_bytes")), meta.get("windows"), int(meta.get("sample_px") or 0))]
    picks = []
    if lossless:
        picks.append("Smallest lossless: <b>{}</b>, about {} as a COG.".format(
            report.esc(lossless["label"]), report.fmt_bytes(lossless.get("est_bytes"))))
    if lossy:
        picks.append("Smallest lossy: <b>{}</b>, about {}{}.".format(
            report.esc(lossy["label"]), report.fmt_bytes(lossy.get("est_bytes")),
            ", PSNR {:.1f} dB".format(lossy["psnr"]) if lossy.get("psnr") else ""))
    body.append("<p>" + "<br>".join(picks) + "</p>")
    table_rows = []
    for r in sorted(rows, key=lambda r: (not r.get("ok"), r.get("est_bytes") or 0)):
        if not r.get("ok"):
            table_rows.append((r.get("label"), ("failed: " + report.esc(r.get("error")), "fail"), "", "", "", "", ""))
            continue
        err = ("PSNR {:.1f} dB".format(r["psnr"]) if r.get("psnr") else
               "max {:.4g}".format(r["max_err"]) if r.get("max_err") else "lossless" if not r.get("lossy") else "")
        table_rows.append((r.get("label"), report.fmt_bytes(r.get("est_bytes")),
                           "{:.1f}%".format(100.0 * (r.get("ratio") or 0)),
                           "{:.0f}".format(r.get("write_mbs") or 0), "{:.0f}".format(r.get("read_mbs") or 0), err,
                           " ".join(r.get("apply") or []) if isinstance(r.get("apply"), list) else report.esc(r.get("apply"))))
    body.append(report.table(table_rows, head=("Codec", "Estimated COG size", "Of raw", "Write MB/s",
                                                "Read MB/s", "Error", "Settings"), numeric=(1, 2, 3, 4)))
    body.append("<p class=\"muted\">Sizes are measured on the sample windows and scaled to the whole raster, "
                "with the overview pyramid. They assume the sample is representative.</p>")
    return "\n".join(body)


class CodecAdvisor(QgsProcessingAlgorithm):
    INPUT = "INPUT"
    SAMPLE = "SAMPLE"
    SPREAD = "SPREAD"
    OUTPUT_HTML = "OUTPUT_HTML"
    BEST_LOSSLESS = "BEST_LOSSLESS"
    BEST_LOSSY = "BEST_LOSSY"

    def createInstance(self):  # noqa: N802 (QGIS name)
        return type(self)()

    def name(self):
        return "codecadvisor"

    def displayName(self):  # noqa: N802 (QGIS name)
        return "Codec Advisor"

    def group(self):
        return ""

    def groupId(self):  # noqa: N802 (QGIS name)
        return ""

    def icon(self):
        return QIcon(os.path.join(HERE, "icons", "advisor.svg"))

    def tags(self):
        return ["codec", "compression", "benchmark", "compare", "advisor", "deflate", "zstd", "lerc", "jpeg", "webp"]

    def shortHelpString(self):  # noqa: N802 (QGIS name)
        return ("Compares the codecs that suit a raster on sample windows of it: size, write and read "
                "speed, and the error of lossy codecs (PSNR or the largest error). Each size is "
                "scaled to the whole raster as a COG, overviews included. Nothing is written next "
                "to the raster; the report opens from the Results Viewer.\n\n"
                "Sample windows spread over the raster give a fairer estimate for rasters with "
                "empty areas.")

    def initAlgorithm(self, config=None):  # noqa: N802 (QGIS name)
        self.addParameter(QgsProcessingParameterRasterLayer(self.INPUT, "Raster layer (a file on disk)"))
        self.addParameter(QgsProcessingParameterEnum(self.SAMPLE, "Sample window (px)",
                                                     [str(s) for s in SAMPLES], defaultValue=1))
        self.addParameter(QgsProcessingParameterBoolean(self.SPREAD, "Spread windows over the raster", True))
        self.addParameter(QgsProcessingParameterFileDestination(self.OUTPUT_HTML, "Report", "HTML files (*.html)"))
        self.addOutput(QgsProcessingOutputString(self.BEST_LOSSLESS, "Smallest lossless codec"))
        self.addOutput(QgsProcessingOutputString(self.BEST_LOSSY, "Smallest lossy codec"))

    def processAlgorithm(self, parameters, context, feedback):  # noqa: N802 (QGIS name)
        path = layer_file(self.parameterAsRasterLayer(parameters, self.INPUT, context))
        if not path:
            raise QgsProcessingException("The Codec Advisor reads raster files on disk; this layer is not a local file.")
        cfg = dict(bench="trial", path=path, sample=SAMPLES[self.parameterAsEnum(parameters, self.SAMPLE, context)],
                   spread=self.parameterAsBool(parameters, self.SPREAD, context))
        tfb = TrialFeedback(feedback)
        with engine_gdal():
            try:
                bench.run_trial(cfg, tfb)
            except Exception as exc:
                raise QgsProcessingException(str(exc))
        out = self.parameterAsFileOutput(parameters, self.OUTPUT_HTML, context)
        report.write(out, "Codec Advisor: " + os.path.basename(path), build_report(tfb.meta, tfb.rows))
        lossless, lossy = best_rows(tfb.rows)
        return {self.OUTPUT_HTML: out, self.BEST_LOSSLESS: lossless["label"] if lossless else "",
                self.BEST_LOSSY: lossy["label"] if lossy else ""}
