"""Guided 3-step Moving Load Manager: Vehicles -> Traffic Lanes -> Moving Load Cases."""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QFormLayout,
    QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QProgressBar, QPushButton, QScrollArea,
    QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget,
    QVBoxLayout, QWidget,
)

from . import theme
from .dialogs import BaseDialog, RenumberDialog, hint, spin, title_label
from .lane_dialog import LanePreview, LaneSectionPreview
from .live_load import (
    BCL_SUBDIVISIONS, MAX_AXLES, VEHICLE_PRESETS, Axle, LiveLoadConfig,
    LiveLoadResults, MovingLoad3DResults, Span, analyze,
    analyze_3d_moving_load, beam_chain_from_project, chain_geometry,
    export_governing_static_case, preset_axles,
)
from .model import (
    CSA_S6_19_MPF, LANE_DIRECTIONS, LANE_DISTRIBUTION_MODES, Lane,
    LiveLoadCase, LiveLoadSubCase, Project, Vehicle,
)
from .renumber import renumber_elements


DIST_MODE_LABELS: Tuple[Tuple[str, str], ...] = (
    ("Auto (Shell -> Lever -> Spine)", "auto"),
    ("Multi-Girder Lever Rule", "lever_rule"),
    ("Cross-Beam / Diaphragm", "cross_beam"),
    ("Direct 3D Deck Shell", "direct_3d"),
    ("Single-Girder Spine (Eccentric)", "spine_eccentric"),
    ("1D Continuous Beam", "1d_beam"),
)

DIR_MODE_LABELS: Tuple[Tuple[str, str], ...] = (
    ("Both Directions (Forward & Backward)", "both"),
    ("Forward (Start -> End)", "forward"),
    ("Backward (End -> Start)", "backward"),
)


