"""Compare the size estimate with the real output on the test samples.

    python tools/estimate_check.py [--tier standard] [--max-mb 600] [NAME ...]

Needs a Python with GDAL. For every raster and codec setting it runs the
estimator, then the real COG conversion, and prints one JSON line per case plus
a summary (median / worst error, seconds). Error = estimate / actual - 1.
"""
import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

CASES = [  # (file, extra cfg)
    ("aerial_buildings_60cm_noncog_rgb.tif", dict(auto_route=True)),
    ("naip_60cm_4band_rgbn.tif", dict(auto_route=True)),
    ("landsat_las_vegas_7band_f32.tif", dict(auto_route=True)),
    ("opera_dswx_water_palette.tif", dict(auto_route=True)),
    ("esa_worldcover_10m_uae_palette.tif", dict(auto_route=True)),
    ("usgs_3dep_grand_canyon_dem_f32.tif", dict(auto_route=True)),
    ("usgs_3dep_1m_lidar_dem_f32.tif", dict(auto_route=True)),
    ("usgs_3dep_1m_lidar_dem_f32.tif", dict(compression="LERC_ZSTD", max_z_error=0.01)),
    ("drone_ortho_5cm_rgb_mask.tif", dict(auto_route=True)),
    ("drone_ortho_5cm_rgb_mask.tif", dict(compression="WEBP", jpeg_quality=75)),
    ("drone_ortho_3mm_noncog_rgb.tif", dict(auto_route=True)),
    ("drone_ortho_1cm_gigapixel_rgb.tif", dict(auto_route=True)),
    ("drone_ortho_1cm_gigapixel_rgb.tif", dict(compression="WEBP", jpeg_quality=75)),
    ("blueberry_dsm_piece.tif", dict(compression="LERC_ZSTD", max_z_error=0.01)),
    ("usgs_3dep_1m_colorado_noncog_dem_f32.tif", dict(auto_route=True)),
    ("usgs_3dep_1m_colorado_noncog_dem_f32.tif", dict(compression="LERC_ZSTD", max_z_error=0.01)),
    ("nlcd_2021_conus_30m_palette.tif", dict(auto_route=True)),
    ("uav_dlr_blueberry_hill_5cm_ortho.tif", dict(auto_route=True)),
    ("uav_dlr_blueberry_hill_5cm_ortho.tif", dict(compression="WEBP", jpeg_quality=75)),
    ("uav_dlr_blueberry_hill_5cm_dsm.tif", dict(compression="LERC_ZSTD", max_z_error=0.01)),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="*")
    ap.add_argument("--samples", default=os.path.join(ROOT, "test_samples"))
    ap.add_argument("--max-mb", type=float, default=600, help="skip files larger than this")
    ap.add_argument("--jsonl", help="also write the rows here")
    a = ap.parse_args()

    from osgeo import gdal
    from rasteropt import worker
    worker._load_gdal()
    from rasteropt import estimator

    rows = []
    out_dir = tempfile.mkdtemp(prefix="ro_estcheck_")
    for i, (name, extra) in enumerate(CASES):
        if a.names and name not in a.names:
            continue
        path = os.path.join(a.samples, name)
        if not os.path.isfile(path) or os.path.getsize(path) > a.max_mb * 1e6:
            continue
        cfg = dict(mode="cog", input_files=[path], blocksize=512, overviews=True, effort="balanced")
        cfg.update(extra)
        t0 = time.time()
        est = estimator.estimate_output(dict(cfg))["files"][0]
        est_s = time.time() - t0
        if est.get("status") != "ok":
            print(json.dumps(dict(raster=name, error=est.get("error"))), flush=True)
            continue
        tag = "c%d" % i
        args = [sys.executable, "-m", "rasteropt", "--cli", "cog", path, "-o", out_dir, "--if-exists", "overwrite",
                "--suffix", "_" + tag]
        if extra.get("auto_route"):
            args.append("--auto-route")
        else:
            args += ["-c", extra["compression"], "-q", str(extra.get("jpeg_quality", 75)),
                     "--max-z-error", str(extra.get("max_z_error", 0))]
        subprocess.run(args, cwd=ROOT, capture_output=True)
        outp = os.path.join(out_dir, os.path.splitext(name)[0] + "_" + tag + ".tif")
        actual = os.path.getsize(outp) if os.path.exists(outp) else None
        if actual:
            os.remove(outp)
        row = dict(raster=name, codec=est["codec"], estimate=est["est_bytes"], low=est["low_bytes"],
                   high=est["high_bytes"], actual=actual, seconds=round(est_s, 2), samples=est["samples"],
                   exact=est["exact"], full=est["full_bytes"], overviews=est["overview_bytes"],
                   err_pct=round((est["est_bytes"] / actual - 1) * 100, 1) if actual else None)
        rows.append(row)
        print(json.dumps(row), flush=True)

    errs = [abs(r["err_pct"]) for r in rows if r["err_pct"] is not None]
    if errs:
        print("\n%d cases: median |error| %.1f%%, worst %.1f%%, within 10%%: %d, beyond 15%%: %d, max %.1f s" % (
            len(errs), statistics.median(errs), max(errs), sum(e <= 10 for e in errs), sum(e > 15 for e in errs),
            max(r["seconds"] for r in rows)))
    if a.jsonl:
        with open(a.jsonl, "w") as fh:
            fh.write("\n".join(json.dumps(r) for r in rows))


if __name__ == "__main__":
    main()
