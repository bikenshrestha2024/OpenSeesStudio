"""CSA S6-19 Aluminum (Sec. 17), Concrete (Sec. 8), and Timber (Sec. 9) Design Dialogs."""

from __future__ import annotations

import csv
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog,
    QFileDialog, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QScrollArea, QTableWidget, QTableWidgetItem, QTabWidget, QTextBrowser,
    QVBoxLayout, QWidget,
)

from . import opsgen, theme
from .aluminum_design import (
    ALUMINUM_ALLOYS, AluminumDesignConfig, AluminumDesignResults,
    format_aluminum_report_html, run_csa_s6_19_aluminum_check,
)
from .concrete_design import (
    ConcreteDesignConfig, ConcreteDesignResults,
    format_concrete_report_html, run_csa_s6_19_concrete_check,
)
from .dialogs import BaseDialog, hint, int_spin, spin
from .model import Project
from .steel_design_dialog import _NumItem
from .timber_design import (
    TimberDesignConfig, TimberDesignResults,
    format_timber_report_html, list_timber_presets, run_csa_s6_19_timber_check,
)
from .viewport import dc_color


class GenericDesignReportDialog(QDialog):
    """Formatted CSA S6-19 HTML calculation report viewer for any design code."""

    def __init__(self, title: str, html_text: str, default_filename: str,
                 parent=None) -> None:
        super().__init__(parent)
        self._html = html_text
        self._default_filename = default_filename
        self.setWindowTitle(title)
        screen = (parent.screen() if parent is not None else None) or QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            self.resize(min(860, max(560, avail.width() - 60)),
                        min(700, max(440, avail.height() - 80)))
        else:
            self.resize(860, 680)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(False)
        self.browser.setHtml(self._html)
        lay.addWidget(self.browser, 1)

        bar = QHBoxLayout()
        export_btn = QPushButton("Export HTML…")
        export_btn.clicked.connect(self._export_html)
        copy_btn = QPushButton("Copy Text")
        copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(self.browser.toPlainText()))
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        bar.addStretch(1)
        bar.addWidget(export_btn)
        bar.addWidget(copy_btn)
        bar.addWidget(close_btn)
        lay.addLayout(bar)

    def _export_html(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Design Report", self._default_filename,
            "HTML files (*.html);;All files (*)")
        if not path:
            return
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(self._html)


