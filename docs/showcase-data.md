# Showcase data

Open datasets that look good in screenshots, the README and the user guide, and that may be
republished with attribution. Licences were checked in December 2026; check them again before a
release, because terms can change.

Client data (for example the SERING DSM used in local tests) is never shown. Publish only numbers
measured on it, not the pixels.

## Picks

| Use | Dataset | Pixel | Licence / credit line | Why it shows well |
|---|---|---|---|---|
| RGB ortho (JPEG, Lanczos pyramids) | **SWISSIMAGE 10 cm**, swisstopo | 10 cm (25 cm in the Alps) | Swiss Open Government Data: free use, also commercial; source must be named. Credit: "© swisstopo" | Sharp, colourful towns, lakes and mountains; shows pyramid sharpness and JPEG savings |
| DSM (LERC ±1 cm vs lossless) | **swissSURFACE3D Raster**, swisstopo | 50 cm | Same as above | Buildings, trees and bridges; hillshade looks striking in before/after shots |
| DTM (same place as the DSM) | **swissALTI3D**, swisstopo | 50 cm | Same as above | DSM minus DTM shows heights of objects; same tiles as SWISSIMAGE |
| RGB + NIR (4-band, NIR-safe routing) | **Beeldmateriaal Nederland** orthophotos (RGB and CIR) | 7.5–8 cm winter, 25 cm summer | CC BY 4.0. Credit: "Beeldmateriaal Nederland (opendata.beeldmateriaal.nl)" | Dense Dutch towns, fields and canals; the CIR set tests the 4th-band rule |
| Sharper ortho (7.5 cm) | **LINZ New Zealand urban aerials** (e.g. Christchurch 2023, Gisborne 2023) | 7.5 cm | CC BY 4.0, credit the licensor named on the layer ("Sourced from LINZ. CC BY 4.0") | Free COGs on AWS (`s3://nz-imagery`, no account); coastal cities, harbours |
| DEM/DSM already LERC | **LINZ New Zealand Elevation** 1 m DEM / DSM | 1 m | CC BY 4.0 | Served as LERC COGs: shows what the app does with input that is already LERC |
| 4-band RGB + NIR | **Geobasis NRW DOP10 RGBI** (Germany) | 10 cm | Datenlizenz Deutschland Zero 2.0 (no attribution required) | JPEG 2000 input with an NIR band: tests the 4th-band rule and JP2 reading; Cologne cathedral, Rhine bridges |
| Drone ortho (UAV) | **OpenAerialMap** | 2–10 cm | CC BY 4.0, attribution to "© OIN contributors"; some uploads add NC/SA terms, so check each image's metadata | Real drone mosaics like the users' own; pick one with CC BY only |

All three swisstopo products cover the same 1 km tiles (LV95, EPSG:2056), so one tile gives a
matching ortho, DSM and DTM: one place shown in every screenshot.

## Suggested tiles

`tools\download_showcase.cmd` (Windows) downloads, into `Downloads\TEST\showcase`:

- **Lucerne**, swisstopo tile 2666-1211: SWISSIMAGE 10 cm (2024), swissSURFACE3D 0.5 m (2020), swissALTI3D 0.5 m (2022).
- **Christchurch**, LINZ: 7.5 cm ortho (2023) of Cathedral Square (BX24_500_028028) and Lyttelton port
  (BX24_500_050056), and the LiDAR 1 m DSM and DEM (2020-21) of tile BX24_10000_0202. The DSM and DEM are
  already LERC COGs.
- **Cologne**, Geobasis NRW: 10 cm RGB + NIR JPEG 2000 (2025) of the cathedral (356/5645) and the Hohenzollern
  bridge (357/5645). NRW replaces these files when it flies again; a failed download means a newer year.

For more, pick 1 km tiles with water, roofs and relief in one frame, for example the Lucerne old town and lake
shore, or Lauterbrunnen valley (cliffs and waterfalls). Download through the swisstopo product pages
(tile picker, or the STAC API at `data.geo.admin.ch`). Keep the downloaded files out of the
repository; `tools/sample_rasters.json` can list their URLs so `fetch` scripts get them again.

## Credit text for the README

> Sample imagery: SWISSIMAGE 10 cm and swissSURFACE3D Raster © swisstopo; aerial photos
> © Beeldmateriaal Nederland (CC BY 4.0); drone imagery © OIN contributors via OpenAerialMap (CC BY 4.0).

Sources: [swisstopo free geodata](https://shop.swisstopo.admin.ch/en/free-geodata),
[OpenAerialMap terms](https://openaerialmap.org/legal),
[Beeldmateriaal 2024 7.5 cm RGB on data.overheid.nl](https://data.overheid.nl/en/dataset/56588-luchtfoto-beeldmateriaal-2024-7-5cm-rgb-open-data).
