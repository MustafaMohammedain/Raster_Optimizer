"""Watch folders: process each new raster once the program that writes it has finished.

A raster counts as complete when its size and date, and those of its side files, are the same on two looks in a
row. It is then processed like any other input. A raster that failed is tried again when it changes. Stops on
Ctrl+C, after the raster in hand.
"""
import os
import time

from .common import DEFAULT_FILTER, gather_inputs

_SIDE = (".ovr", ".msk", ".aux.xml")


def look(cfg):
    """{path: (size, date) of the raster and its side files} for the rasters in the watched folders."""
    found = {}
    for path in gather_inputs(cfg.get("input_files") or [], cfg.get("input_folders") or [], cfg.get("folder_filter") or DEFAULT_FILTER,
                              bool(cfg.get("recursive")), exclude_suffix=cfg.get("output_suffix")):
        stem = os.path.splitext(path)[0]
        state = []
        for p in [path] + [path + s for s in _SIDE] + [stem + ".tfw"]:
            try:
                st = os.stat(p)
                state.append((st.st_size, st.st_mtime_ns))
            except OSError:
                state.append(None)
        if state[0] is not None and state[0][0] > 0:
            found[path] = tuple(state)
    return found


def _inside(path, folder):
    a, b = (os.path.normcase(os.path.realpath(p)) for p in (path, folder))
    return a == b or a.startswith(b.rstrip(os.sep) + os.sep)


def ready(now, before, done):
    """Rasters that did not change since the last look and are not processed in this state yet."""
    return [p for p, state in now.items() if before.get(p) == state and done.get(p) != state]


def run(cfg, seconds, work, if_exists_given=False, wait=time.sleep, say=lambda text: print(text, flush=True)):
    """Look every ``seconds``, hand complete rasters to ``work(cfg)``. Returns the exit code."""
    out = cfg.get("output_folder") or ""
    if not if_exists_given:
        cfg = dict(cfg, if_exists="skip")       # after a restart, finished rasters are not written again
    if out and not str(cfg.get("output_suffix") or "") and any(_inside(out, f) for f in cfg.get("input_folders") or []):
        say("Error: the output folder is inside a watched folder, so outputs would be processed again. Use --suffix, or another folder.")
        return 2
    say("Watching {} (every {} s). Press Ctrl+C to stop.".format(", ".join(cfg.get("input_folders") or []), seconds))
    before, done, failed = {}, {}, set()
    try:
        while True:
            now = look(cfg)
            for path in ready(now, before, done):
                code = work(dict(cfg, input_files=[path], input_folders=[]))
                done[path] = now[path]
                (failed.discard if code == 0 else failed.add)(path)
            before = now
            wait(seconds)
    except KeyboardInterrupt:
        say("Stopped. {} rasters done{}.".format(len(done) - len(failed), ", {} failed: {}".format(
            len(failed), ", ".join(sorted(os.path.basename(p) for p in failed))) if failed else ""))
    return 3 if failed and len(failed) < len(done) else 1 if failed else 0
