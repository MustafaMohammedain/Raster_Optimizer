#!/usr/bin/env python3
"""Write the text of a GitHub release page: which download is for whom, the notes written by hand in
.github/release-notes/v<version>.md, and the details of the RustGIS package.

    python tools/release_page.py 1.3.0 --package dist/raster-optimizer-1.3.0.rgplugin --entry dist/raster-optimizer.json

The release workflow (.github/workflows/rustgis-release.yml) runs it for every version tag.
"""
import argparse
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = "https://github.com/MustafaMohammedain/Raster_Optimizer"
BUTTON = "https://raw.githubusercontent.com/MustafaMohammedain/Raster_Optimizer/main/docs/images/download-windows.svg"


def windows_files(version):
    """The names that tools/build_windows.ps1 gives to the setup file and to the zip."""
    base = f"RasterOptimizer-{version}-win64-preview"
    return base + "-setup.exe", base + ".zip"


def downloads(version, package):
    files = f"{REPO}/releases/download/v{version}"
    setup, portable = windows_files(version)
    return f"""<a href="{files}/{setup}"><img src="{BUTTON}" alt="Download for Windows" height="56"></a>

For Windows 10 or 11. **No QGIS or Python needed.** Prefer not to install? Get the [portable ZIP]({files}/{portable}).
This is a preview without a code signature: if Windows says it protected your PC, choose **More info**, then **Run anyway**.

| You use | How to get it |
|:---|:---|
| **QGIS** 3.34 or later | Nothing to download here. In QGIS, open **Plugins › Manage and Install Plugins** and search for **Raster Optimizer**. |
| **RustGIS** | [{package}]({files}/{package}), then **Plugins › Plugin Manager › Settings › Install From File…** |
"""


def rustgis_details(package, sha256, entry):
    return f"""<details>
<summary>RustGIS package: checksum and registry entry</summary>

The plugin is not sandboxed: it runs as a Python process plugin on RustGIS Desktop and `rustgis-cli`.

```bash
rustgis-cli plugins install {package}
```

SHA-256: `{sha256}`

Entry `registry/raster-optimizer.json` for [opengeos/rustgis-plugins](https://github.com/opengeos/rustgis-plugins):

```json
{entry.strip()}
```

</details>
"""


def page(version, package, sha256, entry, notes=""):
    parts = [downloads(version, package), notes.strip() + "\n" if notes.strip() else "", rustgis_details(package, sha256, entry)]
    return "\n".join(p for p in parts if p)


def main():
    ap = argparse.ArgumentParser(description="Write the text of a GitHub release page.")
    ap.add_argument("version", help="for example 1.3.0")
    ap.add_argument("--package", required=True, type=Path, help="the built .rgplugin file")
    ap.add_argument("--entry", required=True, type=Path, help="the RustGIS registry entry (JSON)")
    ap.add_argument("-o", "--out", type=Path, help="write to this file instead of the screen")
    a = ap.parse_args()
    notes = ROOT / ".github" / "release-notes" / f"v{a.version}.md"
    text = page(a.version, a.package.name, hashlib.sha256(a.package.read_bytes()).hexdigest(),
                a.entry.read_text(encoding="utf-8"), notes.read_text(encoding="utf-8") if notes.is_file() else "")
    if a.out:
        a.out.write_text(text, encoding="utf-8", newline="\n")
    else:
        print(text)


if __name__ == "__main__":
    main()
