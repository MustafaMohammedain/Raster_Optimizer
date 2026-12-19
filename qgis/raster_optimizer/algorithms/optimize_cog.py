"""Optimize (COG): rasters to Cloud Optimized GeoTIFFs (the desktop app's Optimize workspace)."""
from qgis.core import (QgsProcessingException, QgsProcessingParameterBoolean, QgsProcessingParameterEnum,
                       QgsProcessingParameterFeatureSource, QgsProcessingParameterNumber,
                       QgsProcessingParameterString)

from ..engine import cog
from .base import (BLOCKSIZES, FOLDER_TYPES, LEVELS, EngineAlgorithm, advanced, checked_codec, codec_labels,
                   double_type, integer_type, polygon_type)

CODECS = [("AUTO", "Auto-route (a codec for each raster, by its data type)"),
          ("DEFLATE", "DEFLATE (lossless)"), ("ZSTD", "ZSTD (lossless, fast)"), ("LZW", "LZW (lossless)"),
          ("JPEG", "JPEG (lossy, 8-bit RGB / gray)"), ("WEBP", "WebP (lossy, 8-bit RGB / RGBA)"),
          ("LERC", "LERC (lossless / error-bounded, any data type)"),
          ("LERC_DEFLATE", "LERC + DEFLATE (elevation / scientific)"),
          ("LERC_ZSTD", "LERC + ZSTD (elevation / scientific, fast)")]
RESAMPLING = ["AUTO", "AVERAGE", "NEAREST", "BILINEAR", "CUBIC", "LANCZOS"]   # new ones go last: saved models use positions
# Resampling to a new pixel size: the desktop app's list, in its order
PIXEL_RESAMPLING = [("AUTO", "Auto (average for imagery and DEMs, nearest for classes)"),
                    ("AVERAGE", "Average (downsample)"), ("BILINEAR", "Bilinear"), ("CUBIC", "Cubic"),
                    ("CUBICSPLINE", "Cubic spline"), ("LANCZOS", "Lanczos"), ("NEAREST", "Nearest (thematic)"),
                    ("MODE", "Mode (thematic)")]
CLIP_MODES = [("auto", "Auto (transparent for 8-bit RGB, NoData for the rest)"),
              ("alpha", "Transparent (alpha / mask)"), ("nodata", "NoData value")]


