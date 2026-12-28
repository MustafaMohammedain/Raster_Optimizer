# Command line

The command line runs the same engines as the app, without the window. It is useful for scripts,
scheduled tasks and servers.

```powershell
python -m rasteropt --cli <command> [options]
```

Run it from the folder that holds `rasteropt`, with any Python 3.8+. GDAL does not have to be in that
Python. The command line uses the GDAL environment saved by the app. Without one, it uses the newest GDAL
it finds that has the COG driver and passes a write test.

| Command | What it does |
|---|---|
| `cog` | Writes Cloud Optimized GeoTIFFs |
| `compress` | Writes compressed GeoTIFFs |
| `inspect` | Prints a raster's properties and its COG check |
| `compare` | Compares two rasters pixel by pixel, such as a source and its output |
| `bench` | Tests codecs on a sample of a raster, or measures read speed |

`python -m rasteropt --cli <command> --help` prints the options of each command.

## Exit codes

`cog`, `compress` and `bench` return:

| Code | Meaning |
|---|---|
| `0` | Every file was done or skipped (an existing output with `--if-exists skip`, or the size guard `--keep-smaller`) |
| `3` | The batch finished, but some files failed |
| `1` | No file was done or skipped |
| `2` | The batch could not run: no GDAL, no input rasters, invalid settings, or an unexpected error (see the log) |

## Options shared by `cog` and `compress`

| Option | Meaning |
|---|---|
| `inputs` | Raster files or folders, one or more |
| `-o, --out FOLDER` | Output folder. Without it, each output is saved next to its input |
| `--suffix TEXT` | Added to each output name. Default `_COG` (`cog`) or `_compressed` (`compress`) |
| `--if-exists overwrite\|skip\|rename` | What to do when the output exists. Default `rename` (adds `_2`) |
| `--recursive` | Include subfolders of input folders |
| `--filter PATTERNS` | Wildcards for files in folders, separated by `;` |
| `--single-thread` | Do not use several CPU cores inside GDAL |
| `--cache-mb N` | GDAL cache in MB. `0` = automatic (streaming) |
| `--files-at-once N` | Process small files in parallel: `auto`, `1`, `2` or `4` |
| `--mosaic NAME` | Merge all inputs into one output called `NAME`. The rasters must share the pixel grid, bands, data type and NoData value; the last one is on top, without blending. Needs `-o` |
| `--split PIXELS` | Write each raster (or the mosaic) as a grid of outputs up to `PIXELS` wide and high, named `_r01_c01` and so on. Needs `-o` |
| `--bands LIST` | Pick and reorder bands, for example `4,3,2` |
| `--drop-opaque-alpha` | Leave out an alpha band that is 255 everywhere |
| `--to-8bit [percent\|minmax]` | Scale each band to 8 bits for viewing: from the 2nd to the 98th percentile (default), or from minimum to maximum |
| `--set-nodata VALUE` | Give every raster this NoData value. Pixels that hold the old value are rewritten; a value that real data already uses is refused |
| `--stac` | Write a STAC 1.1.0 item (JSON) beside each output: footprint, grid, bands, size and SHA-256 checksum |
| `--stac-date DATE` | Survey date for `--stac`, such as `2026-12-22`. Without it, the date stored in the file, else the date of the file |
| `--watch SECONDS` | Keep running and process each new raster in the input folders once it is complete: the same size and date on two looks in a row. Ctrl+C stops it. Existing outputs are skipped unless `--if-exists` says otherwise |
| `--nodata-mask` | JPEG / WebP: store NoData as an exact on/off mask instead of a pixel value, so the edges stay clean |
| `--sparse` | Do not write empty tiles (`SPARSE_OK=TRUE`) |
| `--temp-folder DIR` | Folder for the temporary rasters of a clip, a new pixel size and the overviews of very large images. Default: next to the output, or a local folder when the output is on a network drive and the local drive has room |
| `-c, --compression CODEC` | `DEFLATE`, `ZSTD`, `LZW`, `JPEG`, `WEBP`, `LERC`, `LERC_DEFLATE` or `LERC_ZSTD` |
| `--auto-route` | Pick the codec per raster (see below). `-c` is then ignored |
| `-q, --quality N` | JPEG or WebP quality, 1–100 |
| `--max-z-error VALUE` | LERC max error per pixel (`0` = lossless, the default). With a unit, such as `1cm` or `0.05ft`, it is converted to the height unit of each raster. A plain number is in the raster's own units |
| `--dry-run` | Write nothing. Print the output name, codec and estimated size of each raster (see below) |
| `--report FILE` | Save the result of each raster as `FILE.json` or `FILE.csv`. `-` prints the JSON to standard output, and the log to standard error |

