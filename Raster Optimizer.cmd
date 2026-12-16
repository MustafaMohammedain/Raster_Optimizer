@echo off
rem Starts Raster Optimizer with the first Python it can find, so a PC that has
rem only QGIS (or OSGeo4W) installed works without any setup.
rem Drop raster files or folders onto this file to queue them.
setlocal EnableDelayedExpansion
set "HERE=%~dp0"
set "APP=%HERE%Raster Optimizer.pyw"

rem 1. The Windows py launcher, then python on PATH (ignoring the Microsoft Store stub).
where pyw >nul 2>nul && ( start "" pyw "%APP%" %* & exit /b 0 )
for /f "delims=" %%P in ('where pythonw 2^>nul') do (
  echo %%P | find /i "WindowsApps" >nul || ( start "" "%%P" "%APP%" %* & exit /b 0 )
)

rem 2. QGIS / OSGeo4W bundled Python.
for %%R in ("%ProgramFiles%" "%ProgramW6432%" "C:" "D:") do (
  for /d %%D in ("%%~R\QGIS*" "%%~R\OSGeo4W*") do (
    for %%B in ("%%~D\apps\Python3*\pythonw.exe" "%%~D\bin\pythonw.exe") do (
      if exist "%%~B" ( start "" "%%~B" "%APP%" %* & exit /b 0 )
    )
  )
)

echo No Python was found. Install QGIS (https://qgis.org/download/)
echo or Python (https://www.python.org/downloads/), then run this file again.
pause
exit /b 1
