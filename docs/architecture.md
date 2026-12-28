# How Raster Optimizer works

Raster Optimizer has three layers. A **launcher** runs in any plain Python. A **local web server**
serves the interface and controls jobs. **Engine processes** run GDAL inside the GDAL environment
you selected, which can be a different Python. GDAL never runs inside the server, so a crash or a
stuck read in GDAL cannot take the interface down. It also means the server's Python needs no GDAL
at all.

```
┌───────────────────────┐   HTTP on 127.0.0.1 (token)   ┌──────────────────────────────┐
│ Interface             │ ────────────────────────────▶ │ rasteropt/app.py             │
│ Edge / Chrome app     │ ◀──────────────────────────── │ local server, settings, jobs │
│ window: web/*         │        JSON polling           └──────────────┬───────────────┘
└───────────────────────┘                                              │ spawns, one per job
                                                                       ▼
                                          ┌─────────────────────────────────────────────┐
                                          │ GDAL Python (OSGeo4W, QGIS, Conda, wheel)    │
                                          │ python -m rasteropt --worker cfg.json        │
                                          │ cog*.py · compress.py · bench.py · verify.py │
                                          │ tagged lines on stdout: L| P| F| S| T| R| D| │
                                          └─────────────────────────────────────────────┘
```

## Launcher

`Raster Optimizer.pyw` adds its folder to `sys.path` and calls `rasteropt.app.main()`. On Windows,
`.pyw` runs without a console window. If start-up fails, the error is shown in a message box.

`python -m rasteropt` does the same from a console:
- `--help` lists the options;
- `--cli` runs the command line without the interface;
- `--worker`, `--inspect`, `--thumb`, `--stats`, `--vector`, `--clipcheck` and `--dryrun` are the
  engine entry points described below.

## Local server (`app.py`)

- **One instance.** On start, the server looks for a running instance (`server.json` in the data
  folder) and pings it. If one answers, the new paths are handed to it and its window is opened
  instead of a second app.
- **Listens on `127.0.0.1` only.** The default port is 8771; if it is busy, another port is used.
  Every API call must carry the per-session token in the `X-Token` header. The token is written
  into the page when it is served.
- **Static files** are served from a fixed list (`STATIC`) only: the script, the stylesheet, the
  logo, the two canvas images and the fonts.
- **API.** `/api/*` routes cover:
  - starting and cancelling jobs (`run`, `cancel`, `poll`);
  - inspecting rasters (`inspect`, `thumb`, `stats`);
  - clip and vector checks (`vector`, `clipcheck`);
  - the sample measurement (`dryrun`);
  - folder previews and drop resolution (`preview`, `resolve_drop`);
  - disk space (`diskfree`);
  - settings and saved presets;
  - choosing or installing a GDAL environment.
- **The window.** The interface opens as a Microsoft Edge or Google Chrome app window. It polls the
  server about three times a second during a batch and every two seconds otherwise.
- **Closing.** When the window closes, the server stops. A running batch is the exception: it
  carries on to the end, and then the server stops. Without any poll from the window, the server
  stops after 2 hours. A pause of more than 60 seconds in the server's own clock (the PC slept, or
  Windows suspended the process) does not count as silence, so the app is still running after the
  PC wakes up.

### Data folder

