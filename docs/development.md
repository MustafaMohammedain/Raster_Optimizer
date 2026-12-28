# Development

## Run from source

```powershell
python -m rasteropt                     # opens the app window
python -m rasteropt --no-browser --port 0   # starts the server only and prints its address
python -m rasteropt --help
```

Run these from the repository folder. The Python that starts the app needs no packages. GDAL runs in
the environment chosen in the GDAL dialog (see [How it works](architecture.md)).

There is no build step. The interface is plain HTML, CSS and JavaScript in `rasteropt/web/`, served
as is. The server adds a build id to the URLs of the stylesheet, the script and the logo: the version
plus the newest change time of the main source files. So the window never runs a stale copy of them
after an update. Fonts and canvas images are cached by file name, so give a changed one a new name.

## Tests

```powershell
python -m unittest discover -s tests -v
```

| File | Covers |
|---|---|
| `tests/test_rasteropt.py` (24 tests) | Pure logic: predictors, creation options, output planning, savings, file collection, codec candidates, the icon, the web assets, `--help`. The server staying up after a pause (as when the PC sleeps), then stopping when idle. Plus GDAL integration on generated rasters: Optimize and Compress batches (JPEG with alpha, DEMs, WebP, size guard), resample and clip, Auto-route on a mixed batch, the sample measurement and clip check, previews and vector reading, both Advisor tests, the HTTP API end to end, and the command line |
| `tests/test_regressions.py` (26 tests) | Regression tests: one test for each bug found in the review before release |
| `tests/test_image_parts.py`, `test_large_dem.py`, `test_jpeg_blank.py` | Very large rasters, on small ones with a lower limit: same pixels as the plain route, same bytes as GDAL's COG driver, empty tiles, space check |
| `tests/test_leftovers.py`, `test_resources.py`, `test_work_folder.py` | Temporary files after a killed run, too little memory, full drives, network drives |
| `tests/test_time_left.py` | The steps and the time left of large files |

The GDAL tests use the same engine discovery as the app. Without a usable GDAL environment they are
skipped, not failed. On a PC with OSGeo4W or QGIS, they run against that GDAL. The server-pause test
needs POSIX signals, so it is skipped on Windows. It lowers the two server time limits with the
environment variables `RO_IDLE_EXIT_S` and `RO_SLEEP_GAP_S`.

**In a browser.** `tests/browser` starts the app, clicks through it in headless Chromium and reads the written files
back with GDAL: every preset, Auto-route, blocked codecs, the max error unit, exact NoData edges, settings of one
raster, the size estimate, names for screen readers and the keyboard. It makes its own rasters
(`make_rasters.py`). Skipped without Playwright:

```powershell
pip install playwright
playwright install chromium
pytest tests/browser
```

Before release, the interface was also checked by hand-written scripts that are not in the repository:
- clip, resample and reload during a batch;
- WCAG 2.2 A and AA rules with axe-core in every view, in both themes, and at 720, 683 and 320 px
  wide;
- keyboard use of the tabs, choice groups, row menu and Configure panel, and Chrome's
  forced-colours emulation for Windows contrast themes.

