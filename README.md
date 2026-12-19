<p align="center">
  <img src="rasteropt/web/icon-animated.svg" width="120" height="120" alt="">
</p>

<h1 align="center">Raster Optimizer</h1>

<p align="center">
  Make rasters fast, compact and efficient for web streaming and the desktop:<br>create Cloud
  Optimized GeoTIFFs (COGs) and compress a variety of raster formats, saving up to 90% of storage.
</p>

<p align="center">
  <a href="https://mustafamohammedain.github.io/Raster_Optimizer/">Live showcase</a> ·
  <a href="docs/user-guide.md">User guide</a> ·
  <a href="qgis/README.md">QGIS plugin</a> ·
  <a href="docs/cli.md">Command line</a> ·
  <a href="docs/architecture.md">How it works</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

![Three rasters planned for Optimize: each row shows the raster, its size and type, the codec it will get and the estimated output size, with a summary of the batch under the table; Configure, with Output & Run first, is on the right and the batch bar with the Run button at the bottom](docs/images/cloud-optimize.png)

Raster Optimizer is a desktop app and a QGIS plugin for remote sensing, photogrammetry, survey and
GIS work. It turns heavy rasters (high-resolution imagery, orthomosaics, DEMs, thematic maps) into
**Cloud Optimized GeoTIFFs** that draw quickly at any zoom and stream over the web, and into
**smaller GeoTIFFs**, with lossless or lossy compression as you choose. It also **inspects** rasters,
so you can see what you have before and after.

It runs GDAL for you, in batches, with settings that suit each kind of raster. It never changes your
source files, and it keeps an output only after checking it against its source.

## Why Cloud Optimized GeoTIFF

A Cloud Optimized GeoTIFF (COG) is a regular GeoTIFF whose inside is arranged for reading in parts:
the image is cut into tiles, reduced-resolution copies (overviews) are stored in the same file, and
the parts are ordered so that a reader can ask for just the bytes it needs with HTTP range requests.
In practice:

- a web map or a cloud tool reads only the part of the image it shows, straight from cloud storage
  or a web server, instead of downloading the whole file;
- desktop GIS draws it quickly at any zoom, because the overviews are inside the file;
- it is still a GeoTIFF, so any software that reads GeoTIFF opens it. One file serves both uses.

