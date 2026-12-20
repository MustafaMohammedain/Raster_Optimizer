# Third-party notices

## Fonts

`rasteropt/web/fonts/` holds two typefaces, unmodified:

| File | Typeface | Copyright | License |
|---|---|---|---|
| `outfit.woff` | Outfit 1.100 | 2021 The Outfit Project Authors ([Outfit-Fonts](https://github.com/Outfitio/Outfit-Fonts)) | SIL Open Font License 1.1 |
| `geistmono.woff2` | Geist Mono 1.701 | 2024 The Geist Project Authors ([geist-font](https://github.com/vercel/geist-font)) | SIL Open Font License 1.1 |

The copyright and license entries above are the ones embedded in the font files. The full license
text is in [`rasteropt/web/fonts/OFL.txt`](rasteropt/web/fonts/OFL.txt).

## Runtime dependencies (not bundled)

Raster Optimizer runs [GDAL](https://gdal.org) (MIT license) through its Python bindings, from
whichever GDAL environment you select: OSGeo4W, QGIS, Conda or a GDAL wheel. NumPy is used when it is
present. Neither is included in this repository.

## Windows download (preview)

The all-in-one Windows zip, built by `tools/build_windows.ps1`, redistributes these components
unmodified. Each keeps its own licence, which is included in the zip next to it:

| Component | Licence | Licence file in the zip |
|---|---|---|
| [Python](https://www.python.org) (embeddable package) | PSF License | `python\LICENSE.txt` |
| [GDAL](https://gdal.org) and [PROJ](https://proj.org), from the [geospatial-wheels](https://github.com/cgohlke/geospatial-wheels) GDAL wheel | MIT, with the notices of the libraries the wheel bundles | `python\Lib\site-packages\gdal-*.dist-info` |
| [NumPy](https://numpy.org) | BSD 3-Clause, with bundled-library notices | `python\Lib\site-packages\numpy-*.dist-info` |
| [pywebview](https://pywebview.flowrl.com) and [pythonnet](https://pythonnet.github.io), with their dependencies (bottle, proxy_tools, clr_loader, cffi, pycparser), for the native window prototype | BSD 3-Clause (pywebview), MIT (pythonnet and the others) | `python\Lib\site-packages\*.dist-info` |
| [Tcl/Tk](https://www.tcl-lang.org) (from the python.org Python, for the file dialogs) | Tcl/Tk license (BSD-style) | `python\tcl\tcl8.6\license.terms` |

## Images

The logo and the UI screenshots in `docs/images/` are generated from synthetic data by
`rasteropt/artwork.py` and `tools/make_sample_rasters.py`.

The real-world visual example figures in `docs/images/` depict open-licensed datasets (not
redistributed in the repository):

- `docs/images/example-1cm-gigapixel-cog.png` — derived from the Kråkerøy Kirke orthophoto by
  **Johannes Andersen** via [OpenAerialMap](https://openaerialmap.org/) ([CC-BY 4.0](https://creativecommons.org/licenses/by/4.0/)).
- `docs/images/example-conus-nlcd-cog.png` — derived from **USGS / MRLC** NLCD 2021 Continental
  United States 30 m land cover (`nlcd_2021_land_cover_30m`, U.S. Public Domain).
- `docs/images/example-christchurch-75mm-ortho.png` — derived from the Christchurch 0.075 m Urban
  Aerial Photos (2023), sourced from **LINZ** ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)).
- `docs/images/example-christchurch-1m-dsm.png` — derived from the Christchurch LiDAR 1 m DSM
  (2020–2021), sourced from **LINZ** ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)).

## Visual comparisons

- Christchurch 0.075 m Urban Aerial Photos (2023), sourced from LINZ. The orthomosaic comparison uses matching crops of the joined source and JPEG COG.
- Christchurch LiDAR 1 m DSM (2020–2021), sourced from LINZ. The elevation comparison uses matching color ramps and multidirectional hillshading on source and LERC crops.
- Both datasets are used under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- QGIS icon from the QGIS project (GIS installation, svg/logos/qgis-icon.svg), adapted for browser display. Windows and QGIS marks identify supported platforms.
- RustGIS logo (`docs/images/rustgis.svg`) from the RustGIS project, [opengeos/rustgis-assets](https://github.com/opengeos/rustgis-assets) ([Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0)), unmodified. It identifies a supported platform.
- The animated preview at the top of the README (`docs/images/visual-examples.svg`) embeds reduced copies of the two comparison crops and the Outfit font (SIL Open Font License 1.1).
