Raster Optimizer __VERSION__ for Windows (64-bit) - PREVIEW
==========================================================

This is a preview of the all-in-one Windows download: it needs no QGIS,
Python or GDAL on the PC. Please report anything that does not work:
https://github.com/MustafaMohammedain/Raster_Optimizer/issues

Start
-----
1. Unzip the whole folder (for example to C:\Tools or your Documents).
   Do not run it from inside the zip.
2. Double-click "Raster Optimizer.exe".
   You can also drop raster files or folders onto it to queue them.

The app opens in an Edge or Chrome app window. Closing that window stops it.

To try the app in its own native window instead (a prototype), double-click
"Raster Optimizer (native window preview).cmd". It shows the same interface,
with native Windows file dialogs.

Windows SmartScreen
-------------------
The exe is not code-signed yet, so Windows may show "Windows protected your
PC" the first time. Click "More info", then "Run anyway". The source code of
every file in this folder is on GitHub.

What is inside
--------------
  Raster Optimizer.exe   small launcher: starts python\pythonw.exe with the app
  app\                   the app (the same files as the GitHub repository)
  python\                Python __PYTHON__ (embeddable), GDAL __GDAL__ and numpy

The app is read-only towards your rasters: every output is a new file.
Settings and logs are kept in %APPDATA%\Raster Optimizer, as with any other
way of running the app. To remove it, delete this folder.

Licences
--------
Raster Optimizer is GPL-3.0-or-later (app\LICENSE). The bundled components
keep their own licences, which travel with them:
  Python (PSF)        python\LICENSE.txt
  GDAL and PROJ (MIT) python\Lib\site-packages\gdal-*.dist-info
  numpy (BSD)         python\Lib\site-packages\numpy-*.dist-info
  pywebview (BSD), pythonnet (MIT) and their dependencies
                      python\Lib\site-packages\*.dist-info
  Tcl/Tk (BSD-style)  python\tcl\tcl8.6\license.terms
See app\THIRD_PARTY_NOTICES.md for the full list.
