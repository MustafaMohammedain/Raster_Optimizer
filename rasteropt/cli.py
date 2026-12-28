"""Headless CLI for Raster Optimizer (COG, GeoTIFF compress, Inspect, Benchmark).

Examples:
    python -m rasteropt --cli cog ortho.tif -o D:\\Out -c JPEG -q 80
    python -m rasteropt --cli cog D:\\DEMs --recursive -c ZSTD --pixel-size 0.5 --clip boundary.gpkg -o D:\\Out
    python -m rasteropt --cli compress dem.tif -c ZSTD --level 6 --keep-smaller
    python -m rasteropt --cli cog dsm_feet.tif -c LERC_DEFLATE --max-z-error 1cm
    python -m rasteropt --cli inspect D:\\Out\\ortho_COG.tif
    python -m rasteropt --cli bench ortho.tif --kind trial
    python -m rasteropt --cli bench big_ortho.tif --kind speed
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

from . import __version__, app, cog_base, common, compress, engine, prepare, report, watch


def _report_path(text):
    if text == "-":
        return text
    if os.path.splitext(text)[1].lower() not in report.FORMATS:
        raise argparse.ArgumentTypeError("the report file must end with .json or .csv")
    path = os.path.abspath(text)
    if not os.path.isdir(os.path.dirname(path)):
        raise argparse.ArgumentTypeError("no such folder: {}".format(os.path.dirname(path)))
    return path


def _add_common_io(p, default_suffix):
    p.add_argument("inputs", nargs="+", help="Input raster files or folders.")
    p.add_argument("-o", "--out", default="", help="Output folder (omit to save next to each input).")
    p.add_argument("--suffix", default=default_suffix, help="Output filename suffix (default: {}).".format(default_suffix))
    p.add_argument("--if-exists", choices=common.IF_EXISTS_MODES, default="rename", help="Existing file policy.")
    p.add_argument("--recursive", action="store_true", help="Include subfolders when an input is a folder.")
    p.add_argument("--filter", default=common.DEFAULT_FILTER, help="Semicolon-separated wildcards for folders.")
    p.add_argument("--single-thread", action="store_true", help="Disable GDAL multithreading.")
    p.add_argument("--cache-mb", type=int, default=0, help="GDAL cache MB (0 = Auto streaming).")
    p.add_argument("--files-at-once", default="auto", help="Parallel small files: auto, 1, 2, 4.")
    p.add_argument("--sparse", action="store_true", help="Skip empty tiles (SPARSE_OK=TRUE).")
    p.add_argument("--temp-folder", default="", metavar="DIR",
                   help="Folder for temporary rasters. Default: next to the output, or a local folder when that is a network drive.")
    p.add_argument("--mosaic", default="", metavar="NAME",
                   help="Merge all inputs into one output called NAME (same grid, last raster on top, no blending). Needs -o.")
    p.add_argument("--split", type=int, default=0, metavar="PIXELS",
                   help="Write each raster (or the mosaic) as a grid of outputs up to PIXELS wide and high. Needs -o.")
    p.add_argument("--bands", default="", metavar="LIST", help="Pick and reorder bands, for example 3,2,1.")
    p.add_argument("--drop-opaque-alpha", action="store_true", help="Leave out an alpha band that is 255 everywhere.")
    p.add_argument("--to-8bit", choices=prepare.SCALE_MODES, nargs="?", const="percent", default="",
                   help="Scale each band to 8 bits for viewing: percent (2nd to 98th percentile, the default) or minmax.")
    p.add_argument("--set-nodata", default="", metavar="VALUE",
                   help="Give every raster this NoData value; pixels that hold the old value are rewritten.")
    p.add_argument("--nodata-mask", action="store_true",
                   help="JPEG / WebP: store NoData pixels as an exact on/off mask, so the edges stay clean.")
    p.add_argument("--stac", action="store_true",
                   help="Write a STAC item (JSON) beside each output, with its footprint, grid, bands and checksum.")
    p.add_argument("--stac-date", default="", metavar="DATE",
                   help="Survey date for --stac, such as 2026-12-22. Without it: the date in the file, else of the file.")
    p.add_argument("--watch", type=int, default=0, metavar="SECONDS",
                   help="Keep running: look into the input folders every SECONDS and process each new raster once it is complete.")
    p.add_argument("--dry-run", action="store_true",
                   help="Write nothing: print the output name, codec and estimated size of each raster.")
    p.add_argument("--report", type=_report_path, metavar="FILE",
                   help="Also save the result of each raster as FILE.json or FILE.csv. A single dash (-) prints the "
                        "JSON to standard output and the log to standard error.")


_MAX_ERROR_HELP = ("LERC max error per pixel (0 = lossless). With a unit, such as 1cm or 0.05ft, it is converted to the "
                   "height unit of each raster; a plain number is in the raster's own units.")


def _max_error(text):
    try:
        return common.parse_max_error(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc))


def build_parser():
    p = argparse.ArgumentParser(
        prog="python -m rasteropt --cli",
        description="Raster Optimizer CLI — COG conversion, GeoTIFF compression, inspection, and benchmarks.",
    )
    p.add_argument("--version", action="version", version="Raster Optimizer " + __version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    # COG
    pc = sub.add_parser("cog", help="Convert rasters to Cloud Optimized GeoTIFF (COG).")
    _add_common_io(pc, "_COG")
    pc.add_argument("-c", "--compression", choices=cog_base.COMPRESS_NAMES, default="DEFLATE")
    pc.add_argument("--auto-route", action="store_true",
                    help="Pick the codec per file: JPEG for 8-bit RGB / RGB+alpha, ZSTD for float, "
                         "DEFLATE for palette / 1-bit, ZSTD for the rest (-c is then ignored).")
    pc.add_argument("--effort", choices=("fast", "balanced", "max"), default="balanced")
    pc.add_argument("--fourth-band", choices=("auto", "data", "alpha"), default="auto",
                    help="What band 4 of a 4-band 8-bit raster is: auto (as marked, NIR-safe), data (keep it as a "
                         "lossless band) or alpha (transparency).")
    pc.add_argument("-q", "--quality", type=int, default=80, help="JPEG / WebP quality 1-100.")
    pc.add_argument("--keep-lossless-lerc", action="store_true",
                    help="With LERC at max error 0: write LERC even for float rasters (default: they are "
                         "written as ZSTD/DEFLATE with predictor 3, the same pixels at about half the size).")
    pc.add_argument("--lossless-only", action="store_true",
                    help="With --auto-route: never pick a lossy codec (RGB goes to ZSTD/DEFLATE, not JPEG).")
    pc.add_argument("--max-z-error", type=_max_error, default=(0.0, common.FILE_UNITS), help=_MAX_ERROR_HELP)
    pc.add_argument("--blocksize", type=int, choices=(256, 512, 1024, 2048), default=512)
    pc.add_argument("--no-overviews", action="store_true", help="Skip building overview pyramid.")
    pc.add_argument("--resampling", choices=("AUTO", "AVERAGE", "NEAREST", "BILINEAR", "CUBIC", "LANCZOS"),
                    default="AUTO",
                    help="Overview resampling. AUTO: LANCZOS for 8-bit RGB photos, NEAREST for class maps, "
                         "AVERAGE otherwise.")
    pc.add_argument("--mask-black", action="store_true", help="Make every exact (0,0,0) pixel of a 3-band 8-bit RGB raster transparent (removes black borders).")
    pc.add_argument("--pixel-size", type=float, default=0.0, help="Target pixel size (GSD) in CRS units.")
    pc.add_argument("--pixel-resampling", default="AUTO", help="Warp resampling method for --pixel-size.")
    pc.add_argument("--to-crs", default="", metavar="EPSG:CODE",
                    help="Convert to another coordinate system. --pixel-size is then in its units.")
    pc.add_argument("--web-tiles", action="store_true",
                    help="Align the output to the tile grid of web maps (EPSG:3857, 256 px tiles, nearest zoom level).")
    pc.add_argument("--clip", default="", help="Vector polygon file to clip rasters to.")
    pc.add_argument("--clip-layer", default="", help="Layer name inside --clip vector.")
    pc.add_argument("--clip-where", default="", help="Optional SQL WHERE filter for --clip.")
    pc.add_argument("--clip-mode", choices=("auto", "alpha", "nodata"), default="auto")
    pc.add_argument("--clip-nodata", default="", help="Custom NoData value when --clip-mode=nodata.")
    pc.add_argument("--no-crop", action="store_true", help="Mask outside polygons without cropping bounds.")
    pc.add_argument("--all-touched", action="store_true", help="Include every pixel touched by polygon boundary.")

    # Compress (GeoTIFF)
    pg = sub.add_parser("compress", help="Compress rasters to optimized GeoTIFF.")
    _add_common_io(pg, "_compressed")
    pg.add_argument("-c", "--compression", choices=compress.COMPRESSIONS, default="DEFLATE")
    pg.add_argument("--auto-route", action="store_true",
                    help="Pick the codec per file (same rule as cog --auto-route; -c is then ignored).")
    pg.add_argument("-l", "--level", type=int, default=6, help="DEFLATE ZLEVEL (1-9) or ZSTD_LEVEL (1-22).")
    pg.add_argument("--fourth-band", choices=("auto", "data", "alpha"), default="auto",
                    help="What band 4 of a 4-band 8-bit raster is: auto (as marked, NIR-safe), data (keep it as a "
                         "lossless band) or alpha (transparency).")
    pg.add_argument("-q", "--quality", type=int, default=85, help="JPEG / WebP quality 1-100.")
    pg.add_argument("--keep-lossless-lerc", action="store_true",
                    help="With LERC at max error 0: write LERC even for float rasters (default: they are "
                         "written as ZSTD/DEFLATE with predictor 3, the same pixels at about half the size).")
    pg.add_argument("--lossless-only", action="store_true",
                    help="With --auto-route: never pick a lossy codec (RGB goes to ZSTD/DEFLATE, not JPEG).")
    pg.add_argument("--max-z-error", type=_max_error, default=(0.0, common.FILE_UNITS), help=_MAX_ERROR_HELP)
    pg.add_argument("--predictor", choices=compress.PREDICTORS, default="auto")
    pg.add_argument("--no-tile", action="store_true", help="Write stripped TIFF instead of tiled.")
    pg.add_argument("--blocksize", type=int, choices=compress.BLOCK_SIZES, default=512)
    pg.add_argument("--bigtiff", choices=compress.BIGTIFF_MODES, default="IF_SAFER")
    pg.add_argument("--overviews", action="store_true", help="Build internal compressed overviews.")
    pg.add_argument("--ovr-resampling", choices=compress.OVR_RESAMPLINGS, default="AUTO")
    pg.add_argument("--keep-smaller", action="store_true", help="Discard output if larger than source.")

    # Inspect
    pi = sub.add_parser("inspect", help="Inspect rasters & validate COG compliance.")
    pi.add_argument("inputs", nargs="+", help="Raster files to inspect.")
    pi.add_argument("--json", action="store_true", help="Print raw JSON output.")

    # Compare
    px = sub.add_parser("compare", help="Compare two rasters pixel by pixel, such as a source and its output.")
    px.add_argument("first", help="First raster, such as the source.")
    px.add_argument("second", help="Second raster, such as the optimized output.")
    px.add_argument("--difference", default="", metavar="FILE.tif", help="Also write second minus first as a GeoTIFF.")
    px.add_argument("--json", action="store_true", help="Print raw JSON output.")

    # Benchmark
    pb = sub.add_parser("bench", help="Codec Advisor (--kind trial) or Read Speed Test (--kind speed).")
    pb.add_argument("input", help="Sample raster file.")
    pb.add_argument("--kind", choices=("trial", "speed"), default="trial")
    pb.add_argument("--sample", type=int, default=2048, help="Sample size in px (trial).")
    pb.add_argument("--no-spread", action="store_true", help="Use single center window instead of 5-window spread.")
    pb.add_argument("--rows", type=int, default=0, help="Strip height in px (speed, 0 = auto).")
    pb.add_argument("-o", "--out", default="", help="Temp output folder for speed test.")

    return p


def _split_inputs(items):
    files, folders = [], []
    for item in items:
        if os.path.isdir(item):
            folders.append(os.path.abspath(item))
        elif os.path.isfile(item):
            files.append(os.path.abspath(item))
        else:
            print("Warning: not found: {}".format(item), file=sys.stderr)
    return files, folders


def _run_worker(eng, cfg, rows=None, log=None):
    """Run a batch in the GDAL environment and print its log. ``rows`` collects the result of each raster."""
    log = log or sys.stdout
    tmp = tempfile.mkdtemp(prefix="rasteropt_cli_")
    cfg_path = os.path.join(tmp, "config.json")
    try:
        with open(cfg_path, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)
        cmd, env = engine.worker_cmd(eng, "--worker", cfg_path)
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
        for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            tag, _, rest = line.partition("|")
            if tag == "L":
                print(rest, flush=True, file=log)
            elif tag == "R" and rows is not None:
                rows.append(json.loads(rest))
            elif tag not in ("P", "F", "I", "S", "T", "R", "D"):
                print(line, flush=True, file=log)
        return proc.wait()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _ask(eng, flag, marker, request):
    """One question to the GDAL environment, answered as a dict (with "error" when it failed)."""
    tmp = tempfile.mkdtemp(prefix="rasteropt_cli_")
    try:
        p = os.path.join(tmp, "req.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(request, fh)
        cmd, env = engine.worker_cmd(eng, flag, p)
        res = subprocess.run(cmd, capture_output=True, text=True, env=env, encoding="utf-8")
        for ln in res.stdout.splitlines():
            if ln.startswith(marker):
                return json.loads(ln[len(marker):])
        return dict(error=(res.stderr or res.stdout or "GDAL returned nothing").strip())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _compare(eng, args):
    """Exit code 0: identical, 1: they differ, 2: they cannot be compared."""
    for p in (args.first, args.second):
        if not os.path.isfile(p):
            print("Error: not found: {}".format(p), file=sys.stderr)
            return 2
    res = _ask(eng, "--compare", "@@COMPARE@@", dict(
        first=os.path.abspath(args.first), second=os.path.abspath(args.second),
        difference=os.path.abspath(args.difference) if args.difference else ""))
    if res.get("error"):
        print("Error: {}".format(res["error"]), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print("Identical" if res["identical"] else "Different")
        for b in res["bands"]:
            print("Band {}: {:,} pixels compared, {:g}% changed, largest difference {:g}{}{}, mean {:.4g}, RMSE {:.4g}{}".format(
                b["band"], b["compared"], b["changed_percent"], b["max_difference"], " " + b["unit"] if b["unit"] else "",
                " at column {}, row {}".format(*b["max_at"]) if b["max_at"] else "", b["mean_difference"], b["rmse"],
                "; NoData moved: {:,} pixels".format(b["only_in_first"] + b["only_in_second"])
                if b["only_in_first"] or b["only_in_second"] else ""))
        if res["bands_first"] != res["bands_second"]:
            print("Bands: {} and {}".format(res["bands_first"], res["bands_second"]))
        if res["difference_raster"]:
            print("Difference: {}".format(res["difference_raster"]))
    return 0 if res["identical"] else 1


def _estimate(eng, cfg):
    """The size estimate the app shows, with the output names. Returns (rows, error)."""
    data = _ask(eng, "--estimate", "@@ESTIMATE@@", dict(cfg, plan_outputs=True))
    for note in data.get("notes") or []:
        print(note, file=sys.stderr)
    return data.get("files") or [], data.get("error")


def _dry_run(eng, cfg, log):
    """Print what a run would write. Returns (report rows, exit code)."""
    found, error = _estimate(eng, cfg)
    if error:
        print("Error: {}".format(error), file=sys.stderr)
        return [], 2
    rows = [report.plan_row(r) for r in found]
    print("Dry run: nothing is written. Sizes are estimates from sample tiles.", file=log)
    for src, r in zip(found, rows):
        name = os.path.basename(r["input"])
        if r["status"] == "would write":
            print("[OK]   {} -> {}  |  {}{}  |  {} -> about {} ({}{:.0f}%)".format(
                name, r["output"], r["codec"],
                " (max error {:g})".format(r["max_error"]) if r["max_error"] else "",
                common.fmt_bytes(r["source_bytes"]), common.fmt_bytes(r["output_bytes"]),
                "-" if r["saved_percent"] >= 0 else "+", abs(r["saved_percent"])), file=log)
            for note in src.get("notes") or []:
                print("       {}".format(note), file=log)
        else:
            print("[{}] {}: {}".format("SKIP" if r["status"] == "skip" else "ERR ", name, r["error"]), file=log)
    good = [r for r in rows if r["status"] == "would write"]
    print("{} of {} rasters would be written: {} -> about {}".format(
        len(good), len(rows), common.fmt_bytes(sum(r["source_bytes"] for r in good)),
        common.fmt_bytes(sum(r["output_bytes"] for r in good))), file=log)
    failed = sum(r["status"] == "would fail" for r in rows)
    return rows, 0 if not failed else 3 if failed < len(rows) else 1


def main(argv=None):
    args = build_parser().parse_args(argv)
    saved = app.load_settings().get("engine")
    eng = engine.find_best_engine(saved)
    if not eng:
        print("Error: no GDAL Python environment detected (install OSGeo4W, QGIS, or a GDAL wheel).", file=sys.stderr)
        return 2

    if args.cmd == "inspect":
        files, _ = _split_inputs(args.inputs)
        if not files:
            print("Error: no valid input files.", file=sys.stderr)
            return 2
        tmp = tempfile.mkdtemp(prefix="rasteropt_cli_")
        try:
            p = os.path.join(tmp, "req.json")
            with open(p, "w", encoding="utf-8") as fh:
                json.dump({"paths": files}, fh)
            cmd, env = engine.worker_cmd(eng, "--inspect", p)
            res = subprocess.run(cmd, capture_output=True, text=True, env=env, encoding="utf-8")
            for ln in res.stdout.splitlines():
                if ln.startswith("@@INSPECT@@"):
                    data = json.loads(ln[len("@@INSPECT@@"):])
                    if args.json:
                        print(json.dumps(data, indent=2))
                    else:
                        for r in data:
                            if not r.get("ok"):
                                print("[ERR] {}: {}".format(r.get("file"), r.get("error")))
                                continue
                            cog = "VALID COG" if (r.get("cog") or {}).get("valid") else "NOT COG"
                            print("[{}] {}  |  {}x{} {}b {}  |  {}  |  {}  |  {} ovr".format(
                                cog, r["file"], r["width"], r["height"], r["bands"], r.get("dtype", "?"),
                                common.fmt_bytes(r.get("size_bytes")), r.get("compression") or "Uncompressed",
                                r.get("overviews", 0)))
                    return 0
            print(res.stderr or res.stdout, file=sys.stderr)
            return 1
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    if args.cmd == "compare":
        return _compare(eng, args)

    if args.cmd == "bench":
        cfg = dict(mode="bench", bench=args.kind, path=os.path.abspath(args.input),
                   sample=args.sample, spread=not args.no_spread, rows=args.rows,
                   out_dir=os.path.abspath(args.out) if args.out else "")
        return _run_worker(eng, cfg)

    files, folders = _split_inputs(args.inputs)
    if not files and not folders:
        print("Error: no valid input files or folders.", file=sys.stderr)
        return 2

    base = dict(
        input_files=files, input_folders=folders, recursive=args.recursive, folder_filter=args.filter,
        output_folder=os.path.abspath(args.out) if args.out else "", same_folder=not bool(args.out),
        output_suffix=args.suffix, if_exists=args.if_exists, compression=args.compression,
        auto_route=bool(args.auto_route),
        jpeg_quality=args.quality, max_z_error=args.max_z_error[0], max_z_error_unit=args.max_z_error[1],
        fourth_band=getattr(args, "fourth_band", "auto"),
        keep_lossless_lerc=bool(getattr(args, "keep_lossless_lerc", False)),
        quality_mode="lossless" if getattr(args, "lossless_only", False) else "",
        blocksize=args.blocksize, sparse_tiles=args.sparse, temp_folder=args.temp_folder, nodata_mask=args.nodata_mask,
        mosaic_name=args.mosaic, split_px=args.split, stac=args.stac, stac_datetime=args.stac_date, bands=args.bands, drop_opaque_alpha=args.drop_opaque_alpha, to_8bit=args.to_8bit or "", set_nodata=args.set_nodata,
        multithread=not args.single_thread, cache_mb=args.cache_mb, files_at_once=args.files_at_once,
    )
    if args.cmd == "cog":
        cfg = dict(base, mode="cog", effort=args.effort, overviews=not args.no_overviews,
                   resampling=args.resampling, mask_black=args.mask_black,
                   pixel_size_enabled=args.pixel_size > 0, pixel_size=args.pixel_size,
                   pixel_resampling=args.pixel_resampling, target_crs=args.to_crs, web_tiles=args.web_tiles,
                   clip_enabled=bool(args.clip), clip_path=os.path.abspath(args.clip) if args.clip else "",
                   clip_layer=args.clip_layer, clip_where=args.clip_where, clip_mode=args.clip_mode,
                   clip_nodata=args.clip_nodata, clip_crop=not args.no_crop, clip_all_touched=args.all_touched)
    else:
        cfg = dict(base, mode="compress", zlevel=args.level, zstd_level=args.level, predictor=args.predictor,
                   tiled=not args.no_tile, bigtiff=args.bigtiff, overviews=args.overviews,
                   ovr_resampling=args.ovr_resampling, keep_smaller=args.keep_smaller)

    if args.stac_date:
        from .stac import StacError, parse_datetime
        try:
            parse_datetime(args.stac_date)
        except StacError as exc:
            print("Error: {}".format(exc), file=sys.stderr)
            return 2
    if args.watch:
        problem = ("--watch needs at least 2 seconds." if args.watch < 2 else "--watch needs a folder to look into." if not folders else
                   "--watch cannot be used with --mosaic, --dry-run or --report." if args.mosaic or args.dry_run or args.report else "")
        if problem:
            print("Error: {}".format(problem), file=sys.stderr)
            return 2
        return watch.run(cfg, args.watch, lambda c: _run_worker(eng, c), if_exists_given="--if-exists" in (argv if argv is not None else sys.argv))
    log = sys.stderr if args.report == "-" else sys.stdout
    if args.dry_run:
        rows, code = _dry_run(eng, cfg, log)
    else:
        found = []
        code = _run_worker(eng, cfg, found, log)
        rows = [report.run_row(r) for r in sorted(found, key=lambda r: r.get("index") or 0)]
    if args.report:
        result = report.build(rows, cfg, (eng.get("info") or {}).get("gdal"), code, dry_run=args.dry_run)
        if args.report == "-":
            sys.stdout.write(report.as_text(result, ".json"))
        else:
            try:
                report.write(result, args.report)
            except OSError as exc:
                print("Error: the report was not saved: {}".format(exc), file=sys.stderr)
                return code or 3
            print("Report: {}".format(args.report), file=log)
    return code
