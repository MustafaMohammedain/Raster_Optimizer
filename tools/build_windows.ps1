<#
Builds the all-in-one Windows download (preview): a folder with a small launcher exe, the app, and an
embeddable Python with GDAL, numpy and Tk, zipped as dist\win\RasterOptimizer-<version>-win64-preview.zip.
With -Setup it also builds RasterOptimizer-<version>-win64-preview-setup.exe from the same folder with
Inno Setup (tools\windows_bundle\setup.iss).

    pwsh tools\build_windows.ps1 -HostPython C:\Python313\python.exe -Setup -Test

-HostPython must be a full python.org Python of the same minor version as -PyEmbed (3.13): it runs pip
to unpack the wheels and lends its Tk files, which the embeddable Python does not have. Nothing is
installed into it. The GitHub workflow "Windows download" runs this script on every version tag.
#>
param(
    [string]$HostPython = "python",
    [string]$PyEmbed = "3.13.17",
    [string]$WheelsRelease = "v2026.11.14",                       # keep equal to engine.PINNED_WHEELS_RELEASE
    [string]$GdalWheel = "gdal-3.13.3-cp313-cp313-win_amd64.whl",
    [string]$Out = "dist\win",
    [switch]$Setup,
    [switch]$Test
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$repo = Split-Path $PSScriptRoot -Parent
Set-Location $repo

function Run([string]$what, [scriptblock]$block) {
    Write-Host "== $what"
    & $block
    if ($LASTEXITCODE -ne 0) { throw "$what failed (exit $LASTEXITCODE)" }
}

# Smoke test with a Python of the bundle, in a clean environment: only System32 on PATH, and no
# PYTHONHOME / PYTHONPATH / GDAL_DATA / PROJ data that could hide a missing file
function Invoke-Smoke([string]$what, [string]$pythonExe, [string]$version) {
    $saved = @{}
    # Remove-Item, not SetEnvironmentVariable($k, $null): from PowerShell 7.5 on, that leaves an empty variable
    foreach ($k in "PATH", "PYTHONHOME", "PYTHONPATH", "GDAL_DATA", "PROJ_LIB", "PROJ_DATA") { $saved[$k] = [Environment]::GetEnvironmentVariable($k); Remove-Item "Env:$k" -ErrorAction SilentlyContinue }
    $env:PATH = "$env:WINDIR\System32;$env:WINDIR"
    try {
        Run $what { & $pythonExe (Join-Path $repo "tools\windows_bundle\smoke_test.py") $version }
    } finally {
        foreach ($k in $saved.Keys) { if ($null -ne $saved[$k]) { Set-Item "Env:$k" $saved[$k] } else { Remove-Item "Env:$k" -ErrorAction SilentlyContinue } }
    }
}

$version = [regex]::Match((Get-Content rasteropt\__init__.py -Raw), '__version__\s*=\s*"([^"]+)"').Groups[1].Value
if (-not $version) { throw "Could not read __version__ from rasteropt\__init__.py" }
$hostMinor = (& $HostPython -c "import sys; print('%d.%d' % sys.version_info[:2])").Trim()
$embedMinor = ($PyEmbed.Split('.')[0..1] -join '.')
if ($hostMinor -ne $embedMinor) { throw "Host Python is $hostMinor but the embeddable Python is $embedMinor; use a $embedMinor host." }
$hostPrefix = (& $HostPython -c "import sys; print(sys.base_prefix)").Trim()
$gdalVersion = [regex]::Match($GdalWheel, '^gdal-([\d.]+)-').Groups[1].Value

$name = "Raster Optimizer $version"
$stage = Join-Path $Out $name
$cache = Join-Path $Out "cache"
$py = Join-Path $stage "python"
$app = Join-Path $stage "app"
New-Item -ItemType Directory -Force $cache | Out-Null
if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
New-Item -ItemType Directory -Force $py, $app | Out-Null

# 1. Downloads (kept in dist\win\cache between local builds)
$embedZip = Join-Path $cache "python-$PyEmbed-embed-amd64.zip"
$wheel = Join-Path $cache $GdalWheel
if (-not (Test-Path $embedZip)) {
    Run "Download embeddable Python $PyEmbed" { curl.exe -L --fail -s -o $embedZip "https://www.python.org/ftp/python/$PyEmbed/python-$PyEmbed-embed-amd64.zip" }
}
if (-not (Test-Path $wheel)) {
    Run "Download $GdalWheel" { curl.exe -L --fail -s -o $wheel "https://github.com/cgohlke/geospatial-wheels/releases/download/$WheelsRelease/$GdalWheel" }
}

# 2. Embeddable Python, told where the packages and the app are. Its ._pth file replaces
#    PYTHONPATH (which embeddable Python ignores), so ..\app is listed here.
Expand-Archive $embedZip -DestinationPath $py
$pth = Get-ChildItem $py -Filter "python3*._pth" | Select-Object -First 1
$zipName = (Get-ChildItem $py -Filter "python3*.zip" | Select-Object -First 1).Name
Set-Content -Path $pth.FullName -Encoding ascii -Value @($zipName, ".", "Lib", "Lib\site-packages", "..\app", "import site")

# 3. GDAL and numpy, unpacked by the host's pip into the bundle (nothing is installed on the host)
$site = Join-Path $py "Lib\site-packages"
Run "Unpack GDAL and numpy" { & $HostPython -m pip install --disable-pip-version-check --no-deps --only-binary=:all: --target $site $wheel "numpy>=2,<3" }
# pywebview (with pythonnet) for the native app window, a prototype started with --native
# (--prefer-binary, not --only-binary: its small pure-Python dependency proxy_tools is published as source only)
Run "Unpack pywebview" { & $HostPython -m pip install --disable-pip-version-check --prefer-binary --target $site "pywebview>=5,<7" }

# 4. Tk for the native file dialogs (the embeddable Python has no tkinter)
Copy-Item (Join-Path $hostPrefix "Lib\tkinter") (Join-Path $py "Lib\tkinter") -Recurse
Get-ChildItem (Join-Path $hostPrefix "DLLs") -Include "_tkinter.pyd", "tcl*.dll", "tk*.dll", "zlib*.dll" -File -Recurse |
    ForEach-Object { Copy-Item $_.FullName $py }
Copy-Item (Join-Path $hostPrefix "tcl") (Join-Path $py "tcl") -Recurse

# 5. The app, as in the repository
Copy-Item "Raster Optimizer.pyw", "Raster Optimizer.ico", LICENSE, README.md, CHANGELOG.md, THIRD_PARTY_NOTICES.md $app
Copy-Item rasteropt (Join-Path $app "rasteropt") -Recurse
Get-ChildItem $stage -Directory -Recurse -Filter "__pycache__" | Remove-Item -Recurse -Force
Get-ChildItem (Join-Path $py "Lib\tkinter") -Directory -Filter "test*" | Remove-Item -Recurse -Force

# 6. Launcher exe, compiled with the C# compiler that ships with Windows (.NET Framework 4)
$csc = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$src = Join-Path $env:TEMP "ro_launcher.cs"
$v4 = ($version -replace '[^\d.]', '') + ".0"
(Get-Content tools\windows_bundle\launcher.cs -Raw).Replace('"0.0.0.0"', '"' + $v4 + '"') | Set-Content $src -Encoding utf8
Run "Compile Raster Optimizer.exe" {
    & $csc /nologo /target:winexe /optimize+ "/win32icon:Raster Optimizer.ico" /r:System.Windows.Forms.dll "/out:$(Join-Path $stage 'Raster Optimizer.exe')" $src
}

# 7. Read me, and a double-click file to try the native window (prototype)
Set-Content (Join-Path $stage "Raster Optimizer (native window preview).cmd") -Encoding ascii -Value @(
    "@echo off",
    "rem Opens Raster Optimizer in its own native window (pywebview + WebView2) instead of an Edge window.",
    "rem A prototype: if it does not open, use Raster Optimizer.exe.",
    'start "" "%~dp0python\pythonw.exe" "%~dp0app\Raster Optimizer.pyw" --native %*')
(Get-Content tools\windows_bundle\README.txt -Raw).Replace("__VERSION__", $version).Replace("__PYTHON__", $PyEmbed).Replace("__GDAL__", $gdalVersion) |
    Set-Content (Join-Path $stage "README.txt") -Encoding utf8

# 8. Smoke test of the folder
if ($Test) { Invoke-Smoke "Smoke test" (Join-Path $py "python.exe") $version }

# 9. Zip (Windows' own tar writes zip files)
$zip = Join-Path $Out "RasterOptimizer-$version-win64-preview.zip"
if (Test-Path $zip) { Remove-Item $zip }
Run "Zip" { tar.exe -a -c -f $zip -C $Out $name }
$folderMB = [math]::Round(((Get-ChildItem $stage -Recurse -File | Measure-Object Length -Sum).Sum) / 1MB, 1)
$zipMB = [math]::Round((Get-Item $zip).Length / 1MB, 1)
Write-Host "Built $zip  ($zipMB MB zipped, $folderMB MB unzipped)"
if ($env:GITHUB_OUTPUT) { "zip=$zip" | Out-File -Append -Encoding utf8 $env:GITHUB_OUTPUT }

# 10. Setup file (Inno Setup), from the same folder
if ($Setup) {
    $iscc = @(
        (Get-Command iscc.exe -ErrorAction SilentlyContinue).Source,
        "$env:ProgramFiles\Inno Setup 7\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 7\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:LOCALAPPDATA\Programs\Inno Setup 7\ISCC.exe", "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
    ) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
    if (-not $iscc) { throw "Inno Setup was not found. Install it from https://jrsoftware.org/isdl.php (free), then run this again." }
    $outAbs = (Resolve-Path $Out).Path
    $stageAbs = (Resolve-Path $stage).Path
    Run "Build setup ($iscc)" { & $iscc /Q "/DAppVersion=$version" "/DSourceDir=$stageAbs" "/DRepoDir=$repo" "/O$outAbs" tools\windows_bundle\setup.iss }
    $setupExe = Join-Path $Out "RasterOptimizer-$version-win64-preview-setup.exe"
    if (-not (Test-Path $setupExe)) { throw "Inno Setup did not write $setupExe" }

    if ($Test) {
        # install silently for this user, test the installed copy, then uninstall and check it is gone
        $dir = Join-Path $env:TEMP "ro_setup_test"
        $menu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Raster Optimizer.lnk"
        if (Test-Path $dir) { Remove-Item -Recurse -Force $dir }
        Write-Host "== Install silently to $dir"
        $p = Start-Process $setupExe -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER", "/DIR=$dir" -Wait -PassThru
        if ($p.ExitCode -ne 0) { throw "Setup exit code $($p.ExitCode)" }
        foreach ($f in "Raster Optimizer.exe", "python\python.exe", "app\Raster Optimizer.pyw", "unins000.exe") {
            if (-not (Test-Path (Join-Path $dir $f))) { throw "Installed copy is missing $f" }
        }
        if (-not (Test-Path $menu)) { throw "Start-menu shortcut missing: $menu" }
        Write-Host "PASS  installed files and Start-menu shortcut"
        Invoke-Smoke "Smoke test of the installed copy" (Join-Path $dir "python\python.exe") $version

        Write-Host "== Uninstall silently"
        Start-Process (Join-Path $dir "unins000.exe") -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait | Out-Null
        # the uninstaller hands over to a copy of itself in TEMP, so wait until the install is gone
        for ($i = 0; $i -lt 60 -and (Test-Path (Join-Path $dir "unins000.exe")); $i++) { Start-Sleep -Seconds 1 }
        $left = if (Test-Path $dir) { @(Get-ChildItem $dir -Recurse -File) } else { @() }
        if ($left.Count -gt 0) { throw "Uninstall left $($left.Count) file(s), e.g. $($left[0].FullName)" }
        if (Test-Path $menu) { throw "Uninstall left the Start-menu shortcut" }
        Write-Host "PASS  uninstall removed the files and the shortcut"
    }
    $setupMB = [math]::Round((Get-Item $setupExe).Length / 1MB, 1)
    Write-Host "Built $setupExe  ($setupMB MB)"
    if ($env:GITHUB_OUTPUT) { "setup=$setupExe" | Out-File -Append -Encoding utf8 $env:GITHUB_OUTPUT }
}
