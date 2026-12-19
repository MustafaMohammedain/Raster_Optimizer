"""List GeoNadir FAIR Data drone surveys that include a DSM, for the "uav" test tier.

    python tools/find_geonadir_dsms.py                         # DSMs with GSD <= 3 cm
    python tools/find_geonadir_dsms.py --max-gsd 0.05 --probe  # also read each DSM header (needs GDAL)
    python tools/find_geonadir_dsms.py --emit 512,733          # print catalog entries to paste

Reads GeoNadir's public static STAC catalog. Data are CC BY 4.0: credit GeoNadir and the
contributing data provider (https://registry.opendata.aws/geonadir-fair-data/).
Standard library only; --probe additionally needs GDAL Python (osgeo).
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin

COLLECTION_URL = "https://data.geonadir.com/stac/collections/geonadir-fair-data/collection.json"
USER_AGENT = "raster-optimizer-sample-finder/1.0"
MIN_PLAUSIBLE_GSD = 0.003  # metres; the catalog holds a few implausible values below this


def fetch_json(url: str, retries: int = 3) -> dict:
    """GET a JSON document, retrying transient network errors."""
    last: Exception | None = None
    for _ in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.load(resp)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last = exc
    raise IOError(f"Could not read {url}: {last}")


def head_size(url: str) -> int | None:
    """Content-Length of a URL via HEAD, or None when unavailable."""
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as resp:
            value = resp.headers.get("Content-Length")
            return int(value) if value and value.isdigit() else None
    except (urllib.error.URLError, OSError, ValueError):
        return None


def summarize(item: dict, item_url: str) -> dict | None:
    """Reduce a STAC item to the fields used for picking; None when it has no DSM."""
    assets = item.get("assets") or {}
    dsm = assets.get("dsm")
    if not dsm or not dsm.get("href"):
        return None
    props = item.get("properties") or {}
    item_id = str(item.get("id") or "")
    bbox = item.get("bbox") or []
    centre = None
    if len(bbox) >= 4:
        centre = ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)
    providers = [p.get("name") for p in (props.get("providers") or item.get("providers") or []) if p.get("name")]
    return {
        "dataset_id": item_id.split("-", 1)[0],
        "item_id": item_id,
        "title": props.get("title") or item.get("title") or item_id,
        "gsd": props.get("gsd"),
        "area_m2": props.get("geonadir:area_m2"),
        "platform": props.get("platform") or ", ".join(props.get("instruments") or []),
        "providers": providers,
        "centre": centre,
        "dsm": urljoin(item_url, dsm["href"]),
        "ortho": urljoin(item_url, assets["ortho"]["href"]) if (assets.get("ortho") or {}).get("href") else None,
        "dtm": urljoin(item_url, assets["dtm"]["href"]) if (assets.get("dtm") or {}).get("href") else None,
        "stac": item_url,
    }


def load_candidates(collection_url: str, workers: int) -> list[dict]:
    """Read every item of the collection and keep those with a DSM."""
    coll = fetch_json(collection_url)
    item_urls = [urljoin(collection_url, ln["href"]) for ln in coll.get("links", []) if ln.get("rel") == "item"]
    print(f"Reading {len(item_urls)} survey records ...", file=sys.stderr)

    def one(url: str) -> dict | None:
        try:
            return summarize(fetch_json(url), url)
        except IOError as exc:
            print(f"  skipped {url}: {exc}", file=sys.stderr)
            return None

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return [r for r in pool.map(one, item_urls) if r]


def probe(url: str) -> dict:
    """Read a remote GeoTIFF header with GDAL: pixel size, dimensions, type, compression."""
    from osgeo import gdal  # imported here so the default listing needs no GDAL

    gdal.UseExceptions()
    gdal.SetConfigOption("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
    ds = gdal.Open("/vsicurl/" + url)
    gt = ds.GetGeoTransform()
    band = ds.GetRasterBand(1)
    return {
        "pixel_m": abs(gt[1]),
        "width": ds.RasterXSize,
        "height": ds.RasterYSize,
        "dtype": gdal.GetDataTypeName(band.DataType),
        "compression": ds.GetMetadataItem("COMPRESSION", "IMAGE_STRUCTURE") or "NONE",
        "nodata": band.GetNoDataValue(),
    }


def catalog_entries(rec: dict, with_ortho: bool) -> list[dict]:
    """sample_rasters.json entries (uav tier) for one survey."""
    did = rec["dataset_id"]
    gsd_cm = round((rec["gsd"] or 0) * 100, 1)
    area_ha = (rec["area_m2"] or 0) / 1e4
    credit = "GeoNadir FAIR Data" + (f"; {', '.join(rec['providers'])}" if rec["providers"] else "")
    out = []
    for kind in ("dsm", "ortho") if with_ortho else ("dsm",):
        url = rec.get(kind)
        if not url:
            continue
        size = head_size(url)
        out.append({
            "id": f"uav_geonadir_{did}_{kind}",
            "tier": "uav",
            "filename": f"uav_geonadir_{did}_{str(gsd_cm).replace('.', 'p')}cm_{kind}.tif",
            "category": f"UAV {kind.upper()} from GeoNadir survey {did}, {gsd_cm} cm GSD ({rec['title']}, {area_ha:.1f} ha)",
            "url": url,
            "approx_mb": round(size / 1e6, 1) if size else 0,
            "size_bytes": size,
            "sha256": "",
            "license": "CC BY 4.0",
            "attribution": credit,
            "source_url": rec["stac"],
            "purpose": "High-resolution UAV test raster for the LERC max-error study and codec benchmarks.",
        })
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--collection", default=COLLECTION_URL, help="STAC collection URL.")
    parser.add_argument("--max-gsd", type=float, default=0.03, help="Largest GSD in metres (default 0.03).")
    parser.add_argument("--limit", type=int, default=40, help="Rows to list (default 40).")
    parser.add_argument("--probe", action="store_true", help="Read each listed DSM header over HTTP (GDAL).")
    parser.add_argument("--emit", help="Comma-separated dataset IDs: print sample_rasters.json entries.")
    parser.add_argument("--with-ortho", action="store_true", help="With --emit, add the orthomosaic too.")
    parser.add_argument("--workers", type=int, default=8, help="Parallel downloads of survey records.")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    recs = load_candidates(args.collection, args.workers)

    if args.emit:
        wanted = {x.strip() for x in args.emit.split(",") if x.strip()}
        chosen = [r for r in recs if r["dataset_id"] in wanted]
        missing = wanted - {r["dataset_id"] for r in chosen}
        if missing:
            print(f"No DSM survey with dataset ID: {', '.join(sorted(missing))}", file=sys.stderr)
        entries = [e for r in chosen for e in catalog_entries(r, args.with_ortho)]
        print(json.dumps(entries, indent=2, ensure_ascii=False))
        return 1 if missing else 0

    rows = [r for r in recs if isinstance(r["gsd"], (int, float)) and MIN_PLAUSIBLE_GSD <= r["gsd"] <= args.max_gsd]
    rows.sort(key=lambda r: (r["gsd"], -(r["area_m2"] or 0)))
    print(f"Surveys with a DSM: {len(recs)}; with GSD <= {args.max_gsd * 100:g} cm: {len(rows)}.\n")
    print(f"{'ID':>6}  {'GSD cm':>6}  {'Area ha':>8}  {'Ortho':5}  {'DTM':3}  {'Lon, lat':18}  Title / platform")
    for r in rows[: args.limit]:
        lonlat = f"{r['centre'][0]:.3f}, {r['centre'][1]:.3f}" if r["centre"] else ""
        print(f"{r['dataset_id']:>6}  {r['gsd'] * 100:6.2f}  {(r['area_m2'] or 0) / 1e4:8.1f}  "
              f"{'yes' if r['ortho'] else '-':5}  {'yes' if r['dtm'] else '-':3}  {lonlat:18}  "
              f"{r['title']} / {r['platform']}")
        if args.probe:
            try:
                p = probe(r["dsm"])
                print(f"{'':8}DSM {p['width']} x {p['height']} px at {p['pixel_m'] * 100:.1f} cm, "
                      f"{p['dtype']}, {p['compression']}, NoData {p['nodata']}")
            except Exception as exc:  # noqa: BLE001 - report and continue with the next survey
                print(f"{'':8}DSM header not readable: {exc}")
    print("\nNext: python tools/find_geonadir_dsms.py --emit <IDs> [--with-ortho] and paste the "
          "output into the \"samples\" list of tools/sample_rasters.json.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
