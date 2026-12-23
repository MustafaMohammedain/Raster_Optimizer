"""What the two algorithms share: the inputs (raster layers and/or a folder), the output folder,
running the engine, and the outputs (the written files, loaded into the project if asked)."""
import os

from qgis.core import (Qgis, QgsProcessing, QgsProcessingAlgorithm, QgsProcessingContext,
                       QgsProcessingException, QgsProcessingOutputMultipleLayers,
                       QgsProcessingOutputNumber, QgsProcessingParameterBoolean,
                       QgsProcessingParameterEnum, QgsProcessingParameterFile,
                       QgsProcessingParameterFolderDestination, QgsProcessingParameterMultipleLayers,
                       QgsProcessingParameterNumber, QgsProcessingParameterString,
                       QgsProviderRegistry)
from qgis.PyQt.QtGui import QIcon

from ..engine.common import DEFAULT_FILTER
from ..feedback import EngineFeedback
from ..gdal_scope import engine_gdal

HERE = os.path.dirname(os.path.dirname(__file__))

IF_EXISTS = [("overwrite", "Overwrite the existing file"), ("skip", "Skip the raster"),
             ("rename", "Save under a new name (_2)")]
LEVELS = [("fast", "Fast"), ("balanced", "Balanced"), ("max", "Smallest")]
BLOCKSIZES = [256, 512, 1024]
FOLDER_TYPES = ", ".join(p.lstrip("*") for p in DEFAULT_FILTER.split(";") if p)   # .tif, .tiff, ...


def raster_type():
    """The raster layer type, in QGIS 3.36+ spelling when it exists."""
    pst = getattr(Qgis, "ProcessingSourceType", None)
    return pst.Raster if pst is not None else QgsProcessing.SourceType.TypeRaster


def integer_type():
    pnt = getattr(Qgis, "ProcessingNumberParameterType", None)
    return pnt.Integer if pnt is not None else QgsProcessingParameterNumber.Type.Integer


def double_type():
    pnt = getattr(Qgis, "ProcessingNumberParameterType", None)
    return pnt.Double if pnt is not None else QgsProcessingParameterNumber.Type.Double


def folder_behavior():
    pfb = getattr(Qgis, "ProcessingFileParameterBehavior", None)
    return pfb.Folder if pfb is not None else QgsProcessingParameterFile.Behavior.Folder


def advanced(param):
    flag = getattr(Qgis, "ProcessingParameterFlag", None)
    param.setFlags(param.flags() | (flag.Advanced if flag is not None else param.FlagAdvanced))
    return param


# The engine's 4th-band choice (see engine.verify.apply_fourth_band), shared by both tools
FOURTH_BAND = [("auto", "Auto (from how band 4 is marked and what it holds)"),
               ("data", "Data: keep band 4 as a band, lossless (NIR, a 4th measurement)"),
               ("alpha", "Transparency: use band 4 as the mask")]


# Unit of the LERC max error (engine.common.max_error_setting). The raster's own units stay first: models
# saved before there was a choice were made with them.
ERROR_UNITS = [("file", "The raster's own units"),
               ("cm", "cm, converted to each raster's height unit"),
               ("m", "m, converted to each raster's height unit"),
               ("ft", "ft, converted to each raster's height unit")]


def gtiff_codecs():
    """The TIFF codecs the GDAL of this QGIS can write, read from the GTiff driver itself (the
    same check as the Codec Advisor's). LERC_ZSTD needs both LERC and ZSTD."""
    from osgeo import gdal
    drv = gdal.GetDriverByName("GTiff")
    opts = ((drv.GetMetadataItem("DMD_CREATIONOPTIONLIST") or "") if drv else "").replace(" ", "")
    return {c for c in ("DEFLATE", "ZSTD", "LZW", "JPEG", "WEBP", "LERC", "LERC_DEFLATE", "LERC_ZSTD")
            if "<Value>{}</Value>".format(c) in opts}


def codec_labels(codecs):
    """The codec menu. A codec this GDAL lacks keeps its place (saved models and scripts pass the
    menu position) and says it is missing; choosing it stops the run with that reason."""
    have = gtiff_codecs()
    return [t if c == "AUTO" or c in have else "{} (not in this QGIS's GDAL)".format(t) for c, t in codecs]