**Auto-route.** The same rule as in the app:
- 8-bit RGB, or RGB plus an alpha band, gets JPEG;
- floating-point rasters get ZSTD;
- palette and 1-bit rasters get DEFLATE;
- everything else, including RGB + NIR, gets ZSTD.

Without ZSTD in your GDAL build, DEFLATE replaces ZSTD. `--lossless-only` sends RGB to ZSTD instead of
JPEG. `--max-z-error` has no effect with `--auto-route`: the command line never routes a DEM to lossy LERC.

**Dry run and report.** `--dry-run` measures sample tiles, as the app does before a batch, and shows what a run
would write. `--report` saves one row per raster: input, output, status, codec, max error (in the raster's
units), source and output size, the saving, whether the output was checked, seconds, and the error if it
failed. The JSON also holds the settings, the GDAL version, the totals and the exit code. The two work together: a
dry run with a report gives the estimate and its range for each raster. Exit codes are the same as for a run.

```powershell
python -m rasteropt --cli cog D:\DEMs --recursive -c LERC_DEFLATE --max-z-error 1cm -o D:\COGs --dry-run --report plan.csv
```

## `cog`

```powershell
python -m rasteropt --cli cog inputs... [options]
```

| Option | Meaning |
|---|---|
| `--effort fast\|balanced\|max` | How hard DEFLATE, ZSTD, LERC_DEFLATE or LERC_ZSTD work. Default `balanced` |
| `--blocksize 256\|512\|1024\|2048` | Tile size in pixels. Default `512` |
| `--no-overviews` | Do not build overview levels |
| `--resampling AUTO\|AVERAGE\|NEAREST\|BILINEAR\|CUBIC\|LANCZOS` | Overview resampling. `AUTO`: nearest neighbour for class maps (a palette, 1-bit, or one integer band with few values in patches), Lanczos for 8-bit RGB, average otherwise |
| `--mask-black` | Make every pure-black `(0, 0, 0)` pixel transparent (3-band 8-bit RGB only); removes black borders |
| `--pixel-size SIZE` | Resample to this pixel size (GSD), in the units of the coordinate system |
| `--pixel-resampling METHOD` | Resampling for `--pixel-size`: `AUTO`, `AVERAGE`, `BILINEAR`, `CUBIC`, `CUBICSPLINE`, `LANCZOS`, `NEAREST`, `MODE` |
| `--to-crs EPSG:CODE` | Convert to another coordinate system. `--pixel-size` is then in its units. Heights and their system stay as they are. The empty corners become NoData or transparent |
| `--web-tiles` | Align the output to the tile grid of web maps: EPSG:3857, 256 px tiles, at the zoom level closest to the source's pixel size |
| `--clip FILE` | Clip to the polygons in a vector file (KML, KMZ, GeoPackage, Shapefile, GeoJSON, GML) |
| `--clip-layer NAME` | Layer to use from `--clip` |
| `--clip-where SQL` | Attribute filter for `--clip`, for example `"phase = 2"` |
| `--clip-mode auto\|alpha\|nodata` | Outside the polygons: transparent (alpha), a NoData value, or chosen automatically |
| `--clip-nodata VALUE` | The NoData value for `--clip-mode nodata` |
| `--no-crop` | Mask outside the polygons, but keep the raster's full extent |
| `--all-touched` | Keep every pixel that the polygon boundary touches |

## `compress`

```powershell
python -m rasteropt --cli compress inputs... [options]
```

