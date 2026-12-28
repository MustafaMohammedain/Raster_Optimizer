# Changelog

All notable changes to Raster Optimizer and its QGIS plugin. Versions follow
[Semantic Versioning](https://semver.org).

## 1.4.0 — 2026-12-28

**Please update if you run batches in which some rasters have settings of their own.** Versions 1.1.0 to 1.3.0 of the
app could overwrite or leave out a file there; see the first point under "Fixed".

### Very large images
- **Clipping an image with transparency no longer copies it.** Only the windows on the clip line are rewritten, the
  inside is read from the source and the outside is skipped. This is used at any size. A new pixel size, the
  black-border mask, "all touched" and rotated rasters still use the warp; the log says why.
- **Large DEMs and DSMs go the same way, from 500 megapixels on.** Before, the whole crop was copied first, 2.6 TB for a DSM
  of 842,975 x 835,537 px, or a warp took over that would have run for days. A test DSM of that size, with 0.1 % data, took
  1 min 53 s with a clip on a 2-core machine. A dense one of 528 megapixels took 20 s instead of 29 s.
- **LERC: NoData is checked while the tiles are written**, in the overviews too, not in a second pass over both files.
- **Empty parts are skipped, with or without a clip.** From 500 megapixels on, fully transparent tiles are found from
  their bytes, and the overviews are built only where there is image, on all processor cores.
- **The COG is written on all processor cores.** GDAL encodes the tiles that hold image, several at a time, and the
  empty tile only once. The file is the same as the one GDAL's COG driver writes, byte for byte.
- **The original is read once instead of twice.** The full-size tiles are made while the overviews are, and wait in the
  temporary folder. The file stays the same, byte for byte. In a simulation of a drive at 30 MB/s a clip took 53 s instead
  of 88 s, on a local drive 40 s instead of 49 s. When the space for it is missing, the original is read twice as before.
- **Empty JPEG tiles are recognised by their size, start and end** instead of being read in full. The search took 49 of
  108 minutes for a 72 GB ortho on a network drive; in a simulation of that drive it is 14 times faster.
- **The size estimate works for them.** Its samples come from the parts that hold image, and empty tiles are counted. It
  took 3 s and said 6.72 GB for a file of 6.75 GB; before, it never ended with a clip on a file of that size, and was 40 %
  too low on a smaller one.
- **The space on the drive is checked before the long steps**, with room for the temporary files. A run that cannot fit
  stops with the numbers instead of failing at the end.
- **Temporary rasters go to a local drive when the output is on a network drive** and there is room. `--temp-folder`
  on the command line sets another folder. When the output drive is too full for them, another local drive is used.
- **Too little memory makes a run slower, not fail.** The piece that found none is done again on its own, and fewer run at
  the same time from then on. A thread that cannot start any more is done without.
- **The steps and the time left are shown for large files**: "Step 3 of 5 · Building overviews", "About 12 min left in this
  step". The time comes from the speed of that step on that file, after its first 20 seconds. In tests of 1 to 3 minutes per
  step it was off by at most an eighth of the step, and for dense DSMs by a sixth, too much. Smaller files show no time.
- On a 2-core machine, an ortho of 477,328 x 1,566,684 px that is almost all empty took 7 min 55 s with a clip. A
  11.7-gigapixel one with 4.9 % image took 57 s.
- **A clip layer in another coordinate system follows the curve of its edges.** It was off by up to 0.3 m along a 6 km
  edge. DEMs too.
- **A clip keeps the holes of an internal mask.** They came out opaque.

### Fixed
- **Rasters with settings of their own no longer lose or overwrite files in a batch.** They run as a group of their own, and
  a group did not know what the others read and write (since 1.1.0). With "Overwrite", two rasters of the same name in
  different folders ended up in one output, and with an empty suffix an original in the output folder could be replaced; with
  "Skip" the second one was left out. Now every raster gets an output of its own, and no original in the list is written to.
- **The HTML report shows what each file was written with.** It showed the settings of the last group of files, or, after a
  restart, whatever was set by then. Each file now has its compression in the table.
- **A group that fails no longer ends the batch.** The groups after it were silently left out.
- **Settings changed during a run are for the next run.** Groups that had not started yet took them over.
- **A raster that is in the list itself and in a folder of the list is written once**, with its own settings.
- **The results of a batch stay listed when files added during it run next**, and a warning no longer hides whether a raster was
  written. Of several rasters with the same name only the one being written is marked.
- **Numbers can be typed again.** In the LERC max error, typing "0.5" or clearing the field switched to lossless and hid the
  field, and "1.05" became 15; in the pixel size, "0.05" became 5. A comma works as the decimal point. With Lossy, the run
  waits for an error above 0.
- **Nothing overlaps when the window is small.** The row buttons lay on the status, the progress on the file name, and
  buttons and numbers were cut off. All views fit now from 380 px wide on; the row buttons move into the "..." menu.
- **The batch bar, the number of files and the time cover the whole run.** With files of different settings they covered
  only the group at work: 100 % while the last file was at 11 %.
- **Temporary files are removed after a forced stop, a crash or a power cut too**, at the latest when the next run or the
  app starts. The log says how much was removed.
- **A finished file is not thrown away when the output cannot be replaced**, for example because it is open in QGIS. It
  stays next to it under a name with the time.
- **Averages in overviews of DEMs are exact when a size is odd.** GDAL's own overviews miss a part of a pixel in one row out of
  256; on rough ground that was up to 0.6 m. For rasters from 500 megapixels on.
- **No dark dotted edge in the overviews of JPEG files with transparency.** From the second level on, about 12 % of the
  pixels along the edge were almost black (GDAL 3.13, in 1.3.0 and before). The full-size image was always right.
- **"Non-square pixels" goes by the size on the ground.** An ortho in degrees with square pixels always got this warning,
  because one degree east is shorter than one degree north.
- **A new version no longer runs the engine of an older copy.** When the saved GDAL was the Python inside another
  Raster Optimizer folder, its engine was used as well.
- **"No GDAL engine selected" no longer stays under the clip layer** when the app starts with a saved clip and GDAL is
  still being looked for.
- **Choosing a clip for the next raster no longer marks the running one as out of bounds**, or offers to remove it. A
  raster that is already written stays shown as done.

### Downloads
- The release page starts with a **Download for Windows** button and says where QGIS and RustGIS users get the
  plugin. The website and the README lead to the same downloads.
- The QGIS plugin zip is no longer attached to GitHub releases: install the plugin from inside QGIS.

## 1.3.0 — 2026-12-23

**Please update if you use LERC.** Versions 1.0.4 to 1.2.0 have two faults in it, described first below. Source
files were never changed, and outputs written with other codecs are not affected.

### Data safety
- **LERC never writes an empty file again.** LERC cannot store complex (SAR), 64-bit integer, Float16, 1-bit or 12-bit
  data. GDAL then prints an error, writes zeros and still returns a file, and versions 1.0.4 to 1.2.0 reported that file
  as done and checked. The app blocked only complex rasters, and 1-bit rasters in Optimize, when they were
  added one by one. These rasters are now refused with the reason, in the app, the command line and both plugins,
  and Auto-route with Lossy keeps Float16 lossless.
- **Every output is compared with its source in up to 25 windows of pixels** before it is saved, besides size, bands,
  data type, georeferencing and NoData. It took 0.1 to 0.4 s on rasters of 13 to 64 megapixels.
- **A clipped DEM keeps its height unit.** GDAL drops the unit of a band when it crops; a DEM in feet could come out of
  the clip without its "ft". (A unit stored in the vertical coordinate system was kept.)
- **12-bit rasters no longer fail** with DEFLATE, ZSTD or LZW: they are written without a predictor.
- **Lossy LERC no longer turns NoData into elevations.** LERC rounds NoData pixels like any other, so a
  NoData value above the data (`9999`, `32767`) or inside its range (`0` on a coastal DEM) could come back
  as 9998.99. On a 13-megapixel DEM with NoData `9999`, 23,210 of 3,967,391 NoData pixels became
  elevations, and the output still passed its check. The *DEM ±1 cm* preset, LERC with a max error and
  Auto-route with Lossy were affected, in the app, the command line and both plugins. The NoData pixels of
  such an output are now compared with the source one by one; if any moved, the raster is written lossless
  instead and the log says so. A NoData value below the data (such as `-9999`), and NaN, keep LERC. The check
  took 1.5 s on a 12000 x 12000 DEM that took 6.2 s to write.

### Auto-route and presets
- **Auto-route with Lossy always uses the documented 1 cm.** It used the hidden LERC max error, so 0.5
  typed for one DEM was also used for the next batch under Auto-route.
- **The Auto-route banner names LERC when DEMs are written lossy.** It said ZSTD in both cases.
- **The 4th-band choice reaches the queue and the size estimate.** *Data* still showed JPEG, and
  *Transparency* showed "ZSTD, lossless" for a raster that was then written as JPEG.
- **Auto-route warns about NoData edges** when it picks JPEG for a raster with NoData, as the RGB Ortho
  preset does.
- **Class maps without a palette keep their codes in the overviews.** Overview resampling *Auto* averaged
  them, so 1.5-7.8% of the overview pixels of a land-cover map held codes that do not exist. One integer
  band with at most 50 values in patches now gets nearest neighbour, also for a new pixel size. Images and
  ordinary DEMs are averaged as before. In the app, the command line and both plugins.
- **One preset is active at a time.** In Compress, Thematic and Max Archive lit up together, and both were
  named Max Archive. A preset picked in Optimize is now followed in Compress, and the other way round.
- **Smaller Compress outputs without tiling:** strips are 64 rows high instead of GDAL's 8 KB (often one row).
  A Float32 DEM within 1 cm went from 24.1 to 18.8 MB, a palette map from 0.14 to 0.08 MB. The size
  estimate for the test files is now within 5% (it was up to 43% too low).
- The log header names Auto-route and the real overview resampling. The size estimate resamples to a new
  pixel size the way the writer does.

### New
- **LERC max error in cm**, converted for each raster from the height unit in the file: 1 cm is 0.0328 on a DEM in
  feet. Auto-route with Lossy and the lossy *DEM* preset use it; before, they wrote 0.01 of the file's own unit, about 3 mm on a
  DEM in feet. *raster's units* keeps the old meaning, and settings saved earlier keep theirs. Also in QGIS, RustGIS and the command
  line (`--max-z-error 1cm`).
- **Auto-route with Lossy is gentle with small values.** A float raster that names no height unit and whose values span
  less than 2.5 (reflectance, NDVI) gets a max error of 0.0001 instead of 0.01. On a Landsat reflectance scene 0.01 meant a mean error
  of 2.2%, and 0.0001 means 0.02%.
- **Exact NoData edges for JPEG and WebP** (off by default): the NoData area is stored as an on/off mask. On an RGB test
  image, 31,438 edge pixels were wrong without it and none with it, for 2% more bytes.
- **Command line:**
  - `--dry-run` prints the output name, codec and estimated size of each raster and writes nothing; `--report` saves
    the result of each raster as JSON or CSV.
  - `--bands`, `--drop-opaque-alpha`, `--to-8bit` and `--set-nodata` pick bands, scale for viewing and give every
    raster one NoData value. With `--set-nodata -9999`, a DEM whose NoData is 9999 can use lossy LERC safely.
  - `--mosaic` merges rasters on the same grid, `--split` writes a grid of tiles. Gaps never look like data.
  - `--to-crs` converts to another coordinate system and `--web-tiles` aligns a COG to the tile grid of web maps.
  - `--stac` writes a STAC 1.1.0 item beside each output; `--watch` processes new rasters in a folder as they are completed.
  - `compare` measures the difference between two rasters, pixel by pixel, and can write it as a raster.
- **RustGIS: clip to polygons**, with the rules of the desktop app and the same pixels. Needs `pyogrio`, which
  RustGIS installs with the plugin.

### Size estimate
- **JPEG of a raster with an alpha band** was estimated about three times too large. The main cause, a large alpha band
  taken as data, was fixed in 1.2.0; the case of partial transparency is fixed now.

### Tests
- The interface is tested in a real browser (`tests/browser`), from the click to the written file.

### GDAL environments
- **The newest GDAL that works is used** when a PC has several. Before, the first folder in alphabetical
  order won, which is usually the oldest QGIS. Order: has the COG driver, is a normal release (not a
  development build or a withdrawn one), can write the codecs the presets use, then the version.
- **Your own choice stays.** An environment picked in the GDAL dialog, or saved by an earlier version, is
  never replaced; the app says when a newer one is installed. An automatic choice moves to a newer GDAL at
  the next start. The command line keeps the saved environment, so scripts do not change GDAL by themselves,
  and the Windows download keeps the GDAL it was tested with.
- **Each environment must pass a write test.** One with a missing PROJ database used to count as usable, and
  then every Optimize run failed.
- **A `PROJ_LIB` set by another program no longer gets in the way.** When the write test fails because of it, the
  GDAL is used with its own PROJ and GDAL data.

## 1.2.0 — 2026-12-20

- **Native app window (prototype):** `--native` opens the same interface in a window of its own
  (pywebview and Microsoft's WebView2) instead of an Edge / Chrome app window: its own taskbar entry
  and icon, and native Windows file dialogs. Opt-in; without pywebview or WebView2 the app opens its
  usual window. The Windows download includes it, with a "native window preview" shortcut.
- **All-in-one Windows download (preview):** `RasterOptimizer-<version>-win64-preview.zip` needs no
  QGIS, Python or GDAL. Unzip it and run `Raster Optimizer.exe`: it starts an embeddable Python 3.13
  that carries GDAL, numpy and Tk. Built and smoke-tested on a clean Windows machine by the new
  "Windows download" workflow, and attached to each release. Not code-signed yet.
- **Windows setup file (preview):** `RasterOptimizer-<version>-win64-preview-setup.exe` installs the
  same bundle for the current user (no administrator rights; an administrator can choose all users),
  with a Start-menu entry, an optional desktop icon and an uninstaller. A newer setup replaces an older
  install; settings and logs in `%APPDATA%\Raster Optimizer` are kept. Built with Inno Setup; the
  workflow installs it silently, tests the installed copy and uninstalls it.
- **Animated logo:** the empty-queue screen in the app, the docs site and the README now show an animated
  logo: the raster is cut into tiles, overview levels are added, and the compressed tiles stream out.
  It stays still when the system asks for reduced motion. The header, favicon and icons stay static.
- **Docs site:** the version shown is now 1.2.0. A new compare page (`compare.html`) has a draggable before/after
  slider for the Christchurch ortho and DEM, and the DEM benchmark on the main page now uses the Christchurch DSM.
- **README:** opens with an animated before/after that plays the compare-page slider by itself (clicking it opens
  the slider), walks through the desktop workflow with screenshots, and uses the official RustGIS logo.
- **Large RGBA orthomosaics get JPEG under Auto-route.** Above 32 megapixels the app used to skip the
  check that band 4 is plain on/off transparency and treat it as data, so a large drone orthomosaic
  with an alpha band was written lossless (ZSTD). It now reads a spread-out sample of tiles instead.
  The warning for an alpha band that holds data now says what was checked, and no longer says "most of
  its values" (any value other than 0 or 255 counts).

## 1.1.0 — 2026-12-19

### Desktop app
- **Warns before a file grows:** when the source is stored lossy (JPEG, WebP, JPEG 2000, LERC) and the codec is lossless, the queue shows *May grow*; a measured size estimate above the source size is marked ▲. In the showcase run, JPEG 2000 tiles grew 9× and LERC DEMs doubled when written losslessly.
- **Choose Lossless or Lossy first:** the Compression panel now starts with **Compression type** (was *Pixels*): *Lossless* or *Lossy*. Codecs and levels stay locked until one is chosen (a preset, a recipe or the Advisor chooses it too), and a run asks for it. Presets show only the ones that fit the type.
- **Codecs that can't write a raster are greyed out:** JPEG and WebP need 8-bit data, so on a Float32 DSM they are disabled with the reason in the tooltip; a codec that fits only some queued rasters gets a dot and says which. A run skips (with a message) any raster its codec can't write, and the engine refuses such a file **before** clipping, not after a 4-minute clip.
- **Panel order:** Compression type → Presets → Compression → Tiling & overviews → Transforms → Output & Run at the bottom. New lossy preset **DEM ±1 cm** (LERC+DEFLATE, every pixel within 1 cm).
- **Levels named:** hovering Fast / Balanced / Smallest shows the level they use (DEFLATE 1 / 6 / 9, ZSTD 1 / 3 / 9), also in their tooltip.
- **Pyramids always on in Optimize:** *Build overview pyramids* is no longer a main switch but a small opt-out under the overview settings, with a warning when turned off.
- **COG status in Inspect:** a green check, amber mark or red cross beside each raster, and a fifth tile in the info strip (*Cloud Optimized: Valid COG · 9 overview levels*); clicking the tile opens *COG Compliance Audit & Pyramid*. The compression line says the level is not stored in the file.
- **Shorter Configure panel:** the setting cards work as an accordion (opening one closes the others; Compression starts open) and each closed card shows its settings on one line.
- **Row buttons are icons:** Run, Inspect and Advisor on each queued raster are small icon buttons with tooltips.
- **Presets after the type:** presets (and Auto-route) appear once Lossless or Lossy is chosen; until then a hint says so. Both DEM presets are now just called **DEM**; the lossy one says *LERC ±1 cm* under it.
- **A running raster keeps its plan:** changing the Configure panel during a run no longer changes the Output plan (codec, size estimate) shown for rasters in that run; they show what they were started with until the run ends.
- **A run of several setting groups survives a page reload:** the groups still to start are kept for the browser tab.
- **Settings per raster:** click a raster (or folder) in the list and the settings panel shows its own settings: codec, level, max error, tiling, overviews, pixel size and so on. A bar says which raster you are editing; **Done** goes back to the batch settings, **Use batch settings** drops its own. Rasters with their own settings are marked *own*. Output folder, naming, clip and mode stay batch-wide. A run groups the rasters by settings and runs the groups one after another; Results lists them all. The size estimate measures each group with its settings.
- **Run one raster:** a **Run** button on each row (and *Run only this* in the row menu) runs that raster or folder alone, with its settings.
- **The size estimate never holds up a run:** starting a batch stops an estimate still running, so the two no longer read the same large files at once. The summary says you can start while it measures.
- **Lossless / Lossy switch in Compression:** Lossless shows ZSTD and DEFLATE; Lossy shows LERC+DEFLATE (DEMs, with a max error above 0) and JPEG / WebP (imagery). LZW, LERC and LERC+ZSTD, and LERC+DEFLATE in Lossless, are under **Advanced codecs**; a codec set by a preset or the Advisor stays visible. Switching picks that side's first codec: ZSTD, or LERC+DEFLATE at 1 cm when the queue holds a DEM (JPEG for imagery). In Lossless, LERC offers **Keep LERC** instead of a max error. The queue shows the codec each raster will really get.
- **Output size estimate by grid sampling:** the figure shown before a run is now measured. Real tiles spread over the whole raster (16, then up to 64, until the 95% range is within ±5% or about 2.5 s) are encoded with the exact settings of the writer, their compressed bytes are read from the TIFF tile table (mask tiles included), and the overview levels are measured at 2× and 4× against full resolution; headers and tile tables are added. The result is “≈ 120 MB (±6%)”. On 20 test rasters the median error was under 4%. It runs automatically after Inspect and when settings change, applies pixel size and clip, and replaces the fixed per-codec ratios and the centre-window dry-run. **Sample Dry-Run** is now **Re-measure**. Results and the log show the estimate next to the real size of each raster.
- **Faster estimate on large uncompressed sources:** the estimator turns on GDAL direct reads (`GTIFF_DIRECT_IO`) for its own threads only, while it samples. Conversion never uses it (it made writing about 50% slower). Same estimate, faster on big strip-organized files such as raw drone exports. Set `RASTEROPT_EST_DIRECT_IO=0` to turn it off.
- **One option builder:** new `rasteropt/cog_options.py` builds the COG creation options and the per-tile encode options for both the writer (`cog.py`) and the estimator, so estimates always use the writer's settings.
- **Codec Advisor sizes include the overview pyramid** (measured per codec on the first sample window) instead of a fixed note.

- **Start without a Python on `PATH`:** new `Raster Optimizer.cmd` launcher finds a Python (the `py` launcher, `PATH`, then the QGIS or OSGeo4W Python) and starts the app, so a PC with only QGIS works.
- **GDAL environment dialog:** when a Python has no pip, **Install GDAL** first tries `python -m ensurepip --upgrade`. New **Install from file…** installs a downloaded GDAL `.whl` offline (`--no-index`), after checking it matches the Python's tag.
- **Pinned GDAL wheel release:** the wheel is taken from the tested `cgohlke/geospatial-wheels` release (`PINNED_WHEELS_RELEASE`) instead of `latest`, and the log shows its GDAL version before installing.

### Shared engine & CLI
- **Clipping up to 4× faster again (fast path):** when the clip only sets outside pixels to NoData (no new pixel size, no black-border mask, same NoData, north-up raster), the engine now crops the polygon's bounding box with multi-threaded reads and burns NoData outside the polygon, instead of a gdal.Warp. On a 16004 x 16004 Float32 LZW strip raster: clip 16 s -> 4.6 s (17.9 s -> 4.5 s in the engine). Pixels equal the warp except on the clip line itself (20 of 214 million pixels whose centre lies exactly on the line). It needs free space for an uncompressed copy of the cropped area (checked; otherwise the warp is used). `RASTEROPT_FAST_CLIP=0` turns it off.
- **The fast clip also works when the clip layer's CRS differs from the raster's** (for example a UTM 40N polygon on a UTM 40N + EGM2008 height DSM). The polygons are copied into the raster's CRS in memory first; before, such clips quietly used the slower warp. When the warp is used, the log says why ("Clip way : standard warp, because ...").
- **Auto-route follows Lossless / Lossy:** with Lossy, float rasters (DEMs) go to LERC+DEFLATE within 1 cm instead of lossless ZSTD; 8-bit photos go to JPEG; palette / 1-bit class rasters stay DEFLATE (class codes must never blend); other data stays ZSTD. With Lossless nothing is lossy. Same rule in the engine, size estimate, Inspector and queue.
- **Faster clip temp file:** the temporary crop is now kept ZSTD-1 compressed (lossless), which also lets the pyramids build on all threads. On a 4.3 GB DSM clip the whole run took 118 s instead of 156–159 s (clip 48 s instead of 76–84 s); output identical in size. `RASTEROPT_CLIP_TEMP=raw` keeps the old uncompressed temp. The free-space check still assumes the uncompressed size.
- **Faster masking after the fast clip:** NoData is written window by window: windows wholly inside the clip polygons are left alone, windows wholly outside are filled without being read, and only the windows the clip line crosses are rasterized. On a 14404 x 14884 test crop 55 of 225 windows needed rasterizing, so about a third of the disk traffic of the old whole-raster pass. Pixels are the same as before.
- **Time for every step in the log:** each step logs its time as it ends (open, clip with its crop and mask parts, COG write, check), and each file ends with the share of time per step ("Share : clip 62%, COG write 35%, ...").
- **Sharper RGB pyramids:** overview resampling *Auto* now uses **Lanczos** for 8-bit RGB / RGBA photos (Average for data, Nearest for palette / 1-bit). On a 5 cm drone ortho the overviews were 15% sharper with 1.7% more contrast, for 1.6% more file size. Average had kept brightness and colour exact but looked soft (the "foggy" look). `LANCZOS` is also a choice in the app, the CLI (`--resampling`) and both plugins.
- **Faster size estimate on strip-organized rasters:** sample tiles are read once into memory and overview sites are grouped in row bands, so each strip is decoded once. On a 16004² LZW strip raster: 8.7 s -> 3.0 s. On 8 test rasters the median estimate error went from 2.4% to 1.6% (worst 11.4%, a JPEG aerial).
- **CLI:** new `--keep-lossless-lerc` and `--lossless-only` (with `--auto-route`).
- **Much faster clipping of strip-organized rasters:** a source over 1 GB stored in strips (or very wide blocks), as LiDAR and Metashape exports often are, is first copied to temporary tiles (only the part the clip needs, read once from top to bottom), then clipped from those. gdal.Warp otherwise decodes every strip again for each chunk across the raster. On a 16004 x 16004 Float32 LZW strip raster with the warp memory at the ratio of a 14 GB raster: clip 24.4 s -> 13.9 s, identical pixels (the copy is read through a VRT on the source's exact grid, so the clip line falls on the same pixels). The temporary copy is deleted right after the clip.
- **Free disk space is checked before the clip**, not after its temporary file is written.
- **Lossless LERC on float data is written as ZSTD or DEFLATE instead:** LERC, LERC_DEFLATE or LERC_ZSTD at max error 0 hardly compresses Float16/32/64 rasters (a 5 cm LiDAR DSM came out 22% larger than its LZW source; on a 200 m piece LERC lossless was 64.3 MB against 64.0 MB uncompressed and 30.8 MB for DEFLATE + predictor 3). By default those files are now written with ZSTD (DEFLATE without ZSTD) and predictor 3: the same pixels, about half the size, and the log says so. The new **Keep LERC** option (`keep_lossless_lerc`) writes lossless LERC anyway. Integer rasters and LERC with a max error above 0 are unchanged.
- **Auto-route follows the Lossless choice:** with `quality_mode` set to `lossless`, 8-bit RGB goes to ZSTD / DEFLATE instead of JPEG.
- **4th band choice:** new `fourth_band` setting (`auto` / `data` / `alpha`, CLI `--fourth-band`) for 8-bit 4-band rasters, in Optimize and Compress. `data` keeps band 4 as a lossless band even when it is marked alpha (NIR, a 4th measurement). `alpha` uses an unmarked band 4 as the transparency mask, so RGB can go to JPEG. `auto` keeps the earlier behaviour. The desktop app shows the choice when a queued raster is 8-bit with 4 bands.

### QGIS plugin
- **Keep LERC at max error 0** (Advanced) in Optimize and Compress, and **LANCZOS** overview resampling (added last, so saved models keep their indexes).
- **The toolbar icon opens a workspace window that docks.** It works like Flight Planner and Raster Shifter: a list of input rasters (from the project, files or a folder), a tab for Optimize (COG) and one for Compress (GeoTIFF), and an output box. **Dock** / **Float** moves it into the QGIS side pane and back, and it remembers which. **Pin on top** and **Processing…** (this tool's dialog with these settings, for batch and models) are there too. Runs go through the same Processing algorithms in a QGIS background task. **Inspect** and **Codec Advisor** run on the selected raster and show their report in the panel. Raster › Raster Optimizer lists the workspace, then the four tools' Processing dialogs.
- **New tools: Inspect raster and Codec Advisor**, as Processing algorithms with an HTML report: COG validation, streaming checks and GIS notes; codec sizes, speed and error, scaled to the whole raster as a COG.
- **Optimize (COG):** new pixel size and resampling method, and clip to polygons. Any polygon layer works: memory, database and web layers, and "selected features only", go through a temporary GeoPackage. There is a SQL filter, an outside mode, NoData, crop and all-touched.
- **Both tools:** new 4th-band choice and sparse tiles, under Advanced. A codec this QGIS's GDAL can't write is marked in the menu and refused with the reason. It keeps its place, so saved models and scripts still pass the same index.
- **Build fix:** the plugin zip now also ships `cog_options.py`, which `cog.py` imports, plus `inspector.py` and `bench.py`.
- **Clean Bandit scan:** the four `try/except/pass` blocks in the engine's inspector, and the dict literal that Bandit read as a hard-coded password, are rewritten, so the security check on plugins.qgis.org reports no issues. Behaviour is unchanged.

### RustGIS plugin
- **Same lossless-LERC rule as the app:** LERC at max error 0 on float rasters is written as ZSTD with predictor 3 unless `keep_lossless_lerc` is on (new option in all Optimize and Compress tools). Auto overview resampling uses Lanczos for 8-bit RGB / RGBA.
- **Sparse tiles and the resampling method** for a new pixel size: `sparse_tiles` and `pixel_resampling`, in all Optimize and Compress tools and active-layer commands.

### Documentation & tests
- **Lossless default stays ZSTD (measured):** on a 4.3 GB drone DSM, ZSTD and DEFLATE gave the same size (4,326 vs 4,337 MB at balanced), and ZSTD read about twice as fast on one core (16.3 vs 33.4 s) and in a viewer-style test (1.7 vs 2.1 s for 400 windows). ArcGIS Pro opened the ZSTD outputs.
- `tools/estimate_check.py` no longer lists the Colorado DEM and NLCD files, which left the sample catalog.
- README: two new real-data examples from the showcase run, with figures in the same layout as the others (Christchurch 7.5 cm ortho, 3,750 MB → 229 MB JPEG COG; Christchurch 1 m DSM, 527 MB → 165.5 MB LERC ±1 cm), and a note on sources that are already compressed. The Colorado DEM example is gone (its file is no longer in the fetch list); the land-cover example stays as a measured result.
- **Clean-Windows checks on GitHub** (`.github/workflows/windows-checks.yml`, `tools/ci_windows_checks.py`), in place of Windows Sandbox: no Python at all (the launcher says what to install), an embeddable Python (Install GDAL stops with a clear message), and a python.org Python (Install from file installs the pinned GDAL wheel offline, then a raster converts). Optional: install QGIS LTR and check the app finds its Python.
- New `docs/showcase-data.md`: open datasets for screenshots and the README (swisstopo SWISSIMAGE / swissSURFACE3D / swissALTI3D, Beeldmateriaal Nederland, OpenAerialMap) with their licences and credit lines. `docs/roadmap.md`: the all-in-one Windows download is studied and moved to *Next*.
- New `test_fast_clip_matches_the_warp`; the RustGIS LERC test checks the lossless swap and Keep LERC.
- New `tests/test_clip_retile.py` (re-tiled clip gives identical pixels, no temp files left), `tests/test_lossless_lerc.py` (lossless LERC swap, Keep LERC, Auto-route in Lossless), and `tests/test_web_logic.py` with `tests/js/per_raster_settings.js` (16 checks of the per-raster settings, run with Node.js).
- **License upgrade & GitHub Pages showcase:** upgraded the project license from MIT to **GNU GPL-3.0-or-later** (`GPL-3.0-or-later`, with commercial licensing available) across the desktop app, QGIS plugin, and RustGIS plugin; added the self-contained interactive v1.0.6 GitHub Pages showcase (`docs/index.html`) and Pages deployment workflow.
- **Tests on every push:** new `.github/workflows/tests.yml` runs `tests/` and `rustgis/tests/` on a conda-forge GDAL, and checks the built QGIS plugin with Bandit, detect-secrets and flake8 (errors only).
- New `docs/parity.md`: what each front-end (desktop, CLI, QGIS, RustGIS) offers, the defaults that still differ, and what is left (clip in RustGIS).
- New `tests/test_cross_engine.py`: the same rasters through the GDAL engine and the rasterio engine must give the same codec and sizes within 2 percent (5 percent for DEFLATE, which depends on each build's zlib). New `tests/test_fourth_band.py`. The QGIS test now finds OSGeo4W's Processing plugin, and checks the new options, Inspect, the Codec Advisor and the workspace (47 checks).

## 1.0.6 — 2026-12-08

### Desktop app
- **LERC / LERC_DEFLATE / LERC_ZSTD in the interface:** added LERC, LERC+DEFLATE, and LERC+ZSTD to the Codec selector in both *Optimize (COG)* and *Compress (GeoTIFF)*, together with a **LERC max error** control (`0` = lossless, quick chips `0`, `0.001`, `0.01`, `0.1`), per-build capability probing (`lerc_deflate`, `lerc_zstd`, `cog_lerc*`), GDAL options preview, pre-flight checks, and Inspect/HTML report display. Clicking **Optimize** or **Compress** on a LERC row in the Codec Advisor now applies both the codec and its `max_z_error`.

### RustGIS plugin
- **LERC / LERC_DEFLATE / LERC_ZSTD support:** added all three LERC codecs and a `max_z_error` parameter across all Optimize (COG) and Compress (GeoTIFF) tools and active-layer commands, with matching overview compression (`OVERVIEW_COMPRESS` + `MAX_Z_ERROR_OVERVIEW` / `COMPRESS_OVERVIEW`), LERC inspection formatting/health notes, and version bump to `1.0.6`.

### QGIS plugin & documentation
- **Version & documentation sync:** bumped version to `1.0.6` across the Desktop app, QGIS plugin, and RustGIS plugin; updated `README.md`, `docs/cli.md`, `docs/user-guide.md`, `docs/roadmap.md`, `qgis/README.md`, `qgis/raster_optimizer/metadata.txt`, and `rustgis/` docs to reflect full LERC support.

## 1.0.5 — 2026-12-08

### QGIS plugin
- **Qt6 compatibility fix:** the "LERC max error per pixel" number field in both *Optimize (COG)* and *Compress (GeoTIFF)* now uses the scoped enum type (via a `double_type()` helper mirroring `integer_type()`) instead of the unscoped `QgsProcessingParameterNumber.Double`, which `plugins.qgis.org`'s Qt6 checker flagged. Works on both QGIS 3.34 (Qt5) and QGIS 4 (Qt6).

## 1.0.4 — 2026-12-08

### QGIS plugin
- **Fixed required metadata:** set the maintainer `email` (was empty) so the plugin passes plugins.qgis.org validation.

### Shared engine, CLI & QGIS plugin
- **LERC / LERC_DEFLATE / LERC_ZSTD are now writable codecs:** the Compress (GeoTIFF) and Optimize (COG) engines can emit the LERC codec family, controlled by a new **`max_z_error`** parameter (`0` = lossless; e.g. `0.01` = 1 cm for metric DEMs). LERC carries no TIFF predictor; `LERC_DEFLATE` / `LERC_ZSTD` add a second lossless pass tuned by the DEFLATE / ZSTD level. Overviews are compressed to match (`OVERVIEW_COMPRESS` + `MAX_Z_ERROR_OVERVIEW` for COG, `MAX_Z_ERROR_OVERVIEW` for GeoTIFF). Availability is checked against the active GDAL build (needs liblerc, plus libzstd for `LERC_ZSTD`). Exposed as new codec choices and a `--max-z-error` flag in the CLI, and as new **Codec** entries plus a **LERC max error per pixel** field in both QGIS algorithms. Auto-route is intentionally unchanged (floats stay on ZSTD/DEFLATE) for maximum reader compatibility — LERC is opt-in. Note: some readers (e.g. GeoServer's default imageio-ext GeoTIFF reader) need the GDAL-backed reader to open LERC files.

### Desktop app
- **LERC codec awareness in the inspection report:** `rasteropt.inspector` now recognizes the LERC codec family. Detected `LERC` / `LERC_DEFLATE` / `LERC_ZSTD` compression is annotated as lossless (`MAX_Z_ERROR=0`) or error-bounded (showing the tolerance), and the GIS health notes recommend `LERC_ZSTD` for uncompressed or generically-compressed non-`Byte`, non-palette rasters (DEMs and scientific grids) — gated on LERC being available in the active GDAL build. Aligns the inspection report with the LERC candidates already offered by `rasteropt.bench`.

## 1.0.3 — 2026-12-07

### Desktop app
- **Out-of-range integer `NoData` warning:** `rasteropt.inspector` now flags integer bands whose declared `NoData` falls outside the data type's representable range (e.g., `NoData: -10000` on 8-bit `Byte` rasters) instead of reporting `"No structural issues detected"`.
- **Concise Pixel Size display:** Abbreviates common CRS units (`metre` → `m`, `degree` → `°`, etc.) and renders square pixels cleanly as a single value (e.g., `0.00312 m`) while preserving full `X × Y unit` on hover.
- **Masked `Byte` preview transparency:** `_make_thumb()` now honors internal/external per-dataset masks (`-b mask`) on `Byte` rasters (skipping only palette/alpha bands) so masked corners render transparent instead of solid black.

### RustGIS plugin
- **Byte-level TIFF IFD/`TileOffsets` COG check:** `rio_engine.inspect_raster()` now inspects TIFF IFD offsets and `TileOffsets` (tag `324`) so valid legacy COGs missing GDAL's optional `LAYOUT=COG` ghost header are recognized as `Legacy COG` (`is_cog=True`) while catching unpacked IFDs, post-main overviews, and `KNOWN_INCOMPATIBLE_EDITION=YES`.
- **Tag `42113` `NoData` health warning:** Recovers out-of-range `GDAL_NODATA` values from TIFF tag `42113` when `rasterio` omits them and surfaces an integer range warning.
- **Plain-text dialog reports:** Replaced raw Markdown (`###`, `**`, backticks, pipe tables) in `main.py` command `report` outputs with clean aligned plain text suited for RustGIS's monospace output panel.

### Documentation & samples
- **Whole-raster gigabyte visual examples:** Added full-raster multi-gigabyte benchmarks (`1.10 GP` 1 cm drone orthophoto, `16.83 GP` CONUS NLCD 2021 land cover, `100.2 MP` Colorado 1 m LiDAR DEM) to `README.md`, and clarified legacy-COG labels in `tools/sample_rasters.json`.

## 1.0.2 — 2026-12-07

### RustGIS plugin
- **Preserve partial alpha in explicit `fourth_band="alpha"` mode:** `_inspect_fourth_band` now verifies whether an explicit 8-bit 4th alpha band is strictly binary `{0, 255}` (`_scan_band_binary`). Non-binary/partial transparency (values `1–254`) or unreadable masks are kept lossless (`ZSTD` in `AUTO` codec mode) or allowed with `WEBP`/`DEFLATE`/`ZSTD`/`LZW`, and explicit `JPEG` raises an error before writing instead of silently flattening partial alpha to a 1-bit internal mask.

### Developer tools
- **URL-referenced production test samples:** Added `tools/sample_rasters.json`, `tools/fetch_test_samples.py` (`--tier standard|ultra|all`, `--only`, SHA-256 verification), and `.gitignore` entry for `test_samples/` so open-source and public-domain high-resolution GeoTIFFs are fetched on demand without storing rasters in Git.

## 1.0.1 — 2026-12-07

### Shared engine, desktop app, CLI & QGIS plugin
- **Default existing-file policy (`rename`):** Changed the default `if_exists` policy from `overwrite` to `rename` across the desktop UI, CLI, shared engines, and QGIS plugin (`version=1.0.1`).
- **Symlink & excluded folder input protection:** Resolved canonical paths (`os.path.realpath`) and checked `os.path.samefile` in `rasteropt.compress.plan_outputs`, `rasteropt.cog_plan._plan_outputs`, and per-file engine guards, and passed excluded `*_COG` / `*_compressed` folder files as `protected_paths` so independent pre-existing files are never overwritten.
- **NIR-safe 4th-band detection:** Updated `rasteropt.verify.alpha_looks_like_data` (and `rasteropt.bench.run_trial`) to scan across all blocks of an alpha-tagged 8-bit 4th band, check NIR/IR band descriptions, and fail safe to lossless on oversized rasters or read errors.

### RustGIS plugin
- **Compatibility:** Declare `minRustgisVersion: "0.7.0"` for `mode: "path"` file inputs, and enforce this check in `rustgis/build_plugin.py`.
- **Symlink & source protection:** Resolve canonical paths (`os.path.realpath`) and check `os.path.samefile` in `plan_output_paths` and engine entry points so symlinks/hardlinks pointing at source files are never overwritten.
- **Excluded folder outputs protection:** Pass excluded `*_COG` / `*_compressed` files as protected paths to `plan_output_paths` and default `if_exists` to `"rename"` across tools and commands, preventing independent existing files from being overwritten.
- **NIR-safe 4th-band handling:** Scan the full band (with a large-raster fail-safe and band-description check) instead of a single 512×512 center sample, and add a `fourth_band` parameter (`auto`, `data`, `alpha`) across COG and GeoTIFF compression tools/commands.
- **Resampling extent & dataset masks:** Use ceiling pixel counts in `_stage_preprocessed_source` so pixel-size resampling covers the full source extent, preserve per-dataset validity masks through `WarpedVRT(..., add_alpha=True)`, store dataset masks internally (`GDAL_TIFF_INTERNAL_MASK="YES"`) in `compress_one_geotiff`, and verify both extent and masks in `_verify_output`.

## 1.0.0 — 2026-12-06

First public release: the desktop app and the QGIS plugin, both version 1.0.0. Version numbers used
before this release (up to 1.2.3) belonged to development builds that were not released.

### Desktop app
- **Optimize (COG).** Writes Cloud Optimized GeoTIFFs with a chosen codec (DEFLATE, ZSTD, LZW, JPEG,
  WebP), tile size and overviews. Optional resampling to a new pixel size, clipping to polygons
  (with an attribute filter, crop and all-touched options), and transparent pure-black borders.
- **Compress (GeoTIFF).** Writes smaller GeoTIFFs with exact DEFLATE (1–9) and ZSTD (1–22) levels,
  JPEG and WebP quality, the TIFF predictor, optional tiling and overviews, and a size guard that
  keeps the original when the output would not be smaller.
- **Auto-route** picks a codec for each raster from its data, so orthophotos, DEMs and thematic maps
  can share one batch.
- **Inspect:** coordinate system, extents, storage layout, bands, health notes, statistics and
  histograms, a quick-look preview with DEM colour ramps, and a COG check.
- **Advisor:** tries the suitable codecs on sample windows of a raster and ranks them by size, speed
  and fidelity; a read-speed test times GDAL cache and thread settings on your disk.
- **Batches:** a raster table that shows the plan for each file (codec, estimated size, problems)
  and then its result; a sample dry-run that measures the output size; a disk budget; cancel with
  the earlier output kept; rasters queued for the next batch; results with an HTML report; and a
  full log with the GDAL options used.
- **Safety:** sources are only read; each output is written to a temporary file and checked against
  its source (size, bands, data type, coordinate system, geotransform, NoData) before it is kept;
  inputs are never overwritten; folder scans skip the tool's own outputs; georeferencing kept only
  in a `.aux.xml` side file is carried into the output.
- **Command line:** `cog`, `compress` and `inspect`, with exit codes for scripts.
- **Interface:** light and dark themes; keyboard shortcuts and keyboard access to the tabs, choices,
  row menus and the Configure panel; text contrast of at least 4.5:1; WCAG 2.2 A and AA checks with
  axe-core in both themes, at widths down to 320 px.

### QGIS plugin
- **Optimize (COG)** and **Compress (GeoTIFF)** as QGIS Processing tools on the same engine as the
  app, so they also work in batch mode, in the model designer and from Python.
- A **Raster Optimizer** button in the Plugins toolbar, whose menu opens either tool, and the same
  two entries under **Raster › Raster Optimizer**.
- Inputs: raster layers stored as files, or a folder (`.tif`, `.tiff`, `.img`, `.asc`, `.jp2`,
  `.vrt`). Outputs can open in the project when the run ends.
- GDAL settings that the engine changes are kept local to the run, so QGIS's own GDAL options, cache
  size and exception mode are the same afterwards. See [qgis/README.md](qgis/README.md).
- Runs on QGIS 3.34 and later, including QGIS 4 (`qgisMaximumVersion` 4.99). `QAction` is imported
  from `QtGui`, where Qt 6 keeps it, with a fallback for Qt 5, and processing enums are written in
  full so they resolve on both Qt 5 and Qt 6.
- A one-line description in the Plugin Manager, and a longer one that does not break lines in the
  middle of sentences.
- Passes the plugins.qgis.org security scan: the best-effort probes in the engine (RAM and CPU
  detection, size estimates, the layout log line, the coordinate-system cross-check) no longer
  swallow errors silently but record them to a debug logger. Behaviour is unchanged.

### Documentation
- A tagline in the README, and a note on how much space you save, with the measured results on
  the sample rasters.