COG is an OGC standard (version 1.0, 2023). Read more at [cogeo.org](https://cogeo.org/), in the
[OGC standard](https://docs.ogc.org/is/21-026/21-026.html) and in GDAL's
[COG driver documentation](https://gdal.org/en/stable/drivers/raster/cog.html).

## What it does

- **Optimize (COG).** Writes Cloud Optimized GeoTIFFs, with the tile size, overviews and codec you
  choose: lossless DEFLATE, ZSTD or LZW, LERC / LERC_DEFLATE / LERC_ZSTD (lossless at max error 0,
  or error-bounded for DEMs and scientific grids), or lossy JPEG or WebP. Optional steps on the way:
  resample to a new pixel size, clip to polygons (GeoPackage, Shapefile, KML, GeoJSON and more, with
  an optional SQL filter), and make pure-black pixels transparent, which removes the black border of
  many orthophotos.
- **Compress (GeoTIFF).** Writes smaller GeoTIFFs for storage and delivery: lossless DEFLATE, ZSTD or
  LZW, LERC / LERC_DEFLATE / LERC_ZSTD (`MAX_Z_ERROR`), or lossy JPEG or WebP, with exact levels
  (DEFLATE 1–9, ZSTD 1–22), quality, max error per pixel and TIFF predictor. Tiling and overviews are
  optional, and a size guard keeps the original when the output would not be smaller.
- **Auto-route.** Picks a codec for each raster from its data, so orthophotos, DEMs and thematic maps
  can share one batch:
  - 8-bit RGB, or RGB with alpha → JPEG;
  - floating-point rasters such as DEMs → ZSTD with the floating-point predictor;
  - palette and 1-bit maps → DEFLATE;
  - everything else, including RGB + NIR → lossless ZSTD.
- **Inspect.** Coordinate system, extents, pixel size, ground area, storage layout, bands and health
  notes; band statistics and histograms on demand; a quick-look preview with colour ramps for DEMs;
  and a COG check, with GDAL's own validator when your GDAL includes it.
- **Advisor.** Tries each suitable codec on sample windows of your raster and reports the estimated
  size, write and read speed, and fidelity (PSNR for 8-bit data, otherwise the largest per-pixel
  error). A read-speed test times GDAL cache and thread settings on your disk.
- **QGIS plugin.** Optimize (COG), Compress (GeoTIFF), Inspect and the Codec Advisor inside QGIS, on
  the same engine: a workspace window that docks into the side pane (the Plugins toolbar icon), the
  Processing Toolbox and the Raster menu. See [qgis/README.md](qgis/README.md) and
  [docs/parity.md](docs/parity.md).
- **RustGIS plugin.** Optimize (COG), Compress (GeoTIFF), Inspect & COG Check, and Codec Advisor inside
  RustGIS Desktop and `rustgis-cli`. See [rustgis/README.md](rustgis/README.md).
- **Command line.** The same batch tools without the window, for scripts and scheduled jobs.

Inputs can be GeoTIFF or any other raster your GDAL reads, such as ERDAS Imagine (`.img`), ASCII
grid (`.asc`), JPEG 2000 (`.jp2`) or a VRT. Outputs are always GeoTIFF.

How much space you save depends on the data, the codec and how the source was stored. On the
uncompressed sample rasters in `tools/`, Compress with Auto-route made the 8-bit RGB image 94%
smaller (JPEG) and the palette land-cover map 94% smaller (lossless DEFLATE), but the Float32 DEM
only 45% smaller (lossless ZSTD). Sources that are already compressed save less.

## Visual Examples (Real-World Data)

Whole-raster benchmarks on large open GeoTIFFs: an orthophoto, a land-cover map and an elevation model. The drone orthophoto is listed in [`tools/sample_rasters.json`](tools/sample_rasters.json) (`python tools/fetch_test_samples.py --tier ultra` downloads it into the git-ignored `test_samples/`); the Christchurch data comes from `tools/download_showcase.cmd` and `tools/download_showcase_heavy.cmd`. The land-cover map is the NLCD 2021 CONUS release from USGS / MRLC, kept here as a measured result; it is no longer in the fetch list.

| Dataset (Whole Raster) | Dimensions & Uncompressed Size | Before | After (Raster Optimizer) | Savings | Verification |
|---|---|---|---|---|---|
| **1.10-GP Drone Orthophoto** (`drone_ortho_1cm_gp`) | `30,999 × 35,552` (`1.10 GP`, `3.31 GB` raw BigTIFF, `1.0 cm/px`) | `3.31 GB` raw BigTIFF / `157.1 MB` OAM JPEG COG | `116.8 MB` WebP q75 COG (`166.5 MB` Auto-route JPEG q80) | **−96.5%** vs raw (**−25.6%** vs OAM JPEG) | Valid OGC COG, 7 overviews `[2..128]`, mask preserved, `37.83 dB` WebP / `46.79 dB` JPEG PSNR |
| **Full-CONUS NLCD 2021 Land Cover** | `161,190 × 104,424` (`16.83 GP`, `16.83 GB` raw, `30 m/px`) | `16.83 GB` raw / `1.636 GB` USGS LZW COG | `1.621 GB` ZSTD COG (`effort=max`, sparse) | **−90.4%** vs raw (**−0.9%** vs USGS LZW, `78.4 s`) | **Bit-exact** (`0` mismatches across all `16.83B` pixels), exact NLCD palette & 11 NEAREST overviews |
| **Christchurch 7.5 cm urban aerials** (8 × 8 LINZ tiles, `tools/download_showcase_heavy.cmd`) | `25,600 × 38,400` (`983 MP`, RGB + alpha, `7.5 cm/px`) | `3,750 MB` uncompressed GeoTIFF (tiles joined; LINZ's own copies are WebP COGs) | `229 MB` JPEG q80 COG (`2,481 MB` lossless ZSTD) | **−94%** in `44 s` (**−34%** lossless in `57 s`) | Valid COG, alpha → mask, `37.7 dB` PSNR on an 800 × 800 detail |
| **Christchurch 1 m LiDAR DSM** (2 × 2 LINZ tiles) | `9,600 × 14,400` (`138 MP`, Float32, `1 m/px`) | `527 MB` uncompressed (tiles joined; LINZ's own copies are LERC COGs) | `165.5 MB` LERC ±1 cm COG (`417 MB` lossless ZSTD) | **−69%** in `6 s` (**−21%** lossless in `5 s`) | LERC: every pixel within 1 cm; ZSTD: lossless |

### 1. Whole 1.10-Gigapixel 1 cm Drone Orthophoto (`3.31 GB` Raw BigTIFF → `116.8 MB` WebP COG)

Starting from a **`3.31 GB` uncompressed stripped BigTIFF** of the entire `30,999 × 35,552` **Kråkerøy Kirke** drone survey (`1.00 cm/px`, `EPSG:32632`, `3.31 GB` raw pixel payload — typical of unoptimized photogrammetry exports), **Auto-route** (`JPEG q80 COG`) reduced storage to **`166.5 MB`** (**−95.0%** vs raw, `85.4 s`, `46.79 dB` native detail), and **WebP q75 COG** compressed the full survey to **`116.8 MB`** (**−96.5%** vs raw, and **−25.6%** smaller than the original `157.1 MB` OpenAerialMap JPEG q75 COG) while keeping all 7 internal overviews (`[2..128]`), its transparency mask, and `37.83 dB` visual fidelity.

![Whole 1.10-gigapixel Kråkerøy Kirke drone orthophoto compressed from a 3.31 GB raw BigTIFF down to a 116.8 MB WebP Cloud Optimized GeoTIFF](docs/images/example-1cm-gigapixel-cog.png)

```powershell
# Re-optimize or convert a whole gigapixel orthophoto to a compact WebP COG
python -m rasteropt --cli cog test_samples/drone_ortho_1cm_gigapixel_rgb.tif -c WEBP -q 75
```

### 2. Whole Continental United States 30 m Land Cover (`16.83 GB` Raw / `16.83 GP` → `1.621 GB` ZSTD COG)

Processing the **entire contiguous United States** (`161,190 × 104,424`, `16.83 billion` categorical pixels, `16.83 GB` uncompressed `UInt8`, distributed by USGS/MRLC as a `1.636 GB` LZW COG), Raster Optimizer streamed the whole CONUS mosaic with `ZSTD` (`--effort max --sparse`) into a **`1.621 GB`** verified COG (**−90.4%** vs raw, and smaller than the USGS LZW distribution) in **`78.4 s`** (bounded `GDAL_CACHEMAX`). A full block-by-block check across all **16,832,104,560 pixels** confirmed **0 class mismatches** with the exact 256-entry NLCD color table and all 11 `NEAREST` overviews preserved.

![Whole Continental US NLCD 2021 16.83-gigapixel land-cover map optimized bit-exact to a 1.621 GB ZSTD COG with native 30 m Chesapeake detail](docs/images/example-conus-nlcd-cog.png)

```powershell
# Whole-CONUS lossless ZSTD COG with sparse empty-tile skipping
python -m rasteropt --cli cog nlcd_2021_conus_30m_palette.tif -c ZSTD --effort max --sparse
```

### 3. Christchurch 7.5 cm Urban Aerials (`3,750 MB` Uncompressed → `229 MB` JPEG COG)

LINZ publishes the 2023 Christchurch 7.5 cm photography on AWS as WebP-compressed COG tiles. An 8 × 8
block of them (Hagley Park to Cathedral Square) was joined into one uncompressed `25,600 × 38,400`
RGB + alpha GeoTIFF of **`3,750 MB`**: the form a photogrammetry export takes, and the form LINZ's
download service uses for other 7.5 cm sets. It became a **`229 MB`** JPEG q80 COG
(**−94%**) in **`44 s`**, with the alpha band kept as a transparency mask and Lanczos overviews.
Lossless ZSTD gives **`2,481 MB`** (**−34%**) in `57 s` when every pixel must stay exact.

![Christchurch 7.5 cm urban aerial mosaic: 3,750 MB uncompressed GeoTIFF written as a 229 MB JPEG q80 COG, with an 800 x 800 px detail of the source and the output side by side](docs/images/example-christchurch-75mm-ortho.png)

```powershell
# Rebuild the showcase data, then convert it
tools\download_showcase.cmd & tools\download_showcase_heavy.cmd
python -m rasteropt --cli cog "Christchurch ortho 7.5cm 2023 8x8 uncompressed.tif" -c JPEG -q 80
```

### 4. Christchurch 1 m LiDAR DSM (`527 MB` Uncompressed → `165.5 MB` LERC ±1 cm COG)

The matching 1 m LiDAR surface model (2 × 2 LINZ tiles, published as LERC COGs, joined into one
uncompressed `9,600 × 14,400` Float32 GeoTIFF) went from
**`527 MB`** uncompressed to **`165.5 MB`** with LERC+DEFLATE at a 1 cm max error (**−69%**, `6 s`), or
to `417 MB` lossless with ZSTD + predictor 3.

![Christchurch 1 m LiDAR DSM mosaic: 527.4 MB uncompressed Float32 written as a 165.5 MB LERC plus or minus 1 cm COG, or 417.0 MB lossless ZSTD](docs/images/example-christchurch-1m-dsm.png)

```powershell
python -m rasteropt --cli cog "Christchurch DSM 1m 2020-21 2x2 uncompressed.tif" -c LERC_DEFLATE --max-z-error 0.01
```

### Sources that are already compressed

A source stored lossy holds far fewer bytes than its pixels, so writing it losslessly makes it
**larger**. Measured on the same showcase run: the Cologne JPEG 2000 tiles (RGB + near-infrared,
`26 MB`) became `231 MB` as lossless ZSTD (**+783%**), and the LINZ LERC DEMs doubled (`39 MB` → `80 MB`).
The app now warns about this in the queue ("May grow", and a ▲ on a size estimate above the source)
before anything runs; pick Lossy (LERC for elevation: `39 MB` → `26 MB` at ±1 cm), or keep the source.

*Open data attribution: 1.0 cm/px Kråkerøy Kirke orthophoto © Johannes Andersen via OpenAerialMap ([CC-BY 4.0](https://creativecommons.org/licenses/by/4.0/)); Contiguous US NLCD 2021 courtesy of USGS / MRLC (U.S. Public Domain); Christchurch 2023 urban aerials and 2020–21 LiDAR sourced from LINZ ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)); Cologne orthophotos © Geobasis NRW (Datenlizenz Deutschland Zero 2.0).*

## Safe by design

- **Sources are only read.** Each output is written to a temporary file next to its target, checked
  against the source (size, band count, data type, georeferencing and NoData), and only then moved
  into place. A cancel, a crash or a failed check never leaves a half-written file under the output
  name, and never destroys an existing output.
- **Inputs are never overwritten.** An output that would land on its own input fails. One that would
  land on another input in the batch gets a `_2` suffix.
- **Folder scans skip the tool's own outputs.** Running a folder twice does not produce
  `name_COG_COG.tif`.
- **Side-file georeferencing is kept.** If the coordinate system or NoData exists only in a `.aux.xml`
  side file, it is carried into the output. Inspecting a raster never changes its `.aux.xml`.
- **A 4th band is transparency only when it is marked as alpha and its values look like it.** JPEG
  keeps any other 4th band, such as NIR, as a band and warns that it becomes lossy. WebP refuses it.
- **Partial failures are reported as such.** A batch where some files fail ends as
  "Done with errors" (exit code `3` on the command line), not "Done".

## Requirements

- **Windows 10 or 11.** The window opens in Microsoft Edge or Google Chrome app mode, and the app
  stops when you close it, unless a batch is still running. The local server and the command line
  also run on Linux, where the automated tests run.
- **Python 3.8 or later** to start the app. A plain Python is enough.
- **GDAL Python bindings**, in any environment on the same PC: OSGeo4W, QGIS, Conda or Miniforge, or
  a GDAL wheel. The app finds them on start. Optimize needs GDAL 3.1 or later (the COG driver). ZSTD,
  WebP and LERC are offered when your GDAL build has them.
- **For the QGIS plugin:** QGIS 3.34 or later, including QGIS 4. It uses the GDAL that comes with QGIS.

## Quick start

> **New, preview:** an all-in-one Windows download that needs no QGIS, Python or GDAL. From
> [Releases](https://github.com/MustafaMohammedain/Raster_Optimizer/releases), get either
> `RasterOptimizer-<version>-win64-preview-setup.exe` (installs for your user, no administrator
> rights, with a Start-menu entry and an uninstaller) or `RasterOptimizer-<version>-win64-preview.zip`
> (portable: unzip and double-click **`Raster Optimizer.exe`**). Neither is code-signed yet, so Windows
> SmartScreen may ask you to confirm (**More info → Run anyway**). Please report anything that does
> not work.

1. Download or clone this repository. Keep the `rasteropt` folder next to `Raster Optimizer.pyw`.
2. Double-click **`Raster Optimizer.pyw`**. With no Python installed except QGIS's, double-click
   **`Raster Optimizer.cmd`** instead: it finds a Python (the `py` launcher, `PATH`, then QGIS or
   OSGeo4W) and starts the app with it.
3. If the GDAL button in the top bar is red, click it. Pick a GDAL environment, or install a GDAL
   wheel from there (see below).
4. Drop rasters or folders onto the window. In the Configure panel, choose an output folder (or
   **Same folder**) and a preset, then select **Optimize to COG** or **Compress GeoTIFFs**.

### Setting up GDAL

| Your PC has | What to do |
|---|---|
| **QGIS** (or OSGeo4W) | Double-click `Raster Optimizer.cmd`. The app finds the GDAL that comes with QGIS. Nothing to install. |
| **Python** (from python.org) | Double-click `Raster Optimizer.pyw`, open the GDAL button and press **Install GDAL**. It installs the tested wheel from [cgohlke/geospatial-wheels](https://github.com/cgohlke/geospatial-wheels) (release pinned in `rasteropt/engine.py`) and shows its GDAL version in the log first. If that Python has no pip, the app tries `python -m ensurepip` first. Offline: download the matching `gdal-…-cpXY-cpXY-win_amd64.whl` yourself and press **Install from file…**. |
| **Neither** | Install [QGIS](https://qgis.org/download/) (the simplest route) or Python from python.org, then follow the row above. |

The [user guide](docs/user-guide.md) walks through every setting.

| | |
|---|---|
| ![Start screen: a card on a plain background with Add files, Add folder and Paste paths](docs/images/empty-state.png) | ![Results of a batch: 3 of 3 converted, 59% smaller, each output checked](docs/images/results.png) |
| ![Inspect: a cloud-optimized DEM with its properties and a before-and-after preview](docs/images/inspect.png) | ![Advisor: codecs ranked by estimated size, speed and fidelity](docs/images/codec-advisor.png) |

The dark theme follows Windows, or can be set in the top bar:

![The Compress workspace in the dark theme](docs/images/compress-dark.png)

## QGIS plugin

1. Build the plugin zip with `python qgis/build_plugin.py`, or take it from a release.
2. In QGIS: **Plugins › Manage and Install Plugins › Install from ZIP**.
3. Use the **Raster Optimizer** button in the Plugins toolbar, **Raster › Raster Optimizer**, or the
   Processing Toolbox. The tools also work in batch mode, in the model designer and from Python.

What it was tested on, and how it behaves inside QGIS: [qgis/README.md](qgis/README.md).

## Command line

```powershell
# Optimize a folder of orthophotos to COG: JPEG quality 80, 0.10 m pixels, clipped to a site boundary
python -m rasteropt --cli cog D:\Orthos --recursive -c JPEG -q 80 --pixel-size 0.10 --clip site.gpkg -o D:\COGs

# Mixed folder: a codec per raster, the same rule as Auto-route in the app
python -m rasteropt --cli cog D:\Survey --recursive --auto-route -o D:\COGs

# Compress a DEM with ZSTD level 6; keep the original if the output is larger
python -m rasteropt --cli compress D:\DEMs\dem.tif -c ZSTD --level 6 --keep-smaller

# Compress a Float32 DEM to COG with LERC+ZSTD (0.01 m max error; use 0 for lossless)
python -m rasteropt --cli cog D:\DEMs\dem.tif -c LERC_ZSTD --max-z-error 0.01 -o D:\COGs

# Inspect a raster and check it as a COG
python -m rasteropt --cli inspect D:\COGs\site_COG.tif
```

Exit codes:
- `0`: every file was done or skipped (an existing output, or the size guard).
- `3`: the batch finished, but some files failed.
- `1`: no file was done or skipped.
- `2`: the batch could not run.

All options are in the [command-line reference](docs/cli.md).

## Documentation

- [User guide](docs/user-guide.md): every workspace and setting, keyboard shortcuts, troubleshooting.
- [QGIS plugin](qgis/README.md): install, the workspace and the four tools, how it behaves inside QGIS, tests.
- [Parity](docs/parity.md): what the desktop app, CLI, QGIS and RustGIS each offer.
- [Command line](docs/cli.md): all commands and options.
- [How it works](docs/architecture.md): the local server, the GDAL engine process, and the safety
  pipeline.
- [Development](docs/development.md): running from source, the tests and the release checklist.
- [Roadmap](docs/roadmap.md) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md)

## Project layout

```
Raster Optimizer.pyw     launcher (double-click; no console window)
Raster Optimizer.ico     Windows icon for shortcuts
rasteropt/               the application package
  app.py                 local web server, settings, job control
  engine.py              finds and checks GDAL environments
  worker.py              entry points that run inside the GDAL environment
  cog.py, compress.py    Optimize (COG) and Compress engines
  cog_*.py               parts of the COG engine: settings, planning, clip and warp, helpers
  verify.py              output checks against the source
  inspector.py, bench.py Inspect and Advisor
  cli.py                 command line
  artwork.py             draws the logo (SVG and .ico)
  web/                   the interface: index.html, app.css, js/ (the script in ordered parts), fonts
qgis/                    the QGIS plugin: Processing tools and a dockable workspace on the same engine
  build_plugin.py        builds the plugin zip (copies the engine in)
  tests/                 the plugin's test, run inside QGIS
rustgis/                 the RustGIS Desktop & CLI plugin (rasterio + numpy backend)
  build_plugin.py        builds and validates the .rgplugin package and registry JSON
  tests/                 the RustGIS plugin tests
tests/                   unit and GDAL integration tests of the app
tools/                   synthetic sample generator (make_sample_rasters.py) and URL-based open test sample fetcher (fetch_test_samples.py, sample_rasters.json)
docs/                    documentation and screenshots
```

## Author

Raster Optimizer is made by Mustafa Mohammedain. Developed with the help of AI coding tools. All code
was reviewed and tested, and is maintained, by the author.

Bug reports and ideas are welcome: see [Contributing](CONTRIBUTING.md).

## License

[GNU GPLv3](LICENSE) (`GPL-3.0-or-later`) © 2026 Mustafa Mohammedain.

Raster Optimizer is free and open-source software: anyone may use, inspect, and modify it under the GNU General Public License v3.0 or later, provided derivative works remain open-source under the same license with attribution. Organizations wishing to embed Raster Optimizer in proprietary or closed-source software may contact the author via [GitHub](https://github.com/MustafaMohammedain/Raster_Optimizer/issues) for a commercial license.

The bundled fonts, Outfit and Geist Mono, are under the SIL Open Font License 1.1; see
[third-party notices](THIRD_PARTY_NOTICES.md). The UI screenshots use synthetic rasters generated
by `tools/make_sample_rasters.py`; the real-world visual example figures derive from open-data
rasters under CC-BY 4.0 and U.S. Public Domain licenses (attributed above and in
[third-party notices](THIRD_PARTY_NOTICES.md)).