class VehicleFootprintDiagram(QWidget):
    """Combined side elevation and plan wheel-footprint diagram for a vehicle."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.rows: List[Tuple[float, float]] = []
        self.wheel_gauge: float = 1800.0
        self.clearance_width: float = 3000.0
        self.variable_axle: Optional[int] = None
        self.variable_min: float = 6.6
        self.variable_max: float = 18.0
        self.setMinimumHeight(210)

    def set_vehicle_data(
        self,
        rows: Sequence[Axle],
        wheel_gauge: float = 1800.0,
        clearance_width: float = 3000.0,
        variable_axle: Optional[int] = None,
        variable_min: float = 6.6,
        variable_max: float = 18.0,
    ) -> None:
        self.rows = [(float(a.load), float(a.spacing)) for a in rows]
        self.wheel_gauge = float(wheel_gauge)
        self.clearance_width = float(clearance_width)
        self.variable_axle = variable_axle
        self.variable_min = float(variable_min)
        self.variable_max = float(variable_max)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#ffffff"))
        if not self.rows:
            p.setPen(QPen(QColor(theme.MUTED)))
            p.drawText(self.rect(), Qt.AlignCenter, "No vehicle defined")
            p.end()
            return

        w, h = float(self.width()), float(self.height())
        gaps = [r[1] for r in self.rows[:-1]]
        total_len = max(sum(gaps), 1.0)
        left, right = 54.0, max(w - 54.0, 90.0)
        scale_x = (right - left) / total_len

        # --- Top band: Side elevation ---
        base_y = h * 0.44
        p.setPen(QPen(QColor("#41566e"), 2.8))
        p.drawLine(QPointF(left - 12, base_y), QPointF(right + 12, base_y))
        cum = 0.0
        xs: List[float] = []
        for i, (load, _sp) in enumerate(self.rows):
            x = left + cum * scale_x
            xs.append(x)
            # Wheel circle
            p.setPen(QPen(QColor("#41566e"), 1.8))
            p.setBrush(QBrush(QColor("#41566e")))
            p.drawEllipse(QPointF(x, base_y + 6.0), 5.5, 5.5)
            p.setBrush(Qt.NoBrush)
            # Load arrow
            p.setPen(QPen(QColor(theme.ORANGE), 1.8))
            p.drawLine(QPointF(x, base_y - 3), QPointF(x, base_y - 32))
            p.setBrush(QBrush(QColor(theme.ORANGE)))
            p.drawPolygon(QPolygonF([
                QPointF(x, base_y - 3),
                QPointF(x - 3.5, base_y - 10),
                QPointF(x + 3.5, base_y - 10),
            ]))
            p.setBrush(Qt.NoBrush)
            p.setFont(QFont("Segoe UI", 8, QFont.Bold))
            p.setPen(QPen(QColor(theme.ORANGE)))
            ly = base_y - (48.0 if i % 2 == 0 else 63.0)
            p.drawText(QRectF(x - 28, ly, 56, 15), Qt.AlignCenter, f"{load:g} kN")
            if i < len(gaps):
                cum += gaps[i]

        # Spacing dimension ticks
        p.setFont(QFont("Segoe UI", 7))
        for i, gap in enumerate(gaps):
            x0, x1 = xs[i], xs[i + 1]
            dim_y = base_y + 22.0
            is_var = (self.variable_axle is not None and i == self.variable_axle)
            col = QColor("#0284c7") if is_var else QColor("#64748b")
            p.setPen(QPen(col, 1.2 if is_var else 1.0))
            p.drawLine(QPointF(x0, dim_y), QPointF(x1, dim_y))
            p.drawLine(QPointF(x0, dim_y - 3), QPointF(x0, dim_y + 3))
            p.drawLine(QPointF(x1, dim_y - 3), QPointF(x1, dim_y + 3))
            txt = (f"{self.variable_min:g}-{self.variable_max:g} m"
                   if is_var else f"{gap:g} m")
            p.drawText(QRectF((x0 + x1) / 2 - 38, dim_y + 2, 76, 13),
                       Qt.AlignCenter, txt)

        # --- Bottom band: Plan wheel footprint ---
        plan_cy = h * 0.80
        half_clr = min(22.0, max(12.0, h * 0.12))
        ratio = (self.wheel_gauge / max(self.clearance_width, 100.0))
        half_g = half_clr * max(0.15, min(0.95, ratio))

        # Clearance envelope box
        p.setPen(QPen(QColor("#16a34a"), 1.2, Qt.DashLine))
        p.setBrush(QBrush(QColor(22, 163, 74, 24)))
        p.drawRect(QRectF(left - 8, plan_cy - half_clr,
                          (right - left) + 16, 2 * half_clr))
        p.setBrush(Qt.NoBrush)

        # Wheel tracks & tire footprints
        p.setPen(QPen(QColor("#7c5cbf"), 1.2, Qt.DotLine))
        p.drawLine(QPointF(left - 4, plan_cy - half_g),
                   QPointF(right + 4, plan_cy - half_g))
        p.drawLine(QPointF(left - 4, plan_cy + half_g),
                   QPointF(right + 4, plan_cy + half_g))

        p.setPen(QPen(QColor("#334155"), 1.0))
        p.setBrush(QBrush(QColor("#475569")))
        for x in xs:
            p.drawRect(QRectF(x - 4.0, plan_cy - half_g - 2.5, 8.0, 5.0))
            p.drawRect(QRectF(x - 4.0, plan_cy + half_g - 2.5, 8.0, 5.0))
        p.setBrush(Qt.NoBrush)

        p.setFont(QFont("Segoe UI", 7))
        p.setPen(QPen(QColor("#475569")))
        p.drawText(
            QRectF(6, 4, w - 12, 14), Qt.AlignLeft,
            f"Total W = {sum(r[0] for r in self.rows):g} kN  |  "
            f"Wheelbase = {sum(gaps):g} m  |  "
            f"Gauge = {self.wheel_gauge / 1000.0:g} m  |  "
            f"Clearance = {self.clearance_width / 1000.0:g} m",
        )
        p.end()


class MovingLoadDialog(BaseDialog):
    """Unified 3-step Moving Load Manager dialog."""

    def __init__(
        self,
        project: Project,
        selected_nodes: Optional[Sequence[int]] = None,
        selected_elements: Optional[Sequence[int]] = None,
        viewport=None,
        initial_step: int = 0,
        parent=None,
    ) -> None:
        super().__init__("Moving Load Manager", parent, 1180)
        self.project = project
        self.viewport = viewport
        self.selected_nodes = [int(t) for t in (selected_nodes or [])]
        self.selected_elements = [int(t) for t in (selected_elements or [])]

        # Working copies committed on Apply/Save or Run
        self.vehicles: Dict[int, Vehicle] = {
            tag: Vehicle.from_dict(v.to_dict())
            for tag, v in project.vehicles.items()
        }
        self.lanes: Dict[int, Lane] = {
            tag: Lane.from_dict(l.to_dict())
            for tag, l in project.lanes.items()
        }
        self.cases: Dict[str, LiveLoadCase] = {
            name: LiveLoadCase.from_dict(c.to_dict())
            for name, c in project.live_load_cases.items()
        }

        self._cur_veh_tag: Optional[int] = None
        self._cur_lane_tag: Optional[int] = None
        self._cur_case_name: Optional[str] = None
        self._lane_points: List[Tuple[float, float, float]] = []
        self._lane_elements: List[int] = []
        self._lane_loading = False
        self._veh_loading = False
        self._case_loading = False

        # Output results (3D OpenSees or 1D continuous beam)
        self.results_3d: Optional[MovingLoad3DResults] = None
        self.results_1d: Optional[LiveLoadResults] = None
        self.chain_geometry = None
        self.ran_case_name: str = ""
        self.renumbered_model: bool = False
        self.exported_static_cases: List[str] = []

        self.resize(1220, 820)
        self.body.addWidget(hint(
            "Guided 3-step Moving Load workflow: (1) Configure design vehicles "
            "(CSA S6 CL-625, BCL-625, CL-800, or custom), (2) Define 3D traffic "
            "lanes with transverse distribution & live 3D preview, and "
            "(3) Combine vehicles and lanes into Moving Load Cases with "
            "CSA S6-19 DLA and Table 3.6 Multi-Presence Factors."
        ))

        self.tabs = QTabWidget()
        self.body.addWidget(self.tabs, 1)

        self._build_step1_vehicles()
        self._build_step2_lanes()
        self._build_step3_cases()
        self._build_footer()

        self._veh_refresh_table()
        if self.vehicles:
            self._veh_load(sorted(self.vehicles)[0])
        else:
            self._veh_new()

        self._lane_refresh_table()
        if self.lanes:
            self._lane_load(sorted(self.lanes)[0])
        else:
            self._lane_set_defaults()

        self._case_refresh_lists()
        if self.cases:
            self._case_load(sorted(self.cases)[0])
        else:
            self._case_new()

        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.tabs.setCurrentIndex(max(0, min(2, int(initial_step))))
        self._sync_footer_nav()

    def closeEvent(self, event) -> None:
        self._clear_viewport_preview()
        super().closeEvent(event)

    def reject(self) -> None:
        self._clear_viewport_preview()
        super().reject()

    def accept(self) -> None:
        self._clear_viewport_preview()
        super().accept()

    def _clear_viewport_preview(self) -> None:
        if self.viewport is not None and hasattr(self.viewport, "clear_lane_preview"):
            self.viewport.clear_lane_preview()

    # =========================================================================
    # STEP 1: VEHICLES
    # =========================================================================
    def _build_step1_vehicles(self) -> None:
        page = QWidget()
        outer = QHBoxLayout(page)

        # Left list
        left = QVBoxLayout()
        left.addWidget(title_label("Saved Vehicles"))
        self.veh_table = QTableWidget(0, 5)
        self.veh_table.setHorizontalHeaderLabels(
            ["Tag", "Name", "Model", "Axles", "Total (kN)"])
        self.veh_table.verticalHeader().setVisible(False)
        self.veh_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.veh_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.veh_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.veh_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.veh_table.setColumnWidth(0, 44)
        self.veh_table.setColumnWidth(2, 82)
        self.veh_table.setColumnWidth(3, 52)
        self.veh_table.setColumnWidth(4, 78)
        self.veh_table.itemSelectionChanged.connect(self._veh_selection_changed)
        left.addWidget(self.veh_table, 1)

        btn_row = QHBoxLayout()
        b_new = QPushButton("New Custom")
        b_new.clicked.connect(self._veh_new)
        b_del = QPushButton("Delete")
        b_del.clicked.connect(self._veh_delete)
        btn_row.addWidget(b_new)
        btn_row.addWidget(b_del)
        btn_row.addStretch(1)
        left.addLayout(btn_row)

        preset_row = QHBoxLayout()
        for preset_name in ("CL-625", "BCL-625", "CL-800"):
            pb = QPushButton(f"+ {preset_name}")
            pb.clicked.connect(lambda _c=False, m=preset_name: self._veh_add_preset(m))
            preset_row.addWidget(pb)
        left.addLayout(preset_row)
        outer.addLayout(left, 3)

        # Right editor
        right = QVBoxLayout()
        form = QFormLayout()
        self.veh_name = QLineEdit("CL-625")
        self.veh_model = QComboBox()
        for label, key in (
            ("CL-625 (CSA S6-19)", "CL-625"),
            ("BCL-625 (BC MoT Variable 6.6-18 m)", "BCL-625"),
            ("CL-800 (1.28x CL-625)", "CL-800"),
            ("Custom Vehicle / Train", "Custom"),
        ):
            self.veh_model.addItem(label, key)

        self.veh_gauge = spin(1.80, 0.0, 10.0, 3, 0.1, "m")
        self.veh_clearance = spin(3.00, 0.5, 12.0, 3, 0.25, "m")
        self.veh_lane_udl = spin(9.0, 0.0, 200.0, 3, 1.0, "kN/m")
        self.veh_lane_factor = spin(0.80, 0.0, 2.0, 3, 0.05, "x")
        self.veh_bcl_sub = QComboBox()
        for val in BCL_SUBDIVISIONS:
            self.veh_bcl_sub.addItem(f"{val:g} m", val)
        self.veh_bcl_sub.setCurrentIndex(1)

        row_g = QHBoxLayout()
        row_g.addWidget(self.veh_gauge)
        row_g.addWidget(QLabel("Clearance"))
        row_g.addWidget(self.veh_clearance)

        row_l = QHBoxLayout()
        row_l.addWidget(self.veh_lane_udl)
        row_l.addWidget(QLabel("Truck Factor"))
        row_l.addWidget(self.veh_lane_factor)

        form.addRow("Name", self.veh_name)
        form.addRow("Vehicle Standard", self.veh_model)
        form.addRow("Wheel Gauge", row_g)
        form.addRow("Lane Load UDL", row_l)
        form.addRow("Variable Spacing Step", self.veh_bcl_sub)
        self.veh_bcl_label = form.labelForField(self.veh_bcl_sub)
        right.addLayout(form)

        self.veh_diagram = VehicleFootprintDiagram()
        right.addWidget(self.veh_diagram)

        self.veh_axle_table = QTableWidget(5, 3)
        self.veh_axle_table.setHorizontalHeaderLabels(
            ["Axle #", "Axle Load (kN)", "Spacing to Next (m)"])
        self.veh_axle_table.verticalHeader().setVisible(False)
        self.veh_axle_table.horizontalHeader().setStretchLastSection(True)
        self.veh_axle_table.setColumnWidth(0, 60)
        self.veh_axle_table.setColumnWidth(1, 130)
        right.addWidget(self.veh_axle_table, 1)

        ax_row = QHBoxLayout()
        self.veh_add_axle = QPushButton("Add Axle")
        self.veh_add_axle.clicked.connect(self._veh_add_axle)
        self.veh_rem_axle = QPushButton("Remove Axle")
        self.veh_rem_axle.clicked.connect(self._veh_remove_axle)
        self.veh_save_btn = QPushButton("Save Vehicle")
        self.veh_save_btn.clicked.connect(self._veh_apply)
        ax_row.addWidget(self.veh_add_axle)
        ax_row.addWidget(self.veh_rem_axle)
        ax_row.addStretch(1)
        ax_row.addWidget(self.veh_save_btn)
        right.addLayout(ax_row)

        outer.addLayout(right, 5)
        self.tabs.addTab(page, "1. Vehicles")

        self.veh_model.currentIndexChanged.connect(self._veh_model_changed)
        self.veh_axle_table.itemChanged.connect(self._veh_diagram_refresh)
        self.veh_gauge.valueChanged.connect(self._veh_diagram_refresh)
        self.veh_clearance.valueChanged.connect(self._veh_diagram_refresh)

    def _veh_refresh_table(self) -> None:
        self.veh_table.blockSignals(True)
        self.veh_table.setRowCount(0)
        for tag in sorted(self.vehicles):
            v = self.vehicles[tag]
            r = self.veh_table.rowCount()
            self.veh_table.insertRow(r)
            total_w = sum(a[0] for a in v.axles)
            vals = [str(tag), v.name, v.model, str(len(v.axles)), f"{total_w:g}"]
            for c, txt in enumerate(vals):
                item = QTableWidgetItem(txt)
                item.setData(Qt.UserRole, tag)
                self.veh_table.setItem(r, c, item)
        self.veh_table.blockSignals(False)
        if self._cur_veh_tag in self.vehicles:
            for r in range(self.veh_table.rowCount()):
                it = self.veh_table.item(r, 0)
                if it and int(it.text()) == self._cur_veh_tag:
                    self.veh_table.selectRow(r)
                    break

    def _veh_selection_changed(self) -> None:
        rows = self.veh_table.selectionModel().selectedRows()
        if rows:
            it = self.veh_table.item(rows[0].row(), 0)
            if it:
                self._veh_load(int(it.text()))

    def _veh_load(self, tag: int) -> None:
        v = self.vehicles.get(tag)
        if v is None:
            return
        self._veh_loading = True
        self._cur_veh_tag = tag
        self.veh_name.setText(v.name)
        idx = self.veh_model.findData(v.model)
        self.veh_model.setCurrentIndex(max(0, idx))
        self.veh_gauge.setValue(float(v.wheel_gauge) / 1000.0)
        self.veh_clearance.setValue(float(v.clearance_width) / 1000.0)
        self.veh_lane_udl.setValue(float(v.lane_udl))
        self.veh_lane_factor.setValue(float(v.lane_truck_factor))
        self.veh_bcl_sub.setCurrentIndex(
            max(0, self.veh_bcl_sub.findData(v.bcl_subdivision)))
        rows = ([Axle(a, s) for a, s in v.axles]
                or preset_axles(v.model if v.model in VEHICLE_PRESETS else "CL-625"))
        self._veh_fill_axles(rows, v.model == "Custom")
        self._veh_loading = False
        self._veh_sync_controls()

    def _veh_new(self) -> None:
        self._cur_veh_tag = None
        self.veh_table.clearSelection()
        self._veh_loading = True
        self.veh_name.setText(f"Custom Truck {len(self.vehicles) + 1}")
        self.veh_model.setCurrentIndex(self.veh_model.findData("Custom"))
        self.veh_gauge.setValue(1.80)
        self.veh_clearance.setValue(3.00)
        self.veh_lane_udl.setValue(9.0)
        self.veh_lane_factor.setValue(0.80)
        self._veh_fill_axles(preset_axles("CL-625"), True)
        self._veh_loading = False
        self._veh_sync_controls()

    def _veh_add_preset(self, model_name: str) -> None:
        tag = max(self.vehicles, default=0) + 1
        axles = [(a.load, a.spacing) for a in preset_axles(model_name)]
        va = 2 if model_name == "BCL-625" else None
        self.vehicles[tag] = Vehicle(
            tag=tag, name=model_name, model=model_name, axles=axles,
            bcl_subdivision=1.0, wheel_gauge=1800.0, clearance_width=3000.0,
            lane_udl=9.0, lane_truck_factor=0.80,
            variable_axle=va, variable_min=6.6, variable_max=18.0,
        )
        self._cur_veh_tag = tag
        self._veh_refresh_table()
        self._veh_load(tag)
        self._case_refresh_lists()

    def _veh_delete(self) -> None:
        if self._cur_veh_tag not in self.vehicles:
            return
        del self.vehicles[self._cur_veh_tag]
        self._cur_veh_tag = None
        self._veh_refresh_table()
        if self.vehicles:
            self._veh_load(sorted(self.vehicles)[0])
        else:
            self._veh_new()
        self._case_refresh_lists()

    def _veh_fill_axles(self, rows: Sequence[Axle], editable: bool) -> None:
        self.veh_axle_table.blockSignals(True)
        self.veh_axle_table.setRowCount(len(rows))
        for i, ax in enumerate(rows):
            it0 = QTableWidgetItem(str(i + 1))
            it0.setFlags(Qt.ItemIsEnabled)
            self.veh_axle_table.setItem(i, 0, it0)
            for col, val in ((1, ax.load), (2, ax.spacing)):
                it = QTableWidgetItem(f"{val:g}")
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                flags = Qt.ItemIsEnabled | (Qt.ItemIsEditable if editable else Qt.NoItemFlags)
                it.setFlags(flags)
                self.veh_axle_table.setItem(i, col, it)
        self.veh_axle_table.blockSignals(False)
        self._veh_diagram_refresh()

    def _veh_read_axles(self) -> List[Axle]:
        out: List[Axle] = []
        for r in range(self.veh_axle_table.rowCount()):
            try:
                w = float(self.veh_axle_table.item(r, 1).text())
            except Exception:
                w = 0.0
            try:
                s = float(self.veh_axle_table.item(r, 2).text())
            except Exception:
                s = 0.0
            out.append(Axle(max(0.0, w), max(0.0, s)))
        if out:
            out[-1].spacing = 0.0
        return out

    def _veh_model_changed(self, *_args) -> None:
        if self._veh_loading:
            return
        model = str(self.veh_model.currentData() or "Custom")
        if model in VEHICLE_PRESETS:
            self._veh_fill_axles(preset_axles(model), False)
            if not self.veh_name.text().strip() or self.veh_name.text().strip() in VEHICLE_PRESETS:
                self.veh_name.setText(model)
        else:
            self._veh_fill_axles(self._veh_read_axles(), True)
        self._veh_sync_controls()

    def _veh_sync_controls(self) -> None:
        model = str(self.veh_model.currentData() or "Custom")
        custom = (model == "Custom")
        bcl = (model == "BCL-625")
        self.veh_bcl_sub.setVisible(bcl)
        self.veh_bcl_sub.setEnabled(bcl)
        if self.veh_bcl_label is not None:
            self.veh_bcl_label.setVisible(bcl)
        self.veh_add_axle.setEnabled(custom)
        self.veh_rem_axle.setEnabled(custom)
        self._veh_diagram_refresh()

    def _veh_diagram_refresh(self, *_args) -> None:
        model = str(self.veh_model.currentData() or "Custom")
        va = 2 if model == "BCL-625" else None
        self.veh_diagram.set_vehicle_data(
            self._veh_read_axles(),
            wheel_gauge=self.veh_gauge.value() * 1000.0,
            clearance_width=self.veh_clearance.value() * 1000.0,
            variable_axle=va, variable_min=6.6, variable_max=18.0,
        )

    def _veh_add_axle(self) -> None:
        rows = self._veh_read_axles()
        if len(rows) >= MAX_AXLES:
            return
        if rows:
            rows[-1].spacing = 4.0
        rows.append(Axle(100.0, 0.0))
        self._veh_fill_axles(rows, True)

    def _veh_remove_axle(self) -> None:
        rows = self._veh_read_axles()
        if len(rows) <= 1:
            return
        rows.pop()
        rows[-1].spacing = 0.0
        self._veh_fill_axles(rows, True)

    def _veh_apply(self) -> None:
        name = self.veh_name.text().strip() or "Vehicle"
        model = str(self.veh_model.currentData() or "Custom")
        axles = (preset_axles(model) if model in VEHICLE_PRESETS
                 else self._veh_read_axles())
        if not axles:
            QMessageBox.warning(self, "Vehicles", "Add at least one axle.")
            return
        tag = (self._cur_veh_tag if self._cur_veh_tag in self.vehicles
               else max(self.vehicles, default=0) + 1)
        self.vehicles[tag] = Vehicle(
            tag=tag,
            name=name,
            model=model,
            axles=[(a.load, a.spacing) for a in axles],
            bcl_subdivision=float(self.veh_bcl_sub.currentData() or 1.0),
            wheel_gauge=self.veh_gauge.value() * 1000.0,
            clearance_width=self.veh_clearance.value() * 1000.0,
            lane_udl=self.veh_lane_udl.value(),
            lane_truck_factor=self.veh_lane_factor.value(),
            variable_axle=2 if model == "BCL-625" else None,
            variable_min=6.6,
            variable_max=18.0,
        )
        self._cur_veh_tag = tag
        self._veh_refresh_table()
        self._case_refresh_lists()
        self.status.setText(f"Saved vehicle {tag}: {name}")

    # =========================================================================
    # STEP 2: TRAFFIC LANES
    # =========================================================================
    def _build_step2_lanes(self) -> None:
        page = QWidget()
        outer = QHBoxLayout(page)

        # Left saved lanes list
        left = QVBoxLayout()
        left.addWidget(title_label("Saved Traffic Lanes"))
        self.lane_table = QTableWidget(0, 6)
        self.lane_table.setHorizontalHeaderLabels(
            ["Tag", "Name", "Len (m)", "Width", "Offset", "Distribution"])
        self.lane_table.verticalHeader().setVisible(False)
        self.lane_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.lane_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.lane_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.lane_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.lane_table.setColumnWidth(0, 38)
        self.lane_table.setColumnWidth(2, 58)
        self.lane_table.setColumnWidth(3, 52)
        self.lane_table.setColumnWidth(4, 58)
        self.lane_table.setColumnWidth(5, 88)
        self.lane_table.itemSelectionChanged.connect(self._lane_selection_changed)
        left.addWidget(self.lane_table, 1)

        lbtns = QHBoxLayout()
        b_lnew = QPushButton("New Lane")
        b_lnew.clicked.connect(self._lane_new)
        b_ldel = QPushButton("Delete")
        b_ldel.clicked.connect(self._lane_delete)
        lbtns.addWidget(b_lnew)
        lbtns.addWidget(b_ldel)
        lbtns.addStretch(1)
        left.addLayout(lbtns)

        self.live_3d_preview_chk = QCheckBox("Live 3D Viewport Preview")
        self.live_3d_preview_chk.setChecked(True)
        self.live_3d_preview_chk.toggled.connect(self._lane_update_preview)
        left.addWidget(self.live_3d_preview_chk)
        outer.addLayout(left, 3)

        # Right lane editor
        right = QVBoxLayout()
        form = QFormLayout()
        self.lane_name = QLineEdit("Lane 1")
        self.lane_sx = spin(0.0, -1e9, 1e9, 3, 0.5, "m")
        self.lane_sy = spin(0.0, -1e9, 1e9, 3, 0.5, "m")
        self.lane_sz = spin(0.0, -1e9, 1e9, 3, 0.5, "m")
        self.lane_ex = spin(10.0, -1e9, 1e9, 3, 0.5, "m")
        self.lane_ey = spin(0.0, -1e9, 1e9, 3, 0.5, "m")
        self.lane_ez = spin(0.0, -1e9, 1e9, 3, 0.5, "m")

        start_row = QHBoxLayout()
        start_row.addWidget(QLabel("X")); start_row.addWidget(self.lane_sx)
        start_row.addWidget(QLabel("Y")); start_row.addWidget(self.lane_sy)
        start_row.addWidget(QLabel("Z")); start_row.addWidget(self.lane_sz)

        end_row = QHBoxLayout()
        end_row.addWidget(QLabel("X")); end_row.addWidget(self.lane_ex)
        end_row.addWidget(QLabel("Y")); end_row.addWidget(self.lane_ey)
        end_row.addWidget(QLabel("Z")); end_row.addWidget(self.lane_ez)

        self.lane_width = spin(3.00, 0.5, 20.0, 3, 0.25, "m")
        self.lane_offset = spin(0.0, -1e6, 1e6, 3, 0.25, "m")
        self.lane_wheel_sp = spin(1.80, 0.0, 10.0, 3, 0.1, "m")
        self.lane_super = spin(0.0, -20.0, 20.0, 2, 0.5, "%")

        geom_row1 = QHBoxLayout()
        geom_row1.addWidget(self.lane_width)
        geom_row1.addWidget(QLabel("Eccentricity (+left)"))
        geom_row1.addWidget(self.lane_offset)

        geom_row2 = QHBoxLayout()
        geom_row2.addWidget(self.lane_wheel_sp)
        geom_row2.addWidget(QLabel("Superelevation"))
        geom_row2.addWidget(self.lane_super)

        self.lane_dir_mode = QComboBox()
        for label, key in DIR_MODE_LABELS:
            self.lane_dir_mode.addItem(label, key)

        self.lane_dist_mode = QComboBox()
        for label, key in DIST_MODE_LABELS:
            self.lane_dist_mode.addItem(label, key)

        form.addRow("Lane Name", self.lane_name)
        form.addRow("Start (m)", start_row)
        form.addRow("End (m)", end_row)
        form.addRow("Lane Width", geom_row1)
        form.addRow("Wheel Spacing", geom_row2)
        form.addRow("Traffic Direction", self.lane_dir_mode)
        form.addRow("Transverse Distribution", self.lane_dist_mode)
        right.addLayout(form)

        # Element path & integrated renumbering
        self.lane_chain_label = QLabel("Straight reference line (no element chain)")
        self.lane_chain_label.setWordWrap(True)
        self.lane_chain_label.setStyleSheet(f"color:{theme.MUTED}; font-size:11px;")
        right.addWidget(self.lane_chain_label)

        path_row = QHBoxLayout()
        self.btn_pick_elems = QPushButton("Auto-Sort Selected Elements")
        self.btn_pick_elems.setEnabled(bool(self.selected_elements))
        self.btn_pick_elems.setToolTip(
            "Trace and auto-sort selected reference-line beam elements along the "
            "traffic path (handles branched grillages without manual renumbering).")
        self.btn_pick_elems.clicked.connect(self._lane_pick_elements)

        self.btn_pick_nodes = QPushButton("Selected Nodes")
        self.btn_pick_nodes.setEnabled(len(self.selected_nodes) >= 2)
        self.btn_pick_nodes.clicked.connect(self._lane_pick_nodes)

        self.btn_rev_path = QPushButton("Reverse Path")
        self.btn_rev_path.clicked.connect(self._lane_reverse_path)

        self.btn_renum_path = QPushButton("Renumber Path...")
        self.btn_renum_path.setToolTip(
            "Sequentially renumber the lane's reference-line elements (or open "
            "the full Element/Node Renumbering tool).")
        self.btn_renum_path.clicked.connect(self._lane_renumber_path)

        path_row.addWidget(self.btn_pick_elems)
        path_row.addWidget(self.btn_pick_nodes)
        path_row.addWidget(self.btn_rev_path)
        path_row.addWidget(self.btn_renum_path)
        right.addLayout(path_row)

        save_lane_btn = QPushButton("Save Lane")
        save_lane_btn.clicked.connect(self._lane_apply)
        right.addWidget(save_lane_btn)

        # 2D Plan & Cross-section previews
        self.lane_plan_preview = LanePreview(self.project)
        self.lane_plan_preview.setMinimumHeight(140)
        right.addWidget(self.lane_plan_preview, 1)
        self.lane_sec_preview = LaneSectionPreview(self.project)
        self.lane_sec_preview.setMinimumHeight(110)
        right.addWidget(self.lane_sec_preview)

        outer.addLayout(right, 5)
        self.tabs.addTab(page, "2. Traffic Lanes")

        self.lane_name.textChanged.connect(self._lane_update_preview)
        for w in (self.lane_sx, self.lane_sy, self.lane_sz,
                  self.lane_ex, self.lane_ey, self.lane_ez):
            w.valueChanged.connect(self._lane_geom_edited)
        for w in (self.lane_width, self.lane_offset, self.lane_wheel_sp,
                  self.lane_super):
            w.valueChanged.connect(self._lane_update_preview)
        self.lane_dir_mode.currentIndexChanged.connect(self._lane_update_preview)
        self.lane_dist_mode.currentIndexChanged.connect(self._lane_update_preview)

    def _lane_set_defaults(self) -> None:
        pts = [n.xyz for n in self.project.nodes.values()]
        if pts:
            x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
            y = sum(p[1] for p in pts) / len(pts)
            z = sum(p[2] for p in pts) / len(pts)
        else:
            x0, x1, y, z = 0.0, 20000.0, 0.0, 0.0
        self._lane_loading = True
        self.lane_sx.setValue(x0 / 1000.0)
        self.lane_sy.setValue(y / 1000.0)
        self.lane_sz.setValue(z / 1000.0)
        self.lane_ex.setValue(x1 / 1000.0)
        self.lane_ey.setValue(y / 1000.0)
        self.lane_ez.setValue(z / 1000.0)
        self._lane_points = []
        self._lane_elements = []
        self._lane_loading = False
        self._lane_update_preview()

    def _lane_refresh_table(self) -> None:
        self.lane_table.blockSignals(True)
        self.lane_table.setRowCount(0)
        for tag in sorted(self.lanes):
            ln = self.lanes[tag]
            r = self.lane_table.rowCount()
            self.lane_table.insertRow(r)
            vals = [
                str(tag), ln.name,
                f"{ln.length / 1000.0:.2f}",
                f"{ln.width / 1000.0:g}",
                f"{ln.offset / 1000.0:+.2f}",
                ln.distribution_mode,
            ]
            for c, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setData(Qt.UserRole, tag)
                self.lane_table.setItem(r, c, it)
        self.lane_table.blockSignals(False)
        if self._cur_lane_tag in self.lanes:
            for r in range(self.lane_table.rowCount()):
                it = self.lane_table.item(r, 0)
                if it and int(it.text()) == self._cur_lane_tag:
                    self.lane_table.selectRow(r)
                    break

    def _lane_selection_changed(self) -> None:
        rows = self.lane_table.selectionModel().selectedRows()
        if rows:
            it = self.lane_table.item(rows[0].row(), 0)
            if it:
                self._lane_load(int(it.text()))

    def _lane_load(self, tag: int) -> None:
        ln = self.lanes.get(tag)
        if ln is None:
            return
        self._lane_loading = True
        self._cur_lane_tag = tag
        self.lane_name.setText(ln.name)
        self.lane_sx.setValue(ln.start[0] / 1000.0)
        self.lane_sy.setValue(ln.start[1] / 1000.0)
        self.lane_sz.setValue(ln.start[2] / 1000.0)
        self.lane_ex.setValue(ln.end[0] / 1000.0)
        self.lane_ey.setValue(ln.end[1] / 1000.0)
        self.lane_ez.setValue(ln.end[2] / 1000.0)
        self.lane_width.setValue(ln.width / 1000.0)
        self.lane_offset.setValue(ln.offset / 1000.0)
        self.lane_wheel_sp.setValue(ln.wheel_spacing / 1000.0)
        self.lane_super.setValue(ln.superelevation * 100.0)
        self.lane_dir_mode.setCurrentIndex(
            max(0, self.lane_dir_mode.findData(ln.direction_mode)))
        self.lane_dist_mode.setCurrentIndex(
            max(0, self.lane_dist_mode.findData(ln.distribution_mode)))
        self._lane_points = list(ln.points)
        self._lane_elements = list(ln.element_tags)
        self._lane_loading = False
        self._update_chain_label()
        self._lane_update_preview()

    def _lane_new(self) -> None:
        self._cur_lane_tag = None
        self.lane_table.clearSelection()
        self.lane_name.setText(f"Lane {len(self.lanes) + 1}")
        self._lane_set_defaults()
        self._update_chain_label()

    def _lane_delete(self) -> None:
        if self._cur_lane_tag not in self.lanes:
            return
        del self.lanes[self._cur_lane_tag]
        self._cur_lane_tag = None
        self._lane_refresh_table()
        if self.lanes:
            self._lane_load(sorted(self.lanes)[0])
        else:
            self._lane_new()
        self._case_refresh_lists()

    def _lane_geom_edited(self, *_args) -> None:
        if self._lane_loading:
            return
        self._lane_points = []
        self._lane_elements = []
        self._update_chain_label()
        self._lane_update_preview()

    def _update_chain_label(self) -> None:
        if self._lane_elements and len(self._lane_points) >= 2:
            lane = self._build_current_lane(0)
            dz = max(p[2] for p in self._lane_points) - min(p[2] for p in self._lane_points)
            vc_txt = f", vertical profile ΔZ={dz / 1000.0:.2f} m" if dz > 10.0 else ""
            self.lane_chain_label.setText(
                f"Element path: {len(self._lane_elements)} beam(s) "
                f"[{self._lane_elements[0]} -> {self._lane_elements[-1]}], "
                f"L={lane.length / 1000.0:.2f} m{vc_txt}"
            )
        else:
            self.lane_chain_label.setText("Straight reference line (Start -> End)")

    def _build_current_lane(self, tag: int) -> Lane:
        s = (self.lane_sx.value() * 1000.0,
             self.lane_sy.value() * 1000.0,
             self.lane_sz.value() * 1000.0)
        e = (self.lane_ex.value() * 1000.0,
             self.lane_ey.value() * 1000.0,
             self.lane_ez.value() * 1000.0)
        return Lane(
            tag=tag,
            name=self.lane_name.text().strip() or f"Lane {tag}",
            start=s,
            end=e,
            offset=self.lane_offset.value() * 1000.0,
            width=self.lane_width.value() * 1000.0,
            points=list(self._lane_points),
            element_tags=list(self._lane_elements),
            wheel_spacing=self.lane_wheel_sp.value() * 1000.0,
            direction_mode=str(self.lane_dir_mode.currentData() or "both"),
            distribution_mode=str(self.lane_dist_mode.currentData() or "auto"),
            superelevation=self.lane_super.value() / 100.0,
        )

    def _lane_update_preview(self, *_args) -> None:
        if self._lane_loading:
            return
        tag = self._cur_lane_tag if self._cur_lane_tag is not None else -1
        lane = self._build_current_lane(tag)
        self.lane_plan_preview.set_lane(
            lane.start, lane.end, lane.offset, lane.points)
        self.lane_sec_preview.set_lane(lane.start, lane.end, lane.offset)
        if (self.viewport is not None and hasattr(self.viewport, "set_lane_preview")
                and self.tabs.currentIndex() == 1
                and self.live_3d_preview_chk.isChecked()
                and lane.length > 1e-3):
            self.viewport.set_lane_preview(lane)
        elif self.viewport is not None and hasattr(self.viewport, "clear_lane_preview"):
            self.viewport.clear_lane_preview()

    def _lane_pick_nodes(self) -> None:
        nodes = [t for t in self.selected_nodes if t in self.project.nodes]
        if len(nodes) < 2:
            return
        a = self.project.node_xyz(nodes[0])
        b = self.project.node_xyz(nodes[-1])
        self._lane_loading = True
        self.lane_sx.setValue(a[0] / 1000.0)
        self.lane_sy.setValue(a[1] / 1000.0)
        self.lane_sz.setValue(a[2] / 1000.0)
        self.lane_ex.setValue(b[0] / 1000.0)
        self.lane_ey.setValue(b[1] / 1000.0)
        self.lane_ez.setValue(b[2] / 1000.0)
        self._lane_points = []
        self._lane_elements = []
        self._lane_loading = False
        self._update_chain_label()
        self._lane_update_preview()

    def _lane_pick_elements(self) -> None:
        geom = chain_geometry(self.project, self.selected_elements)
        if geom is None:
            QMessageBox.warning(
                self, "Traffic Lanes",
                "Could not trace a continuous beam path from the selected elements.")
            return
        pts = [pt for _dist, pt in geom["points"]]
        self._lane_loading = True
        self._lane_points = pts
        self._lane_elements = list(geom["element_tags"])
        self.lane_sx.setValue(pts[0][0] / 1000.0)
        self.lane_sy.setValue(pts[0][1] / 1000.0)
        self.lane_sz.setValue(pts[0][2] / 1000.0)
        self.lane_ex.setValue(pts[-1][0] / 1000.0)
        self.lane_ey.setValue(pts[-1][1] / 1000.0)
        self.lane_ez.setValue(pts[-1][2] / 1000.0)
        self._lane_loading = False
        self._update_chain_label()
        self._lane_update_preview()

    def _lane_reverse_path(self) -> None:
        self._lane_loading = True
        if self._lane_points:
            self._lane_points.reverse()
            self._lane_elements.reverse()
            a, b = self._lane_points[0], self._lane_points[-1]
        else:
            a = (self.lane_ex.value() * 1000.0,
                 self.lane_ey.value() * 1000.0,
                 self.lane_ez.value() * 1000.0)
            b = (self.lane_sx.value() * 1000.0,
                 self.lane_sy.value() * 1000.0,
                 self.lane_sz.value() * 1000.0)
        self.lane_sx.setValue(a[0] / 1000.0)
        self.lane_sy.setValue(a[1] / 1000.0)
        self.lane_sz.setValue(a[2] / 1000.0)
        self.lane_ex.setValue(b[0] / 1000.0)
        self.lane_ey.setValue(b[1] / 1000.0)
        self.lane_ez.setValue(b[2] / 1000.0)
        self._lane_loading = False
        self._update_chain_label()
        self._lane_update_preview()

    def _lane_renumber_path(self) -> None:
        # If an element path is loaded on this lane, offer quick 1-click renumber
        # or full RenumberDialog.
        dlg = RenumberDialog(
            self.project,
            selected_elements=self._lane_elements or self.selected_elements,
            selected_nodes=self.selected_nodes,
            parent=self,
        )
        if not dlg.exec():
            return
        mapping = dlg.apply_renumber()
        if not mapping:
            return
        self.renumbered_model = True
        if dlg.entity_kind == "elements":
            self._lane_elements = [mapping.get(t, t) for t in self._lane_elements]
            self.selected_elements = [mapping.get(t, t) for t in self.selected_elements]
            for ln in self.lanes.values():
                ln.element_tags = [mapping.get(t, t) for t in ln.element_tags]
                ln.distribution_elements = [mapping.get(t, t) for t in ln.distribution_elements]
        else:
            self.selected_nodes = [mapping.get(t, t) for t in self.selected_nodes]
        self._update_chain_label()
        self._lane_update_preview()
        if self.viewport is not None:
            self.viewport.update()
        self.status.setText(f"Renumbered {len(mapping)} {dlg.entity_kind}.")

    def _lane_apply(self) -> None:
        tag = (self._cur_lane_tag if self._cur_lane_tag in self.lanes
               else max(self.lanes, default=0) + 1)
        lane = self._build_current_lane(tag)
        if lane.length <= 1e-3:
            QMessageBox.warning(
                self, "Traffic Lanes",
                "Lane start and end points must be distinct.")
            return
        self.lanes[tag] = lane
        self._cur_lane_tag = tag
        self._lane_refresh_table()
        self._case_refresh_lists()
        self.status.setText(f"Saved traffic lane {tag}: {lane.name}")

    # =========================================================================
    # STEP 3: MOVING LOAD CASES & RESULTS
    # =========================================================================
    def _build_step3_cases(self) -> None:
        page = QWidget()
        outer = QVBoxLayout(page)

        top = QHBoxLayout()

        # Left: Case settings
        cfg_box = QGroupBox("Moving Load Case Configuration")
        cfg_form = QFormLayout(cfg_box)

        case_row = QHBoxLayout()
        self.case_selector = QComboBox()
        self.case_selector.currentIndexChanged.connect(self._case_selected)
        b_cnew = QPushButton("New")
        b_cnew.clicked.connect(self._case_new)
        b_cdel = QPushButton("Delete")
        b_cdel.clicked.connect(self._case_delete)
        case_row.addWidget(self.case_selector, 1)
        case_row.addWidget(b_cnew)
        case_row.addWidget(b_cdel)

        self.case_name_edit = QLineEdit("LL_CSA")
        self.case_solver_mode = QComboBox()
        self.case_solver_mode.addItem("Auto (3D OpenSeesPy)", "auto")
        self.case_solver_mode.addItem("3D OpenSeesPy (Transverse + Vertical Curve)", "3d_opensees")
        self.case_solver_mode.addItem("1D Continuous Beam (Fast Spine)", "1d_beam")

        self.case_load_mode = QComboBox()
        self.case_load_mode.addItem("Governing Envelope (Max of Truck & Lane)", "envelope")
        self.case_load_mode.addItem("Truck Load Only (with DLA)", "truck")
        self.case_load_mode.addItem("Lane Load Only (0.80 Truck + UDL, no DLA)", "lane")

        scale_row = QHBoxLayout()
        self.case_scale = spin(1.0, 0.01, 100.0, 3, 0.1, "x")
        self.case_sweep = spin(0.50, 0.05, 5.0, 2, 0.25, "m")
        scale_row.addWidget(self.case_scale)
        scale_row.addWidget(QLabel("Sweep Step"))
        scale_row.addWidget(self.case_sweep)

        cfg_form.addRow("Saved Cases", case_row)
        cfg_form.addRow("Case Name", self.case_name_edit)
        cfg_form.addRow("Solver Engine", self.case_solver_mode)
        cfg_form.addRow("Load Combination", self.case_load_mode)
        cfg_form.addRow("Scale Factor", scale_row)
        top.addWidget(cfg_box, 5)

        # Right: CSA S6-19 DLA & Table 3.6 Multi-Presence Factors
        code_box = QGroupBox("CSA S6-19 Dynamic Load Allowance (DLA) & Multi-Presence (Table 3.6)")
        code_lay = QVBoxLayout(code_box)
        dla_form = QFormLayout()
        self.case_dla_mode = QComboBox()
        self.case_dla_mode.addItem("Auto CSA S6-19 Cl. 3.8.4.5 (40% / 30% / 25%)", "auto")
        self.case_dla_mode.addItem("Manual Override", "manual")
        self.case_dla_mode.currentIndexChanged.connect(self._case_sync_dla)

        dla_row = QHBoxLayout()
        self.case_dla_override = spin(25.0, 0.0, 100.0, 1, 5.0, "%")
        self.case_dla_mult = spin(100.0, 0.0, 100.0, 1, 10.0, "%")
        dla_row.addWidget(self.case_dla_override)
        dla_row.addWidget(QLabel("Multiplier d"))
        dla_row.addWidget(self.case_dla_mult)

        self.case_wood_dla = QCheckBox("Wood structure DLA reduction (0.70x, Cl. 3.8.4.5.4)")
        dla_form.addRow("DLA Mode", self.case_dla_mode)
        dla_form.addRow("Manual DLA", dla_row)
        dla_form.addRow("", self.case_wood_dla)
        code_lay.addLayout(dla_form)

        # Table 3.6 MPF row
        mpf_hdr = QHBoxLayout()
        mpf_hdr.addWidget(QLabel("Multi-Lane Modification Factors (Table 3.6):"))
        b_mpf_reset = QPushButton("Reset S6-19")
        b_mpf_reset.clicked.connect(self._reset_mpf)
        mpf_hdr.addStretch(1)
        mpf_hdr.addWidget(b_mpf_reset)
        code_lay.addLayout(mpf_hdr)

        mpf_row = QHBoxLayout()
        self.mpf_spins = []
        for idx, val in enumerate(CSA_S6_19_MPF):
            lbl = f"{idx + 1}+" if idx == 5 else f"{idx + 1}L"
            mpf_row.addWidget(QLabel(lbl))
            sp = spin(val, 0.0, 2.0, 2, 0.05)
            sp.setMaximumWidth(64)
            self.mpf_spins.append(sp)
            mpf_row.addWidget(sp)
        code_lay.addLayout(mpf_row)
        top.addWidget(code_box, 5)
        outer.addLayout(top)

        # Middle: Sub-load cases builder
        sc_box = QGroupBox("Sub-Load Cases (Vehicle + Assigned Lanes + Min/Max Loaded Lanes)")
        sc_lay = QVBoxLayout(sc_box)

        add_bar = QHBoxLayout()
        self.sc_vehicle = QComboBox()
        self.sc_scale = spin(1.0, 0.01, 100.0, 2, 0.1, "x")
        self.sc_min_loaded = QSpinBox()
        self.sc_min_loaded.setRange(1, 12)
        self.sc_min_loaded.setValue(1)
        self.sc_max_loaded = QSpinBox()
        self.sc_max_loaded.setRange(1, 12)
        self.sc_max_loaded.setValue(2)
        b_add_sc = QPushButton("Add Sub-Case")
        b_add_sc.clicked.connect(self._sc_add)
        b_rem_sc = QPushButton("Remove Selected")
        b_rem_sc.clicked.connect(self._sc_remove)

        add_bar.addWidget(QLabel("Vehicle:"))
        add_bar.addWidget(self.sc_vehicle, 1)
        add_bar.addWidget(QLabel("Scale:"))
        add_bar.addWidget(self.sc_scale)
        add_bar.addWidget(QLabel("Min Lanes:"))
        add_bar.addWidget(self.sc_min_loaded)
        add_bar.addWidget(QLabel("Max Lanes:"))
        add_bar.addWidget(self.sc_max_loaded)
        add_bar.addWidget(b_add_sc)
        add_bar.addWidget(b_rem_sc)
        sc_lay.addLayout(add_bar)

        mid_split = QHBoxLayout()
        # Lane checklist
        lane_col = QVBoxLayout()
        lane_col.addWidget(QLabel("Select lanes for new sub-case:"))
        self.sc_lane_list = QListWidget()
        self.sc_lane_list.setMaximumHeight(110)
        lane_col.addWidget(self.sc_lane_list)
        mid_split.addLayout(lane_col, 2)

        # Active sub-cases table
        self.sc_table = QTableWidget(0, 5)
        self.sc_table.setHorizontalHeaderLabels(
            ["Vehicle", "Assigned Lanes", "Scale", "Min Loaded", "Max Loaded"])
        self.sc_table.verticalHeader().setVisible(False)
        self.sc_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.sc_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.sc_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.sc_table.setMaximumHeight(130)
        mid_split.addWidget(self.sc_table, 5)
        sc_lay.addLayout(mid_split)
        outer.addWidget(sc_box)

        # Bottom: Run controls & Envelope Results Preview
        res_box = QGroupBox("Analysis & Envelope Results")
        res_lay = QVBoxLayout(res_box)

        run_row = QHBoxLayout()
        self.btn_run_case = QPushButton("Run Moving Load Analysis")
        self.btn_run_case.setDefault(True)
        self.btn_run_case.clicked.connect(self._run_analysis)
        self.res_comp_combo = QComboBox()
        for comp in ("My", "Vz", "Vy", "Mz", "Fx", "Mx"):
            self.res_comp_combo.addItem(comp, comp)
        self.res_comp_combo.currentIndexChanged.connect(self._refresh_results_table)
        self.btn_export_gov = QPushButton("Export Governing Position to Static Case")
        self.btn_export_gov.setEnabled(False)
        self.btn_export_gov.clicked.connect(self._export_governing)
        self.btn_apply_view = QPushButton("Apply Envelopes to 3D View")
        self.btn_apply_view.setEnabled(False)
        self.btn_apply_view.clicked.connect(self.accept)

        run_row.addWidget(self.btn_run_case)
        run_row.addWidget(QLabel("Component:"))
        run_row.addWidget(self.res_comp_combo)
        run_row.addStretch(1)
        run_row.addWidget(self.btn_export_gov)
        run_row.addWidget(self.btn_apply_view)
        res_lay.addLayout(run_row)

        self.res_table = QTableWidget(0, 5)
        self.res_table.setHorizontalHeaderLabels(
            ["Element", "Max Envelope", "Min Envelope", "Abs Peak", "Governing Placement"])
        self.res_table.verticalHeader().setVisible(False)
        self.res_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.res_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.res_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.res_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        res_lay.addWidget(self.res_table, 1)
        outer.addWidget(res_box, 1)

        self.tabs.addTab(page, "3. Moving Load Cases")
        self._case_sync_dla()

    def _build_footer(self) -> None:
        row = QHBoxLayout()
        self.btn_prev = QPushButton("<- Previous Step")
        self.btn_prev.clicked.connect(
            lambda: self.tabs.setCurrentIndex(max(0, self.tabs.currentIndex() - 1)))
        self.btn_next = QPushButton("Next Step ->")
        self.btn_next.clicked.connect(
            lambda: self.tabs.setCurrentIndex(min(2, self.tabs.currentIndex() + 1)))
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setMaximumWidth(220)
        self.status = QLabel("Ready.")
        self.status.setStyleSheet(f"color:{theme.MUTED}; font-size:11px;")
        btn_save_close = QPushButton("Save & Close")
        btn_save_close.clicked.connect(self._save_and_accept)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)

        row.addWidget(self.btn_prev)
        row.addWidget(self.btn_next)
        row.addWidget(self.progress)
        row.addWidget(self.status, 1)
        row.addWidget(btn_save_close)
        row.addWidget(btn_cancel)
        self.body.addLayout(row)

    def _on_tab_changed(self, idx: int) -> None:
        self._sync_footer_nav()
        if idx == 1:
            self._lane_update_preview()
        else:
            self._clear_viewport_preview()
        if idx == 2:
            self._case_refresh_lists()

    def _sync_footer_nav(self) -> None:
        idx = self.tabs.currentIndex()
        self.btn_prev.setEnabled(idx > 0)
        self.btn_next.setEnabled(idx < 2)

    def _reset_mpf(self) -> None:
        for sp, val in zip(self.mpf_spins, CSA_S6_19_MPF):
            sp.setValue(val)

    def _case_sync_dla(self) -> None:
        manual = (self.case_dla_mode.currentData() == "manual")
        self.case_dla_override.setEnabled(manual)

    def _case_refresh_lists(self) -> None:
        # Refresh vehicles combo & lane checklist in Step 3
        cur_v = self.sc_vehicle.currentData()
        self.sc_vehicle.blockSignals(True)
        self.sc_vehicle.clear()
        for tag in sorted(self.vehicles):
            v = self.vehicles[tag]
            self.sc_vehicle.addItem(f"[{tag}] {v.name} ({v.model})", tag)
        if cur_v is not None:
            idx = self.sc_vehicle.findData(cur_v)
            if idx >= 0:
                self.sc_vehicle.setCurrentIndex(idx)
        self.sc_vehicle.blockSignals(False)

        self.sc_lane_list.clear()
        for tag in sorted(self.lanes):
            ln = self.lanes[tag]
            it = QListWidgetItem(
                f"[{tag}] {ln.name}  (L={ln.length/1000:.1f}m, e={ln.offset/1000:+.2f}m)")
            it.setData(Qt.UserRole, tag)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked)
            self.sc_lane_list.addItem(it)
        if self.lanes:
            self.sc_max_loaded.setValue(max(1, len(self.lanes)))

        # Refresh saved cases combo
        self.case_selector.blockSignals(True)
        self.case_selector.clear()
        for name in sorted(self.cases):
            self.case_selector.addItem(name, name)
        if self._cur_case_name in self.cases:
            self.case_selector.setCurrentIndex(
                self.case_selector.findData(self._cur_case_name))
        self.case_selector.blockSignals(False)

    def _case_selected(self, *_args) -> None:
        if self._case_loading:
            return
        name = self.case_selector.currentData()
        if name and name in self.cases:
            self._case_load(str(name))

    def _case_load(self, name: str) -> None:
        c = self.cases.get(name)
        if c is None:
            return
        self._case_loading = True
        self._cur_case_name = name
        self.case_name_edit.setText(c.name)
        self.case_solver_mode.setCurrentIndex(
            max(0, self.case_solver_mode.findData(c.solver_mode)))
        self.case_load_mode.setCurrentIndex(
            max(0, self.case_load_mode.findData(c.load_mode)))
        self.case_scale.setValue(float(c.scale_factor))
        self.case_sweep.setValue(float(c.sweep_increment))
        if c.dla_override is None:
            self.case_dla_mode.setCurrentIndex(0)
        else:
            self.case_dla_mode.setCurrentIndex(1)
            self.case_dla_override.setValue(float(c.dla_override) * 100.0)
        self.case_dla_mult.setValue(float(c.dla_multiplier) * 100.0)
        self.case_wood_dla.setChecked(bool(c.wood_dla_reduction))
        for sp, val in zip(self.mpf_spins, c.mpf_table or CSA_S6_19_MPF):
            sp.setValue(float(val))
        self._sc_populate_table(c.effective_subcases())
        self._case_loading = False
        self._case_sync_dla()

    def _case_new(self) -> None:
        self._case_loading = True
        self._cur_case_name = None
        base = "LL_CSA"
        idx = 1
        name = base
        while name in self.cases:
            idx += 1
            name = f"{base}_{idx}"
        self.case_name_edit.setText(name)
        self.case_solver_mode.setCurrentIndex(0)
        self.case_load_mode.setCurrentIndex(0)
        self.case_scale.setValue(1.0)
        self.case_sweep.setValue(0.50)
        self.case_dla_mode.setCurrentIndex(0)
        self.case_dla_mult.setValue(100.0)
        self.case_wood_dla.setChecked(False)
        self._reset_mpf()
        # Auto-seed one sub-case if vehicles and lanes exist
        default_scs = []
        if self.vehicles and self.lanes:
            vtag = sorted(self.vehicles)[0]
            ltags = sorted(self.lanes)
            default_scs.append(LiveLoadSubCase(vtag, ltags, 1.0, 1, len(ltags)))
        self._sc_populate_table(default_scs)
        self._case_loading = False
        self._case_sync_dla()

    def _case_delete(self) -> None:
        name = self.case_selector.currentData()
        if name and name in self.cases:
            del self.cases[name]
            self._cur_case_name = None
            self._case_refresh_lists()
            if self.cases:
                self._case_load(sorted(self.cases)[0])
            else:
                self._case_new()

    def _sc_populate_table(self, subcases: Sequence[LiveLoadSubCase]) -> None:
        self.sc_table.setRowCount(0)
        for sc in subcases:
            self._sc_append_row(sc)

    def _sc_append_row(self, sc: LiveLoadSubCase) -> None:
        r = self.sc_table.rowCount()
        self.sc_table.insertRow(r)
        v = self.vehicles.get(sc.vehicle_tag)
        vname = v.name if v else f"Vehicle {sc.vehicle_tag}"
        lnames = ", ".join(
            self.lanes[t].name if t in self.lanes else f"Lane {t}"
            for t in sc.lane_tags
        )
        vals = [vname, lnames, f"{sc.scale_factor:g}",
                str(sc.min_loaded), str(sc.max_loaded)]
        for c, txt in enumerate(vals):
            it = QTableWidgetItem(txt)
            if c == 0:
                it.setData(Qt.UserRole, sc.to_dict())
            self.sc_table.setItem(r, c, it)

    def _sc_add(self) -> None:
        vtag = self.sc_vehicle.currentData()
        if vtag is None:
            QMessageBox.warning(self, "Moving Load Cases",
                                "Define at least one vehicle in Step 1 first.")
            return
        ltags = []
        for i in range(self.sc_lane_list.count()):
            it = self.sc_lane_list.item(i)
            if it.checkState() == Qt.Checked:
                ltags.append(int(it.data(Qt.UserRole)))
        if not ltags:
            QMessageBox.warning(self, "Moving Load Cases",
                                "Check at least one traffic lane to assign.")
            return
        mn = min(self.sc_min_loaded.value(), len(ltags))
        mx = max(mn, min(self.sc_max_loaded.value(), len(ltags)))
        sc = LiveLoadSubCase(
            vehicle_tag=int(vtag),
            lane_tags=ltags,
            scale_factor=self.sc_scale.value(),
            min_loaded=mn,
            max_loaded=mx,
        )
        self._sc_append_row(sc)

    def _sc_remove(self) -> None:
        rows = sorted({idx.row() for idx in self.sc_table.selectionModel().selectedRows()},
                      reverse=True)
        for r in rows:
            self.sc_table.removeRow(r)

    def _sc_collect(self) -> List[LiveLoadSubCase]:
        out: List[LiveLoadSubCase] = []
        for r in range(self.sc_table.rowCount()):
            it = self.sc_table.item(r, 0)
            if it is not None:
                data = it.data(Qt.UserRole)
                if isinstance(data, dict):
                    out.append(LiveLoadSubCase.from_dict(data))
        return out

    def _build_current_case(self) -> LiveLoadCase:
        name = self.case_name_edit.text().strip() or "LL_CSA"
        scs = self._sc_collect()
        if not scs and self.vehicles and self.lanes:
            vtag = int(self.sc_vehicle.currentData() or sorted(self.vehicles)[0])
            ltags = sorted(self.lanes)
            scs = [LiveLoadSubCase(vtag, ltags, 1.0, 1, len(ltags))]
        v0 = scs[0].vehicle_tag if scs else 0
        l0 = scs[0].lane_tags[0] if (scs and scs[0].lane_tags) else 0
        veh = self.vehicles.get(v0)
        udl = float(veh.lane_udl) if veh else 9.0
        manual = (self.case_dla_mode.currentData() == "manual")
        return LiveLoadCase(
            name=name,
            vehicle_tag=v0,
            lane_tag=l0,
            lane_udl=udl,
            dla_override=(self.case_dla_override.value() / 100.0 if manual else None),
            dla_multiplier=self.case_dla_mult.value() / 100.0,
            subcases=scs,
            mpf_table=[sp.value() for sp in self.mpf_spins],
            load_mode=str(self.case_load_mode.currentData() or "envelope"),
            scale_factor=self.case_scale.value(),
            solver_mode=str(self.case_solver_mode.currentData() or "auto"),
            sweep_increment=self.case_sweep.value(),
            wood_dla_reduction=self.case_wood_dla.isChecked(),
        )

    def _sync_working_data_to_project(self) -> None:
        self.project.vehicles = {
            tag: Vehicle.from_dict(v.to_dict())
            for tag, v in self.vehicles.items()
        }
        self.project.lanes = {
            tag: Lane.from_dict(l.to_dict())
            for tag, l in self.lanes.items() if l.length > 1e-6
        }
        self.project.live_load_cases = {
            name: LiveLoadCase.from_dict(c.to_dict())
            for name, c in self.cases.items()
        }

    def _save_and_accept(self) -> None:
        # Persist current case if valid subcases exist
        if self._sc_collect():
            case = self._build_current_case()
            self.cases[case.name] = case
            self._cur_case_name = case.name
        self._sync_working_data_to_project()
        self.accept()

    def _run_analysis(self) -> None:
        if not self.vehicles:
            QMessageBox.warning(self, "Moving Load Analysis",
                                "Define at least one vehicle in Step 1.")
            return
        if not self.lanes:
            QMessageBox.warning(self, "Moving Load Analysis",
                                "Define at least one traffic lane in Step 2.")
            return
        case = self._build_current_case()
        if not case.effective_subcases():
            QMessageBox.warning(self, "Moving Load Analysis",
                                "Add at least one sub-load case assigning a vehicle to lanes.")
            return
        self.cases[case.name] = case
        self._cur_case_name = case.name
        self._case_refresh_lists()
        self._sync_working_data_to_project()

        self.progress.setValue(0)
        self.status.setText("Running moving-load analysis...")

        def progress(frac: float, msg: str) -> None:
            self.progress.setValue(int(max(0.0, min(1.0, frac)) * 1000))
            self.status.setText(msg)
            QApplication.processEvents()

        solver_mode = str(case.solver_mode or "auto").lower()
        use_1d = (solver_mode == "1d_beam")
        if solver_mode == "auto":
            # Use 1D only if every referenced lane explicitly requested 1d_beam
            ref_lanes = [self.project.lanes[t]
                         for sc in case.effective_subcases()
                         for t in sc.lane_tags if t in self.project.lanes]
            use_1d = bool(ref_lanes) and all(
                ln.distribution_mode == "1d_beam" for ln in ref_lanes)

        try:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            if use_1d:
                self._run_1d_fallback(case, progress)
            else:
                self.results_3d = analyze_3d_moving_load(
                    self.project, case, progress=progress)
                self.results_1d = None
                self.ran_case_name = case.name
        except Exception as exc:
            self.status.setText(f"Error: {exc}")
            QMessageBox.warning(self, "Moving Load Analysis", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()

        self.progress.setValue(1000)
        self.btn_apply_view.setEnabled(True)
        self.btn_export_gov.setEnabled(self.results_3d is not None)
        self._refresh_results_table()
        if self.results_3d is not None:
            self.status.setText(
                f"3D analysis complete: {len(self.results_3d.element_max)} members evaluated.")
        else:
            self.status.setText("1D moving-load analysis complete.")

    def _run_1d_fallback(self, case: LiveLoadCase, progress) -> None:
        sc = case.effective_subcases()[0]
        veh = self.project.vehicles[sc.vehicle_tag]
        lane = self.project.lanes[sc.lane_tags[0]]
        tags = list(lane.element_tags) or [
            t for t, e in self.project.elements.items() if e.kind == "beam"
        ]
        chain = beam_chain_from_project(self.project, tags)
        if chain is None:
            raise ValueError("No continuous beam chain with supports was found for 1D mode.")
        spans, E_pa, I_m4, _note = chain
        self.chain_geometry = chain_geometry(self.project, tags)
        axles = [Axle(a, s) for a, s in veh.axles]
        cfg = LiveLoadConfig(
            E=E_pa, I=I_m4, elems_per_span=20,
            truck_increment=max(0.05, case.sweep_increment),
            load_case=case.load_mode,
            dla_override=case.dla_override,
            dla_multiplier=case.dla_multiplier,
            lane_udl=veh.lane_udl,
            truck_model=veh.model,
            bcl_subdivision=veh.bcl_subdivision,
            lane_name=lane.name,
            lane_start=0.0,
            lane_end=lane.length / 1000.0,
            lane_offset=lane.offset / 1000.0,
            direction_mode=lane.direction_mode,
            wood_dla_reduction=case.wood_dla_reduction,
            lane_truck_factor=veh.lane_truck_factor,
        )
        self.results_1d = analyze(spans, axles, cfg, progress)
        self.results_3d = None
        self.ran_case_name = case.name

    def _refresh_results_table(self) -> None:
        self.res_table.setRowCount(0)
        comp = str(self.res_comp_combo.currentData() or "My")
        is_mom = comp in ("Mx", "My", "Mz")
        scale = 1e-3 if is_mom else 1.0
        unit = "kN·m" if is_mom else "kN"

        if self.results_3d is not None:
            rows = self.results_3d.envelope_summary_rows(comp)
            for row in rows[:80]:
                r = self.res_table.rowCount()
                self.res_table.insertRow(r)
                gov = (row["gov_max"] if abs(row["max"]) >= abs(row["min"])
                       else row["gov_min"])
                pls = gov.get("placements") or []
                desc = ", ".join(
                    f"{pl['lane_name']}: {pl['vehicle_name']}@{pl['lead_m']:.1f}m "
                    f"({pl['load_kind']}, {pl['direction'][0].upper()})"
                    for pl in pls
                )
                if gov.get("n_lanes", 1) > 1:
                    desc = f"[MPF={gov.get('mpf', 1.0):.2f}] " + desc
                vals = [
                    str(row["elem"]),
                    f"{row['max'] * scale:+.2f} {unit}",
                    f"{row['min'] * scale:+.2f} {unit}",
                    f"{row['abs_peak'] * scale:.2f} {unit}",
                    desc,
                ]
                for c, txt in enumerate(vals):
                    it = QTableWidgetItem(txt)
                    if c == 0:
                        it.setData(Qt.UserRole, (row["elem"],
                                                 "max" if abs(row["max"]) >= abs(row["min"]) else "min"))
                    self.res_table.setItem(r, c, it)
        elif self.results_1d is not None:
            sel = self.results_1d.selected
            pts = sel.moment if is_mom else sel.shear
            if pts:
                r = self.res_table.rowCount()
                self.res_table.insertRow(r)
                mx = max(p.max for p in pts)
                mn = min(p.min for p in pts)
                vals = ["1D Spine", f"{mx:+.2f} {unit}", f"{mn:+.2f} {unit}",
                        f"{max(abs(mx), abs(mn)):.2f} {unit}",
                        self.results_1d.config.lane_name]
                for c, txt in enumerate(vals):
                    self.res_table.setItem(r, c, QTableWidgetItem(txt))

    def _export_governing(self) -> None:
        if self.results_3d is None:
            return
        comp = str(self.res_comp_combo.currentData() or "My")
        elem_tag = None
        extreme = "max"
        rows = self.res_table.selectionModel().selectedRows()
        if rows:
            it = self.res_table.item(rows[0].row(), 0)
            if it and isinstance(it.data(Qt.UserRole), tuple):
                elem_tag, extreme = it.data(Qt.UserRole)
        try:
            cname = export_governing_static_case(
                self.project, self.results_3d,
                elem_tag=elem_tag, component=comp, extreme=extreme,
            )
        except Exception as exc:
            QMessageBox.warning(self, "Export Governing Position", str(exc))
            return
        self.exported_static_cases.append(cname)
        self.status.setText(f"Created static OpenSees load case '{cname}'.")
        QMessageBox.information(
            self, "Exported Governing Position",
            f"Created static load case '{cname}' with the governing wheel loads "
            "(including DLA and Multi-Presence Factor). You can now run Static "
            "Analysis or export OpenSees Tcl for this case."
        )
