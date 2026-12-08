"""CSA S6-19 Steel Design Check dialog, D/C table, and element report viewer."""

from __future__ import annotations

import csv
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog,
    QFileDialog, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QScrollArea, QTableWidget, QTableWidgetItem,
    QTabWidget, QTextBrowser, QVBoxLayout, QWidget,
)

from . import opsgen, theme
from .dialogs import BaseDialog, hint, spin
from .model import Project
from .steel_design import (
    DesignConfig, ElementDesignResult, SignPoleComboSpec, SteelDesignResults,
    detect_s6_19_cases, format_element_report_html,
    generate_s6_19_sign_pole_combos, run_csa_s6_19_check,
)
from .viewport import dc_color


class _NumItem(QTableWidgetItem):
    """Table item that sorts numerically by UserRole while displaying formatted text."""

    def __init__(self, text: str, value: float) -> None:
        super().__init__(text)
        self.setData(Qt.UserRole, float(value))
        self.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

    def __lt__(self, other: QTableWidgetItem) -> bool:
        a = self.data(Qt.UserRole)
        b = other.data(Qt.UserRole)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return float(a) < float(b)
        return super().__lt__(other)


class ElementDesignReportDialog(QDialog):
    """Formatted CSA S6-19 per-element design calculation report viewer."""

    def __init__(self, result: ElementDesignResult,
                 config: Optional[DesignConfig] = None,
                 parent=None) -> None:
        super().__init__(parent)
        self.result = result
        self.config = config
        self.setWindowTitle(
            f"CSA S6-19 Design Report — Element {result.elem_tag} "
            f"({result.section_name})")
        screen = (parent.screen() if parent is not None else None) or QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            self.resize(min(840, max(560, avail.width() - 60)),
                        min(680, max(440, avail.height() - 80)))
        else:
            self.resize(840, 660)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)

        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(False)
        self._html = format_element_report_html(result, config)
        self.browser.setHtml(self._html)
        lay.addWidget(self.browser, 1)

        bar = QHBoxLayout()
        export_btn = QPushButton("Export HTML…")
        export_btn.clicked.connect(self._export_html)
        copy_btn = QPushButton("Copy Text")
        copy_btn.clicked.connect(self._copy_text)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        bar.addStretch(1)
        bar.addWidget(export_btn)
        bar.addWidget(copy_btn)
        bar.addWidget(close_btn)
        lay.addLayout(bar)

    def _export_html(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Design Report",
            f"CSA_S6_19_Elem_{self.result.elem_tag}.html",
            "HTML files (*.html);;All files (*)")
        if not path:
            return
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(self._html)

    def _copy_text(self) -> None:
        QApplication.clipboard().setText(self.browser.toPlainText())