`%APPDATA%\Raster Optimizer\` (the home folder on other systems) holds:

| File | What it holds |
|---|---|
| `settings.json` | the form, saved presets (`recipes`), the selected GDAL environment, the window size |
| `server.json` | the running instance's port and token, for the single-instance check |
| `running_job.json` | the job that is running, so a restarted server can reattach to it |
| `events.log` | a short history of batches and server events (trimmed to its last 512 KB when it passes 1 MB) |

## GDAL environments (`engine.py`)

`discover_candidates()` looks for Python interpreters with GDAL. It checks the Python that runs the
app, `OSGeo4W*` folders on each drive, `QGIS*` installs under Program Files, and Conda, Miniforge
and Mambaforge environments. Each candidate is probed in its own process.
The probe reports the GDAL version, whether the COG and GTiff drivers exist, and which codecs the
GTiff and COG drivers can write (ZSTD, WebP, LERC), and writes one small georeferenced COG in memory. A
candidate counts as usable when GDAL imports, the GTiff driver is present and that write test passes (it
fails, for example, when the PROJ database is missing). If it fails while `PROJ_LIB`, `PROJ_DATA`, `GDAL_DATA` or
`GDAL_DRIVER_PATH` is set, perhaps by another program, the probe runs again without them; if that works, the
environment is used that way, for the conversions too. The GDAL dialog can also
add a `python.exe` by hand, or install a pre-built GDAL wheel.

`engine_rank()` orders usable environments: the COG driver, a normal release rather than a development
build or a withdrawn version, the codecs the presets need, then the newest GDAL. The version matters for
the output: before 3.9.2, the COG driver let the black collar of an RGBA orthomosaic bleed into its JPEG
overviews ([GDAL release notes](https://github.com/OSGeo/gdal/blob/master/NEWS.md), 3.9.2, #10536). `settings.json` records whether
an environment was picked by hand (`chosen`): a manual choice is never replaced, only a newer GDAL is
offered; an automatic one is re-evaluated at each start of the app. The Windows download always starts with
its own GDAL.

## Engine processes (`worker.py`)

Every GDAL task runs as `python -m rasteropt --<task> <file.json>` in the selected environment.

- **Batches** (`--worker`) stream tagged lines on stdout:

  | Tag | Meaning |
  |---|---|
  | `L|text` | a log line |
  | `P|pct` | overall progress, 0–100 |
  | `F|done|total|index|name` | the file being written |
  | `I|path` | the full path of that file |
  | `S|text` | the current stage (for example "Building overviews") |
  | `T|step|steps|seconds` | the step of a large raster, and the seconds left in it (empty: not known) |
  | `R|{json}` | the result for one file |
  | `D|ok|count|skipped|failed` | the batch is done |

  The same lines go to a stream file. A server that restarts during a batch reattaches to the
  running worker and reads the record so far.
- **Cancel** creates a cancel file. The worker checks for it as it goes, at most every 0.2 s, and
  stops after the current GDAL step.
- **Exit codes:**
  - `0` every file done, or skipped by the size guard;
  - `3` done, but some files failed;
  - `1` nothing done;
  - `2` the batch could not run (no GDAL, invalid settings, no inputs).
- **Short tasks** (`--inspect`, `--thumb`, `--stats`, `--vector`, `--clipcheck`, `--dryrun`) print one
  marked JSON result, for example `@@INSPECT@@[...]`.

## The safety pipeline (`cog.py`, `compress.py`, `verify.py`)

For every file:

1. **Plan.** Output names are worked out for the whole batch first (`plan_outputs`). An output that
   would land on its own input is an error. One that would land on another input gets `_2`.
   Folder scans leave out the tool's own earlier outputs.
2. **Write to a temporary file.** The file sits next to the target, named
   `.<name>.ro_tmp_<pid>_<thread>.tif` (Compress uses `rc_tmp`).
3. **Check it against the source** (`verify.py`):
   - pixel size and band count;
   - data type;
   - coordinate system and geotransform;
   - NoData: the value, and after lossy LERC also which pixels hold it (`nodata_changed`). If the max
     error moved any, the raster is written again, lossless;
   - the mask, where one applies;
   - pixels, in up to 25 windows spread over the raster (`sample_differs`). GDAL can fail to encode a tile, print an
     error and still return a file with the right size and tags. LERC does this for data it cannot store
     (complex, 64-bit, Float16, 1-bit), so those are also refused before writing (`common.lerc_refusal`).
4. **Replace.** Only a file that passes the check is moved over the target, with `os.replace`. Stale
   `.aux.xml`, `.ovr` and `.msk` side files of the old output are removed.

A cancel, a crash or a failed check leaves the old output untouched. No half-written file sits under
the output name. Every engine process keeps a list of its temporary files (`leftovers.py`). If it is killed outright, the
app removes what is left after the forced stop or at its next start, and the engine does so before its next run. Folder
scans ignore those names.

Georeferencing or NoData that lives only in a `.aux.xml` side file (GDAL's PAM) is read and carried
into the output. Inspect, statistics and previews never write a `.aux.xml`; see
`inspector._KeepAuxXml`.

## Very large rasters

A drone ortho of a corridor can have hundreds of gigapixels, most of them empty. From 500 megapixels on
(`RASTEROPT_PARTS_MIN_MP`), images with an alpha band and one-band DEMs with NoData, stored in tiles, are read in parts:

1. **Empty tiles** (`image_clip.py`, `jpeg_blank.py`): found from the bytes in the file, without decoding the rest.
2. **Clip** (`image_clip.py`): a quadtree sorts the raster into inside, outside and on the clip line. Only windows on the line
   are rewritten; the inside is read from the source through a VRT. For images this is used at any size.
3. **Overviews** (`pyramid.py`): only where there is data, on all cores. Each window is read at full resolution and shrunk
   in one piece. While the first level is made, the full-size tiles are encoded and kept, so the source is read once.
4. **Writing** (`cog_parts.py`): GDAL encodes the tiles, several at a time, and this module puts them in COG order. The
   file is the one of GDAL's COG driver, byte for byte. Anything unusual goes to the driver itself, and
   `RASTEROPT_COG_PARTS=0` always does.
5. **Check**, as for every file.

`parts_size.py` works out the output size and the temporary space before step 3. The time left (`common.TimeLeft`) comes from
the speed of the step at work; speeds of earlier runs are not used, because they differ too much between rasters. A part
that finds no memory is done again on its own, and fewer run at the same time from then on.

## Auto-route

Auto-route picks a codec per raster, from the data and the Lossless / Lossy choice (`common.route_codec`).
The rules below are for Lossy, and for the command line and the plugins, which have no such choice; with
Lossless, RGB also goes to ZSTD:
- **8-bit RGB, or RGB plus an alpha band → JPEG.** If the "alpha" band's values look like data
  rather than transparency, JPEG is not used: any value other than 0 or 255 counts as data. Up to
  32 megapixels every tile of the band is read; above that, a sample of whole tiles spread over the
  raster (the corners, the centre and an even grid, about 32 megapixels in all). If the band cannot be
  read it is treated as data. The log says which check was made.
- **Floating-point rasters → ZSTD** with the floating-point predictor, or DEFLATE when the GDAL
  build has no ZSTD. With Lossy chosen in the app: LERC+DEFLATE within 0.01 (`AUTO_LOSSY_MAX_Z_ERROR`).
- **Palette and 1-bit rasters → DEFLATE.** With overview resampling on Auto, their overviews use
  nearest neighbour, so classes are never blended. The same goes for a class map saved without its
  palette (`common.looks_like_classes`): one integer band whose sample has at most 50 values and at most
  45% of side-by-side pixels that differ. It keeps the ZSTD codec, which was smaller than DEFLATE for it.
- **Everything else, including RGB + NIR → lossless ZSTD**, or DEFLATE when the GDAL build has no
  ZSTD.

## Interface (`rasteropt/web/`)

The interface is one HTML page, one stylesheet and a script in ten ordered parts (`web/js/`), with
no build step and no framework.
It reads the job state from `/api/poll` and redraws only what changed. The raster table redraws when a
file starts or finishes, and keeps keyboard focus and scroll position. The design notes are at the
top of `app.css`.

## Before the codec

Some options change the raster itself. Each has a module of its own, and the engines only see a GDAL dataset:

| Module | Does |
|---|---|
| `tiles.py` | Replaces the inputs by small VRT files: one mosaic of all of them, or a grid of tiles of each |
| `prepare.py` | Band tools in a VRT: pick and reorder bands, drop an opaque alpha, scale to 8 bits, one NoData value |
| `reproject.py` | Plans the warp to another coordinate system or to the tile grid of web maps |
| `stac.py` | After a file is done: its STAC item |
| `compare.py` | The `compare` command: two rasters, pixel by pixel |
| `watch.py`, `report.py` | Command line only: watched folders, and the JSON / CSV report |

The LERC max error is a number and a unit until a raster is open. `verify.lerc_limit` then converts it with the band's
height unit and scale.

## QGIS plugin (`qgis/`)

The plugin runs the same engine modules (`cog*.py`, `compress.py`, `verify.py`, `prepare.py`, `common.py` ...), copied
into the plugin by `qgis/build_plugin.py`. It has no server and no engine process: each tool is a
QGIS Processing algorithm that calls the engine in the thread QGIS runs it in, one raster at a time.

Because the engine then shares the process with QGIS, `gdal_scope.py` keeps the run from changing
QGIS's own GDAL state: options the engine sets become thread-local and are restored afterwards, the
block cache size is left alone, GDAL exceptions are switched on only for the run, and one run waits
for another. The engine's progress and results reach QGIS through `feedback.py`. The Plugins toolbar
button and the Raster menu entries open the same dialog as the Processing Toolbox. Details and tests
are in [qgis/README.md](../qgis/README.md).
