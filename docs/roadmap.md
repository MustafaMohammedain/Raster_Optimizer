# Roadmap

Planned work, roughly in order. Nothing here is promised for a date; open an issue to discuss an
item or to suggest another.

## Priority

Found on a real 8-gigapixel drone delivery (Pix4D, Wingtra Comite Dam, December 2026).

- **Large RGBA orthomosaics get JPEG under Auto-route.** Before treating band 4 as transparency, the
  app checks that it holds only 0 and 255. Above 32 megapixels it skips that check and treats band 4
  as data, so every large drone orthomosaic with an alpha band is planned as ZSTD instead of JPEG, and
  the log then says "most of its values are neither 0 nor 255" although nothing was read. Fix: check a
  spread-out sample of tiles (or a low overview) instead of giving up, and when no check was made, say
  so instead of reporting values.
- **Height units for LERC.** The vertical unit is stored in the file (the vertical CRS, and the band's
  unit type), but the LERC max error is a bare number in the file's own units, and Auto-route's
  "within 1 cm" uses 0.01 whatever the unit: on a DSM in US feet that is about 3 mm. Fix: show the unit
  next to the field ("in US survey feet, from the file"), let people type the tolerance in cm and
  convert it per file, and have Auto-route's 1 cm follow the file's unit. When the file has no
  vertical unit, say "in the file's height units".
- **Size estimate for JPEG with an alpha mask.** On the same orthomosaic the estimate was 4.42 GB and
  the output 1.33 GB. Find out why the sample over-estimates this case.

## Next

- **Exact NoData with lossy codecs (opt-in).** Today JPEG and WebP can change pixel values beside
  NoData areas; the app warns about this ("NoData edges"). An option would write a mask from the
  NoData value so the edge stays exact.
- **Command line: `--dry-run` and a machine-readable report.** The sample measurement and a JSON or
  CSV result per file, for scripts and audits.
- **Browser tests in the repository.** The interface checks used during development (batches,
  statuses, accessibility) packaged with their test-data generator, so contributors can run them.
- **QGIS plugin on plugins.qgis.org.** Optimize (COG), Compress (GeoTIFF), Inspect and the Codec
  Advisor are in [`qgis/`](../qgis/README.md), with clipping, resampling and a dockable workspace.
  The headless test passes on QGIS 3.44 (OSGeo4W, GDAL 3.13). Next: try the workspace by hand in QGIS
  3.44 LTR and QGIS 4, then publish.
- **Clip in the RustGIS plugin.** The registry allows a vector reader in `requirements.txt`; see
  [parity.md](parity.md).
- **All-in-one Windows download (studied December 2026; worth doing).** For PCs with neither QGIS
  nor Python, which today cannot run the app at all. Plan:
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

- **Watch folders.** Point Raster Optimizer at the export folder of a processing tool (Pix4D,
  Metashape, DJI Terra). It then optimizes and checks each new raster once it is complete, with a
  saved preset.
- **Before-and-after swipe in Inspect.** A split view with synchronised zoom, plus a map of the
  difference between the original and a lossy output.
- **Mosaic and retile.** Merge many tiles into one COG through a VRT, or split a very large raster
  into a tile grid.
- **Band tools.** Drop an alpha band that is fully opaque, pick or reorder bands (for example RGB out
  of RGB + NIR), scale 16-bit imagery to 8-bit for viewing, and harmonise NoData values.
- **Reprojection and web tiling.** A target coordinate system, and GDAL's COG `TILING_SCHEME`
  (for example `GoogleMapsCompatible`) for web maps.
- **STAC metadata.** A STAC item written beside each COG, with its footprint, pixel size and checksum.
- **Cloud upload.** Send finished COGs to S3-compatible storage, Azure Blob or Google Cloud Storage,
  check range-request speed, and keep a small local VRT that points at the cloud copy.
- **More formats.** MRF (Meta Raster Format, with LERC or JPEG) and raster PMTiles.

## Done

See the [changelog](../CHANGELOG.md).