The QGIS plugin has its own test, run with the Python of a QGIS install: see
[qgis/README.md](../qgis/README.md#build-and-test).

## Change the interface

- `rasteropt/web/app.css` starts with the design notes: layout, colour roles, type scale and the
  contrast rule. Colours are CSS custom properties, set once for light and once for dark
  (`:root[data-theme="dark"]`). Every text colour must keep at least 4.5:1 contrast on the panel
  colour.
- Keep text at 12 px or more and click targets at 24 × 24 px or more.
- The script is in ordered parts, `rasteropt/web/js/NN-name.js` (core, util, nav, form, queue, run,
  inspect, advisor, io, boot). They are classic scripts that share one global scope, loaded in name
  order by `index.html`; a test checks that the page loads every part, in order. A new part needs
  only a new file with the right number: the server lists `js/*.js` itself.
- The script refers to elements by `id`. `tests/test_rasteropt.py` fails if it asks for an id that
  the page does not have.
- New static files must be added to `STATIC` in `app.py`. Apart from the page itself (`index.html`,
  served at `/`), the server serves no other file from `rasteropt/web/`. A test checks that every file
  in `STATIC` exists, and that every file the stylesheet loads is listed.

## Build the Windows download (preview)

```powershell
pwsh tools\build_windows.ps1 -HostPython C:\Python313\python.exe -Setup -Test
```

This makes `dist\win\RasterOptimizer-<version>-win64-preview.zip`: a folder with

- `Raster Optimizer.exe`, a small launcher (`tools/windows_bundle/launcher.cs`, compiled with the C#
  compiler that ships with Windows) that starts `python\pythonw.exe` with `app\Raster Optimizer.pyw`
  and passes on dropped files;
- `app\`, the app as in the repository;
- `python\`, the official embeddable Python with the pinned GDAL wheel (cgohlke/geospatial-wheels) and
  numpy unpacked into `Lib\site-packages`, plus Tk copied from the host Python for the file dialogs.
  Its `._pth` file lists `..\app`, because embeddable Python ignores `PYTHONPATH`.

The host Python must be a full python.org Python of the same minor version (3.13). It only runs pip
to unpack the wheels and lends its Tk files; nothing is installed into it. `-Test` runs
`tools/windows_bundle/smoke_test.py` with the bundled Python and only System32 on `PATH`: GDAL with
the COG driver, numpy and Tk come from the bundle, a raster converts to a COG through the command
line, and the app picks the bundled Python as its GDAL engine.

`-Setup` also builds `RasterOptimizer-<version>-win64-preview-setup.exe` from the same folder with
[Inno Setup](https://jrsoftware.org/isinfo.htm) (`tools/windows_bundle/setup.iss`; install Inno Setup
6.3 or later to build it locally). It installs per user by default, with no administrator rights,
into `%LOCALAPPDATA%\Programs\Raster Optimizer`. Keep its `AppId` unchanged: that is how a newer
setup finds and replaces an older install. With `-Test` the script also installs the setup silently,
runs the smoke test on the installed copy, uninstalls it and checks that no file or shortcut is left.

The "Windows download" workflow (`.github/workflows/windows-build.yml`) runs the same script on a
clean Windows machine when you start it by hand, on pull requests that change the build, and on
every version tag, where it attaches the zip to the release. Keep its version pins equal to
`windows-checks.yml` and `engine.PINNED_WHEELS_RELEASE`.

## Regenerate the artwork

```powershell
python rasteropt/artwork.py                  # logo: icon.svg, docs logo.svg, .ico, and 1024px QGIS icon.png
python tools/make_sample_rasters.py <folder> # the rasters used in the screenshots (numpy, GDAL)
```

Both are seeded and give the same output on every run. The repository's SVG and PNG files may also
carry C2PA content credentials (provenance metadata) added when they were saved, so they can differ
from a fresh output in that metadata only.

The animated logo, `rasteropt/web/icon-animated.svg`, is drawn by hand and not made by `artwork.py`. `docs/assets/img/logo-animated.svg` is a copy of it. It is shown on the app's empty-queue screen, in the docs hero and at the top of the README; the header, favicon, `.ico` and QGIS icon stay static. Its animation runs only when the system allows motion, and its resting state is the static logo. A test checks that it ends on the same shapes as `icon.svg` and that both copies are identical, so if you change the logo in `artwork.py`, update the animated file too.

`docs/images/icon-alt-fh6a.svg` is an alternative logo ("Quadtree Stream") that is not used. It is
kept as an option for a future change of `rasteropt/web/icon.svg`.

## Production test rasters

Open-source and public-domain production test rasters are referenced by URL in
`tools/sample_rasters.json` rather than stored in Git, and fetched on demand into `test_samples/`
(which is listed in `.gitignore`):

```powershell
python tools/fetch_test_samples.py --list
python tools/fetch_test_samples.py --tier standard
python tools/fetch_test_samples.py --tier ultra
python tools/fetch_test_samples.py
```

The QGIS plugin's tool icons, `qgis/raster_optimizer/icons/optimize.svg` and `compress.svg`, are the
app's Optimize and Compress tab icons with their colours written in (slate `#7d8a98`, crimson
`#fa1228`), since QGIS does not read the app's CSS variables.

## Release checklist

The app and the plugin share one version number.

1. Set `__version__` in `rasteropt/__init__.py`, and `version` and `changelog` in
   `qgis/raster_optimizer/metadata.txt`.
2. Add the changes to `CHANGELOG.md`, and write the text of the release page in
   `.github/release-notes/v<version>.md`. The release workflow adds the download
   links above it (`tools/release_page.py`).
3. Run the tests on a PC with GDAL, and the plugin's test with a QGIS Python
   ([qgis/README.md](../qgis/README.md#build-and-test)).
4. Retake the screenshots in `docs/images/` if the interface changed.
5. Tag the release, for example `git tag v1.0.0`, and push the tag. The workflows create the GitHub release
   and attach the Windows and RustGIS files.
6. Build the QGIS plugin, `python qgis/build_plugin.py`, and upload the zip to plugins.qgis.org. QGIS users
   install it from inside QGIS, so it is not attached to the GitHub release.
