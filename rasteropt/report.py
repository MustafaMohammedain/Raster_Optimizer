"""Machine-readable result of a command-line batch: one JSON object, or a CSV with a row per raster.

Pure Python (no GDAL). ``cli.py`` collects the rows that the engine reports (``R|`` lines of a run, or
the size estimate of a ``--dry-run``) and hands them over here.
"""
import csv
import datetime
import io
import json
import os

from . import __version__
from .common import compute_savings, file_size_bytes

FORMATS = (".json", ".csv")
COLUMNS = ("input", "output", "status", "codec", "max_error", "source_bytes", "output_bytes", "saved_percent",
           "estimate_low_bytes", "estimate_high_bytes", "checked", "seconds", "error")
SKIPPED = {"SKIPPED": "an output exists already", "SKIPPED_LARGER": "the output would be larger than the source"}


def _line(text):
    """An error on one line: GDAL repeats some messages on several."""
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    return lines[0] if lines else None


def run_row(r):
    """A result row of the engine as a report row."""
    status = str(r.get("status") or "")
    skipped = status in SKIPPED
    ok = status == "OK"
    return dict(
        input=r.get("input"), output=r.get("output") if ok or status == "SKIPPED" else None,
        status="ok" if ok else "skipped" if skipped else "failed",
        codec=r.get("compression"), max_error=r.get("max_z_error"),
        source_bytes=r.get("original_bytes"), output_bytes=r.get("final_bytes") if ok else None,
        saved_percent=round(r.get("reduction_pct") or 0.0, 2) if ok else None,
        checked=bool(r.get("verified")) if ok else None, seconds=round(r.get("elapsed") or 0.0, 2),
        error=None if ok else SKIPPED.get(status) or _line(status))


def plan_row(r):
    """A row of the size estimate (``--dry-run``) as a report row."""
    ok = r.get("status") == "ok"
    src = file_size_bytes(r.get("path"))
    est = r.get("est_bytes") if ok else None
    return dict(
        input=r.get("path"), output=r.get("output"),
        status="skip" if r.get("skip") else "would write" if ok else "would fail",
        codec=r.get("codec"), max_error=r.get("max_z_error"), source_bytes=src, output_bytes=est,
        saved_percent=round(compute_savings(src, est)["reduction_pct"], 2) if ok else None,
        estimate_low_bytes=r.get("low_bytes") if ok else None, estimate_high_bytes=r.get("high_bytes") if ok else None,
        checked=None, seconds=r.get("seconds"), error=SKIPPED["SKIPPED"] if r.get("skip") else _line(r.get("error")))


def build(rows, cfg, gdal, exit_code, dry_run=False):
    rows = [dict(dict.fromkeys(COLUMNS), **row) for row in rows]
    done = [r for r in rows if r["status"] in ("ok", "would write")]
    return dict(
        tool="Raster Optimizer", version=__version__, gdal=gdal, dry_run=dry_run,
        finished=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), exit_code=exit_code,
        summary=dict(files=len(rows), done=len(done),
                     skipped=sum(r["status"] in ("skipped", "skip") for r in rows),
                     failed=sum(r["status"] in ("failed", "would fail") for r in rows),
                     source_bytes=sum(r["source_bytes"] or 0 for r in done),
                     output_bytes=sum(r["output_bytes"] or 0 for r in done)),
        settings={k: v for k, v in sorted(cfg.items()) if k not in ("input_files", "input_folders")},
        inputs=list(cfg.get("input_files") or []) + list(cfg.get("input_folders") or []), files=rows)


def as_text(report, fmt):
    if fmt == ".csv":
        buf = io.StringIO()
        out = csv.DictWriter(buf, COLUMNS, lineterminator="\r\n")
        out.writeheader()
        out.writerows(report["files"])
        return buf.getvalue()
    return json.dumps(report, indent=2, ensure_ascii=False) + "\n"


def write(report, path):
    """Write next to ``path`` first, so an earlier report is only replaced by a complete one."""
    fmt = os.path.splitext(path)[1].lower()
    tmp = path + ".tmp"
    # Excel reads a CSV as UTF-8 only when it starts with a byte order mark
    with open(tmp, "w", encoding="utf-8-sig" if fmt == ".csv" else "utf-8", newline="") as fh:
        fh.write(as_text(report, fmt))
    os.replace(tmp, path)