class _BaseCodeDesignDialog(BaseDialog):
    """Shared non-modal two-tab CSA S6-19 design dialog base class."""

    designCompleted = Signal(object)
    viewportDisplayChanged = Signal(bool, bool)
    elementHighlighted = Signal(int)

    COLUMNS: List[str] = []
    DC_COL_INDEX: int = 0
    STATUS_COL_INDEX: int = 0
    CODE_TITLE: str = "CSA S6-19"
    CSV_DEFAULT: str = "CSA_S6_19_Design.csv"

    def __init__(self, window_title: str, project: Project,
                 static_cache: Optional[Dict[str, opsgen.StaticResults]] = None,
                 selected_elements: Optional[List[int]] = None,
                 parent=None) -> None:
        super().__init__(window_title, parent, 820)
        self.setModal(False)
        self.project = project
        self.static_cache = static_cache if static_cache is not None else {}
        self.selected_elements = list(selected_elements or [])
        self.results = None
        self._fitted_once = False
        self.setMinimumSize(780, 480)
        self.body.setContentsMargins(10, 8, 10, 8)
        self.body.setSpacing(6)

        self.tabs = QTabWidget()
        self.body.addWidget(self.tabs, 1)

        self._build_setup_tab()
        self._build_results_tab()

        footer = QHBoxLayout()
        self.progress_label = QLabel(f"Ready. Select load combinations and parameters, then run the {self.CODE_TITLE} check.")
        self.progress_label.setStyleSheet(f"color:{theme.MUTED};")
        footer.addWidget(self.progress_label, 1)
        self.clear_vp_btn = QPushButton("Clear Viewport D/C")
        self.clear_vp_btn.clicked.connect(lambda: self.viewportDisplayChanged.emit(False, False))
        self.run_btn = QPushButton(f"Run {self.CODE_TITLE} Check")
        self.run_btn.setDefault(True)
        self.run_btn.clicked.connect(self._run_check)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.close)
        footer.addWidget(self.clear_vp_btn)
        footer.addWidget(self.run_btn)
        footer.addWidget(close_btn)
        self.body.addLayout(footer)

        self._fit_to_screen()
        self.refresh_project()

    def _fit_to_screen(self) -> None:
        parent = self.parentWidget()
        screen = (parent.screen() if parent is not None else None) or QApplication.primaryScreen()
        if screen is None:
            self.resize(1040, 640)
            return
        avail = screen.availableGeometry()
        w = min(1080, max(780, avail.width() - 48))
        h = min(680, max(480, avail.height() - 64))
        self.resize(w, h)
        self.move(avail.left() + max(0, (avail.width() - w) // 2),
                  avail.top() + max(0, (avail.height() - h) // 2))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._fitted_once:
            self._fitted_once = True
            self._fit_to_screen()

    def _build_setup_tab(self) -> None:
        page = QWidget()
        lay = QHBoxLayout(page)
        lay.setContentsMargins(8, 8, 8, 8)

        # Left: Load combinations & cases checklist
        left_box = QWidget()
        c_lay = QVBoxLayout(left_box)
        c_lay.setContentsMargins(0, 0, 0, 0)
        hdr = QLabel("<b>Load Combinations &amp; Cases to Check</b>")
        c_lay.addWidget(hdr)
        c_bar = QHBoxLayout()
        btn_all = QPushButton("Select All")
        btn_all.clicked.connect(lambda: self._set_all_combos(True))
        btn_none = QPushButton("Clear")
        btn_none.clicked.connect(lambda: self._set_all_combos(False))
        self.combo_count_lbl = QLabel("0 selected")
        self.combo_count_lbl.setStyleSheet(f"color:{theme.MUTED};")
        c_bar.addWidget(btn_all)
        c_bar.addWidget(btn_none)
        c_bar.addStretch(1)
        c_bar.addWidget(self.combo_count_lbl)
        c_lay.addLayout(c_bar)

        self.combo_list = QListWidget()
        self.combo_list.setMinimumHeight(140)
        self.combo_list.itemChanged.connect(self._update_combo_count)
        c_lay.addWidget(self.combo_list, 1)
        c_lay.addWidget(hint("Checked load combinations (or basic load cases if no combinations exist) are solved and enveloped."))
        lay.addWidget(left_box, 2)

        # Right: Scrollable design parameters form
        right_scroll = QScrollArea()
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QFrame.StyledPanel)
        right_inner = QWidget()
        r_lay = QVBoxLayout(right_inner)
        r_lay.setContentsMargins(10, 8, 10, 8)
        r_lay.setSpacing(5)
        self._populate_params_form(r_lay)
        r_lay.addStretch(1)
        right_scroll.setWidget(right_inner)
        lay.addWidget(right_scroll, 3)

        self.tabs.addTab(page, "Setup & Parameters")

    def _populate_params_form(self, r_lay: QVBoxLayout) -> None:
        raise NotImplementedError

    def _build_results_tab(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(8, 8, 8, 8)

        self.summary_label = QLabel(f"Run a {self.CODE_TITLE} check to see element D/C results.")
        self.summary_label.setStyleSheet(
            f"background:#f4f8fc; border:1px solid {theme.BORDER}; border-radius:4px;"
            "padding:6px 10px; font-weight:600;")
        lay.addWidget(self.summary_label)

        ctrl = QHBoxLayout()
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter by element tag, section, or combo…")
        self.filter_edit.textChanged.connect(self._apply_table_filter)
        self.status_filter = QComboBox()
        self.status_filter.addItem("All", "all")
        self.status_filter.addItem("FAIL only", "fail")
        self.status_filter.addItem("PASS only", "pass")
        self.status_filter.currentIndexChanged.connect(self._apply_table_filter)

        self.show_dc_chk = QCheckBox("Show D/C on Viewport")
        self.show_dc_chk.setChecked(True)
        self.show_dc_chk.toggled.connect(self._emit_viewport_display)
        self.show_labels_chk = QCheckBox("Show D/C Labels")
        self.show_labels_chk.setChecked(True)
        self.show_labels_chk.toggled.connect(self._emit_viewport_display)

        self.report_btn = QPushButton("View Element Report…")
        self.report_btn.setEnabled(False)
        self.report_btn.clicked.connect(self._open_selected_report)
        self.export_csv_btn = QPushButton("Export CSV…")
        self.export_csv_btn.setEnabled(False)
        self.export_csv_btn.clicked.connect(self._export_csv)

        ctrl.addWidget(self.filter_edit, 2)
        ctrl.addWidget(self.status_filter)
        ctrl.addWidget(self.show_dc_chk)
        ctrl.addWidget(self.show_labels_chk)
        ctrl.addStretch(1)
        ctrl.addWidget(self.report_btn)
        ctrl.addWidget(self.export_csv_btn)
        lay.addLayout(ctrl)

        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(23)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._table_selection_changed)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self._open_selected_report())
        lay.addWidget(self.table, 1)

        self.tabs.addTab(page, "Design Check Table")

    def set_selected_elements(self, tags: List[int]) -> None:
        self.selected_elements = list(tags)

    def refresh_project(self) -> None:
        checked_prev = {
            self.combo_list.item(i).data(Qt.UserRole)
            for i in range(self.combo_list.count())
            if self.combo_list.item(i).checkState() == Qt.Checked
        }
        self.combo_list.blockSignals(True)
        self.combo_list.clear()
        for cname, c in self.project.combos.items():
            item = QListWidgetItem(f"{cname}  ({len(c.factors)} cases)")
            item.setData(Qt.UserRole, cname)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            default_chk = (cname in checked_prev) if checked_prev else (not cname.upper().startswith("SLS"))
            item.setCheckState(Qt.Checked if default_chk else Qt.Unchecked)
            self.combo_list.addItem(item)
        if not self.project.combos:
            for cname in self.project.cases:
                item = QListWidgetItem(f"{cname}  (Load Case)")
                item.setData(Qt.UserRole, cname)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked)
                self.combo_list.addItem(item)
        self.combo_list.blockSignals(False)
        self._update_combo_count()

    def _selected_combos(self) -> List[str]:
        combos = [
            str(self.combo_list.item(i).data(Qt.UserRole))
            for i in range(self.combo_list.count())
            if self.combo_list.item(i).checkState() == Qt.Checked
        ]
        if not combos:
            combos = list(self.project.combos.keys())[:1] or list(self.project.cases.keys())[:1]
        return combos

    def _set_all_combos(self, checked: bool) -> None:
        state = Qt.Checked if checked else Qt.Unchecked
        self.combo_list.blockSignals(True)
        for i in range(self.combo_list.count()):
            self.combo_list.item(i).setCheckState(state)
        self.combo_list.blockSignals(False)
        self._update_combo_count()

    def _update_combo_count(self, *_args) -> None:
        n = sum(1 for i in range(self.combo_list.count())
                if self.combo_list.item(i).checkState() == Qt.Checked)
        self.combo_count_lbl.setText(f"{n} / {self.combo_list.count()} selected")

    def _emit_viewport_display(self) -> None:
        self.viewportDisplayChanged.emit(
            self.show_dc_chk.isChecked(),
            self.show_labels_chk.isChecked(),
        )

    def _selected_elem_tag(self) -> Optional[int]:
        row = self.table.currentRow()
        if row < 0:
            return None
        it = self.table.item(row, 0)
        return int(it.text()) if it is not None else None

    def _table_selection_changed(self) -> None:
        tag = self._selected_elem_tag()
        self.report_btn.setEnabled(tag is not None and self.results is not None)
        if tag is not None:
            self.elementHighlighted.emit(tag)

    def _apply_table_filter(self) -> None:
        needle = self.filter_edit.text().strip().lower()
        mode = self.status_filter.currentData() or "all"
        for row in range(self.table.rowCount()):
            txt_parts = [self.table.item(row, c).text().lower()
                         for c in range(min(6, self.table.columnCount()))
                         if self.table.item(row, c) is not None]
            st_it = self.table.item(row, self.STATUS_COL_INDEX)
            st_txt = st_it.text() if st_it is not None else ""
            hide = False
            if mode == "fail" and st_txt == "PASS":
                hide = True
            elif mode == "pass" and st_txt != "PASS":
                hide = True
            if needle and not any(needle in p for p in txt_parts):
                hide = True
            self.table.setRowHidden(row, hide)

    def _export_csv(self) -> None:
        if self.results is None or not self.results.elements:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, f"Export {self.CODE_TITLE} Design Table",
            self.CSV_DEFAULT, "CSV files (*.csv);;All files (*)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(self.COLUMNS)
            for row in range(self.table.rowCount()):
                w.writerow([
                    self.table.item(row, c).text() if self.table.item(row, c) else ""
                    for c in range(self.table.columnCount())
                ])

    def _run_check(self) -> None:
        raise NotImplementedError

    def _open_selected_report(self) -> None:
        raise NotImplementedError


