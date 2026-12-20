"""Native app window (prototype): the same interface in a window of its own, through pywebview and
Microsoft's WebView2 (the Edge engine that comes with Windows), instead of an Edge / Chrome ``--app``
window. Started with ``--native`` (or RASTEROPT_NATIVE=1) when pywebview is installed; otherwise the
app opens its usual browser window.

The local server stays as it is: the window simply loads its address. What the native window adds:
its own window and taskbar entry with the app icon, native Windows file dialogs (no Tk needed), and a
close event the app hears directly.
"""
import os
import threading

WINDOW = None           # the open pywebview window, or None
_ICON = None

RASTER_TYPES = "*.tif;*.tiff;*.img;*.asc;*.jp2;*.vrt;*.ecw;*.sid;*.png;*.jpg;*.dem;*.nc;*.hdf"
VECTOR_TYPES = "*.gpkg;*.shp;*.kml;*.kmz;*.geojson;*.json;*.gml;*.fgb;*.sqlite;*.tab;*.mif;*.dxf"


def wanted(args):
    """True when the native window was asked for on the command line or in the environment."""
    return "--native" in args or os.environ.get("RASTEROPT_NATIVE", "") == "1"


def available():
    """pywebview is importable (WebView2 itself is only found when the window opens)."""
    try:
        import webview  # noqa: F401
        return True
    except Exception:
        return False


def dialog_spec(kind):
    """What the native dialog for a pick ``kind`` looks like: (dialog, multiple, file_types).

    ``dialog`` is 'open' or 'folder'. Same kinds as AppState.pick (the Tk dialogs)."""
    if kind in ("files", "file"):
        return "open", kind == "files", ("Raster files ({})".format(RASTER_TYPES), "GeoTIFF (*.tif;*.tiff)", "All files (*.*)")
    if kind == "vector":
        return "open", False, ("Vector files ({})".format(VECTOR_TYPES), "All files (*.*)")
    if kind == "wheel":
        return "open", False, ("Python wheel (*.whl)", "All files (*.*)")
    if kind == "python":
        return "open", False, ("Python interpreter (python*.exe)", "All files (*.*)")
    return "folder", False, ()


def pick(kind, initial_dir=None):
    """Show a native Windows file or folder dialog in the open window; returns a list of paths."""
    import webview
    dialog, multiple, types = dialog_spec(kind)
    fd = getattr(webview, "FileDialog", None)             # pywebview 5+; older versions have constants
    if dialog == "folder":
        dtype = fd.FOLDER if fd else webview.FOLDER_DIALOG
    else:
        dtype = fd.OPEN if fd else webview.OPEN_DIALOG
    res = WINDOW.create_file_dialog(dtype, directory=initial_dir or "", allow_multiple=multiple, file_types=types)
    if not res:
        return []
    if isinstance(res, str):
        res = [res]
    return [os.path.normpath(p) for p in res]


def close():
    """Close the window (the Quit button, or the server shutting down)."""
    w = WINDOW
    if w is not None:
        try:
            w.destroy()
        except Exception:
            pass


def _set_icon(window):
    # pywebview has no window-icon option on Windows; set it on the WinForms form it uses
    if not _ICON or not os.path.isfile(_ICON):
        return
    try:
        import clr  # pythonnet, which pywebview uses on Windows
        clr.AddReference("System.Drawing")    # a .NET assembly must be loaded before it can be imported
        from System.Drawing import Icon
        window.native.Icon = Icon(_ICON)
    except Exception:
        pass


def run(url, title, geometry, icon, storage_dir, on_closed):
    """Open the window and block until it closes; then call ``on_closed``. Must run on the main thread.

    Returns False when the window could not open (no pywebview or no WebView2), so the caller can
    fall back to the browser window."""
    global WINDOW, _ICON
    try:
        import webview
    except Exception:
        return False
    _ICON = icon
    if os.name == "nt":
        try:
            import ctypes
            # its own taskbar entry and icon, not grouped under python.exe
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MustafaMohammedain.RasterOptimizer")
        except Exception:
            pass
    g = geometry or {}
    kw = dict(width=max(1180, int(g.get("w", 1480))), height=max(720, int(g.get("h", 920))),
              min_size=(980, 640), text_select=True)
    if "x" in g and -200 < g["x"] < 10000 and -200 < g.get("y", 0) < 10000:
        kw.update(x=int(g["x"]), y=int(g["y"]))
    try:
        WINDOW = webview.create_window(title, url, **kw)
        WINDOW.events.shown += lambda: _set_icon(WINDOW)
        os.makedirs(storage_dir, exist_ok=True)
        # not private: the interface keeps its preferences (theme, queue, folds) in local storage
        webview.start(gui="edgechromium" if os.name == "nt" else None, private_mode=False, storage_path=storage_dir)
    except Exception:
        WINDOW = None
        return False
    WINDOW = None
    threading.Thread(target=on_closed, daemon=True).start()
    return True
