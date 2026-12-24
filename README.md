<p align="center">
  <img src="rasteropt/web/icon-animated.svg" width="92" height="92" alt="">
</p>

<h1 align="center">Raster Optimizer</h1>

<p align="center">
  Make rasters fast, compact and efficient for web streaming and the desktop:<br>create Cloud
  Optimized GeoTIFFs (COGs) and compress a variety of raster formats, saving up to 90% of storage.
</p>

<p align="center">
  <a href="#get-started">Get started</a> ·
  <a href="https://mustafamohammedain.github.io/Raster_Optimizer/compare.html">Compare rasters</a> ·
  <a href="#from-source-to-delivery">Desktop workflow</a> ·
  <a href="docs/user-guide.md">User guide</a> ·
  <a href="https://mustafamohammedain.github.io/Raster_Optimizer/">Live showcase</a>
</p>

[![Christchurch aerial image and color hillshade. The ortho shrank by 93.9% and the DEM by 69%.](docs/images/visual-examples.svg)](https://mustafamohammedain.github.io/Raster_Optimizer/compare.html)

**Compare before and after** · [Ortho](https://mustafamohammedain.github.io/Raster_Optimizer/compare.html#ortho) · [DEM](https://mustafamohammedain.github.io/Raster_Optimizer/compare.html#city) · [Test details](#test-details)

## Get started

| Platform&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; | First step |
|:---|:---|
| <img src="docs/images/windows.svg" width="18" alt="" align="absmiddle"> **Windows** | **[Download for Windows](https://github.com/MustafaMohammedain/Raster_Optimizer/releases/latest)**, as an installer or a portable ZIP, for Windows 10 or 11. No QGIS or Python needed. Preview builds are unsigned. |
| <img src="docs/images/qgis.svg" width="18" alt="" align="absmiddle"> **QGIS** | In QGIS 3.34+, open **Plugins → Manage and Install Plugins**, search for **Raster Optimizer** and install it. |
| <img src="docs/images/rustgis.svg" width="18" alt="" align="absmiddle"> **RustGIS** | [Download the .rgplugin file](https://github.com/MustafaMohammedain/Raster_Optimizer/releases/latest) or [build it](rustgis/README.md). In RustGIS Desktop, open **Plugins → Plugin Manager → Settings → Install From File**. |
| <img src="docs/images/terminal.svg" width="18" alt="" align="absmiddle"> **CLI** | From the source folder, run `python -m rasteropt --cli cog --help`. [Command examples](docs/cli.md) |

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

## From source to delivery

**1. Choose a preset.** Add the orthomosaic and select **RGB Ortho**. Raster Optimizer samples the image to estimate the output size. Here it predicted **230 MB** for a **3.66 GB** file.

![Raster Optimizer desktop with the Christchurch orthomosaic, RGB Ortho preset and estimated savings](docs/images/desktop-optimize.png)

**2. Optimize to COG.** Choose an output folder and run the batch. The finished file was **229 MB**, saving **3.44 GB**.

![Desktop Results showing 93.9% saved in 1 minute and 31 seconds](docs/images/desktop-results.png)

**3. Check the output.** Open **Inspect** to confirm the COG structure, pixel size and coordinate system. The Christchurch file kept its **7.5 cm** grid and gained **seven overview levels**.

![Desktop Inspect showing a valid COG, seven overview levels, EPSG 2193 and the Christchurch preview](docs/images/desktop-inspect.png)

Use **Compress** for a smaller GeoTIFF or **Advisor** to compare codecs on a sample. [Desktop guide](docs/user-guide.md) · [QGIS guide](qgis/README.md)

<details>
<summary>Choosing compression</summary>

- **Viewing copies** · Try JPEG or WebP for RGB imagery. Check sharp edges at full resolution.
- **Exact values** · Use lossless ZSTD, DEFLATE or LZW for analytical data. Use nearest-neighbour overviews for class codes.
- **Elevation** · Set LERC error in the stored height units. One centimetre is 0.01 m or about 0.0328 US survey feet.
- **Mixed batches** · Auto-route picks a codec per raster. With **Lossless** chosen, every value is kept; with **Lossy**, 8-bit RGB goes to JPEG and DEMs to LERC within 1 cm.

</details>

## More benchmarks

<details>
<summary><b>Drone Ortho</b> · 1 cm · 1.10 gigapixels</summary>

3.31 GB raw → 116.8 MB WebP COG

![Drone Ortho benchmark showing 3.31 GB raw → 116.8 MB WebP COG](docs/images/example-1cm-gigapixel-cog.png)

</details>

<details>
<summary><b>Land Cover</b> · 30 m · 16.83 gigapixels</summary>

16.83 GB raw → 1.621 GB ZSTD COG

![Land Cover benchmark showing 16.83 GB raw → 1.621 GB ZSTD COG](docs/images/example-conus-nlcd-cog.png)

</details>

<a id="test-details"></a>
<details>
<summary>Test details and data sources</summary>

The Christchurch sliders show matching crops. File sizes cover the full rasters.

| Dataset | Input | Optimized COG | Quality check |
|---|---|---|---|
| Drone ortho · 1 cm | 3.31 GB raw | 116.8 MB · WebP q75 | 25.6% smaller than the supplied JPEG COG. Seven overviews and mask retained. |
| Land cover · 30 m | 16.83 GB raw | 1.621 GB · ZSTD | 0.9% smaller than the USGS LZW COG. All classes and the palette preserved. |
| Urban ortho · 7.5 cm | 3.66 GB uncompressed | 229 MB · JPEG quality 80 | 34.8 dB PSNR on the 1,600 × 1,600 pixel river crossing |
| DEM · 1 m | 527.4 MB uncompressed | 165.5 MB · LERC + DEFLATE | 1 cm compression error limit. Lossless ZSTD produced 417 MB. |

The Christchurch tests used mosaics of 64 aerial tiles and four elevation tiles. The DEM is a digital surface model. Both hillshades use the same lighting and color scale. Christchurch file sizes follow the desktop app’s 1,024-based units.

![Christchurch ortho benchmark](docs/images/example-christchurch-75mm-ortho.png)

![Christchurch elevation benchmark](docs/images/example-christchurch-1m-dsm.png)

[Live benchmarks](https://mustafamohammedain.github.io/Raster_Optimizer/#benchmarks) · [Showcase data](docs/showcase-data.md) · [Sample rasters](tools/sample_rasters.json)

</details>

Kråkerøy Kirke drone imagery © Johannes Andersen via OpenAerialMap. NLCD 2021 land cover courtesy of USGS / MRLC (public domain). Christchurch aerial imagery (2023) and elevation data (2020–2021) sourced from LINZ. Drone and Christchurch crops, hillshades and compressed comparisons under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

[How it works](docs/architecture.md) · [Development](docs/development.md) · [Roadmap](docs/roadmap.md) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md)

## Author

Raster Optimizer is made by Mustafa Mohammedain. Developed with the help of AI coding tools. All code
was reviewed and tested, and is maintained, by the author.

Bug reports and ideas are welcome: see [Contributing](CONTRIBUTING.md).

## License

[GNU GPLv3](LICENSE) (`GPL-3.0-or-later`) © 2026 Mustafa Mohammedain.

Raster Optimizer is free and open-source software: anyone may use, inspect, and modify it under the GNU General Public License v3.0 or later, provided derivative works remain open-source under the same license with attribution. Organizations wishing to embed Raster Optimizer in proprietary or closed-source software may contact the author via [GitHub](https://github.com/MustafaMohammedain/Raster_Optimizer/issues) for a commercial license.

The bundled fonts, Outfit and Geist Mono, are under the SIL Open Font License 1.1; see
[third-party notices](THIRD_PARTY_NOTICES.md).