def checked_codec(codecs, index):
    code = codecs[index][0]
    if code != "AUTO" and code not in gtiff_codecs():
        from osgeo import gdal
        raise QgsProcessingException(
            "The GDAL of this QGIS ({}) cannot write {}. Choose another codec, or Auto-route."
            .format(gdal.__version__, code))
    return code


def polygon_type():
    pst = getattr(Qgis, "ProcessingSourceType", None)
    return pst.VectorPolygon if pst is not None else QgsProcessing.SourceType.TypeVectorPolygon


def layer_file(layer):
    """The file behind a raster layer, or None when it is not a local GDAL file."""
    if layer is None or layer.providerType() != "gdal":
        return None
    path = QgsProviderRegistry.instance().decodeUri("gdal", layer.source()).get("path") or ""
    return path if os.path.isfile(path) else None


class EngineAlgorithm(QgsProcessingAlgorithm):
    """Base for the algorithms that run a batch through the shared engine."""

    INPUT = "INPUT"
    INPUT_FOLDER = "INPUT_FOLDER"
    RECURSIVE = "RECURSIVE"
    SUFFIX = "SUFFIX"
    IF_EXISTS = "IF_EXISTS"
    OUTPUT = "OUTPUT"
    LOAD = "LOAD"
    OUTPUT_FILES = "OUTPUT_FILES"
    DONE = "DONE"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"

    default_suffix = ""
    icon_file = ""                  # a file in icons/, set by each tool (else the plugin icon)

    def createInstance(self):  # noqa: N802 (QGIS name)
        return type(self)()

    def group(self):
        return ""

    def groupId(self):  # noqa: N802 (QGIS name)
        return ""

    def icon(self):
        if self.icon_file:
            return QIcon(os.path.join(HERE, "icons", self.icon_file))
        return QIcon(os.path.join(HERE, "icon.png"))

    # ── parameters shared by both tools ───────────────────────────────────────
    def add_input_parameters(self):
        self.addParameter(QgsProcessingParameterMultipleLayers(
            self.INPUT, "Raster layers (files on disk)", layerType=raster_type(), optional=True))
        self.addParameter(QgsProcessingParameterFile(
            self.INPUT_FOLDER, "Or a folder of rasters ({})".format(FOLDER_TYPES),
            behavior=folder_behavior(), optional=True))
        self.addParameter(QgsProcessingParameterBoolean(self.RECURSIVE, "Include subfolders", False))

    MAX_Z_ERROR = "MAX_Z_ERROR"
    MAX_Z_ERROR_UNIT = "MAX_Z_ERROR_UNIT"

    def add_max_error_parameters(self):
        self.addParameter(QgsProcessingParameterNumber(
            self.MAX_Z_ERROR, "LERC max error per pixel (0 = lossless)", double_type(), 0.0, minValue=0.0))
        self.addParameter(QgsProcessingParameterEnum(
            self.MAX_Z_ERROR_UNIT, "Unit of the LERC max error", [t for _, t in ERROR_UNITS], defaultValue=0))

    def max_error_cfg(self, parameters, context):
        return dict(max_z_error=self.parameterAsDouble(parameters, self.MAX_Z_ERROR, context),
                    max_z_error_unit=ERROR_UNITS[self.parameterAsEnum(parameters, self.MAX_Z_ERROR_UNIT, context)][0])

    FOURTH_BAND = "FOURTH_BAND"
    SPARSE_TILES = "SPARSE_TILES"
    NODATA_MASK = "NODATA_MASK"

    def add_band_parameters(self):
        """4th band, exact NoData edges and sparse tiles: the same advanced settings in both tools."""
        self.addParameter(advanced(QgsProcessingParameterEnum(
            self.FOURTH_BAND, "4th band of 8-bit 4-band rasters", [t for _, t in FOURTH_BAND], defaultValue=0)))
        self.addParameter(advanced(QgsProcessingParameterBoolean(
            self.NODATA_MASK, "Exact NoData edges for JPEG and WebP (store NoData as an on/off mask)", False)))
        self.addParameter(advanced(QgsProcessingParameterBoolean(
            self.SPARSE_TILES, "Leave out empty tiles (sparse files; nodata or fully transparent)", False)))

    def band_cfg(self, parameters, context):
        return dict(fourth_band=FOURTH_BAND[self.parameterAsEnum(parameters, self.FOURTH_BAND, context)][0],
                    nodata_mask=self.parameterAsBool(parameters, self.NODATA_MASK, context),
                    sparse_tiles=self.parameterAsBool(parameters, self.SPARSE_TILES, context))

    def add_output_parameters(self):
        self.addParameter(QgsProcessingParameterString(self.SUFFIX, "Suffix added to each output name",
                                                       self.default_suffix))
        self.addParameter(QgsProcessingParameterEnum(self.IF_EXISTS, "When an output file already exists",
                                                     [t for _, t in IF_EXISTS], defaultValue=2))
        self.addParameter(QgsProcessingParameterFolderDestination(self.OUTPUT, "Output folder"))
        self.addParameter(QgsProcessingParameterBoolean(self.LOAD, "Open the outputs in the project", True))
        self.addOutput(QgsProcessingOutputMultipleLayers(self.OUTPUT_FILES, "Written rasters"))
        self.addOutput(QgsProcessingOutputNumber(self.DONE, "Rasters written"))
        self.addOutput(QgsProcessingOutputNumber(self.FAILED, "Rasters that failed"))
        self.addOutput(QgsProcessingOutputNumber(self.SKIPPED, "Rasters skipped"))

    def common_cfg(self, parameters, context):
        layers = self.parameterAsLayerList(parameters, self.INPUT, context) or []
        files, not_files = [], []
        for lyr in layers:
            path = layer_file(lyr)
            (files.append(path) if path else not_files.append(lyr.name()))
        folder = self.parameterAsFile(parameters, self.INPUT_FOLDER, context) or ""
        if not files and not folder:
            raise QgsProcessingException(
                "Choose raster layers stored as files, or a folder of rasters."
                + (" These layers are not local raster files: {}.".format(", ".join(not_files)) if not_files else ""))
        out = self.parameterAsString(parameters, self.OUTPUT, context)
        if not out:
            raise QgsProcessingException("Choose an output folder.")
        os.makedirs(out, exist_ok=True)
        return not_files, dict(
            input_files=files,
            input_folders=[folder] if folder else [],
            folder_filter=DEFAULT_FILTER,   # the same file types as the desktop app's folder scan
            recursive=self.parameterAsBool(parameters, self.RECURSIVE, context),
            output_folder=out,
            same_folder=False,
            output_suffix=self.parameterAsString(parameters, self.SUFFIX, context),
            if_exists=IF_EXISTS[self.parameterAsEnum(parameters, self.IF_EXISTS, context)][0],
            files_at_once="1",          # one file at a time, in this thread (see gdal_scope)
            cache_mb=0,
        )

    # ── running the engine ────────────────────────────────────────────────────
    def run_engine(self, run, cfg, parameters, context, feedback, not_files):
        for name in not_files:
            feedback.reportError("Left out (not a local raster file): {}".format(name), False)
        efb = EngineFeedback(feedback)
        with engine_gdal():
            try:
                run(cfg, efb)
            except Exception as exc:        # the engine's own errors explain themselves
                raise QgsProcessingException(str(exc))
        rows = [r for r in efb.results if isinstance(r, dict)]
        written = [r["output"] for r in rows if r.get("status") == "OK" and r.get("output")]
        skipped = sum(1 for r in rows if str(r.get("status", "")).startswith("SKIPPED"))
        failed = sum(1 for r in rows if r.get("status") not in ("OK", "SKIPPED", "SKIPPED_LARGER"))
        if self.parameterAsBool(parameters, self.LOAD, context):
            for path in written:
                context.addLayerToLoadOnCompletion(path, QgsProcessingContext.LayerDetails(
                    os.path.splitext(os.path.basename(path))[0], context.project(), self.OUTPUT_FILES))
        feedback.pushInfo("{} written, {} skipped, {} failed.".format(len(written), skipped, failed))
        return {self.OUTPUT: cfg["output_folder"], self.OUTPUT_FILES: written,
                self.DONE: len(written), self.FAILED: failed, self.SKIPPED: skipped}
