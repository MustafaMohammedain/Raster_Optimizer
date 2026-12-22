# Roadmap

Planned work, roughly in order. Nothing here is promised for a date; open an issue to discuss an
item or to suggest another.

## Next

- **The new tools in the app window.** The engine and the command line can already pick and reorder bands, scale to
  8 bits, give every raster one NoData value, merge and split rasters, convert the coordinate system, write web map
  tiles and STAC items, watch folders and compare two rasters. Next: their place in the interface.
- **Before-and-after swipe in Inspect.** A split view with synchronised zoom, plus a map of the difference
  between the original and a lossy output. The measurements exist (`compare`); the view does not.
- **Native app window (prototype on the `native-window` branch, December 2026).** Today the interface
  runs in an Edge / Chrome `--app` window over a local web server, with Tk for the file dialogs. The
  interface itself stays as it is (HTML, CSS and JavaScript). What changes is the window: pywebview
  shows it in a native window through WebView2, the Edge engine built into Windows, with its own
  taskbar entry and icon, native Windows file dialogs and a close event the app hears directly. The
  prototype still loads the local server's address and is opt-in (`--native`). If it holds up: make
  it the default in the Windows download, drop Tk from the bundle, and then consider pywebview's
  JavaScript-to-Python bridge in place of the HTTP API, keeping the server for Linux and the command
  line. Not planned: Electron or Tauri (a rewrite of the packaging for little gain) or Qt (a rewrite
  of the interface).
- **QGIS plugin on plugins.qgis.org.** Submitted (version 1.2.0) and in review. The headless test passes on QGIS 3.44
  and 4.4.
- **All-in-one Windows download: preview built (December 2026).** For PCs with neither QGIS nor
  Python. The unsigned zip is now built and smoke-tested by `tools/build_windows.ps1` and the
  "Windows download" workflow (see [development.md](development.md)). Still to do: try it on PCs
  with no Python or QGIS, measure start-up time, then the installer, Store listing and signing below.
  The original plan:
  - *Build*: not a PyInstaller one-file EXE (it unpacks to a temp folder at every start, which is
    slow with GDAL's DLLs and is a common antivirus false-positive trigger). Instead a folder app:
    the official embeddable Python, the pinned Windows GDAL wheel from cgohlke/geospatial-wheels
    (the one the sandbox test already uses), numpy, and the app; a small `Raster Optimizer.exe`
    launcher that starts `pythonw` with the app. Shipped as a zip and as an Inno Setup installer.
  - *Size*: to be measured on the first build (GDAL wheel + PROJ data are the bulk).
  - *Signing*: Azure Artifact Signing (about $9.99 a month) is open to individual developers only in
    the USA and Canada, so elsewhere the options are an OV certificate (about $150-300 a year), the
    Microsoft Store (free, the Store signs the package, no SmartScreen warning), or unsigned with a
    "More info > Run anyway" note. Even signed builds show SmartScreen warnings until downloads build
    reputation. Suggested order: unsigned zip on GitHub Releases first, Store listing second.
  - *Licences*: add GDAL, PROJ, Python and numpy notices to `THIRD_PARTY_NOTICES.md`; GDAL (MIT),
    PROJ (MIT), numpy (BSD) and Python (PSF) all allow redistribution with their notices.
  - *CI*: a Windows job in `tests.yml` that builds the zip, runs `rasteropt --cli` on a test raster
    from it, and attaches it to the release.

## Later

- **Cloud upload.** Send finished COGs to S3-compatible storage, Azure Blob or Google Cloud Storage,
  check range-request speed, and keep a small local VRT that points at the cloud copy.
- **More formats.** Raster PMTiles (GDAL can only write vector PMTiles, so this needs another library), and MRF (Meta
  Raster Format, with LERC or JPEG).

## Done

See the [changelog](../CHANGELOG.md).