class OptimizeToCog(EngineAlgorithm):
    CODEC = "CODEC"
    LEVEL = "LEVEL"
    QUALITY = "QUALITY"
    MAX_Z_ERROR = "MAX_Z_ERROR"
    KEEP_LOSSLESS_LERC = "KEEP_LOSSLESS_LERC"
    BLOCKSIZE = "BLOCKSIZE"
    OVERVIEWS = "OVERVIEWS"
    RESAMPLING = "RESAMPLING"
    MASK_BLACK = "MASK_BLACK"
    PIXEL_SIZE = "PIXEL_SIZE"
    PIXEL_RESAMPLING = "PIXEL_RESAMPLING"
    CLIP = "CLIP"
    CLIP_WHERE = "CLIP_WHERE"
    CLIP_CROP = "CLIP_CROP"
    CLIP_MODE = "CLIP_MODE"
    CLIP_NODATA = "CLIP_NODATA"
    CLIP_ALL_TOUCHED = "CLIP_ALL_TOUCHED"

    default_suffix = "_COG"
    icon_file = "optimize.svg"

    def name(self):
        return "optimizecog"

    def displayName(self):  # noqa: N802 (QGIS name)
        return "Optimize (COG)"

    def tags(self):
        return ["cog", "cloud optimized geotiff", "geotiff", "tiles", "overviews", "pyramids", "web", "stream",
                "convert", "lerc", "dem", "elevation"]

    def shortHelpString(self):  # noqa: N802 (QGIS name)
        return ("Writes a Cloud Optimized GeoTIFF (COG) for each raster: a GeoTIFF with internal tiles, "
                "overviews and a byte layout that lets a reader fetch only the parts it needs, over "
                "HTTP range requests. COGs draw quickly at any zoom in QGIS and stream from cloud "
                "storage, and any software that reads GeoTIFF can open them.\n\n"
                "Inputs: raster layers stored as files, or a folder of rasters ({types}).\n\n"
                "Each output is written to a temporary file, compared with its source (size, bands, "
                "data type, coordinate system, geotransform, NoData), and only then saved under its "
                "name. Inputs are never overwritten, and a cancelled run keeps any earlier output.\n\n"
                "Auto-route picks the codec for each raster: JPEG for 8-bit RGB, ZSTD with the "
                "floating-point predictor for DEMs, DEFLATE for palette and 1-bit maps, ZSTD for the "
                "rest (including RGB + NIR).\n\n"
                "Optional: a new pixel size (in the raster's own units) with a resampling method, and "
                "a clip to polygons (any polygon layer; a SQL filter picks some of its features, and "
                "\"selected features only\" works too). Outside the polygons becomes transparent or "
                "NoData, and the output can be cropped to them.\n\n"
                "Codecs that the GDAL of this QGIS cannot write are marked in the list.\n\n"
                "Rasters are converted one after the other with the GDAL of this QGIS.").format(types=FOLDER_TYPES)

    def initAlgorithm(self, config=None):  # noqa: N802 (QGIS name)
        self.add_input_parameters()
        self.addParameter(QgsProcessingParameterEnum(self.CODEC, "Codec", codec_labels(CODECS), defaultValue=0))
        self.addParameter(QgsProcessingParameterEnum(self.LEVEL, "Compression level (DEFLATE, ZSTD)",
                                                     [t for _, t in LEVELS], defaultValue=1))
        self.addParameter(QgsProcessingParameterNumber(self.QUALITY, "Quality (JPEG, WebP)", integer_type(),
                                                       80, minValue=1, maxValue=100))
        self.addParameter(QgsProcessingParameterNumber(
            self.MAX_Z_ERROR, "LERC max error per pixel (0 = lossless)",
            double_type(), 0.0, minValue=0.0))
        self.addParameter(advanced(QgsProcessingParameterBoolean(
            self.KEEP_LOSSLESS_LERC,
            "Keep LERC at max error 0 for float rasters (default: written as ZSTD with predictor 3, about half the size)",
            False)))
        self.addParameter(QgsProcessingParameterEnum(self.BLOCKSIZE, "Tile size (px)",
                                                     [str(b) for b in BLOCKSIZES], defaultValue=1))
        self.addParameter(QgsProcessingParameterBoolean(self.OVERVIEWS, "Build overviews", True))
        self.addParameter(QgsProcessingParameterEnum(self.RESAMPLING, "Overview resampling", RESAMPLING,
                                                     defaultValue=0))
        self.addParameter(advanced(QgsProcessingParameterBoolean(
            self.MASK_BLACK, "Make black (0,0,0) borders transparent (8-bit RGB)", False)))
        self.addParameter(QgsProcessingParameterNumber(
            self.PIXEL_SIZE, "New pixel size, in the raster's units (0 = keep)", double_type(), 0.0, minValue=0.0))
        self.addParameter(QgsProcessingParameterEnum(
            self.PIXEL_RESAMPLING, "Resampling to the new pixel size", [t for _, t in PIXEL_RESAMPLING],
            defaultValue=0))
        self.addParameter(QgsProcessingParameterFeatureSource(
            self.CLIP, "Clip to polygons", [polygon_type()], optional=True))
        self.addParameter(advanced(QgsProcessingParameterString(
            self.CLIP_WHERE, "Clip: only the features matching (SQL, e.g. name = 'Block A')", "", optional=True)))
        self.addParameter(advanced(QgsProcessingParameterBoolean(
            self.CLIP_CROP, "Clip: crop the output to the polygons", True)))
        self.addParameter(advanced(QgsProcessingParameterEnum(
            self.CLIP_MODE, "Clip: outside the polygons", [t for _, t in CLIP_MODES], defaultValue=0)))
        self.addParameter(advanced(QgsProcessingParameterString(
            self.CLIP_NODATA, "Clip: NoData value (empty = the raster's own, else chosen)", "", optional=True)))
        self.addParameter(advanced(QgsProcessingParameterBoolean(
            self.CLIP_ALL_TOUCHED, "Clip: keep every pixel the polygons touch", False)))
        self.add_band_parameters()
        self.add_output_parameters()

    def clip_cfg(self, parameters, context, feedback):
        """The clip layer as a file the engine (OGR) can open: a layer from a file is used as it is;
        a memory, database or web layer, or "selected features only", is first written to a
        temporary GeoPackage by QGIS."""
        if self.parameterAsSource(parameters, self.CLIP, context) is None:
            return dict(clip_enabled=False)
        path, layer_name = self.parameterAsCompatibleSourceLayerPathAndLayerName(
            parameters, self.CLIP, context, ["gpkg", "shp", "geojson", "fgb"], "gpkg", feedback)
        if not path:
            raise QgsProcessingException("The clip layer could not be read.")
        mode = CLIP_MODES[self.parameterAsEnum(parameters, self.CLIP_MODE, context)][0]
        return dict(clip_enabled=True, clip_path=path, clip_layer=layer_name or "",
                    clip_where=self.parameterAsString(parameters, self.CLIP_WHERE, context) or "",
                    clip_crop=self.parameterAsBool(parameters, self.CLIP_CROP, context),
                    clip_mode=mode,
                    clip_nodata=(self.parameterAsString(parameters, self.CLIP_NODATA, context) or "").strip(),
                    clip_all_touched=self.parameterAsBool(parameters, self.CLIP_ALL_TOUCHED, context))

    def processAlgorithm(self, parameters, context, feedback):  # noqa: N802 (QGIS name)
        not_files, cfg = self.common_cfg(parameters, context)
        codec = checked_codec(CODECS, self.parameterAsEnum(parameters, self.CODEC, context))
        pixel_size = self.parameterAsDouble(parameters, self.PIXEL_SIZE, context)
        cfg.update(self.clip_cfg(parameters, context, feedback))
        cfg.update(self.band_cfg(parameters, context))
        cfg.update(
            mode="cog",
            auto_route=codec == "AUTO",
            compression="DEFLATE" if codec == "AUTO" else codec,
            effort=LEVELS[self.parameterAsEnum(parameters, self.LEVEL, context)][0],
            jpeg_quality=self.parameterAsInt(parameters, self.QUALITY, context),
            max_z_error=self.parameterAsDouble(parameters, self.MAX_Z_ERROR, context),
            keep_lossless_lerc=self.parameterAsBool(parameters, self.KEEP_LOSSLESS_LERC, context),
            blocksize=BLOCKSIZES[self.parameterAsEnum(parameters, self.BLOCKSIZE, context)],
            overviews=self.parameterAsBool(parameters, self.OVERVIEWS, context),
            resampling=RESAMPLING[self.parameterAsEnum(parameters, self.RESAMPLING, context)],
            mask_black=self.parameterAsBool(parameters, self.MASK_BLACK, context),
            pixel_size_enabled=pixel_size > 0,
            pixel_size=pixel_size,
            pixel_resampling=PIXEL_RESAMPLING[self.parameterAsEnum(parameters, self.PIXEL_RESAMPLING, context)][0],
        )
        return self.run_engine(cog.COGConverter().run, cfg, parameters, context, feedback, not_files)
