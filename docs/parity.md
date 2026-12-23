# Feature parity across the four front-ends

Raster Optimizer runs in four places:

- **Desktop app:** `Raster Optimizer.pyw`, with a web UI and a GDAL engine subprocess.
- **CLI:** `python -m rasteropt --cli`, the same engine.
- **QGIS plugin:** `qgis/raster_optimizer`. Its engine modules are copied from `rasteropt/` at build time.
- **RustGIS plugin:** `rustgis/raster_optimizer`, a re-implementation on rasterio.

The first three share one engine. RustGIS reproduces its rules, and `tests/test_cross_engine.py` checks that it agrees with them.

| Feature | Desktop | CLI | QGIS | RustGIS |
|---|---|---|---|---|
| Optimize (COG) | ✓ | ✓ `cog` | ✓ | ✓ |
| Compress (GeoTIFF) | ✓ | ✓ `compress` | ✓ | ✓ |
| Auto-route | ✓ | ✓ `--auto-route` | ✓ | ✓ |
| DEFLATE, ZSTD, LZW, JPEG, WebP | ✓ | ✓ | ✓ (¹) | ✓ |
| LERC, LERC_DEFLATE, LERC_ZSTD + max error | ✓ | ✓ `--max-z-error` | ✓ | ✓ |
| Max error in cm, m or ft, converted to each raster's height unit | ✓ | ✓ `--max-z-error 1cm` | ✓ | ✓ |
| Lossless LERC on float data written as ZSTD/DEFLATE + predictor 3 | ✓ | ✓ | ✓ | ✓ |
| Exact NoData edges for JPEG and WebP | ✓ | ✓ `--nodata-mask` | ✓ | ✓ |
| Effort level (Fast / Balanced / Smallest) | ✓ | ✓ `--effort` | ✓ | ✓ |
| Pixel size and resampling method | ✓ | ✓ `--pixel-size`, `--pixel-resampling` | ✓ | ✓ |
| Clip to polygons (SQL filter, outside mode, NoData, crop, all-touched) | ✓ | ✓ `--clip…` | ✓ (²) | ✓ (³) |
| 4th band: auto / data / transparency | ✓ | ✓ `--fourth-band` | ✓ | ✓ |
| Sparse tiles (empty tiles left out) | ✓ | ✓ `--sparse` | ✓ | ✓ |
| Black borders → transparent | ✓ | ✓ `--mask-black` | ✓ | ✓ |
| Inspect, with COG validation | ✓ | ✓ `inspect` | ✓ Inspect raster | ✓ |
| Codec Advisor (compression trial) | ✓ | ✓ `bench --kind trial` | ✓ | ✓ |
| Read speed test | ✓ | ✓ `bench --kind speed` | not planned (⁴) | not planned |
| Output size estimate (grid sampling, ± range) | ✓ | ✓ `--dry-run` | not planned (⁵) | not planned |
| Output checked against the source before it is saved, sample pixels included | ✓ | ✓ | ✓ | ✓ |
| Report of a batch as JSON or CSV | not yet | ✓ `--report` | not planned | not planned |
| Compare two rasters pixel by pixel | not yet (⁶) | ✓ `compare` | not planned | not planned |
| Band tools, one NoData value, mosaic, split | not yet (⁶) | ✓ | not planned (⁷) | not planned |
| New coordinate system, web map tiles | not yet (⁶) | ✓ `--to-crs`, `--web-tiles` | not planned (⁷) | not planned |
| STAC items, watched folders | not yet (⁶) | ✓ `--stac`, `--watch` | not planned | not planned |

1. **QGIS codecs.** A codec that the GDAL of this QGIS can't write stays in the menu, marked "(not in this QGIS's GDAL)". If you choose it, the run stops and says why. It isn't removed from the menu because saved models and scripts pass the menu position, and positions have to mean the same codec on every machine.
2. **QGIS clip layers.** Any polygon layer works. A memory, database or web layer, or "Selected features only", is first written to a temporary GeoPackage by QGIS (`parameterAsCompatibleSourceLayerPathAndLayerName`).
3. **RustGIS clip.** For the COG tools. The vector file is read with `pyogrio`, because rasterio cannot; the rules are those of `cog_clip.py`, and `test_cross_engine.py` compares the pixels of both engines. A rotated raster needs the desktop app.
4. **Read speed test in QGIS.** It changes GDAL's cache size and thread count for the whole process, and inside QGIS those settings belong to QGIS.
5. **Size estimate in QGIS.** The estimator samples tiles on several threads, but the QGIS plugin runs the engine in one thread so that its GDAL settings stay thread-local (see `qgis/raster_optimizer/gdal_scope.py`).
6. **Not in the app window yet.** The engine and the command line have it; the screens are being designed.
7. **QGIS has its own tools** for these: Rearrange bands, Merge, Retile and Warp.

## The QGIS workspace

The Plugins toolbar icon opens the Raster Optimizer workspace. It works like the Flight Planner and Raster Shifter windows:

- It floats, or it docks into the QGIS side pane with **Dock** / **Float**, and it remembers which.
- **Pin on top** keeps the floating window in front.
- **Processing…** opens the current tool's Processing dialog with the workspace's settings, for batch mode and models.

The workspace builds its settings from the Processing algorithms' own parameters, so the labels, choices and defaults match the Toolbox dialogs exactly.

## Defaults that still differ

The front-ends don't all start from the same values yet. Unifying them into one shared table was **deferred** on 2026-12-16:

| Setting | Desktop / CLI | QGIS | RustGIS |
|---|---|---|---|
| Compress: default codec | DEFLATE | DEFLATE | Auto-route |
| Compress: ZSTD level | 6 | 9 | 9 |
| JPEG / WebP quality | 80 | 80 (Optimize), 85 (Compress) | 80 (Optimize), 85 (Compress) |

## How parity is tested

- `tests/test_cross_engine.py` runs the same rasters through the GDAL engine and the rasterio engine (RGB, DEM, palette and RGBA, with Auto-route). For each pair it checks:
  - the same codec;
  - both outputs pass their own checks;
  - sizes within 2% (5% for DEFLATE, whose output depends on the zlib inside each GDAL build).
- `qgis/tests/test_plugin_in_qgis.py` runs inside QGIS. It checks:
  - COGs are byte-identical to the CLI's;
  - Compress outputs have the same pixels and metadata;
  - the new options and tools work;
  - the workspace docks, floats and runs in a QGIS task;
  - QGIS's GDAL state is unchanged after every run.
- `tests/test_fourth_band.py` covers the 4th-band choice in the GDAL engine and the CLI.