| Option | Meaning |
|---|---|
| `-l, --level N` | DEFLATE level 1–9 (DEFLATE / LERC_DEFLATE), or ZSTD level 1–22 (ZSTD / LERC_ZSTD) |
| `--predictor auto\|1\|2\|3` | TIFF predictor (DEFLATE, ZSTD, LZW; ignored for LERC). `auto`: 3 for floating point, 2 for other integer data, 1 (none) for palette, 1-bit and complex rasters |
| `--no-tile` | Write strips instead of tiles |
| `--blocksize 256\|512\|1024` | Tile size in pixels |
| `--bigtiff IF_SAFER\|IF_NEEDED\|YES\|NO` | BigTIFF container (needed above 4 GB) |
| `--overviews` | Build internal overview levels |
| `--ovr-resampling AUTO\|AVERAGE\|NEAREST\|BILINEAR\|CUBIC\|LANCZOS` | Overview resampling |
| `--keep-smaller` | Size guard: keep the original when the output would be larger |

## `inspect`

```powershell
python -m rasteropt --cli inspect rasters... [--json]
```

Prints one line per raster:

```
[VALID COG] site_COG.tif  |  12000x9000 3b Byte  |  41.2 MB  |  JPEG  |  5 ovr
```

The fields are: the COG check, the file name, its size in pixels, bands and data type, file size,
compression, and overview levels. `--json` prints the full result, including the coordinate system,
the extents and the health notes.

## `compare`

```powershell
python -m rasteropt --cli compare source.tif output.tif [--difference FILE.tif] [--json]
```

Reads both rasters in full and prints, for each band, how many pixels changed, the largest difference and where
it is, the mean difference, the RMSE, and how many NoData pixels moved. `--difference` also writes the second
raster minus the first as a GeoTIFF. The two rasters need the same size and grid. Exit code `0`: identical, `1`: they
differ, `2`: they cannot be compared.

```
Different
Band 1: 13,046,544 pixels compared, 97.6325% changed, largest difference 0.0100098 at column 172, row 0, mean 0.004916, RMSE 0.005725
```

## `bench`

```powershell
python -m rasteropt --cli bench raster [--kind trial|speed] [options]
```

| Option | Meaning |
|---|---|
| `--kind trial` | Codec Advisor: tries every suitable codec on sample windows |
| `--kind speed` | Read Speed Test: converts full-width strips to COG with different GDAL cache and thread settings, each from a cold read |
| `--sample N` | Codec Advisor: sample size in pixels |
| `--no-spread` | Codec Advisor: use one centre window instead of five spread across the raster |
| `--rows N` | Read Speed Test: strip height in pixels (`0` = 10240). Halved when the raster is too short for enough separate strips |
| `-o, --out FOLDER` | Read Speed Test: scratch folder |

## Examples

```powershell
# Orthophotos to COG: JPEG quality 80, 0.10 m pixels, clipped to a site boundary
python -m rasteropt --cli cog D:\Orthos --recursive -c JPEG -q 80 --pixel-size 0.10 --clip site.gpkg -o D:\COGs

# A mixed survey folder, with a codec per raster
python -m rasteropt --cli cog D:\Survey --recursive --auto-route -o D:\COGs

# DEMs with ZSTD level 6, keeping any original that would grow
python -m rasteropt --cli compress D:\DEMs --recursive -c ZSTD --level 6 --keep-smaller -o D:\DEMs_small

# DEMs to COG with LERC+ZSTD, every pixel within 1 cm, whether the DEM is in metres or feet
python -m rasteropt --cli cog D:\DEMs --recursive -c LERC_ZSTD --max-z-error 1cm -o D:\DEM_COGs

# A tiled delivery as one COG, for a web map, with a STAC item
python -m rasteropt --cli cog D:\Tiles --mosaic site_ortho --auto-route --web-tiles --stac --stac-date 2026-12-01 -o D:\Web

# One NoData value for a mixed set of DEMs, within 1 cm
python -m rasteropt --cli cog D:\DEMs --set-nodata -9999 -c LERC_DEFLATE --max-z-error 1cm -o D:\DEM_COGs

# Optimize every ortho that the photogrammetry software exports, as soon as it is finished
python -m rasteropt --cli cog D:\Exports --recursive --auto-route --watch 30 -o D:\COGs

# Check a delivered COG
python -m rasteropt --cli inspect D:\COGs\site_COG.tif

# Which codec suits this ortho?
python -m rasteropt --cli bench D:\Orthos\sample.tif --kind trial
```

In a PowerShell script, `$LASTEXITCODE` holds the exit code after each command.
