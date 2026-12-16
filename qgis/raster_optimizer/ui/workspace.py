"""The Raster Optimizer workspace: one window, opened from the toolbar icon, that floats or docks
into the QGIS side pane (the same Dock / Float and Pin on top controls as Flight Planner and Raster
Shifter).

It holds a list of input rasters and the settings of the two tools. The settings are built from
the Processing algorithms' own parameters (labels, choices, defaults, limits), so the workspace and
the Processing dialogs cannot drift apart; a run goes through the same algorithm, in a QGIS
background task. Inspect and the Codec Advisor run on the selected raster and show their report in
the Report tab."""
import contextlib
import os

from qgis.core import (Qgis, QgsApplication, QgsMapLayerProxyModel, QgsProcessing, QgsProcessingAlgRunnerTask,
                       QgsProcessingContext, QgsProcessingFeatureSourceDefinition, QgsProcessingFeedback,
                       QgsProject, QgsRasterLayer, QgsSettings)
from qgis.gui import QgsCollapsibleGroupBox, QgsMapLayerComboBox
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDockWidget, QDoubleSpinBox,
                                 QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                                 QMenu, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSpinBox, QSplitter,
                                 QTableWidget, QTableWidgetItem, QTabWidget, QTextBrowser, QVBoxLayout, QWidget)

from ..algorithms.base import IF_EXISTS, integer_type, layer_file
from ..engine.common import DEFAULT_FILTER, gather_inputs

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_NAME = "Raster Optimizer"
SETTINGS = "raster_optimizer/"
PROVIDER = "rasteroptimizer:"
# the tools in the workspace's tabs: (algorithm name, tab title)
TOOLS = [("optimizecog", "Optimize (COG)"), ("compressgeotiff", "Compress (GeoTIFF)")]
# parameters the workspace itself provides (the input list and the Output box)
OWN = {"INPUT", "INPUT_FOLDER", "RECURSIVE", "OUTPUT", "LOAD", "SUFFIX", "IF_EXISTS"}


def _scoped(owner, enum_name, member, legacy=None):
    group = getattr(owner, enum_name, None)
    if group is not None and hasattr(group, member):
        return getattr(group, member)
    return getattr(owner, legacy or member)


DOCK_LEFT = _scoped(Qt, "DockWidgetArea", "LeftDockWidgetArea")
DOCK_RIGHT = _scoped(Qt, "DockWidgetArea", "RightDockWidgetArea")
HORIZONTAL = _scoped(Qt, "Orientation", "Horizontal")
VERTICAL = _scoped(Qt, "Orientation", "Vertical")
STAYS_ON_TOP = _scoped(Qt, "WindowType", "WindowStaysOnTopHint")
USER_ROLE = _scoped(Qt, "ItemDataRole", "UserRole")
NO_EDIT = _scoped(QAbstractItemView, "EditTrigger", "NoEditTriggers")
SELECT_ROWS = _scoped(QAbstractItemView, "SelectionBehavior", "SelectRows")
STRETCH = _scoped(QHeaderView, "ResizeMode", "Stretch")
TO_CONTENTS = _scoped(QHeaderView, "ResizeMode", "ResizeToContents")
WRAP_LONG_ROWS = _scoped(QFormLayout, "RowWrapPolicy", "WrapLongRows")
NO_HSCROLL = _scoped(Qt, "ScrollBarPolicy", "ScrollBarAlwaysOff")
COMBO_SHRINK = _scoped(QComboBox, "SizeAdjustPolicy", "AdjustToMinimumContentsLengthWithIcon")
FLAG_ADVANCED = _scoped(Qgis, "ProcessingParameterFlag", "Advanced") if hasattr(Qgis, "ProcessingParameterFlag") \
    else None


def polygon_filter():
    lf = getattr(Qgis, "LayerFilter", None)
    if lf is not None and hasattr(lf, "PolygonLayer"):
        return lf.PolygonLayer
    return _scoped(QgsMapLayerProxyModel, "Filter", "PolygonLayer")


