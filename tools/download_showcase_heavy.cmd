@echo off
rem Heavy showcase rasters for Raster Optimizer: real data, rebuilt the way it is delivered.
rem   1. Christchurch ortho 7.5 cm (2023), 8 x 8 LINZ 1:500 tiles from Hagley Park to Cathedral Square
rem      -> one uncompressed RGB GeoTIFF, 25600 x 38400 px, about 2.9 GB (the tiles themselves are WebP COGs).
rem   2. Christchurch LiDAR DSM 1 m (2020-21), 2 x 2 tiles -> one uncompressed Float32 GeoTIFF, about 0.55 GB.
rem Downloads about 1.4 GB of tiles first (kept in showcase\Christchurch\tiles, ask at the end to delete).
rem Needs the GDAL tools of OSGeo4W / QGIS (C:\OSGeo4W). Data: Sourced from LINZ, CC BY 4.0
rem (Christchurch City Council, Environment Canterbury).
setlocal EnableDelayedExpansion
set "OUT=%USERPROFILE%\Downloads\TEST\showcase\Christchurch"
set "TI=%OUT%\tiles\ortho"
set "TD=%OUT%\tiles\dsm"
for %%D in ("%OUT%" "%TI%" "%TD%") do if not exist "%%~D" mkdir "%%~D"

set "O4W=C:\OSGeo4W"
if not exist "%O4W%\bin\gdal_translate.exe" (
  echo GDAL tools not found in %O4W%\bin. Install QGIS/OSGeo4W, or set O4W in this file to its folder.
  pause & exit /b 1
)
call "%O4W%\bin\o4w_env.bat"

set "NI=https://nz-imagery.s3.ap-southeast-2.amazonaws.com/canterbury/christchurch_2023_0.075m/rgb/2193"
set "NE=https://nz-elevation.s3.ap-southeast-2.amazonaws.com/canterbury/christchurch_2020-2021/dsm_1m/2193"

echo Downloading 64 ortho tiles (about 1.2 GB)...
if exist "%TI%\list.txt" del "%TI%\list.txt"
for /L %%R in (23,1,30) do for /L %%C in (23,1,30) do (
  set "R=000%%R" & set "C=000%%C"
  set "N=BX24_500_!R:~-3!!C:~-3!.tiff"
  if not exist "%TI%\!N!" (
    curl.exe -s -L --fail --retry 3 -o "%TI%\!N!.part" "%NI%/!N!" && move /y "%TI%\!N!.part" "%TI%\!N!" >nul || echo   missing: !N!
  )
  if exist "%TI%\!N!" echo %TI%\!N!>>"%TI%\list.txt"
)

echo Downloading 4 DSM tiles (about 0.25 GB)...
if exist "%TD%\list.txt" del "%TD%\list.txt"
for %%T in (0201 0202 0301 0302) do (
  set "N=BX24_10000_%%T.tiff"
  if not exist "%TD%\!N!" (
    curl.exe -s -L --fail --retry 3 -o "%TD%\!N!.part" "%NE%/!N!" && move /y "%TD%\!N!.part" "%TD%\!N!" >nul || echo   missing: !N!
  )
  if exist "%TD%\!N!" echo %TD%\!N!>>"%TD%\list.txt"
)

set "F1=%OUT%\Christchurch ortho 7.5cm 2023 8x8 uncompressed.tif"
set "F2=%OUT%\Christchurch DSM 1m 2020-21 2x2 uncompressed.tif"
if not exist "%F1%" (
  echo Building the ortho mosaic...
  gdalbuildvrt -q -input_file_list "%TI%\list.txt" "%TI%\mosaic.vrt"
  gdal_translate -q -of GTiff -co BIGTIFF=YES -co COMPRESS=NONE -co PHOTOMETRIC=RGB "%TI%\mosaic.vrt" "%F1%"
)
if not exist "%F2%" (
  echo Building the DSM mosaic...
  gdalbuildvrt -q -input_file_list "%TD%\list.txt" "%TD%\mosaic.vrt"
  gdal_translate -q -of GTiff -co BIGTIFF=IF_SAFER -co COMPRESS=NONE "%TD%\mosaic.vrt" "%F2%"
)
echo.
dir /-c "%OUT%\*uncompressed.tif"
echo.
set /p Q=Delete the downloaded tiles (keeps the two big files)? [y/N] 
if /i "%Q%"=="y" rmdir /s /q "%OUT%\tiles"
pause
