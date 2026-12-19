@echo off
rem Downloads the showcase data for Raster Optimizer screenshots and the README.
rem Files go to %USERPROFILE%\Downloads\TEST\showcase (not into the repository). Run it again to fetch what is missing.
rem
rem  Lucerne (Switzerland), swisstopo tile 2666-1211: ortho 10 cm, DSM 0.5 m, DTM 0.5 m.  Credit: (c) swisstopo
rem  Christchurch (New Zealand), LINZ: ortho 7.5 cm (Cathedral Square, Lyttelton port), LiDAR DSM + DEM 1 m.
rem      CC BY 4.0. Credit: Sourced from LINZ; licensed by Christchurch City Council / Environment Canterbury, CC BY 4.0
rem  Cologne (Germany), Geobasis NRW: 4-band RGB + NIR ortho 10 cm, JPEG 2000 (cathedral, Hohenzollern bridge).
rem      Datenlizenz Deutschland Zero 2.0. NRW replaces "akt" files when it flies again: a 404 means a newer year.
setlocal
set "OUT=%USERPROFILE%\Downloads\TEST\showcase"
for %%D in ("%OUT%" "%OUT%\Christchurch" "%OUT%\Cologne") do if not exist "%%~D" mkdir "%%~D"

set "B=https://data.geo.admin.ch"
call :get "%B%/ch.swisstopo.swissimage-dop10/swissimage-dop10_2024_2666-1211/swissimage-dop10_2024_2666-1211_0.1_2056.tif" "Lucerne ortho 10cm 2024.tif"
call :get "%B%/ch.swisstopo.swisssurface3d-raster/swisssurface3d-raster_2020_2666-1211/swisssurface3d-raster_2020_2666-1211_0.5_2056_5728.tif" "Lucerne DSM 0.5m 2020.tif"
call :get "%B%/ch.swisstopo.swissalti3d/swissalti3d_2022_2666-1211/swissalti3d_2022_2666-1211_0.5_2056_5728.tif" "Lucerne DTM 0.5m 2022.tif"

set "NI=https://nz-imagery.s3.ap-southeast-2.amazonaws.com/canterbury/christchurch_2023_0.075m/rgb/2193"
set "NE=https://nz-elevation.s3.ap-southeast-2.amazonaws.com/canterbury/christchurch_2020-2021"
call :get "%NI%/BX24_500_028028.tiff" "Christchurch\Christchurch ortho 7.5cm 2023 Cathedral Square.tif"
call :get "%NI%/BX24_500_050056.tiff" "Christchurch\Christchurch ortho 7.5cm 2023 Lyttelton port.tif"
call :get "%NE%/dsm_1m/2193/BX24_10000_0202.tiff" "Christchurch\Christchurch DSM 1m 2020-21.tif"
call :get "%NE%/dem_1m/2193/BX24_10000_0202.tiff" "Christchurch\Christchurch DEM 1m 2020-21.tif"

set "NW=https://www.opengeodata.nrw.de/produkte/geobasis/lusat/akt/dop/dop_jp2_f10"
call :get "%NW%/dop10rgbi_32_356_5645_1_nw_2025.jp2" "Cologne\Cologne RGBI 10cm 2025 cathedral.jp2"
call :get "%NW%/dop10rgbi_32_357_5645_1_nw_2025.jp2" "Cologne\Cologne RGBI 10cm 2025 Hohenzollern bridge.jp2"

echo.
echo Done. Files are in "%OUT%"
dir /s /-c "%OUT%\*.tif" "%OUT%\*.jp2" | findstr /r /c:"^[0-9]" /c:"File(s)"
pause
exit /b 0

:get
if exist "%OUT%\%~2" ( echo Already there: %~2 & exit /b 0 )
echo Downloading %~2 ...
curl.exe -L --fail --retry 3 -o "%OUT%\%~2.part" "%~1" && move /y "%OUT%\%~2.part" "%OUT%\%~2" >nul || ( echo   FAILED: %~2 & del "%OUT%\%~2.part" 2>nul )
exit /b 0