def is_advanced(param):
    if FLAG_ADVANCED is not None:
        return bool(param.flags() & FLAG_ADVANCED)
    return bool(param.flags() & param.FlagAdvanced)


def plugin_icon():
    return QIcon(os.path.join(HERE, "icon.png"))


def fmt_bytes(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return "{:.0f} {}".format(n, unit) if unit == "B" else "{:.1f} {}".format(n, unit)
        n /= 1024.0
    return ""


class TrimmedSpinBox(QDoubleSpinBox):
    """A double spin box that shows 0.05, not 0.050000."""

    def textFromValue(self, value):  # noqa: N802 (Qt name)
        return "{:.10g}".format(value)


class RunFeedback(QgsProcessingFeedback):
    """Feedback whose messages reach the workspace's log from the task's thread."""
    message = pyqtSignal(str, bool)

    def pushInfo(self, info):  # noqa: N802 (QGIS name)
        super().pushInfo(info)
        self.message.emit(str(info), False)

    def reportError(self, error, fatalError=False):  # noqa: N802,N803 (QGIS names)
        super().reportError(error, fatalError)
        self.message.emit(str(error), True)


class ParamForm(QWidget):
    """A form for one algorithm, from its parameter definitions; advanced ones in a collapsed box."""

    def __init__(self, alg, parent=None):
        super().__init__(parent)
        self.alg = alg
        self.getters = {}
        self.widgets = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        basic = QFormLayout()
        adv_box = QgsCollapsibleGroupBox("Advanced")
        adv_box.setCollapsed(True)
        adv = QFormLayout(adv_box)
        for form in (basic, adv):               # the Processing labels are long: wrap rather than widen
            form.setRowWrapPolicy(WRAP_LONG_ROWS)
        for param in alg.parameterDefinitions():
            if param.name() in OWN:
                continue
            made = self._widget(param)
            if made is None:
                continue
            widget, getter = made
            self.getters[param.name()] = getter
            self.widgets[param.name()] = widget
            label = QLabel(param.description() + ":")
            label.setWordWrap(True)
            label.setMinimumWidth(120)
            (adv if is_advanced(param) else basic).addRow(label, widget)
        outer.addLayout(basic)
        if adv.rowCount():
            outer.addWidget(adv_box)
        outer.addStretch(1)

    def _widget(self, p):
        kind = p.type()
        if kind == "enum":
            w = QComboBox()
            w.setSizeAdjustPolicy(COMBO_SHRINK)
            w.setMinimumContentsLength(16)
            w.addItems(p.options())
            for i, text in enumerate(p.options()):
                w.setItemData(i, text, _scoped(Qt, "ItemDataRole", "ToolTipRole"))
            w.setCurrentIndex(int(p.defaultValue() or 0))
            return w, w.currentIndex
        if kind == "boolean":
            w = QCheckBox()
            w.setChecked(bool(p.defaultValue()))
            return w, w.isChecked
        if kind == "number":
            integer = p.dataType() == integer_type()
            w = QSpinBox() if integer else TrimmedSpinBox()
            if not integer:
                w.setDecimals(6)
            lo, hi = p.minimum(), p.maximum()
            w.setRange(int(lo) if integer else lo, int(min(hi, 2 ** 31 - 1)) if integer else hi)
            w.setValue(int(p.defaultValue() or 0) if integer else float(p.defaultValue() or 0))
            return w, w.value
        if kind == "string":
            w = QLineEdit(str(p.defaultValue() or ""))
            return w, w.text
        if kind == "source":                    # the clip polygons
            box = QWidget()
            lay = QHBoxLayout(box)
            lay.setContentsMargins(0, 0, 0, 0)
            combo = QgsMapLayerComboBox()
            combo.setSizeAdjustPolicy(COMBO_SHRINK)
            combo.setMinimumContentsLength(12)
            combo.setFilters(polygon_filter())
            combo.setAllowEmptyLayer(True)
            combo.setLayer(None)
            selected = QCheckBox("Selected features only")
            lay.addWidget(combo, 1)
            lay.addWidget(selected)
            box.combo, box.selected = combo, selected

            def value():
                layer = combo.currentLayer()
                if layer is None:
                    return None
                if selected.isChecked():
                    return QgsProcessingFeatureSourceDefinition(layer.id(), True)
                return layer.id()
            return box, value
        return None

    def values(self):
        return {name: get() for name, get in self.getters.items()}


class RasterOptimizerWorkspace(QDialog):
    """The workspace window; ``set_docked`` moves its contents into a QDockWidget and back."""

    finishedRun = pyqtSignal(bool, dict)          # for tests and scripts: ok, the algorithm's results

    def __init__(self, iface, parent=None):
        super().__init__(parent or (iface.mainWindow() if iface else None))
        self.iface = iface
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(plugin_icon())
        self.resize(1080, 700)
        self.setMinimumSize(760, 520)
        self._dock = None
        self._is_docked = False
        self._pinned = False
        self._task = None
        self._context = None
        self._feedback = None
        self._running = None
        self._files = []
        self._suffix_edited = False
        self._build_ui()
        self._load_settings()

    # ── UI ────────────────────────────────────────────────────────────────────
    def _build_ui(self):
        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(0, 0, 0, 0)
        self._body = QWidget(self)
        self._outer.addWidget(self._body)
        root = QVBoxLayout(self._body)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        hdr = QHBoxLayout()
        sub = QLabel("Make rasters fast and compact: Cloud Optimized GeoTIFFs and compressed GeoTIFFs, "
                     "each output checked against its source before it is saved.")
        sub.setWordWrap(True)
        sub.setStyleSheet("color: palette(placeholderText);")
        self.pinBtn = QPushButton("Pin on top")
        self.pinBtn.setCheckable(True)
        self.pinBtn.setToolTip("Keep the floating window above QGIS")
        self.dockBtn = QPushButton("Dock")
        self.dockBtn.setToolTip("Dock into the QGIS side pane (or float it again)")
        self.procBtn = QPushButton("Processing…")
        self.procBtn.setToolTip("Open this tool's Processing dialog with these settings (batch mode, models)")
        hdr.addWidget(sub, 1)
        for b in (self.pinBtn, self.dockBtn, self.procBtn):
            hdr.addWidget(b)
        root.addLayout(hdr)

        self.splitter = QSplitter(HORIZONTAL)
        self.splitter.addWidget(self._build_inputs())
        self.splitter.addWidget(self._build_settings())
        self.splitter.setStretchFactor(0, 4)
        self.splitter.setStretchFactor(1, 7)
        self.splitter.setSizes([400, 680])
        root.addWidget(self.splitter, 1)

        foot = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setVisible(False)
        self.statusLbl = QLabel("")
        self.statusLbl.setStyleSheet("color: palette(placeholderText);")
        self.cancelBtn = QPushButton("Cancel")
        self.cancelBtn.setVisible(False)
        self.runBtn = QPushButton("Run")
        self.runBtn.setDefault(True)
        self.runBtn.setMinimumWidth(120)
        self.runBtn.setStyleSheet("font-weight: 600; padding: 5px 14px;")
        self.closeBtn = QPushButton("Close")
        foot.addWidget(self.statusLbl, 1)
        foot.addWidget(self.progress, 1)
        foot.addWidget(self.cancelBtn)
        foot.addWidget(self.runBtn)
        foot.addWidget(self.closeBtn)
        root.addLayout(foot)

        self.pinBtn.toggled.connect(self._set_pinned)
        self.dockBtn.clicked.connect(self.toggle_dock)
        self.procBtn.clicked.connect(self.open_processing)
        self.runBtn.clicked.connect(self.run_tool)
        self.cancelBtn.clicked.connect(self.cancel)
        self.closeBtn.clicked.connect(self.close)
        self._tab_changed(0)            # the suffix of the first tool, and the button states

    def _build_inputs(self):
        box = QGroupBox("Input rasters")
        lay = QVBoxLayout(box)
        row = QHBoxLayout()
        self.addLayersBtn = QPushButton("Add from QGIS…")
        self.addFilesBtn = QPushButton("Add files…")
        self.addFolderBtn = QPushButton("Add folder…")
        self.recursiveChk = QCheckBox("Subfolders")
        self.removeBtn = QPushButton("Remove")
        self.clearBtn = QPushButton("Clear")
        for w in (self.addLayersBtn, self.addFilesBtn, self.addFolderBtn, self.recursiveChk):
            row.addWidget(w)
        row.addStretch(1)
        lay.addLayout(row)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["File", "Size", "Folder"])
        self.table.setEditTriggers(NO_EDIT)
        self.table.setSelectionBehavior(SELECT_ROWS)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, TO_CONTENTS)
        hh.setSectionResizeMode(1, TO_CONTENTS)
        hh.setSectionResizeMode(2, STRETCH)
        lay.addWidget(self.table, 1)
        row2 = QHBoxLayout()
        self.inspectBtn = QPushButton("Inspect")
        self.inspectBtn.setToolTip("Report on the selected raster: format, tiling, overviews, COG validation")
        self.advisorBtn = QPushButton("Codec Advisor")
        self.advisorBtn.setToolTip("Compare codecs on sample windows of the selected raster")
        row2.addWidget(self.removeBtn)
        row2.addWidget(self.clearBtn)
        row2.addSpacing(12)
        row2.addWidget(self.inspectBtn)
        row2.addWidget(self.advisorBtn)
        row2.addStretch(1)
        lay.addLayout(row2)

        self.addLayersBtn.clicked.connect(self._add_layers_menu)
        self.addFilesBtn.clicked.connect(self._add_files)
        self.addFolderBtn.clicked.connect(self._add_folder)
        self.removeBtn.clicked.connect(self._remove_selected)
        self.clearBtn.clicked.connect(lambda: self.set_files([]))
        self.inspectBtn.clicked.connect(lambda: self.run_report("inspect"))
        self.advisorBtn.clicked.connect(lambda: self.run_report("codecadvisor"))
        self.table.itemSelectionChanged.connect(self._sync_buttons)
        return box

    def _build_settings(self):
        right = QWidget()
        lay = QVBoxLayout(right)
        lay.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()
        self.forms = {}
        reg = QgsApplication.processingRegistry()
        for name, title in TOOLS:
            alg = reg.createAlgorithmById(PROVIDER + name)
            if alg is None:
                continue
            form = ParamForm(alg)
            self.forms[name] = form
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(NO_HSCROLL)
            scroll.setWidget(form)
            self.tabs.addTab(scroll, title)
        self.report = QTextBrowser()
        self.report.setOpenExternalLinks(True)
        self.report.setHtml("<p style='color:gray'>Select a raster on the left and press Inspect or "
                            "Codec Advisor.</p>")
        self.tabs.addTab(self.report, "Report")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.tabs.addTab(self.log, "Log")
        lay.addWidget(self.tabs, 1)

        out = QGroupBox("Output")
        form = QFormLayout(out)
        row = QHBoxLayout()
        self.outEdit = QLineEdit()
        self.outEdit.setPlaceholderText("Choose an output folder")
        pick = QPushButton("Choose…")
        pick.clicked.connect(self._pick_output)
        row.addWidget(self.outEdit, 1)
        row.addWidget(pick)
        form.addRow("Folder:", row)
        self.suffixEdit = QLineEdit()
        self.suffixEdit.textEdited.connect(lambda _t: setattr(self, "_suffix_edited", True))
        form.addRow("Suffix:", self.suffixEdit)
        self.existsCombo = QComboBox()
        self.existsCombo.setSizeAdjustPolicy(COMBO_SHRINK)
        self.existsCombo.addItems([t for _, t in IF_EXISTS])
        self.existsCombo.setCurrentIndex(2)
        form.addRow("If the file exists:", self.existsCombo)
        self.loadChk = QCheckBox("Open the outputs in the project")
        self.loadChk.setChecked(True)
        form.addRow(self.loadChk)
        lay.addWidget(out)
        self.tabs.currentChanged.connect(self._tab_changed)
        return right

    # ── inputs ────────────────────────────────────────────────────────────────
    def files(self):
        return list(self._files)

    def set_files(self, paths):
        seen, out = set(), []
        for p in paths:
            key = os.path.normcase(os.path.abspath(p))
            if key not in seen and os.path.isfile(p):
                seen.add(key)
                out.append(os.path.abspath(p))
        self._files = out
        self.table.setRowCount(len(out))
        for i, p in enumerate(out):
            item = QTableWidgetItem(os.path.basename(p))
            item.setData(USER_ROLE, p)
            item.setToolTip(p)
            self.table.setItem(i, 0, item)
            self.table.setItem(i, 1, QTableWidgetItem(fmt_bytes(os.path.getsize(p))))
            self.table.setItem(i, 2, QTableWidgetItem(os.path.dirname(p)))
        if out and not self.outEdit.text().strip():
            self.outEdit.setText(os.path.join(os.path.dirname(out[0]), "optimized"))
        self._sync_buttons()

    def add_files(self, paths):
        self.set_files(self._files + list(paths))

    def _raster_layers(self):
        layers = []
        for lyr in QgsProject.instance().mapLayers().values():
            if isinstance(lyr, QgsRasterLayer) and layer_file(lyr):
                layers.append(lyr)
        return sorted(layers, key=lambda lyr: lyr.name().lower())

    def _add_layers_menu(self):
        layers = self._raster_layers()
        menu = QMenu(self)
        if not layers:
            act = menu.addAction("No raster layers stored as local files")
            act.setEnabled(False)
        else:
            menu.addAction("All raster layers ({})".format(len(layers))).triggered.connect(
                lambda: self.add_files([layer_file(lyr) for lyr in layers]))
            menu.addSeparator()
            for lyr in layers:
                menu.addAction(lyr.name()).triggered.connect(
                    lambda _c=False, path=layer_file(lyr): self.add_files([path]))
        menu.exec(self.addLayersBtn.mapToGlobal(self.addLayersBtn.rect().bottomLeft()))

    def _add_files(self):
        start = QgsSettings().value(SETTINGS + "last_dir", "")
        types = " ".join(p for p in DEFAULT_FILTER.split(";") if p)
        paths, _ = QFileDialog.getOpenFileNames(self, "Add rasters", start,
                                                "Rasters ({});;All files (*.*)".format(types))
        if paths:
            QgsSettings().setValue(SETTINGS + "last_dir", os.path.dirname(paths[0]))
            self.add_files(paths)

    def _add_folder(self):
        start = QgsSettings().value(SETTINGS + "last_dir", "")
        folder = QFileDialog.getExistingDirectory(self, "Add a folder of rasters", start)
        if folder:
            QgsSettings().setValue(SETTINGS + "last_dir", folder)
            self.add_folder(folder, self.recursiveChk.isChecked())

    def add_folder(self, folder, recursive=False):
        """The same file types as the desktop app's folder scan."""
        self.add_files(gather_inputs([], [folder], DEFAULT_FILTER, recursive))

    def _remove_selected(self):
        rows = {i.row() for i in self.table.selectedIndexes()}
        self.set_files([p for i, p in enumerate(self._files) if i not in rows])

    def _selected_file(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if rows:
            return self._files[rows[0]]
        return self._files[0] if len(self._files) == 1 else None

    def _sync_buttons(self):
        busy = self._task is not None
        has = bool(self._files)
        self.removeBtn.setEnabled(has and not busy and bool(self.table.selectedIndexes()))
        self.clearBtn.setEnabled(has and not busy)
        one = self._selected_file() is not None
        self.inspectBtn.setEnabled(one and not busy)
        self.advisorBtn.setEnabled(one and not busy)
        tool = self.current_tool()
        self.runBtn.setEnabled(has and not busy and tool is not None)
        self.procBtn.setEnabled(tool is not None)
        self.runBtn.setText("Run " + dict(TOOLS).get(tool, "") if tool else "Run")

    def _pick_output(self):
        folder = QFileDialog.getExistingDirectory(self, "Output folder", self.outEdit.text())
        if folder:
            self.outEdit.setText(folder)

    def current_tool(self):
        i = self.tabs.currentIndex()
        return TOOLS[i][0] if 0 <= i < len(TOOLS) else getattr(self, "_last_tool", None)

    def _tab_changed(self, index):
        if 0 <= index < len(TOOLS):
            self._last_tool = TOOLS[index][0]
            if not self._suffix_edited:
                alg = self.forms[TOOLS[index][0]].alg
                self.suffixEdit.setText(getattr(alg, "default_suffix", ""))
        self._sync_buttons()

    # ── running ───────────────────────────────────────────────────────────────
    def parameters(self, tool=None):
        """The Processing parameters for a tool, from this window."""
        tool = tool or self.current_tool()
        params = dict(self.forms[tool].values())
        params.update(INPUT=self.files(), OUTPUT=self.outEdit.text().strip(), SUFFIX=self.suffixEdit.text(),
                      IF_EXISTS=self.existsCombo.currentIndex(), LOAD=False)
        return params

    def open_processing(self):
        import processing
        tool = self.current_tool()
        if tool:
            params = self.parameters(tool)
            params["LOAD"] = self.loadChk.isChecked()
            if not params["OUTPUT"]:
                params.pop("OUTPUT")
            processing.execAlgorithmDialog(PROVIDER + tool, params)

    def run_tool(self, tool=None):
        tool = tool or self.current_tool()
        if not tool or not self._files:
            return False
        if not self.outEdit.text().strip():
            self._log("Choose an output folder.", True)
            self.tabs.setCurrentWidget(self.log)
            return False
        QgsSettings().setValue(SETTINGS + "output_folder", self.outEdit.text().strip())
        return self._start(tool, self.parameters(tool))

    def run_report(self, tool, path=None):
        path = path or self._selected_file()
        if not path:
            return False
        return self._start(tool, {"INPUT": path, "OUTPUT_HTML": QgsProcessing.TEMPORARY_OUTPUT})

    def _start(self, tool, params):
        if self._task is not None:
            return False
        alg = QgsApplication.processingRegistry().createAlgorithmById(PROVIDER + tool)
        self._context = QgsProcessingContext()
        self._context.setProject(QgsProject.instance())
        self._feedback = RunFeedback()
        self._feedback.message.connect(self._log)
        self._feedback.progressChanged.connect(lambda p: self.progress.setValue(int(p)))
        self._task = QgsProcessingAlgRunnerTask(alg, params, self._context, self._feedback)
        self._task.executed.connect(self._done)
        self._running = tool
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self.cancelBtn.setVisible(True)
        self.statusLbl.setText("Running {}…".format(alg.displayName()))
        self._log("── {} ──".format(alg.displayName()))
        self._sync_buttons()
        QgsApplication.taskManager().addTask(self._task)
        return True

    def cancel(self):
        if self._feedback is not None:
            self._feedback.cancel()
        if self._task is not None:
            with contextlib.suppress(RuntimeError):
                self._task.cancel()

    def _done(self, ok, results):
        tool, self._running = self._running, None
        self._task = None
        self.progress.setVisible(False)
        self.cancelBtn.setVisible(False)
        results = dict(results or {})
        if tool in ("inspect", "codecadvisor"):
            html = results.get("OUTPUT_HTML")
            if ok and html and os.path.isfile(html):
                with open(html, encoding="utf-8") as fh:
                    self.report.setHtml(fh.read())
                self.tabs.setCurrentWidget(self.report)
            self.statusLbl.setText("Report ready." if ok else "The report failed; see the Log tab.")
        else:
            written = results.get("OUTPUT_FILES") or []
            if ok and self.loadChk.isChecked():
                for path in written:
                    QgsProject.instance().addMapLayer(QgsRasterLayer(path, os.path.splitext(os.path.basename(path))[0]))
            self.statusLbl.setText("{} written, {} skipped, {} failed.".format(
                len(written), int(results.get("SKIPPED") or 0), int(results.get("FAILED") or 0)) if ok
                else "The run stopped; see the Log tab.")
            if not ok or results.get("FAILED"):
                self.tabs.setCurrentWidget(self.log)
        self._sync_buttons()
        self.finishedRun.emit(bool(ok), results)

    def _log(self, text, error=False):
        self.log.appendPlainText(("ERROR: " if error else "") + str(text))

    # ── dock / float, pin on top ──────────────────────────────────────────────
    def is_docked(self):
        return self._is_docked

    def toggle_dock(self):
        self.set_docked(not self._is_docked)

    def set_docked(self, docked):
        docked = bool(docked)
        if self.iface is None or docked == self._is_docked:
            return
        if docked:
            if self._dock is None:
                self._dock = QDockWidget(APP_NAME, self.iface.mainWindow())
                self._dock.setObjectName("RasterOptimizerDock")
                self._dock.setAllowedAreas(DOCK_LEFT | DOCK_RIGHT)
            self._outer.removeWidget(self._body)
            self._dock.setWidget(self._body)
            self.hide()
            self.iface.addDockWidget(DOCK_RIGHT, self._dock)
            self._dock.setFloating(False)
            self._dock.show()
            self._dock.raise_()
            self.splitter.setOrientation(VERTICAL)
            self.dockBtn.setText("Float")
            self.pinBtn.setVisible(False)
            self.closeBtn.setVisible(False)
            self._is_docked = True
        else:
            if self._dock is not None:
                self._dock.setWidget(None)
                self._dock.hide()
                self.iface.removeDockWidget(self._dock)
            self._outer.addWidget(self._body)
            self._body.show()
            self.splitter.setOrientation(HORIZONTAL)
            self.dockBtn.setText("Dock")
            self.pinBtn.setVisible(True)
            self.closeBtn.setVisible(True)
            self._is_docked = False
            self.setWindowFlag(STAYS_ON_TOP, self._pinned)
            self.show()
            self.raise_()
            self.activateWindow()
        QgsSettings().setValue(SETTINGS + "docked", self._is_docked)

    def _set_pinned(self, on):
        self._pinned = bool(on)
        self.pinBtn.setText("Pinned" if on else "Pin on top")
        if not self._is_docked:
            visible, geo = self.isVisible(), self.geometry()
            self.setWindowFlag(STAYS_ON_TOP, self._pinned)
            if visible:
                self.show()
                self.setGeometry(geo)
                self.raise_()
        QgsSettings().setValue(SETTINGS + "pinned_on_top", self._pinned)

    def show_workspace(self):
        if self._is_docked and self._dock is not None:
            self._dock.show()
            self._dock.raise_()
        else:
            if self.isMinimized():
                self.showNormal()
            self.show()
            self.raise_()
            self.activateWindow()

    def _load_settings(self):
        s = QgsSettings()
        self.outEdit.setText(str(s.value(SETTINGS + "output_folder", "") or ""))
        if str(s.value(SETTINGS + "pinned_on_top", "false")).lower() == "true":
            self.pinBtn.setChecked(True)

    def cleanup(self):
        """Called on plugin unload: stop a run, give the contents back, remove the dock."""
        self.cancel()
        if self._dock is not None:
            if self._is_docked:
                with contextlib.suppress(RuntimeError):
                    self._dock.setWidget(None)
                    self._outer.addWidget(self._body)
                self._is_docked = False
            if self.iface is not None:
                with contextlib.suppress(RuntimeError):
                    self.iface.removeDockWidget(self._dock)
            with contextlib.suppress(RuntimeError):
                self._dock.close()
                self._dock.deleteLater()
            self._dock = None