# --------------------------------------------------------------------------- #
# 1. CSA S6-19 Section 17 Aluminum Design Dialog
# --------------------------------------------------------------------------- #
class AluminumDesignDialog(_BaseCodeDesignDialog):
    """CSA S6-19 Section 17 Aluminum Member Design Check Dialog."""

    COLUMNS = [
        "Elem", "Section", "Shape", "Class", "End", "Governing Combo",
        "L_bay (mm)", "KL/r", "N (kN)", "My (kN·m)", "Mz (kN·m)",
        "V_eff (kN)", "Axial D/C", "Bend D/C", "Shear D/C", "Max D/C",
        "Clause", "Status",
    ]
    DC_COL_INDEX = 15
    STATUS_COL_INDEX = 17
    CODE_TITLE = "CSA S6-19 Sec. 17 Aluminum"
    CSV_DEFAULT = "CSA_S6_19_Aluminum_Design.csv"

    def __init__(self, project: Project,
                 static_cache: Optional[Dict[str, opsgen.StaticResults]] = None,
                 selected_elements: Optional[List[int]] = None,
                 parent=None) -> None:
        super().__init__("CSA S6-19 Section 17 — Aluminum Design Check",
                         project, static_cache, selected_elements, parent)

    def _populate_params_form(self, r_lay: QVBoxLayout) -> None:
        form = QFormLayout()
        form.setVerticalSpacing(4)

        self.alloy_combo = QComboBox()
        for name in ALUMINUM_ALLOYS:
            self.alloy_combo.addItem(name, name)
        self.alloy_combo.currentIndexChanged.connect(self._on_alloy_changed)

        self.fy_spin = spin(240.0, 20.0, 600.0, 1, 5.0, "MPa")
        self.fu_spin = spin(260.0, 20.0, 700.0, 1, 5.0, "MPa")
        self.fwy_spin = spin(105.0, 10.0, 400.0, 1, 5.0, "MPa")
        self.fwu_spin = spin(165.0, 10.0, 500.0, 1, 5.0, "MPa")
        self.heat_treated_chk = QCheckBox("Fully heat-treated alloy (α = 0.2 unwelded)")
        self.heat_treated_chk.setChecked(True)
        self.e_spin = spin(70000.0, 10000.0, 120000.0, 0, 1000.0, "MPa")
        self.use_mat_e_chk = QCheckBox("Use material E when defined")
        self.use_mat_e_chk.setChecked(True)
        self.phiy_spin = spin(0.90, 0.50, 1.00, 2, 0.05)
        self.phiu_spin = spin(0.75, 0.50, 1.00, 2, 0.05)

        self.weld_combo = QComboBox()
        self.weld_combo.addItem("Unwelded (Base Metal)", "unwelded")
        self.weld_combo.addItem("Transverse weld at ends (Cl. 17.11.2.2 d)", "transverse_ends")
        self.weld_combo.addItem("Transverse weld away from ends (Fo = Fwy)", "transverse_interior")
        self.weld_combo.addItem("Longitudinal welds (Cl. 17.8.4.2 / 17.11.2.4)", "longitudinal")
        self.weld_ratio_spin = spin(0.20, 0.0, 1.0, 2, 0.05)
        self.net_ratio_spin = spin(1.00, 0.30, 1.00, 2, 0.05)

        self.ltb_combo = QComboBox()
        self.ltb_combo.addItem("Auto bay (Unrestrained, Cl. 17.12.3.2)", "auto_bay")
        self.ltb_combo.addItem("Continuous lateral support (No LTB)", "continuous")
        self.ltb_combo.addItem("Tension flange restrained (Cl. 17.12.3.1)", "tension_flange")
        self.ltb_combo.addItem("Fixed Lu override", "override")
        self.lu_spin = spin(3000.0, 10.0, 100000.0, 1, 200.0, "mm")
        self.lu_spin.setEnabled(False)
        self.ltb_combo.currentIndexChanged.connect(
            lambda: self.lu_spin.setEnabled(self.ltb_combo.currentData() == "override"))

        self.load_ht_combo = QComboBox()
        self.load_ht_combo.addItem("Centroid (Ω = 1.00)", "centroid")
        self.load_ht_combo.addItem("Toward centroid / Top flange (Ω = 1.40)", "top_flange")
        self.load_ht_combo.addItem("Away from centroid / Bottom flange (Ω = 0.71)", "bottom_flange")

        self.len_combo = QComboBox()
        self.len_combo.addItem("Auto collinear bays", "auto_bay")
        self.len_combo.addItem("Individual element length", "element")
        self.len_combo.addItem("Fixed L override", "override")
        self.l_spin = spin(3000.0, 10.0, 100000.0, 1, 200.0, "mm")
        self.l_spin.setEnabled(False)
        self.len_combo.currentIndexChanged.connect(
            lambda: self.l_spin.setEnabled(self.len_combo.currentData() == "override"))

        self.slend_combo = QComboBox()
        self.slend_combo.addItem("120 (Chords — Cl. 17.11.1)", 120.0)
        self.slend_combo.addItem("150 (Diagonals — Cl. 17.11.1)", 150.0)
        self.slend_combo.addItem("100 (Tubes under wind — Cl. 17.11.1)", 100.0)

        self.al_only_chk = QCheckBox("Aluminum members only (E ~ 55–85 GPa or named Aluminum)")
        self.al_only_chk.setChecked(True)
        self.sel_only_chk = QCheckBox("Check selected elements only")

        form.addRow("Alloy-Temper (Table 17.2)", self.alloy_combo)
        form.addRow("Yield strength Fy", self.fy_spin)
        form.addRow("Ultimate strength Fu", self.fu_spin)
        form.addRow("Welded yield Fwy", self.fwy_spin)
        form.addRow("Welded ultimate Fwu", self.fwu_spin)
        form.addRow("", self.heat_treated_chk)
        form.addRow("Elastic modulus E", self.e_spin)
        form.addRow("", self.use_mat_e_chk)
        form.addRow("φy / φu (Cl. 17.5.7)", self._pair(self.phiy_spin, self.phiu_spin))
        form.addRow("Weld condition", self.weld_combo)
        form.addRow("HAZ area ratio Aw/Ag", self.weld_ratio_spin)
        form.addRow("Net area ratio Ane/Ag", self.net_ratio_spin)
        form.addRow("LTB bracing (Lu)", self.ltb_combo)
        form.addRow("Fixed Lu override", self.lu_spin)
        form.addRow("Load height Ω (Cl. 17.12.3.2)", self.load_ht_combo)
        form.addRow("Unbraced length L", self.len_combo)
        form.addRow("Fixed L override", self.l_spin)
        form.addRow("Slenderness limit KL/r", self.slend_combo)
        r_lay.addLayout(form)
        r_lay.addWidget(self.al_only_chk)
        r_lay.addWidget(self.sel_only_chk)

    @staticmethod
    def _pair(a: QWidget, b: QWidget) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(a); h.addWidget(b)
        return w

    def _on_alloy_changed(self) -> None:
        spec = ALUMINUM_ALLOYS.get(str(self.alloy_combo.currentData() or ""))
        if spec is None:
            return
        self.fy_spin.setValue(spec.Fy)
        self.fu_spin.setValue(spec.Fu)
        self.fwy_spin.setValue(spec.Fwy)
        self.fwu_spin.setValue(spec.Fwu)
        self.heat_treated_chk.setChecked(spec.heat_treated)

    def _build_config(self) -> AluminumDesignConfig:
        return AluminumDesignConfig(
            combos=self._selected_combos(),
            elements=(self.selected_elements if self.sel_only_chk.isChecked() else None),
            aluminum_only=self.al_only_chk.isChecked(),
            alloy=str(self.alloy_combo.currentData() or "6061-T6 (Extrusion)"),
            fy_mpa=self.fy_spin.value(),
            fu_mpa=self.fu_spin.value(),
            fwy_mpa=self.fwy_spin.value(),
            fwu_mpa=self.fwu_spin.value(),
            heat_treated=self.heat_treated_chk.isChecked(),
            e_mpa=self.e_spin.value(),
            use_material_e=self.use_mat_e_chk.isChecked(),
            phi_y=self.phiy_spin.value(),
            phi_u=self.phiu_spin.value(),
            weld_condition=str(self.weld_combo.currentData() or "unwelded"),
            weld_area_ratio=self.weld_ratio_spin.value(),
            net_area_ratio=self.net_ratio_spin.value(),
            ltb_bracing=str(self.ltb_combo.currentData() or "auto_bay"),
            Lu_override_mm=self.lu_spin.value(),
            load_height=str(self.load_ht_combo.currentData() or "centroid"),
            length_mode=str(self.len_combo.currentData() or "auto_bay"),
            L_override_mm=self.l_spin.value(),
            slenderness_limit=float(self.slend_combo.currentData() or 120.0),
        )

    def _run_check(self) -> None:
        cfg = self._build_config()
        try:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            res = run_csa_s6_19_aluminum_check(
                self.project, cfg, static_cache=self.static_cache,
                progress=lambda _s, _t, m: (self.progress_label.setText(m), QApplication.processEvents()))
        except Exception as exc:
            QMessageBox.critical(self, "CSA S6-19 Aluminum Check Failed", str(exc))
            self.progress_label.setText("Aluminum design check failed.")
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.results = res
        self._populate_table(res)
        self.tabs.setCurrentIndex(1)
        self.progress_label.setText(
            f"Checked {len(res.elements)} aluminum element(s) across {len(res.combos_checked)} combo(s). Max D/C = {res.max_dc:.3f}.")
        self.designCompleted.emit(res)

    def _populate_table(self, res: AluminumDesignResults) -> None:
        self.table.setSortingEnabled(False)
        items = sorted(res.elements.values(), key=lambda r: -r.governing.max_dc)
        self.table.setRowCount(len(items))
        for row, r in enumerate(items):
            g = r.governing
            cells = [
                _NumItem(str(r.elem_tag), float(r.elem_tag)),
                QTableWidgetItem(r.section_name),
                QTableWidgetItem(r.sec_props.shape),
                QTableWidgetItem(r.alum_class),
                QTableWidgetItem(g.end),
                QTableWidgetItem(g.combo),
                _NumItem(f"{r.L_bay_mm:.0f}", r.L_bay_mm),
                _NumItem(f"{r.KL_r_max:.1f}", r.KL_r_max),
                _NumItem(f"{g.N_kN:.2f}", g.N_kN),
                _NumItem(f"{g.My_kNm:.2f}", g.My_kNm),
                _NumItem(f"{g.Mz_kNm:.2f}", g.Mz_kNm),
                _NumItem(f"{g.V_eff_kN:.2f}", g.V_eff_kN),
                _NumItem(f"{g.axial_dc:.3f}", g.axial_dc),
                _NumItem(f"{g.bending_dc:.3f}", g.bending_dc),
                _NumItem(f"{g.shear_dc:.3f}", g.shear_dc),
                _NumItem(f"{g.max_dc:.3f}", g.max_dc),
                QTableWidgetItem(g.governing_clause),
                QTableWidgetItem(r.status),
            ]
            fnt = cells[15].font(); fnt.setBold(True)
            cells[15].setForeground(QBrush(dc_color(g.max_dc))); cells[15].setFont(fnt)
            cells[17].setForeground(QBrush(QColor("#16a34a") if r.status == "PASS" else QColor("#dc2626")))
            cells[17].setFont(fnt)
            for c, it in enumerate(cells):
                self.table.setItem(row, c, it)
        self.table.setSortingEnabled(True)
        self.table.resizeColumnsToContents()
        gov = f"Elem {res.max_dc_elem} (D/C = {res.max_dc:.3f})" if res.max_dc_elem is not None else "-"
        self.summary_label.setText(
            f"CSA S6-19 Sec. 17 Aluminum Summary: {len(res.elements)} checked · "
            f"PASS: {res.pass_count} · FAIL: {res.fail_count} · Governing: {gov}")
        self.export_csv_btn.setEnabled(bool(res.elements))
        self.report_btn.setEnabled(False)
        self._apply_table_filter()

    def _open_selected_report(self) -> None:
        tag = self._selected_elem_tag()
        if tag is None or self.results is None or tag not in self.results.elements:
            return
        r = self.results.elements[tag]
        dlg = GenericDesignReportDialog(
            f"CSA S6-19 Aluminum Report — Element {r.elem_tag}",
            format_aluminum_report_html(r, self.results.config),
            f"CSA_S6_19_Aluminum_Elem_{r.elem_tag}.html", self)
        dlg.exec()


