# -*- coding: utf-8 -*-
"""Temporary files that nobody removes: of a run that was stopped by force, crashed, or lost its power.

A run removes its own temporary files when it ends, fails or is cancelled. For the other cases each engine process writes
down every temporary file it is about to make, in a list of its own in FOLDER, and keeps that list open. A list that is
not in use any more belongs to a process that is gone, so the files in it can go. Taken over from COPC Converter.

Files from versions without lists are found by their name in the folders a run writes to, when nobody touched them for
two days. Windows does not delete a file that is open, on this PC or on another one in the network."""
import os
import re
import threading
import time
import uuid

from .common import file_size_bytes

FOLDER = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "Raster Optimizer", "temporary files")
# only names that this program makes; GDAL adds endings such as .ovr.tmp
NAME = re.compile(r"(~cog_clip_[a-z0-9_]{8}(_level\d*)?\.(tif|tiles)|\..+\.r[oc]_tmp_\d+_\d+\.tif|~rasteropt_speedtest\.(vrt|tif))"
                  r"(\.(ovr|msk|aux\.xml|tmp))*", re.I)
IDLE_DAYS = 2

_lock, _mine = threading.Lock(), None


def start(folder=None):
    """Begin the list of this process. Without it, as in the QGIS plugin, note() does nothing."""
    global _mine
    folder = folder or FOLDER
    try:
        os.makedirs(folder, exist_ok=True)
        fh = open(os.path.join(folder, "{}_{}.txt".format(os.getpid(), uuid.uuid4().hex[:8])), "w", encoding="utf-8")
        _hold(fh)
        _mine = fh
    except OSError:
        _mine = None


def note(*paths):
    """These temporary files are about to be made."""
    with _lock:
        if _mine is not None:
            try:
                _mine.writelines(os.path.abspath(p) + "\n" for p in paths)
                _mine.flush()
            except (OSError, ValueError):
                pass


def end():
    """The process has finished its work: its list goes, and whatever is still there of its files."""
    global _mine
    with _lock:
        fh, _mine = _mine, None
    if fh is not None:
        fh.close()
        _sweep_list(fh.name, 0)


def _hold(fh):
    if os.name != "nt":                         # Windows does not delete an open file; elsewhere a lock says so
        import fcntl
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _take(path):
    """The files in a list, which is gone then, or None while its process is running."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            _hold(fh)
            files = [line.rstrip("\n") for line in fh if line.strip()]
        os.remove(path)
        return files
    except (OSError, ValueError):
        return None


def _remove(path, patience):
    """Delete a temporary file and what GDAL made beside it. Returns (all gone, files, bytes). Just after a program was
    ended its files can still be locked, so it is tried again for ``patience`` seconds."""
    folder, name = os.path.split(path)
    if not NAME.fullmatch(name):
        return True, 0, 0
    if not os.path.isdir(folder):
        return False, 0, 0                      # a drive that is away now: next time
    until, count, freed = time.time() + patience, 0, 0
    while True:
        try:
            left = [n for n in os.listdir(folder) if n == name or n.startswith(name + ".") and NAME.fullmatch(n)]
        except OSError:
            return False, count, freed
        for n in list(left):
            full = os.path.join(folder, n)
            size = file_size_bytes(full)
            try:
                os.remove(full)
                left.remove(n)
                count, freed = count + 1, freed + size
            except FileNotFoundError:
                left.remove(n)
            except OSError:
                pass
        if not left:
            return True, count, freed
        if time.time() >= until:
            return False, count, freed
        time.sleep(0.25)


def _sweep_list(path, patience):
    files = _take(path)
    count = freed = 0
    if not files:
        return 0, 0
    stay = []
    for name in dict.fromkeys(files):
        gone, n, size = _remove(name, patience)
        count, freed = count + n, freed + size
        if not gone:
            stay.append(name)
    if stay:
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.writelines(n + "\n" for n in stay)
        except OSError:
            pass
    return count, freed


def sweep(folders=(), patience=0, lists=None):
    """Remove what runs that were cut off left behind. ``folders``: also look there for old files by their name. Returns
    (files, bytes)."""
    lists = lists or FOLDER
    count = freed = 0
    try:
        found = [os.path.join(lists, n) for n in os.listdir(lists) if n.endswith(".txt")]
    except OSError:
        found = []
    for path in found:
        if _mine is None or os.path.normcase(path) != os.path.normcase(_mine.name):
            n, size = _sweep_list(path, patience)
            count, freed = count + n, freed + size
    for folder in {os.path.normcase(os.path.abspath(f)): f for f in folders if f}.values():
        try:
            names = [n for n in os.listdir(folder) if NAME.fullmatch(n)]
        except OSError:
            continue
        for name in names:
            path = os.path.join(folder, name)
            try:
                if time.time() - os.path.getmtime(path) < IDLE_DAYS * 86400:
                    continue
                size = file_size_bytes(path)
                os.remove(path)
                count, freed = count + 1, freed + size
            except OSError:
                pass
    return count, freed


def report(count, freed):
    """A line for the log, or None when there was nothing."""
    if not count:
        return None
    size = "{:.1f} GB".format(freed / 1024.0 ** 3) if freed >= 1024 ** 3 else "{:.0f} MB".format(freed / 1024.0 ** 2)
    return "{} temporary file{} of a run that was cut off removed ({})".format(count, "" if count == 1 else "s", size)
