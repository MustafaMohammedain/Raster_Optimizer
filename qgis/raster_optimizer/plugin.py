"""Registers the Processing provider and adds Raster Optimizer to the QGIS interface:
- a Raster Optimizer icon in the Plugins toolbar, which opens the workspace: a window that floats
  or docks into the QGIS side pane (ui/workspace.py);
- Raster > Raster Optimizer in the menu bar: the workspace, then each tool's Processing dialog.

The tools stay ordinary Processing algorithms, so batch mode, the model designer and Python keep
working as for any Processing tool."""
import contextlib
import os

from qgis.core import QgsApplication, QgsSettings
from qgis.PyQt.QtGui import QIcon

try:                                        # Qt 6 (QGIS 4): QAction is in QtGui
    from qgis.PyQt.QtGui import QAction
except ImportError:                         # Qt 5 (QGIS 3): QAction is in QtWidgets
    from qgis.PyQt.QtWidgets import QAction

from .provider import RasterOptimizerProvider

HERE = os.path.dirname(__file__)
MENU = "Raster Optimizer"           # the sub-menu under Raster
WORKSPACE_LABEL = "Raster Optimizer…"

# (algorithm name, label, icon, tooltip), in the order they appear in the Raster menu
TOOLS = [
    ("optimizecog", "Optimize (COG)", "optimize.svg",
     "Write Cloud Optimized GeoTIFFs: tiled, with overviews, for fast display and web streaming"),
    ("compressgeotiff", "Compress (GeoTIFF)", "compress.svg",
     "Write smaller GeoTIFFs, lossless or lossy, with exact codec levels"),
    ("inspect", "Inspect raster", "inspect.svg",
     "Report on a raster: format, tiling, overviews, COG validation"),
    ("codecadvisor", "Codec Advisor", "advisor.svg",
     "Compare codecs on sample windows of a raster: size, speed and error"),
]


def tool_icon(file_name):
    return QIcon(os.path.join(HERE, "icons", file_name))


class RasterOptimizerPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.provider = None
        self.actions = []               # the Raster menu entries
        self.toolbar_action = None
        self.workspace = None

    def initProcessing(self):  # noqa: N802 (QGIS name)
        if self.provider is None:
            self.provider = RasterOptimizerProvider()
            QgsApplication.processingRegistry().addProvider(self.provider)

    def initGui(self):  # noqa: N802 (QGIS name)
        self.initProcessing()
        window = self.iface.mainWindow()
        self.toolbar_action = QAction(QIcon(os.path.join(HERE, "icon.png")), WORKSPACE_LABEL, window)
        self.toolbar_action.setToolTip("Raster Optimizer: COGs and compressed GeoTIFFs (a window that docks)")
        self.toolbar_action.triggered.connect(self.open_workspace)
        self.iface.addToolBarIcon(self.toolbar_action)
        self.iface.addPluginToRasterMenu(MENU, self.toolbar_action)
        self.actions = [self.toolbar_action]
        for alg_name, label, icon, tip in TOOLS:
            action = QAction(tool_icon(icon), label, window)
            action.setToolTip(tip)
            action.setStatusTip(tip)
            action.triggered.connect(lambda _checked=False, name=alg_name: self.open_tool(name))
            self.iface.addPluginToRasterMenu(MENU, action)
            self.actions.append(action)

    def open_workspace(self):
        from .ui.workspace import RasterOptimizerWorkspace

        if self.workspace is None:
            self.workspace = RasterOptimizerWorkspace(self.iface, parent=self.iface.mainWindow())
            if str(QgsSettings().value("raster_optimizer/docked", "false")).lower() == "true":
                self.workspace.set_docked(True)
        self.workspace.show_workspace()
        return self.workspace

    def unload(self):
        if self.workspace is not None:
            self.workspace.cleanup()
            with contextlib.suppress(RuntimeError):
                self.workspace.close()
                self.workspace.deleteLater()
            self.workspace = None
        for action in self.actions:
            self.iface.removePluginRasterMenu(MENU, action)
        if self.toolbar_action is not None:
            self.iface.removeToolBarIcon(self.toolbar_action)
        for action in self.actions:
            with contextlib.suppress(RuntimeError):
                action.deleteLater()
        self.actions, self.toolbar_action = [], None
        if self.provider is not None:
            QgsApplication.processingRegistry().removeProvider(self.provider)
            self.provider = None

    def open_tool(self, alg_name):
        """Opens the tool's dialog, as a double-click in the Processing Toolbox does."""
        import processing  # QGIS's Processing plugin, loaded by the time a user clicks

        processing.execAlgorithmDialog("{}:{}".format(self.provider.id(), alg_name))