# --------------------------------------------------------------------------- #
# 2. CSA S6-19 Section 8 Reinforced Concrete Design Dialog
# --------------------------------------------------------------------------- #
class ConcreteDesignDialog(_BaseCodeDesignDialog):
    """CSA S6-19 Section 8 Reinforced Concrete Beam & Column Design Check Dialog."""

    COLUMNS = [
        "Elem", "Section", "Role", "ρ (%)", "End", "Governing Combo",
        "L_bay (mm)", "Pf (kN)", "My,des (kN·m)", "Mz,des (kN·m)",
        "Vf (kN)", "Axial D/C", "Flex/PMM D/C", "Shear D/C", "Max D/C",
        "Clause", "Status",
    ]
    DC_COL_INDEX = 14
    STATUS_COL_INDEX = 16
    CODE_TITLE = "CSA S6-19 Sec. 8 Concrete"
    CSV_DEFAULT = "CSA_S6_19_Concrete_Design.csv"

    def __init__(self, project: Project,
                 static_cache: Optional[Dict[str, opsgen.StaticResults]] = None,
                 selected_elements: Optional[List[int]] = None,
                 parent=None) -> None:
        super().__init__("CSA S6-19 Section 8 — Reinforced Concrete Design Check",
                         project, static_cache, selected_elements, parent)

    def _populate_params_form(self, r_lay: QVBoxLayout) -> None:
        form = QFormLayout()
        form.setVerticalSpacing(4)

        self.fc_spin = spin(35.0, 15.0, 85.0, 1, 5.0, "MPa")
        self.use_mat_fc_chk = QCheckBox("Use material f'c when defined")
        self.use_mat_fc_chk.setChecked(True)
        self.fy_spin = spin(400.0, 200.0, 600.0, 1, 20.0, "MPa")
        self.fyt_spin = spin(400.0, 200.0, 600.0, 1, 20.0, "MPa")
        self.phic_spin = spin(0.75, 0.50, 1.00, 2, 0.05)
        self.phis_spin = spin(0.90, 0.50, 1.00, 2, 0.05)
        self.dens_combo = QComboBox()
        self.dens_combo.addItem("Normal density (fcr = 0.40√f'c)", "normal")
        self.dens_combo.addItem("Semi-low density (0.34√f'c)", "semi_low")
        self.dens_combo.addItem("Low density (0.30√f'c)", "low")

        self.role_combo = QComboBox()
        self.role_combo.addItem("Auto (Beam vs Column)", "auto")
        self.role_combo.addItem("Column (3D P-M-M Interaction)", "column")
        self.role_combo.addItem("Beam (Flexure + Shear)", "beam")

        self.cover_spin = spin(40.0, 10.0, 150.0, 1, 5.0, "mm")
        self.beam_nbot = int_spin(4, 1, 40)
        self.beam_dbbot = spin(25.0, 10.0, 56.4, 1, 5.0, "mm")
        self.beam_ntop = int_spin(2, 0, 40)
        self.beam_dbtop = spin(20.0, 10.0, 56.4, 1, 5.0, "mm")

        self.col_nx = int_spin(4, 2, 30)
        self.col_ny = int_spin(4, 2, 30)
        self.col_nbars = int_spin(12, 6, 80)
        self.col_db = spin(25.0, 15.0, 56.4, 1, 5.0, "mm")
        self.conf_combo = QComboBox()
        self.conf_combo.addItem("Tied (Pr,max = 0.75 Po — Cl. 8.8.5.6)", "tied")
        self.conf_combo.addItem("Spiral (Pr,max = 0.80 Po — Cl. 8.8.5.6)", "spiral")

        self.dbt_spin = spin(10.0, 6.0, 30.0, 1, 2.0, "mm")
        self.s_spin = spin(150.0, 25.0, 600.0, 1, 25.0, "mm")
        self.nlegs_z = int_spin(2, 1, 12)
        self.nlegs_y = int_spin(2, 1, 12)
        self.shear_combo = QComboBox()
        self.shear_combo.addItem("General Method (Cl. 8.9.3.7/8 — MCFT)", "general")
        self.shear_combo.addItem("Simplified Method (Cl. 8.9.3.6)", "simplified")

        self.frame_combo = QComboBox()
        self.frame_combo.addItem("Braced against sway", "braced")
        self.frame_combo.addItem("Unbraced / Sway", "unbraced")
        self.imp_chk = QCheckBox("Include geometric imperfection ei,max (Cl. 8.8.5.4)")
        self.imp_chk.setChecked(True)
        self.amp_chk = QCheckBox("Amplify moments when slender (λ > λ_lim)")
        self.amp_chk.setChecked(True)
        self.conc_only_chk = QCheckBox("Concrete members only (Concrete02 or E ~ 18–50 GPa)")
        self.conc_only_chk.setChecked(True)
        self.sel_only_chk = QCheckBox("Check selected elements only")

        def _pair(a, b):
            w = QWidget(); h = QHBoxLayout(w); h.setContentsMargins(0, 0, 0, 0)
            h.addWidget(a); h.addWidget(b); return w

        form.addRow("Concrete f'c", self.fc_spin)
        form.addRow("", self.use_mat_fc_chk)
        form.addRow("Rebar fy / fyt", _pair(self.fy_spin, self.fyt_spin))
        form.addRow("φc / φs (Table 8.1)", _pair(self.phic_spin, self.phis_spin))
        form.addRow("Concrete density", self.dens_combo)
        form.addRow("Member role", self.role_combo)
        form.addRow("Clear cover", self.cover_spin)
        form.addRow("Beam bottom (n × db)", _pair(self.beam_nbot, self.beam_dbbot))
        form.addRow("Beam top (n × db)", _pair(self.beam_ntop, self.beam_dbtop))
        form.addRow("Column rect (nx × ny)", _pair(self.col_nx, self.col_ny))
        form.addRow("Column circ bars / db", _pair(self.col_nbars, self.col_db))
        form.addRow("Column confinement", self.conf_combo)
        form.addRow("Stirrup/Tie dbt / s", _pair(self.dbt_spin, self.s_spin))
        form.addRow("Shear legs (z / y)", _pair(self.nlegs_z, self.nlegs_y))
        form.addRow("Shear method", self.shear_combo)
        form.addRow("Frame sway", self.frame_combo)
        r_lay.addLayout(form)
        r_lay.addWidget(self.imp_chk)
        r_lay.addWidget(self.amp_chk)
        r_lay.addWidget(self.conc_only_chk)
        r_lay.addWidget(self.sel_only_chk)

    def _build_config(self) -> ConcreteDesignConfig:
        return ConcreteDesignConfig(
            combos=self._selected_combos(),
            elements=(self.selected_elements if self.sel_only_chk.isChecked() else None),
            concrete_only=self.conc_only_chk.isChecked(),
            fc_mpa=self.fc_spin.value(),
            use_material_fc=self.use_mat_fc_chk.isChecked(),
            fy_mpa=self.fy_spin.value(),
            fyt_mpa=self.fyt_spin.value(),
            phi_c=self.phic_spin.value(),
            phi_s=self.phis_spin.value(),
            density_class=str(self.dens_combo.currentData() or "normal"),
            member_type=str(self.role_combo.currentData() or "auto"),
            cover_mm=self.cover_spin.value(),
            beam_n_bot=self.beam_nbot.value(),
            beam_db_bot=self.beam_dbbot.value(),
            beam_n_top=self.beam_ntop.value(),
            beam_db_top=self.beam_dbtop.value(),
            col_nx=self.col_nx.value(),
            col_ny=self.col_ny.value(),
            col_n_bars=self.col_nbars.value(),
            col_db=self.col_db.value(),
            confinement_type=str(self.conf_combo.currentData() or "tied"),
            dbt_mm=self.dbt_spin.value(),
            s_mm=self.s_spin.value(),
            n_legs_z=self.nlegs_z.value(),
            n_legs_y=self.nlegs_y.value(),
            shear_method=str(self.shear_combo.currentData() or "general"),
            frame_type=str(self.frame_combo.currentData() or "braced"),
            include_imperfection=self.imp_chk.isChecked(),
            amplify_slender=self.amp_chk.isChecked(),
        )

    def _run_check(self) -> None:
        cfg = self._build_config()
        try:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            res = run_csa_s6_19_concrete_check(
                self.project, cfg, static_cache=self.static_cache,
                progress=lambda _s, _t, m: (self.progress_label.setText(m), QApplication.processEvents()))
        except Exception as exc:
            QMessageBox.critical(self, "CSA S6-19 Concrete Check Failed", str(exc))
            self.progress_label.setText("Concrete design check failed.")
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.results = res
        self._populate_table(res)
        self.tabs.setCurrentIndex(1)
        self.progress_label.setText(
            f"Checked {len(res.elements)} RC element(s) across {len(res.combos_checked)} combo(s). Max D/C = {res.max_dc:.3f}.")
        self.designCompleted.emit(res)

    def _populate_table(self, res: ConcreteDesignResults) -> None:
        self.table.setSortingEnabled(False)
        items = sorted(res.elements.values(), key=lambda r: -r.governing.max_dc)
        self.table.setRowCount(len(items))
        for row, r in enumerate(items):
            g = r.governing
            cells = [
                _NumItem(str(r.elem_tag), float(r.elem_tag)),
                QTableWidgetItem(r.section_name),
                QTableWidgetItem(r.member_role),
                _NumItem(f"{r.rho_long * 100:.2f}", r.rho_long * 100),
                QTableWidgetItem(g.end),
                QTableWidgetItem(g.combo),
                _NumItem(f"{r.L_bay_mm:.0f}", r.L_bay_mm),
                _NumItem(f"{g.Pf_kN:.2f}", g.Pf_kN),
                _NumItem(f"{g.My_design_kNm:.2f}", g.My_design_kNm),
                _NumItem(f"{g.Mz_design_kNm:.2f}", g.Mz_design_kNm),
                _NumItem(f"{g.shear_z.Vf_kN:.2f}", g.shear_z.Vf_kN),
                _NumItem(f"{g.axial_dc:.3f}", g.axial_dc),
                _NumItem(f"{g.flexure_pmm_dc:.3f}", g.flexure_pmm_dc),
                _NumItem(f"{g.shear_dc:.3f}", g.shear_dc),
                _NumItem(f"{g.max_dc:.3f}", g.max_dc),
                QTableWidgetItem(g.governing_clause),
                QTableWidgetItem(r.status),
            ]
            fnt = cells[14].font(); fnt.setBold(True)
            cells[14].setForeground(QBrush(dc_color(g.max_dc))); cells[14].setFont(fnt)
            cells[16].setForeground(QBrush(QColor("#16a34a") if r.status == "PASS" else QColor("#dc2626")))
            cells[16].setFont(fnt)
            for c, it in enumerate(cells):
                self.table.setItem(row, c, it)
        self.table.setSortingEnabled(True)
        self.table.resizeColumnsToContents()
        gov = f"Elem {res.max_dc_elem} (D/C = {res.max_dc:.3f})" if res.max_dc_elem is not None else "-"
        self.summary_label.setText(
            f"CSA S6-19 Sec. 8 Concrete Summary: {len(res.elements)} checked · "
            f"PASS: {res.pass_count} · FAIL: {res.fail_count} · Governing: {gov}")
        self.export_csv_btn.setEnabled(bool(res.elements))
        self.report_btn.setEnabled(False)
        self._apply_table_filter()

    def _open_selected_report(self) -> None:
        tag = self._selected_elem_tag()
        if tag is None or self.results is None or tag not in self.results.elements:
            return
        r = self.results.elements[tag]
        dlg = GenericDesignReportDialog(
            f"CSA S6-19 Concrete Report — Element {r.elem_tag}",
            format_concrete_report_html(r, self.results.config),
            f"CSA_S6_19_Concrete_Elem_{r.elem_tag}.html", self)
        dlg.exec()