class SteelDesignDialog(BaseDialog):
    """CSA S6-19 Steel Member Design Check, Load Combination Generator & D/C Table."""

    combosGenerated = Signal(int)
    designCompleted = Signal(object)
    viewportDisplayChanged = Signal(bool, bool)
    elementHighlighted = Signal(int)

    COLUMNS = [
        "Elem", "Section", "Shape", "Class", "End", "Governing Combo",
        "L_bay (mm)", "KL/r", "N (kN)", "My (kN·m)", "Mz (kN·m)",
        "V (kN)", "Axial D/C", "Bend D/C", "Shear D/C", "Max D/C",
        "Clause", "Status",
    ]

    def __init__(self, project: Project,
                 static_cache: Optional[Dict[str, opsgen.StaticResults]] = None,
                 selected_elements: Optional[List[int]] = None,
                 model_locked: bool = False,
                 parent=None) -> None:
        super().__init__("CSA S6-19 Steel Member Design Check", parent, 820)
        self.setModal(False)
        self.project = project
        self.static_cache = static_cache if static_cache is not None else {}
        self.selected_elements = list(selected_elements or [])
        self.model_locked = bool(model_locked)
        self.results: Optional[SteelDesignResults] = None
        self._fitted_once = False
        self.setMinimumSize(780, 480)
        self.body.setContentsMargins(10, 8, 10, 8)
        self.body.setSpacing(6)

        self.tabs = QTabWidget()
        self.body.addWidget(self.tabs, 1)

        self._build_setup_tab()
        self._build_results_tab()

        footer = QHBoxLayout()
        self.progress_label = QLabel("Ready. Configure combinations and parameters, then run the check.")
        self.progress_label.setStyleSheet(f"color:{theme.MUTED};")
        footer.addWidget(self.progress_label, 1)
        self.clear_vp_btn = QPushButton("Clear Viewport D/C")
        self.clear_vp_btn.clicked.connect(
            lambda: self.viewportDisplayChanged.emit(False, False))
        self.run_btn = QPushButton("Run CSA S6-19 Check")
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
        max_w = max(780, avail.width() - 48)
        max_h = max(480, avail.height() - 64)
        w = min(1080, max_w)
        h = min(660, max_h)
        self.resize(w, h)
        cx = avail.left() + max(0, (avail.width() - w) // 2)
        cy = avail.top() + max(0, (avail.height() - h) // 2)
        self.move(cx, cy)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._fitted_once:
            self._fitted_once = True
            self._fit_to_screen()

    # ------------------------------------------------------------------ UI
    def _build_setup_tab(self) -> None:
        page = QWidget()
        lay = QHBoxLayout(page)
        lay.setContentsMargins(8, 8, 8, 8)

        # Left column: Load combination generator + combo selection
        left = QVBoxLayout()

        gen_box = QGroupBox("CSA S6-19 Sign Pole Load Combination Generator")
        g_lay = QVBoxLayout(gen_box)
        g_lay.setContentsMargins(8, 8, 8, 8)
        g_lay.setSpacing(5)
        g_form = QFormLayout()
        g_form.setVerticalSpacing(4)
        self.steel_dead_edit = QLineEdit()
        self.steel_dead_edit.setPlaceholderText("Comma-separated, e.g. DL")
        self.other_dead_edit = QLineEdit()
        self.other_dead_edit.setPlaceholderText("e.g. DL_CONC, D_SIGN, D_RAIL")
        self.dry_wind_edit = QLineEdit()
        self.dry_wind_edit.setPlaceholderText("N, T, X e.g. W00N, W00T, W00X")
        self.ice1_edit = QLineEdit()
        self.ice1_edit.setPlaceholderText("Tag, Ice, WN, WT, WX e.g. 15, ICE15, W15N, W15T, W15X")
        self.ice2_edit = QLineEdit()
        self.ice2_edit.setPlaceholderText("Tag, Ice, WN, WT, WX e.g. 31, ICE31, W31N, W31T, W31X")
        g_form.addRow("Steel Dead (1.10 / 0.95)", self.steel_dead_edit)
        g_form.addRow("Other Dead (1.20 / 0.90)", self.other_dead_edit)
        g_form.addRow("Dry Wind (N, T, X)", self.dry_wind_edit)
        g_form.addRow("Ice Profile 1", self.ice1_edit)
        g_form.addRow("Ice Profile 2", self.ice2_edit)
        g_lay.addLayout(g_form)

        gen_opts = QHBoxLayout()
        self.include_sls_chk = QCheckBox("Include SLS combos")
        self.include_sls_chk.setChecked(True)
        self.replace_combos_chk = QCheckBox("Replace matching names")
        self.replace_combos_chk.setChecked(True)
        self.gen_btn = QPushButton("Generate CSA S6-19 Combos")
        self.gen_btn.clicked.connect(self._generate_combos)
        gen_opts.addWidget(self.include_sls_chk)
        gen_opts.addWidget(self.replace_combos_chk)
        gen_opts.addStretch(1)
        gen_opts.addWidget(self.gen_btn)
        g_lay.addLayout(gen_opts)
        g_lay.addWidget(hint(
            "Generates CSA S6-19 Table 3.3 permanent branches × Annex A3.2 wind/ice patterns "
            "(±1.0N±0.2T, ±0.6N±0.3T, ±1.0X) as load combinations."))
        left.addWidget(gen_box)

        combo_box = QGroupBox("Load Combinations to Check")
        c_lay = QVBoxLayout(combo_box)
        c_bar = QHBoxLayout()
        btn_uls = QPushButton("Select ULS")
        btn_uls.clicked.connect(self._select_uls_combos)
        btn_all = QPushButton("Select All")
        btn_all.clicked.connect(lambda: self._set_all_combos(True))
        btn_none = QPushButton("Clear")
        btn_none.clicked.connect(lambda: self._set_all_combos(False))
        self.combo_count_lbl = QLabel("0 selected")
        self.combo_count_lbl.setStyleSheet(f"color:{theme.MUTED};")
        c_bar.addWidget(btn_uls)
        c_bar.addWidget(btn_all)
        c_bar.addWidget(btn_none)
        c_bar.addStretch(1)
        c_bar.addWidget(self.combo_count_lbl)
        c_lay.addLayout(c_bar)

        self.combo_list = QListWidget()
        self.combo_list.setMinimumHeight(90)
        self.combo_list.itemChanged.connect(self._update_combo_count)
        c_lay.addWidget(self.combo_list, 1)
        left.addWidget(combo_box, 1)
        lay.addLayout(left, 3)

        # Right column: Design parameters inside a scroll area so dialog always fits screen
        right_box = QGroupBox("CSA S6-19 Design Parameters")
        right_outer = QVBoxLayout(right_box)
        right_outer.setContentsMargins(4, 6, 4, 6)
        right_scroll = QScrollArea()
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QFrame.NoFrame)
        right_inner = QWidget()
        r_lay = QVBoxLayout(right_inner)
        r_lay.setContentsMargins(6, 4, 6, 4)
        r_lay.setSpacing(4)
        form = QFormLayout()
        form.setVerticalSpacing(4)

        self.fy_spin = spin(300.0, 50.0, 1200.0, 1, 10.0, " MPa")
        self.use_mat_fy_chk = QCheckBox("Use material Fy when defined")
        self.use_mat_fy_chk.setChecked(False)
        self.e_spin = spin(200000.0, 1000.0, 500000.0, 0, 5000.0, " MPa")
        self.use_mat_e_chk = QCheckBox("Use material E (fallback above)")
        self.use_mat_e_chk.setChecked(True)
        self.phis_spin = spin(0.95, 0.50, 1.00, 2, 0.05)
        self.phic_spin = spin(0.90, 0.50, 1.00, 2, 0.05)

        self.n_combo = QComboBox()
        self.n_combo.addItem("1.34 (CSA S6-19 / Class C)", 1.34)
        self.n_combo.addItem("2.24 (Class H / Stress-relieved)", 2.24)
        self.n_combo.addItem("Auto (2.24 Class H / 1.34 other)", 0.0)
        self.n_combo.addItem("0.98 (Heavy Groups 4 & 5)", 0.98)

        self.member_type_combo = QComboBox()
        self.member_type_combo.addItem("Auto (Beam / Column / Brace)", "auto")
        self.member_type_combo.addItem("Column (Compression + Bending)", "column")
        self.member_type_combo.addItem("Beam (Flexural + LTB)", "beam")
        self.member_type_combo.addItem("Brace (Axial / Truss)", "brace")

        self.frame_type_combo = QComboBox()
        self.frame_type_combo.addItem("Braced frame", "braced")
        self.frame_type_combo.addItem("Unbraced frame (1st-order)", "unbraced_first_order")
        self.frame_type_combo.addItem("Unbraced frame (2nd-order P-Δ)", "unbraced_second_order")

        self.omega1_combo = QComboBox()
        self.omega1_combo.addItem("1.00 (Conservative / Uniform)", "fixed")
        self.omega1_combo.addItem("Auto from end moments (0.6 - 0.4κ)", "auto")

        self.omega2_combo = QComboBox()
        self.omega2_combo.addItem("Auto from moment diagram", "auto")
        self.omega2_combo.addItem("1.00 (Uniform moment)", "fixed")

        self.ltb_bracing_combo = QComboBox()
        self.ltb_bracing_combo.addItem("Auto bay (Lu = L_bay)", "auto_bay")
        self.ltb_bracing_combo.addItem("Continuous lateral support (no LTB)", "continuous")
        self.ltb_bracing_combo.addItem("Fixed Lu override", "override")
        self.lu_override_spin = spin(3000.0, 10.0, 100000.0, 1, 200.0, " mm")
        self.lu_override_spin.setEnabled(False)
        self.ltb_bracing_combo.currentIndexChanged.connect(
            lambda: self.lu_override_spin.setEnabled(
                self.ltb_bracing_combo.currentData() == "override"))

        self.length_mode_combo = QComboBox()
        self.length_mode_combo.addItem("Auto collinear bays (recommended)", "auto_bay")
        self.length_mode_combo.addItem("Individual element length", "element")
        self.length_mode_combo.addItem("Fixed override L", "override")
        self.l_override_spin = spin(1800.0, 10.0, 100000.0, 1, 100.0, " mm")
        self.l_override_spin.setEnabled(False)
        self.length_mode_combo.currentIndexChanged.connect(
            lambda: self.l_override_spin.setEnabled(
                self.length_mode_combo.currentData() == "override"))

        self.k_mode_combo = QComboBox()
        self.k_mode_combo.addItem("Auto (1.0 braced bay / 2.0 free tip)", "auto")
        self.k_mode_combo.addItem("Fixed Ky, Kz override", "fixed")
        self.ky_spin = spin(1.0, 0.3, 5.0, 2, 0.1)
        self.kz_spin = spin(1.0, 0.3, 5.0, 2, 0.1)
        self.ky_spin.setEnabled(False)
        self.kz_spin.setEnabled(False)
        self.k_mode_combo.currentIndexChanged.connect(self._sync_k_mode)

        self.slender_combo = QComboBox()
        self.slender_combo.addItem("120 (Main compression member)", 120.0)
        self.slender_combo.addItem("160 (Secondary / bracing)", 160.0)
        self.slender_combo.addItem("200 (Tension / general)", 200.0)

        self.steel_only_chk = QCheckBox("Steel members only (E ≥ 150 GPa, A > 10 mm²)")
        self.steel_only_chk.setChecked(True)
        self.selected_only_chk = QCheckBox("Check selected elements only")
        self.selected_only_chk.setChecked(False)
        self.infer_dodec_chk = QCheckBox(
            "Infer isotropic User sections as Hollow Dodecagon")
        self.infer_dodec_chk.setChecked(True)

        form.addRow("Yield strength Fy", self.fy_spin)
        form.addRow("", self.use_mat_fy_chk)
        form.addRow("Elastic modulus E", self.e_spin)
        form.addRow("", self.use_mat_e_chk)
        form.addRow("φs (tension / bending / shear)", self.phis_spin)
        form.addRow("φc (compression)", self.phic_spin)
        form.addRow("Member type", self.member_type_combo)
        form.addRow("Frame type", self.frame_type_combo)
        form.addRow("Buckling parameter n", self.n_combo)
        form.addRow("Moment factor ω1", self.omega1_combo)
        form.addRow("LTB bracing (Lu)", self.ltb_bracing_combo)
        form.addRow("Fixed Lu override", self.lu_override_spin)
        form.addRow("LTB moment factor ω2", self.omega2_combo)
        form.addRow("Unbraced length L", self.length_mode_combo)
        form.addRow("Fixed L override", self.l_override_spin)
        form.addRow("Effective length factor K", self.k_mode_combo)
        form.addRow("Ky override", self.ky_spin)
        form.addRow("Kz override", self.kz_spin)
        form.addRow("Slenderness limit KL/r", self.slender_combo)
        r_lay.addLayout(form)
        r_lay.addWidget(self.steel_only_chk)
        r_lay.addWidget(self.selected_only_chk)
        r_lay.addWidget(self.infer_dodec_chk)
        r_lay.addStretch(1)
        right_scroll.setWidget(right_inner)
        right_outer.addWidget(right_scroll, 1)
        lay.addWidget(right_box, 2)

        self.tabs.addTab(page, "Setup & Load Combinations")

    def _build_results_tab(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(8, 8, 8, 8)

        self.summary_label = QLabel("Run a CSA S6-19 check to see element D/C results.")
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

    # ------------------------------------------------------------------ state
    def set_locked(self, locked: bool) -> None:
        self.model_locked = bool(locked)

    def set_selected_elements(self, tags: List[int]) -> None:
        self.selected_elements = list(tags)

    def refresh_project(self) -> None:
        """Reload detected sign-pole case mapping and available load combinations."""
        spec = detect_s6_19_cases(self.project)
        self.steel_dead_edit.setText(", ".join(spec.steel_dead))
        self.other_dead_edit.setText(", ".join(spec.other_dead))
        self.dry_wind_edit.setText(", ".join(spec.dry_wind) if any(spec.dry_wind) else "")
        self.ice1_edit.setText(
            ", ".join(spec.ice_profiles[0]) if len(spec.ice_profiles) >= 1 else "")
        self.ice2_edit.setText(
            ", ".join(spec.ice_profiles[1]) if len(spec.ice_profiles) >= 2 else "")
        self._populate_combo_list()

    def _populate_combo_list(self) -> None:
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
            item.setCheckState(Qt.Checked if cname in checked_prev else Qt.Unchecked)
            self.combo_list.addItem(item)
        self.combo_list.blockSignals(False)
        if not checked_prev:
            self._select_uls_combos()
        else:
            self._update_combo_count()

    def _select_uls_combos(self) -> None:
        all_names = [self.combo_list.item(i).data(Qt.UserRole)
                     for i in range(self.combo_list.count())]
        has_combined = any(
            name.startswith(("DMAX_", "DSMAX_", "DSMIN_", "DMIN_", "ULS_"))
            for name in all_names
        )
        self.combo_list.blockSignals(True)
        for i in range(self.combo_list.count()):
            it = self.combo_list.item(i)
            name = str(it.data(Qt.UserRole) or "")
            up = name.upper()
            if up.startswith("SLS"):
                sel = False
            elif has_combined:
                sel = up.startswith(("DMAX_", "DSMAX_", "DSMIN_", "DMIN_", "ULS_"))
            else:
                sel = not up.startswith("U_")
            it.setCheckState(Qt.Checked if sel else Qt.Unchecked)
        self.combo_list.blockSignals(False)
        self._update_combo_count()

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

    def _sync_k_mode(self) -> None:
        fixed = self.k_mode_combo.currentData() == "fixed"
        self.ky_spin.setEnabled(fixed)
        self.kz_spin.setEnabled(fixed)

    def _emit_viewport_display(self) -> None:
        self.viewportDisplayChanged.emit(
            self.show_dc_chk.isChecked(),
            self.show_labels_chk.isChecked(),
        )

    # ------------------------------------------------------------------ actions
    def _parse_csv_field(self, text: str) -> List[str]:
        return [part.strip() for part in text.split(",") if part.strip()]

    def _generate_combos(self) -> None:
        if self.model_locked:
            QMessageBox.warning(
                self, "Model locked",
                "Unlock the model (Ctrl+L) before adding generated load combinations.")
            return

        steel_dead = self._parse_csv_field(self.steel_dead_edit.text())
        other_dead = self._parse_csv_field(self.other_dead_edit.text())

        dw = self._parse_csv_field(self.dry_wind_edit.text())
        dry_wind = (
            dw[0] if len(dw) > 0 else "",
            dw[1] if len(dw) > 1 else "",
            dw[2] if len(dw) > 2 else "",
        )

        ice_profiles = []
        for edit in (self.ice1_edit, self.ice2_edit):
            parts = self._parse_csv_field(edit.text())
            if len(parts) >= 2:
                ice_profiles.append((
                    parts[0],
                    parts[1],
                    parts[2] if len(parts) > 2 else "",
                    parts[3] if len(parts) > 3 else "",
                    parts[4] if len(parts) > 4 else "",
                ))

        spec = SignPoleComboSpec(
            steel_dead=steel_dead,
            other_dead=other_dead,
            dry_wind=dry_wind,
            ice_profiles=ice_profiles,
            include_sls=self.include_sls_chk.isChecked(),
        )
        combos = generate_s6_19_sign_pole_combos(spec)
        if not combos:
            QMessageBox.warning(
                self, "No combinations generated",
                "Enter at least one Dead or Wind/Ice load case name.")
            return

        added = 0
        replace = self.replace_combos_chk.isChecked()
        for combo in combos:
            if combo.name in self.project.combos and not replace:
                continue
            self.project.combos[combo.name] = combo
            added += 1

        self._populate_combo_list()
        self._select_uls_combos()
        self.progress_label.setText(f"Generated {added} CSA S6-19 load combination(s).")
        self.combosGenerated.emit(added)

    def _build_config(self) -> DesignConfig:
        combos = [
            str(self.combo_list.item(i).data(Qt.UserRole))
            for i in range(self.combo_list.count())
            if self.combo_list.item(i).checkState() == Qt.Checked
        ]
        if not combos:
            combos = list(self.project.cases.keys())[:1]
        k_fixed = self.k_mode_combo.currentData() == "fixed"
        n_data = float(self.n_combo.currentData() or 0.0)
        return DesignConfig(
            combos=combos,
            elements=(self.selected_elements if self.selected_only_chk.isChecked() else None),
            steel_only=self.steel_only_chk.isChecked(),
            fy_mpa=self.fy_spin.value(),
            use_material_fy=self.use_mat_fy_chk.isChecked(),
            e_mpa=self.e_spin.value(),
            use_material_e=self.use_mat_e_chk.isChecked(),
            phi_s=self.phis_spin.value(),
            phi_c=self.phic_spin.value(),
            n_buckling=n_data if n_data > 0.0 else 1.34,
            auto_n_buckling=(n_data <= 0.0),
            omega1_mode=str(self.omega1_combo.currentData() or "fixed"),
            omega1_value=1.0,
            length_mode=str(self.length_mode_combo.currentData() or "auto_bay"),
            L_override_mm=self.l_override_spin.value(),
            ky_override=self.ky_spin.value() if k_fixed else None,
            kz_override=self.kz_spin.value() if k_fixed else None,
            slenderness_limit=float(self.slender_combo.currentData() or 120.0),
            infer_user_as_dodecagon=self.infer_dodec_chk.isChecked(),
            member_type=str(self.member_type_combo.currentData() or "auto"),
            frame_type=str(self.frame_type_combo.currentData() or "braced"),
            ltb_bracing=str(self.ltb_bracing_combo.currentData() or "auto_bay"),
            Lu_override_mm=self.lu_override_spin.value(),
            omega2_mode=str(self.omega2_combo.currentData() or "auto"),
        )

    def _run_check(self) -> None:
        cfg = self._build_config()

        def _prog(step: int, total: int, msg: str) -> None:
            self.progress_label.setText(msg)
            QApplication.processEvents()

        try:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            res = run_csa_s6_19_check(
                self.project, cfg, static_cache=self.static_cache, progress=_prog)
        except Exception as exc:
            QMessageBox.critical(self, "CSA S6-19 Design Check Failed", str(exc))
            self.progress_label.setText("Design check failed.")
            return
        finally:
            QApplication.restoreOverrideCursor()

        self.results = res
        self._populate_results_table(res)
        self.tabs.setCurrentIndex(1)
        self.progress_label.setText(
            f"Checked {len(res.elements)} element(s) across {len(res.combos_checked)} "
            f"combo(s) ({res.solver_mode}). Max D/C = {res.max_dc:.3f}.")
        self.designCompleted.emit(res)

    def _populate_results_table(self, res: SteelDesignResults) -> None:
        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)
        items = sorted(res.elements.values(), key=lambda r: -r.governing.max_dc)
        self.table.setRowCount(len(items))

        for row, r in enumerate(items):
            g = r.governing
            c_dc = dc_color(g.max_dc)
            cls_txt = r.effective_class or r.sec_props.section_class
            cells = [
                _NumItem(str(r.elem_tag), float(r.elem_tag)),
                QTableWidgetItem(r.section_name),
                QTableWidgetItem(r.sec_props.shape),
                QTableWidgetItem(cls_txt),
                QTableWidgetItem(g.end),
                QTableWidgetItem(g.combo),
                _NumItem(f"{r.L_bay_mm:.0f}", r.L_bay_mm),
                _NumItem(f"{r.KL_r_max:.1f}", r.KL_r_max),
                _NumItem(f"{g.N_kN:.2f}", g.N_kN),
                _NumItem(f"{g.My_kNm:.2f}", g.My_kNm),
                _NumItem(f"{g.Mz_kNm:.2f}", g.Mz_kNm),
                _NumItem(f"{g.V_res_kN:.2f}", g.V_res_kN),
                _NumItem(f"{g.axial_dc:.3f}", g.axial_dc),
                _NumItem(f"{g.bending_dc:.3f}", g.bending_dc),
                _NumItem(f"{g.shear_dc:.3f}", g.shear_dc),
                _NumItem(f"{g.max_dc:.3f}", g.max_dc),
                QTableWidgetItem(g.governing_clause or g.mode),
                QTableWidgetItem(r.status),
            ]
            cells[0].setData(Qt.UserRole + 1, r.elem_tag)
            cells[15].setForeground(QBrush(c_dc))
            fnt = cells[15].font()
            fnt.setBold(True)
            cells[15].setFont(fnt)
            cells[17].setForeground(
                QBrush(QColor("#16a34a") if r.status == "PASS" else QColor("#dc2626")))
            cells[17].setFont(fnt)
            for col, cell in enumerate(cells):
                self.table.setItem(row, col, cell)

        self.table.setSortingEnabled(True)
        self.table.resizeColumnsToContents()

        gov_txt = (f"Elem {res.max_dc_elem} (D/C = {res.max_dc:.3f})"
                   if res.max_dc_elem is not None else "-")
        self.summary_label.setText(
            f"CSA S6-19 Summary: {len(res.elements)} checked  ·  "
            f"PASS: {res.pass_count}  ·  FAIL: {res.fail_count}  ·  "
            f"Governing: {gov_txt}")
        self.export_csv_btn.setEnabled(bool(res.elements))
        self.report_btn.setEnabled(False)
        self._apply_table_filter()

    def _apply_table_filter(self) -> None:
        needle = self.filter_edit.text().strip().lower()
        mode = self.status_filter.currentData() or "all"
        for row in range(self.table.rowCount()):
            tag_txt = (self.table.item(row, 0).text() if self.table.item(row, 0) else "")
            sec_txt = (self.table.item(row, 1).text() if self.table.item(row, 1) else "")
            cmb_txt = (self.table.item(row, 5).text() if self.table.item(row, 5) else "")
            st_txt = (self.table.item(row, 17).text() if self.table.item(row, 17) else "")
            hide = False
            if mode == "fail" and st_txt == "PASS":
                hide = True
            elif mode == "pass" and st_txt != "PASS":
                hide = True
            if needle and (needle not in tag_txt.lower()
                           and needle not in sec_txt.lower()
                           and needle not in cmb_txt.lower()):
                hide = True
            self.table.setRowHidden(row, hide)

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

    def _open_selected_report(self) -> None:
        tag = self._selected_elem_tag()
        if tag is None or self.results is None or tag not in self.results.elements:
            return
        dlg = ElementDesignReportDialog(
            self.results.elements[tag], self.results.config, self)
        dlg.exec()

    def _export_csv(self) -> None:
        if self.results is None or not self.results.elements:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export CSA S6-19 Design Table",
            "CSA_S6_19_Design_Check.csv", "CSV files (*.csv);;All files (*)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(self.COLUMNS)
            for r in sorted(self.results.elements.values(),
                            key=lambda x: -x.governing.max_dc):
                g = r.governing
                w.writerow([
                    r.elem_tag, r.section_name, r.sec_props.shape,
                    r.effective_class or r.sec_props.section_class, g.end, g.combo,
                    f"{r.L_bay_mm:.1f}", f"{r.KL_r_max:.2f}", f"{g.N_kN:.3f}",
                    f"{g.My_kNm:.3f}", f"{g.Mz_kNm:.3f}", f"{g.V_res_kN:.3f}",
                    f"{g.axial_dc:.4f}", f"{g.bending_dc:.4f}", f"{g.shear_dc:.4f}",
                    f"{g.max_dc:.4f}", g.governing_clause or g.mode, r.status,
                ])