# --------------------------------------------------------------------------- #
# 3. CSA S6-19 Section 9 Timber Design Dialog
# --------------------------------------------------------------------------- #
class TimberDesignDialog(_BaseCodeDesignDialog):
    """CSA S6-19 Section 9 Wood / Timber Design Check Dialog."""

    COLUMNS = [
        "Elem", "Section", "Timber Grade", "End", "Governing Combo",
        "KD", "Cc_max", "N (kN)", "My (kN·m)", "Vf (kN)",
        "Axial D/C", "Bend D/C", "Shear D/C", "Bearing D/C", "Max D/C",
        "Clause", "Status",
    ]
    DC_COL_INDEX = 14
    STATUS_COL_INDEX = 16
    CODE_TITLE = "CSA S6-19 Sec. 9 Timber"
    CSV_DEFAULT = "CSA_S6_19_Timber_Design.csv"

    def __init__(self, project: Project,
                 static_cache: Optional[Dict[str, opsgen.StaticResults]] = None,
                 selected_elements: Optional[List[int]] = None,
                 parent=None) -> None:
        super().__init__("CSA S6-19 Section 9 — Timber Design Check",
                         project, static_cache, selected_elements, parent)

    def _populate_params_form(self, r_lay: QVBoxLayout) -> None:
        form = QFormLayout()
        form.setVerticalSpacing(4)

        self.use_mat_chk = QCheckBox("Use Timber material strengths when assigned")
        self.use_mat_chk.setChecked(True)

        self.preset_combo = QComboBox()
        for lbl, sp in list_timber_presets():
            self.preset_combo.addItem(lbl, sp)
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)

        self.fb_spin = spin(15.8, 0.5, 100.0, 2, 0.5, "MPa")
        self.fv_spin = spin(1.5, 0.1, 20.0, 2, 0.1, "MPa")
        self.fc_spin = spin(11.0, 0.5, 100.0, 2, 0.5, "MPa")
        self.fcp_spin = spin(7.0, 0.5, 50.0, 2, 0.5, "MPa")
        self.ft_spin = spin(7.0, 0.5, 100.0, 2, 0.5, "MPa")
        self.e50_spin = spin(12000.0, 1000.0, 30000.0, 0, 500.0, "MPa")
        self.e05_spin = spin(8000.0, 1000.0, 25000.0, 0, 500.0, "MPa")

        self.svc_combo = QComboBox()
        self.svc_combo.addItem("Wet service (default — Cl. 9.5.5)", "wet")
        self.svc_combo.addItem("Semi-wet service (Glulam Table 9.3)", "semi-wet")
        self.svc_combo.addItem("Dry service (KS = 1.00)", "dry")

        self.treat_combo = QComboBox()
        self.treat_combo.addItem("Untreated / Preservative unincised (KT = 1.00)", "untreated")
        self.treat_combo.addItem("Preservative-treated incised ≤ 89 mm (Table 9.6)", "incised")

        self.kd_combo = QComboBox()
        self.kd_combo.addItem("Auto from combo cases (0.65 / 1.00 / 1.15)", "auto")
        self.kd_combo.addItem("Fixed 1.00 (Standard)", "1.00")
        self.kd_combo.addItem("Fixed 0.65 (Permanent / Dead only)", "0.65")
        self.kd_combo.addItem("Fixed 1.15 (Wind / Seismic)", "1.15")

        self.n_share = int_spin(1, 1, 25)
        self.lat_combo = QComboBox()
        self.lat_combo.addItem("Auto bay (Cl. 9.6.3)", "auto_bay")
        self.lat_combo.addItem("Continuous lateral support (KL = 1.0)", "continuous")
        self.lat_combo.addItem("Fixed Lu override", "override")
        self.lu_spin = spin(3000.0, 10.0, 50000.0, 1, 200.0, "mm")
        self.lu_spin.setEnabled(False)
        self.lat_combo.currentIndexChanged.connect(
            lambda: self.lu_spin.setEnabled(self.lat_combo.currentData() == "override"))

        self.frame_combo = QComboBox()
        self.frame_combo.addItem("Braced against side-sway", "braced")
        self.frame_combo.addItem("Unbraced / Side-sway", "unbraced")

        self.check_brg_chk = QCheckBox("Check bearing / compression at angle to grain (Cl. 9.10)")
        self.check_brg_chk.setChecked(True)
        self.brg_len_spin = spin(150.0, 15.0, 2000.0, 1, 25.0, "mm")
        self.brg_ang_spin = spin(90.0, 0.0, 90.0, 1, 5.0, "°")
        self.brg_end_chk = QCheckBox("Bearing within 75 mm of member end (KZcp = 1.0)")
        self.brg_end_chk.setChecked(True)

        self.timber_only_chk = QCheckBox("Timber members only (Timber kind or E ~ 3–20 GPa)")
        self.timber_only_chk.setChecked(True)
        self.sel_only_chk = QCheckBox("Check selected elements only")

        def _pair(a, b):
            w = QWidget(); h = QHBoxLayout(w); h.setContentsMargins(0, 0, 0, 0)
            h.addWidget(a); h.addWidget(b); return w

        form.addRow("", self.use_mat_chk)
        form.addRow("Fallback Preset (Tables 9.16–9.20)", self.preset_combo)
        form.addRow("fb / fv", _pair(self.fb_spin, self.fv_spin))
        form.addRow("fc (∥) / fcp (⊥)", _pair(self.fc_spin, self.fcp_spin))
        form.addRow("ft (∥)", self.ft_spin)
        form.addRow("E50 / E05", _pair(self.e50_spin, self.e05_spin))
        form.addRow("Service condition", self.svc_combo)
        form.addRow("Treatment", self.treat_combo)
        form.addRow("Load duration KD", self.kd_combo)
        form.addRow("Load-sharing members n", self.n_share)
        form.addRow("Lateral support (KL)", self.lat_combo)
        form.addRow("Fixed Lu override", self.lu_spin)
        form.addRow("Frame sway", self.frame_combo)
        form.addRow("Bearing length / angle θ", _pair(self.brg_len_spin, self.brg_ang_spin))
        r_lay.addLayout(form)
        r_lay.addWidget(self.check_brg_chk)
        r_lay.addWidget(self.brg_end_chk)
        r_lay.addWidget(self.timber_only_chk)
        r_lay.addWidget(self.sel_only_chk)
        # Initialize fallback to Douglas Fir-Larch No. 1 Beam & Stringer
        for i in range(self.preset_combo.count()):
            sp = self.preset_combo.itemData(i)
            if sp and sp.category == "Beam and Stringer" and sp.species == "Douglas Fir-Larch" and sp.grade == "No. 1":
                self.preset_combo.setCurrentIndex(i)
                break

    def _on_preset_changed(self) -> None:
        sp = self.preset_combo.currentData()
        if sp is None:
            return
        self.fb_spin.setValue(sp.fb)
        self.fv_spin.setValue(sp.fv)
        self.fc_spin.setValue(sp.fc)
        self.fcp_spin.setValue(sp.fcp)
        self.ft_spin.setValue(sp.ft)
        self.e50_spin.setValue(sp.E50)
        self.e05_spin.setValue(sp.E05)

    def _build_config(self) -> TimberDesignConfig:
        sp = self.preset_combo.currentData()
        kd_d = str(self.kd_combo.currentData() or "auto")
        kd_mode = "auto" if kd_d == "auto" else "fixed"
        kd_val = 1.0 if kd_d == "auto" else float(kd_d)
        return TimberDesignConfig(
            combos=self._selected_combos(),
            elements=(self.selected_elements if self.sel_only_chk.isChecked() else None),
            timber_only=self.timber_only_chk.isChecked(),
            use_material_props=self.use_mat_chk.isChecked(),
            timber_type=sp.timber_type if sp else "Sawn Lumber",
            timber_category=sp.category if sp else "Beam and Stringer",
            timber_species=sp.species if sp else "Douglas Fir-Larch",
            timber_grade=sp.grade if sp else "No. 1",
            fb_mpa=self.fb_spin.value(),
            fb_neg_mpa=sp.fb_neg if sp else self.fb_spin.value(),
            fv_mpa=self.fv_spin.value(),
            fc_mpa=self.fc_spin.value(),
            fcp_mpa=self.fcp_spin.value(),
            ft_mpa=self.ft_spin.value(),
            ftn_mpa=sp.ftn if sp else self.ft_spin.value(),
            E50_mpa=self.e50_spin.value(),
            E05_mpa=self.e05_spin.value(),
            service_condition=str(self.svc_combo.currentData() or "wet"),
            treatment=str(self.treat_combo.currentData() or "untreated"),
            kd_mode=kd_mode,
            kd_value=kd_val,
            n_load_sharing=self.n_share.value(),
            lateral_support=str(self.lat_combo.currentData() or "auto_bay"),
            Lu_override_mm=self.lu_spin.value(),
            frame_type=str(self.frame_combo.currentData() or "braced"),
            check_bearing=self.check_brg_chk.isChecked(),
            bearing_length_mm=self.brg_len_spin.value(),
            bearing_angle_deg=self.brg_ang_spin.value(),
            bearing_near_end=self.brg_end_chk.isChecked(),
        )

    def _run_check(self) -> None:
        cfg = self._build_config()
        try:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            res = run_csa_s6_19_timber_check(
                self.project, cfg, static_cache=self.static_cache,
                progress=lambda _s, _t, m: (self.progress_label.setText(m), QApplication.processEvents()))
        except Exception as exc:
            QMessageBox.critical(self, "CSA S6-19 Timber Check Failed", str(exc))
            self.progress_label.setText("Timber design check failed.")
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.results = res
        self._populate_table(res)
        self.tabs.setCurrentIndex(1)
        self.progress_label.setText(
            f"Checked {len(res.elements)} timber element(s) across {len(res.combos_checked)} combo(s). Max D/C = {res.max_dc:.3f}.")
        self.designCompleted.emit(res)

    def _populate_table(self, res: TimberDesignResults) -> None:
        self.table.setSortingEnabled(False)
        items = sorted(res.elements.values(), key=lambda r: -r.governing.max_dc)
        self.table.setRowCount(len(items))
        for row, r in enumerate(items):
            g = r.governing
            cells = [
                _NumItem(str(r.elem_tag), float(r.elem_tag)),
                QTableWidgetItem(r.section_name),
                QTableWidgetItem(r.species_grade),
                QTableWidgetItem(g.end),
                QTableWidgetItem(g.combo),
                _NumItem(f"{g.KD:.2f}", g.KD),
                _NumItem(f"{r.Cc_max:.1f}", r.Cc_max),
                _NumItem(f"{g.N_kN:.2f}", g.N_kN),
                _NumItem(f"{g.My_kNm:.2f}", g.My_kNm),
                _NumItem(f"{g.Vf_eff_kN:.2f}", g.Vf_eff_kN),
                _NumItem(f"{g.axial_dc:.3f}", g.axial_dc),
                _NumItem(f"{g.bending_dc:.3f}", g.bending_dc),
                _NumItem(f"{g.shear_dc:.3f}", g.shear_dc),
                _NumItem(f"{g.bearing_dc:.3f}", g.bearing_dc),
                _NumItem(f"{g.max_dc:.3f}", g.max_dc),
                QTableWidgetItem(g.governing_clause),
                QTableWidgetItem(r.status),
            ]
            fnt = cells[14].font(); fnt.setBold(True)
            cells[14].setForeground(QBrush(dc_color(g.max_dc))); cells[14].setFont(fnt)
            cells[16].setForeground(QBrush(QColor("#16a34a") if r.status == "PASS" else QColor("#dc2626")))
            cells[16].setFont(fnt)
            for c, it in enumerate(cells):
                self.table.setItem(row, c, it)
        self.table.setSortingEnabled(True)
        self.table.resizeColumnsToContents()
        gov = f"Elem {res.max_dc_elem} (D/C = {res.max_dc:.3f})" if res.max_dc_elem is not None else "-"
        self.summary_label.setText(
            f"CSA S6-19 Sec. 9 Timber Summary: {len(res.elements)} checked · "
            f"PASS: {res.pass_count} · FAIL: {res.fail_count} · Governing: {gov}")
        self.export_csv_btn.setEnabled(bool(res.elements))
        self.report_btn.setEnabled(False)
        self._apply_table_filter()

    def _open_selected_report(self) -> None:
        tag = self._selected_elem_tag()
        if tag is None or self.results is None or tag not in self.results.elements:
            return
        r = self.results.elements[tag]
        dlg = GenericDesignReportDialog(
            f"CSA S6-19 Timber Report — Element {r.elem_tag}",
            format_timber_report_html(r, self.results.config),
            f"CSA_S6_19_Timber_Elem_{r.elem_tag}.html", self)
        dlg.exec()
