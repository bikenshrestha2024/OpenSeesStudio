"""Dialog boxes for model generation, loads and analysis settings."""

from __future__ import annotations

import copy
import math
from typing import Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox,
                               QCompleter, QDialog,
                               QDialogButtonBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QGridLayout,
                               QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem,
                               QMenu, QMessageBox, QPushButton, QRadioButton,
                               QSpinBox, QTableWidget, QTableWidgetItem,
                               QTabWidget, QVBoxLayout, QWidget)

from . import steelsections, theme
from .groundmotion import load_ground_motion
from .hinge_catalog import (MATERIALS as HINGE_MATERIALS,
                            SPRING_HINGE_MATERIALS,
                            image_path as hinge_image)
from .model import (BRICK_KINDS, CATEGORY_OPENSEES_KINDS, COMBINATION_KINDS,
                    ELEMENT_KINDS, LOADCASE_KINDS, LOAD_DIRECTIONS,
                    MATERIAL_KINDS,
                    SECTION_SHAPES, SHAPE_LABELS, SHELL_LABELS,
                    SHELL_QUAD_TYPES, SHELL_TRI_TYPES, SHELL_TYPES,
                    SOLID_KINDS, SOLID_LABELS, TET_KINDS,
                    Element, LoadCase, LoadCombination, Material, Project,
                    Section, TimeHistoryCase,
                    create_material_template, fmt)
from .units import UNITS


# --------------------------------------------------------------------------- #
# widgets
# --------------------------------------------------------------------------- #
def spin(value: float = 0.0, lo: float = -1e9, hi: float = 1e9, dec: int = 3,
         step: float = 100.0, suffix: str = "") -> QDoubleSpinBox:
    w = QDoubleSpinBox()
    w.setRange(lo, hi)
    w.setDecimals(dec)
    w.setSingleStep(step)
    w.setValue(value)
    if suffix:
        w.setSuffix(" " + suffix)
    w.setKeyboardTracking(False)
    return w


def int_spin(value: int = 1, lo: int = 1, hi: int = 100000) -> QSpinBox:
    w = QSpinBox()
    w.setRange(lo, hi)
    w.setValue(value)
    return w


def hint(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setStyleSheet(f"color: {theme.MUTED}; font-size: 11px;")
    lab.setWordWrap(True)
    return lab


def title_label(text: str) -> QLabel:
    lab = QLabel(text)
    f = QFont("Segoe UI", 9, QFont.Bold)
    lab.setFont(f)
    lab.setStyleSheet(f"color: {theme.ACCENT_DARK}; margin-top: 2px;")
    return lab


class BaseDialog(QDialog):
    def __init__(self, title: str, parent=None, width: int = 460) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(width)
        self.setModal(True)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(14, 12, 14, 12)
        self.body.setSpacing(9)

    def buttons(self, ok_text: str = "Apply", cancel_text: str = "Close") -> None:
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton(cancel_text)
        cancel.clicked.connect(self.reject)
        ok = QPushButton(ok_text)
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        self.body.addLayout(row)


def _list_line(text: str) -> str:
    return text.replace(" ", "")


def parse_tags(text: str) -> List[int]:
    out: List[int] = []
    for part in _list_line(text).split(","):
        if not part:
            continue
        if "-" in part[1:]:
            a, b = part.split("-", 1)
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return out


# --------------------------------------------------------------------------- #
# node / element
# --------------------------------------------------------------------------- #
class NodeDialog(BaseDialog):
    def __init__(self, project: Project, parent=None) -> None:
        super().__init__("Create Nodes", parent, 420)
        self.project = project
        self.body.addWidget(title_label("Coordinates"))
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self.x = spin(0.0, -1e12, 1e12, UNITS.length_decimals,
                        UNITS.length(100.0), UNITS.length_unit)
        self.y = spin(0.0, -1e12, 1e12, UNITS.length_decimals,
                        UNITS.length(100.0), UNITS.length_unit)
        self.z = spin(0.0, -1e12, 1e12, UNITS.length_decimals,
                        UNITS.length(100.0), UNITS.length_unit)
        form.addRow("X", self.x)
        form.addRow("Y", self.y)
        form.addRow("Z", self.z)
        self.body.addLayout(form)

        self.body.addWidget(title_label("Repeat"))
        grid = QGridLayout()
        self.count = int_spin(1, 1, 500)
        self.dx = spin(0.0, -1e12, 1e12, UNITS.length_decimals,
                         UNITS.length(100.0), UNITS.length_unit)
        self.dy = spin(0.0, -1e12, 1e12, UNITS.length_decimals,
                         UNITS.length(100.0), UNITS.length_unit)
        self.dz = spin(0.0, -1e12, 1e12, UNITS.length_decimals,
                         UNITS.length(100.0), UNITS.length_unit)
        grid.addWidget(QLabel("Number of nodes"), 0, 0)
        grid.addWidget(self.count, 0, 1)
        grid.addWidget(QLabel("ΔX  ΔY  ΔZ  spacing"), 1, 0, 1, 2)
        row = QHBoxLayout()
        row.addWidget(self.dx); row.addWidget(self.dy); row.addWidget(self.dz)
        grid.addLayout(row, 2, 0, 1, 2)
        self.body.addLayout(grid)
        self.body.addWidget(hint("Node tags are assigned automatically. "
                                 "Repeated nodes are spaced by (ΔX, ΔY, ΔZ) each step."))
        self.buttons("Create")

    def positions(self) -> List[Tuple[float, float, float]]:
        n = self.count.value()
        return [(UNITS.length_base(self.x.value() + i * self.dx.value()),
                 UNITS.length_base(self.y.value() + i * self.dy.value()),
                 UNITS.length_base(self.z.value() + i * self.dz.value())) for i in range(n)]


class ElementDialog(BaseDialog):
    def __init__(self, project: Project, selected_nodes: List[int], parent=None) -> None:
        super().__init__("Create Elements", parent, 470)
        self.project = project
        self.body.addWidget(title_label("Element type"))
        self.kind = QComboBox()
        self.kind.addItem("Beam  (elasticBeamColumn, 2 nodes)", "beam")
        self.kind.addItem("Truss (2 nodes)", "truss")
        self.kind.addItem("Tension-only truss (2 nodes)", "truss_tension")
        self.kind.addItem("Compression-only truss (2 nodes)", "truss_compression")
        self.kind.addItem("Cable (corotTruss, tension-only, 2 nodes)", "cable")
        self.kind.addItem("Nonlinear frame - forceBeamColumn (fibre, 2 nodes)",
                          "force_beam")
        self.kind.addItem("Nonlinear frame - dispBeamColumn (fibre, 2 nodes)",
                          "disp_beam")
        self.kind.addItem("Shell (ShellMITC4, 4 nodes)", "shell")
        self.kind.addItem("3D Brick - stdBrick (8 nodes)", "brick")
        self.kind.addItem("3D Brick - bbarBrick (8 nodes, B-bar)", "bbar_brick")
        self.kind.addItem("3D Brick - SSPbrick (8 nodes, single-point)", "ssp_brick")
        self.kind.addItem("3D Tetrahedron - FourNodeTetrahedron (4 nodes)", "tet")
        self.kind.currentIndexChanged.connect(self._sync)
        self.body.addWidget(self.kind)

        form = QFormLayout()
        self._form = form
        self.nodes = QLineEdit(", ".join(str(t) for t in selected_nodes))
        self.nodes.setPlaceholderText("e.g. 1, 2")
        form.addRow("Node i, j [, k, l]", self.nodes)
        self.mat = QComboBox()
        for m in project.materials.values():
            self.mat.addItem(f"{m.tag}  {m.name}", m.tag)
        self.sec = QComboBox()
        for s in project.sections.values():
            self.sec.addItem(f"{s.tag}  {s.name}", s.tag)
        form.addRow("Material", self.mat)
        form.addRow("Section", self.sec)
        self.body.addLayout(form)

        self.orient_box = QGroupBox("Beam orientation (local z axis)")
        ob = QVBoxLayout(self.orient_box)
        self.auto = QCheckBox("Automatic (global Z, or global X for vertical members)")
        self.auto.setChecked(True)
        ob.addWidget(self.auto)
        row = QHBoxLayout()
        self.vx = spin(0.0, -1, 1, 3, 0.1)
        self.vy = spin(0.0, -1, 1, 3, 0.1)
        self.vz = spin(1.0, -1, 1, 3, 0.1)
        row.addWidget(QLabel("vecxz"))
        row.addWidget(self.vx); row.addWidget(self.vy); row.addWidget(self.vz)
        ob.addLayout(row)
        self.auto.toggled.connect(lambda on: [w.setEnabled(not on) for w in (self.vx, self.vy, self.vz)])
        [w.setEnabled(False) for w in (self.vx, self.vy, self.vz)]
        self.body.addWidget(self.orient_box)

        self.shell_box = QGroupBox("Shell formulation & thickness")
        sb = QFormLayout(self.shell_box)
        self.shell_type = QComboBox()
        for key in SHELL_TYPES:
            self.shell_type.addItem(SHELL_LABELS[key], key)
        self.shell_type.currentIndexChanged.connect(self._sync)
        self.thickness = spin(UNITS.length(100.0), UNITS.length(0.001), UNITS.length(1e7),
                              UNITS.length_decimals, UNITS.length(10.0), UNITS.length_unit)
        sb.addRow("Shell type", self.shell_type)
        sb.addRow("Thickness", self.thickness)
        self.body.addWidget(self.shell_box)
        self.shell_box.setVisible(False)

        self.frame_box = QGroupBox("Fibre section and beam integration")
        ff = QFormLayout(self.frame_box)
        self.integration = QComboBox()
        for name in ("Lobatto", "Legendre", "NewtonCotes", "Radau"):
            self.integration.addItem(name, name)
        self.int_points = int_spin(5, 2, 40)
        ff.addRow("Integration", self.integration)
        ff.addRow("Integration points", self.int_points)
        self.body.addWidget(self.frame_box)
        self.frame_box.setVisible(False)

        self.solid_box = QGroupBox("3D solid element")
        slay = QVBoxLayout(self.solid_box)
        self.solid_guide = hint("")
        slay.addWidget(self.solid_guide)
        self.body.addWidget(self.solid_box)
        self.solid_box.setVisible(False)

        self.orient_box.setVisible(True)

        self.body.addWidget(hint("Tip: select nodes in the viewport first; their tags "
                                 "are filled in automatically. Cable elements use "
                                 "corotTruss with TensionOnly; give them a sag or lateral "
                                 "restraint so they are not perfectly straight. "
                                 "Nonlinear frames build a fibre section from the "
                                 "selected section and material."))
        self._sync()
        self.buttons("Create")

    def _sync(self) -> None:
        kind = self.kind.currentData()
        is_solid = kind in SOLID_KINDS
        self.shell_box.setVisible(kind == "shell")
        self.orient_box.setVisible(kind in ("beam", "force_beam", "disp_beam"))
        self.frame_box.setVisible(kind in ("force_beam", "disp_beam"))
        self.solid_box.setVisible(is_solid)
        self.sec.setVisible(not is_solid)
        sec_label = self._form.labelForField(self.sec)
        if sec_label is not None:
            sec_label.setVisible(not is_solid)
        nodes_label = self._form.labelForField(self.nodes)
        if kind in BRICK_KINDS:
            if nodes_label is not None:
                nodes_label.setText("Nodes (8 per brick)")
            self.nodes.setPlaceholderText("e.g. 1, 2, 3, 4, 5, 6, 7, 8")
            self.solid_guide.setText(
                "8-node hexahedral brick: enter bottom face nodes 1–4 CCW, "
                "then top face nodes 5–8 directly above 1–4. Uses ElasticIsotropic "
                "(E, ν, ρ) with 3 translational DOFs per node.")
        elif kind in TET_KINDS:
            if nodes_label is not None:
                nodes_label.setText("Nodes (4 per tet)")
            self.nodes.setPlaceholderText("e.g. 1, 2, 3, 4")
            self.solid_guide.setText(
                "4-node linear tetrahedron: enter base triangle nodes 1–3 CCW "
                "and apex node 4. Uses ElasticIsotropic (E, ν, ρ) with 3 "
                "translational DOFs per node.")
        elif kind == "shell":
            st = str(self.shell_type.currentData() or "ShellMITC4")
            need = 3 if st in SHELL_TRI_TYPES else 4
            if nodes_label is not None:
                nodes_label.setText(f"Nodes ({need} per shell)")
            self.nodes.setPlaceholderText(
                "e.g. 1, 2, 3" if need == 3 else "e.g. 1, 2, 3, 4")
        else:
            if nodes_label is not None:
                nodes_label.setText("Node i, j")
            self.nodes.setPlaceholderText("e.g. 1, 2")

    def spec(self) -> dict:
        tags = parse_tags(self.nodes.text())
        vec = None if self.auto.isChecked() else [self.vx.value(), self.vy.value(), self.vz.value()]
        kind = self.kind.currentData()
        behavior = {"truss_tension": "tension",
                    "truss_compression": "compression"}.get(kind, "")
        real_kind = "truss" if kind in ("truss_tension", "truss_compression") else kind
        return {"kind": real_kind, "nodes": tags,
                "mat": self.mat.currentData(), "sec": self.sec.currentData(),
                "vecxz": vec if real_kind in ("beam", "force_beam", "disp_beam") else None,
                "thickness": UNITS.length_base(self.thickness.value()),
                "shell_type": str(self.shell_type.currentData() or "ShellMITC4"),
                "behavior": behavior,
                "integration": str(self.integration.currentData()),
                "integration_points": int(self.int_points.value())}


class SubdivideDialog(BaseDialog):
    def __init__(self, eligible: int, selected: int, parent=None) -> None:
        super().__init__("Subdivide Elements", parent, 440)
        self.eligible = eligible
        self.body.addWidget(title_label("Division"))
        row = QHBoxLayout()
        row.addWidget(QLabel("Number of divisions per element"))
        self.divisions = int_spin(2, 2, 200)
        self.divisions.setMinimumWidth(90)
        row.addWidget(self.divisions)
        row.addStretch(1)
        self.body.addLayout(row)
        self.summary = QLabel()
        self.summary.setStyleSheet(f"color:{theme.ACCENT_DARK}; font-weight:600;")
        self.body.addWidget(self.summary)
        if selected > eligible:
            self.body.addWidget(hint(
                f"{selected - eligible} selected element(s) are not two-node beams, "
                "frame members or trusses and will be left unchanged."))
        self.body.addWidget(hint(
            "Each selected element is replaced by equal-length segments. Intermediate "
            "nodes are created or reused, and element loads are carried onto the new "
            "segments."))
        self.divisions.valueChanged.connect(self._update_summary)
        self._update_summary()
        self.buttons("Subdivide")

    def _update_summary(self) -> None:
        n = self.divisions.value()
        self.summary.setText(
            f"{self.eligible} element(s) × {n} divisions = "
            f"{self.eligible * n} element(s)")

    def spec(self) -> int:
        return self.divisions.value()


class RenumberDialog(BaseDialog):
    """Renumber elements or nodes sequentially along a path or coordinate axes."""

    def __init__(self, project: Project,
                 selected_elements: Optional[List[int]] = None,
                 selected_nodes: Optional[List[int]] = None,
                 parent=None) -> None:
        super().__init__("Renumber Elements / Nodes", parent, 540)
        from .renumber import AXIS_CHOICES, sort_element_path, sort_elements_by_axes, sort_nodes_by_axes

        self.project = project
        self.selected_elements = [int(t) for t in (selected_elements or [])
                                  if int(t) in project.elements]
        self.selected_nodes = [int(t) for t in (selected_nodes or [])
                               if int(t) in project.nodes]
        self._sort_path = sort_element_path
        self._sort_elems = sort_elements_by_axes
        self._sort_nodes = sort_nodes_by_axes

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self.target = QComboBox()
        if self.selected_elements:
            self.target.addItem(
                f"Selected elements ({len(self.selected_elements)})", "sel_elements")
        self.target.addItem(f"All elements ({len(project.elements)})", "all_elements")
        if self.selected_nodes:
            self.target.addItem(
                f"Selected nodes ({len(self.selected_nodes)})", "sel_nodes")
        self.target.addItem(f"All nodes ({len(project.nodes)})", "all_nodes")

        self.order_mode = QComboBox()
        self.order_mode.addItem("Along connected path (traffic direction)", "path")
        self.order_mode.addItem("By coordinate axes (1st → 2nd → 3rd)", "axes")

        self.start_tag = int_spin(1, 1, 1000000)
        self.step = int_spin(1, 1, 1000)
        self.axis1 = QComboBox()
        self.axis2 = QComboBox()
        self.axis3 = QComboBox()
        for ax in AXIS_CHOICES:
            self.axis1.addItem(ax, ax)
            self.axis2.addItem(ax, ax)
            self.axis3.addItem(ax, ax)
        self.axis1.setCurrentText("+X")
        self.axis2.setCurrentText("+Y")
        self.axis3.setCurrentText("+Z")

        ax_row = QHBoxLayout()
        ax_row.addWidget(QLabel("1st:")); ax_row.addWidget(self.axis1)
        ax_row.addWidget(QLabel("2nd:")); ax_row.addWidget(self.axis2)
        ax_row.addWidget(QLabel("3rd:")); ax_row.addWidget(self.axis3)

        form.addRow("Target", self.target)
        form.addRow("Ordering", self.order_mode)
        form.addRow("Start tag", self.start_tag)
        form.addRow("Increment", self.step)
        form.addRow("Sort axes", ax_row)
        self.body.addLayout(form)

        self.preview_label = QLabel()
        self.preview_label.setStyleSheet(f"color:{theme.ACCENT_DARK}; font-weight:600;")
        self.body.addWidget(self.preview_label)

        self.preview_table = QTableWidget(0, 3)
        self.preview_table.setHorizontalHeaderLabels(["Order", "Current Tag", "New Tag"])
        self.preview_table.verticalHeader().setVisible(False)
        self.preview_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.preview_table.horizontalHeader().setStretchLastSection(True)
        self.preview_table.setMaximumHeight(190)
        self.body.addWidget(self.preview_table)
        self.body.addWidget(hint(
            "All element loads, nodal loads, supports, springs, constraints, hinges, "
            "traffic lanes, and groups are automatically updated to the new tags."))

        for w in (self.target, self.order_mode, self.axis1, self.axis2, self.axis3):
            w.currentIndexChanged.connect(self._refresh_preview)
        self.start_tag.valueChanged.connect(self._refresh_preview)
        self.step.valueChanged.connect(self._refresh_preview)
        self._refresh_preview()
        self.buttons("Renumber")

    def ordered_tags(self) -> Tuple[str, List[int]]:
        tgt = str(self.target.currentData())
        mode = str(self.order_mode.currentData())
        axes = (self.axis1.currentText(), self.axis2.currentText(), self.axis3.currentText())
        if tgt in ("sel_nodes", "all_nodes"):
            tags = self.selected_nodes if tgt == "sel_nodes" else sorted(self.project.nodes)
            return "nodes", self._sort_nodes(self.project, tags, axes)
        tags = self.selected_elements if tgt == "sel_elements" else sorted(self.project.elements)
        if mode == "path":
            res = self._sort_path(self.project, tags, axis=axes[0])
            if res is not None and (len(res["element_tags"]) >= 2 or len(tags) <= 1):
                return "elements", list(res["element_tags"])
        return "elements", self._sort_elems(self.project, tags, axes)

    @property
    def entity_kind(self) -> str:
        tgt = str(self.target.currentData())
        return "nodes" if tgt in ("sel_nodes", "all_nodes") else "elements"

    def apply_renumber(self) -> Dict[int, int]:
        from .renumber import renumber_elements, renumber_nodes
        kind, ordered = self.ordered_tags()
        if not ordered:
            return {}
        if kind == "nodes":
            return renumber_nodes(
                self.project, ordered,
                start_tag=self.start_tag.value(), step=self.step.value(),
            )
        return renumber_elements(
            self.project, ordered,
            start_tag=self.start_tag.value(), step=self.step.value(),
        )

    def _refresh_preview(self) -> None:
        tgt = str(self.target.currentData())
        is_nodes = tgt in ("sel_nodes", "all_nodes")
        if is_nodes and self.order_mode.currentData() == "path":
            self.order_mode.blockSignals(True)
            self.order_mode.setCurrentIndex(1)
            self.order_mode.blockSignals(False)
        is_path = (self.order_mode.currentData() == "path" and not is_nodes)
        self.axis2.setEnabled(not is_path)
        self.axis3.setEnabled(not is_path)

        kind, ordered = self.ordered_tags()
        s0 = self.start_tag.value()
        st = self.step.value()
        self.preview_label.setText(
            f"Will renumber {len(ordered)} {kind[:-1]}(s): {s0} .. {s0 + max(len(ordered) - 1, 0) * st}"
        )
        show = ordered[:25]
        self.preview_table.setRowCount(len(show))
        for i, old in enumerate(show):
            new_t = s0 + i * st
            for c, val in enumerate((str(i + 1), str(old), str(new_t))):
                item = QTableWidgetItem(val)
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.preview_table.setItem(i, c, item)

    def spec(self) -> dict:
        kind, ordered = self.ordered_tags()
        return {
            "entity": kind,
            "ordered_tags": ordered,
            "start_tag": self.start_tag.value(),
            "step": self.step.value(),
        }


class MeshShellDialog(BaseDialog):
    """OpenSees shell meshing dialog (block2D, mesh('quad'), mesh('tri'), structured tri)."""

    def __init__(self, project: Project, selected_shells: List[int],
                 parent=None) -> None:
        super().__init__("Mesh Shell (OpenSees)", parent, 520)
        self.project = project
        self.selected_shells = list(selected_shells)

        self.body.addWidget(title_label("Source"))
        mode_row = QHBoxLayout()
        self.mode_selected = QRadioButton(
            f"Selected shell(s) ({len(self.selected_shells)})")
        self.mode_new = QRadioButton("Generate new rectangular shell patch")
        if self.selected_shells:
            self.mode_selected.setChecked(True)
        else:
            self.mode_selected.setEnabled(False)
            self.mode_new.setChecked(True)
        mode_row.addWidget(self.mode_selected)
        mode_row.addWidget(self.mode_new)
        self.body.addLayout(mode_row)

        self.patch_box = QGroupBox("New shell patch geometry")
        pf = QFormLayout(self.patch_box)
        self.plane = QComboBox()
        self.plane.addItem("XY plane (horizontal slab / deck)", "xy")
        self.plane.addItem("XZ plane (vertical wall along X)", "xz")
        self.plane.addItem("YZ plane (vertical wall along Y)", "yz")
        self.ox = spin(0.0, -1e9, 1e9, UNITS.length_decimals, UNITS.length(500.0), UNITS.length_unit)
        self.oy = spin(0.0, -1e9, 1e9, UNITS.length_decimals, UNITS.length(500.0), UNITS.length_unit)
        self.oz = spin(0.0, -1e9, 1e9, UNITS.length_decimals, UNITS.length(500.0), UNITS.length_unit)
        orow = QHBoxLayout()
        orow.addWidget(QLabel("X")); orow.addWidget(self.ox)
        orow.addWidget(QLabel("Y")); orow.addWidget(self.oy)
        orow.addWidget(QLabel("Z")); orow.addWidget(self.oz)
        self.len_u = spin(UNITS.length(4000.0), UNITS.length(10.0), UNITS.length(1e8),
                          UNITS.length_decimals, UNITS.length(500.0), UNITS.length_unit)
        self.len_v = spin(UNITS.length(3000.0), UNITS.length(10.0), UNITS.length(1e8),
                          UNITS.length_decimals, UNITS.length(500.0), UNITS.length_unit)
        self.mat = QComboBox()
        for t, m in project.materials.items():
            self.mat.addItem(f"{t}: {m.name}", t)
        self.thickness = spin(UNITS.length(200.0), UNITS.length(1.0), UNITS.length(10000.0),
                              UNITS.length_decimals, UNITS.length(25.0), UNITS.length_unit)
        pf.addRow("Plane", self.plane)
        pf.addRow("Origin", orow)
        pf.addRow("Width (u)", self.len_u)
        pf.addRow("Length / Height (v)", self.len_v)
        pf.addRow("Material", self.mat)
        pf.addRow("Thickness", self.thickness)
        self.body.addWidget(self.patch_box)

        self.body.addWidget(title_label("OpenSees shell meshing options"))
        form = QFormLayout()
        self._mesh_form = form
        self.method = QComboBox()
        self.method.addItem("Structured Quad — OpenSees block2D (nx × ny)", "block2d")
        self.method.addItem("Mapped Quad — OpenSees mesh('quad') (target size)", "mesh_quad")
        self.method.addItem("Unstructured Tri — OpenSees mesh('tri') Delaunay", "mesh_tri")
        self.method.addItem("Structured Tri — Diagonal-split (nx × ny)", "structured_tri")
        self.shell_type = QComboBox()
        self.nx = int_spin(4, 1, 100)
        self.ny = int_spin(4, 1, 100)
        self.mesh_size = spin(UNITS.length(500.0), UNITS.length(5.0), UNITS.length(1e7),
                              UNITS.length_decimals, UNITS.length(100.0), UNITS.length_unit)
        form.addRow("Meshing method", self.method)
        form.addRow("Shell element", self.shell_type)
        form.addRow("Divisions nx", self.nx)
        form.addRow("Divisions ny", self.ny)
        form.addRow("Target mesh size", self.mesh_size)
        self.body.addLayout(form)

        self._hint = hint("")
        self.body.addWidget(self._hint)
        self.mode_selected.toggled.connect(self._sync)
        self.method.currentIndexChanged.connect(self._sync)
        self._sync()
        self.buttons("Mesh Shell")

    def _sync(self) -> None:
        self.patch_box.setVisible(self.mode_new.isChecked())
        method = str(self.method.currentData() or "block2d")
        is_tri = method in ("mesh_tri", "structured_tri")
        uses_size = method in ("mesh_quad", "mesh_tri")

        prev = self.shell_type.currentData()
        allowed = SHELL_TRI_TYPES if is_tri else SHELL_QUAD_TYPES
        self.shell_type.blockSignals(True)
        self.shell_type.clear()
        for key in allowed:
            self.shell_type.addItem(SHELL_LABELS[key], key)
        idx = self.shell_type.findData(prev)
        self.shell_type.setCurrentIndex(idx if idx >= 0 else 0)
        self.shell_type.blockSignals(False)

        self._mesh_form.setRowVisible(self.nx, not uses_size)
        self._mesh_form.setRowVisible(self.ny, not uses_size)
        self._mesh_form.setRowVisible(self.mesh_size, uses_size)
        if method == "block2d":
            self._hint.setText(
                "Uses OpenSees block2D to generate a structured nx × ny grid of "
                "4-node quadrilateral shell elements (ShellMITC4, ShellDKGQ, or ShellNLDKGQ).")
        elif method == "mesh_quad":
            self._hint.setText(
                "Uses OpenSees mesh('line') + mesh('quad') to generate mapped "
                "4-node quadrilateral shells at the target element size.")
        elif method == "mesh_tri":
            self._hint.setText(
                "Uses OpenSees mesh('line') + mesh('tri') (Triangle Delaunay) to "
                "generate 3-node triangular shells (ShellDKGT or ShellNLDKGT).")
        else:
            self._hint.setText(
                "Subdivides into nx × ny cells and splits each cell into 2 "
                "alternating 3-node triangular shells (ShellDKGT or ShellNLDKGT).")

    def spec(self) -> dict:
        plane = str(self.plane.currentData() or "xy")
        ox = UNITS.length_base(self.ox.value())
        oy = UNITS.length_base(self.oy.value())
        oz = UNITS.length_base(self.oz.value())
        lu = UNITS.length_base(self.len_u.value())
        lv = UNITS.length_base(self.len_v.value())
        if plane == "xy":
            corners = [(ox, oy, oz), (ox + lu, oy, oz),
                       (ox + lu, oy + lv, oz), (ox, oy + lv, oz)]
        elif plane == "xz":
            corners = [(ox, oy, oz), (ox + lu, oy, oz),
                       (ox + lu, oy, oz + lv), (ox, oy, oz + lv)]
        else:
            corners = [(ox, oy, oz), (ox, oy + lu, oz),
                       (ox, oy + lu, oz + lv), (ox, oy, oz + lv)]
        return {
            "mode": "selected" if self.mode_selected.isChecked() else "new",
            "method": str(self.method.currentData() or "block2d"),
            "shell_type": str(self.shell_type.currentData() or "ShellMITC4"),
            "nx": int(self.nx.value()),
            "ny": int(self.ny.value()),
            "mesh_size": UNITS.length_base(self.mesh_size.value()),
            "corners": corners,
            "mat": int(self.mat.currentData() or 1),
            "thickness": UNITS.length_base(self.thickness.value()),
        }


class MeshSolidDialog(BaseDialog):
    """OpenSees solid meshing dialog (block3D hexahedra, 5/6-tet, 1->8 tet refinement)."""

    def __init__(self, project: Project, selected_solids: List[int],
                 parent=None) -> None:
        super().__init__("Mesh Solid (OpenSees)", parent, 520)
        self.project = project
        self.selected_solids = list(selected_solids)
        self._has_sel_tets = any(
            project.elements[t].kind in TET_KINDS
            for t in self.selected_solids if t in project.elements)

        self.body.addWidget(title_label("Source"))
        mode_row = QHBoxLayout()
        self.mode_selected = QRadioButton(
            f"Selected solid(s) ({len(self.selected_solids)})")
        self.mode_new = QRadioButton("Generate new 3D solid block")
        if self.selected_solids:
            self.mode_selected.setChecked(True)
        else:
            self.mode_selected.setEnabled(False)
            self.mode_new.setChecked(True)
        mode_row.addWidget(self.mode_selected)
        mode_row.addWidget(self.mode_new)
        self.body.addLayout(mode_row)

        self.block_box = QGroupBox("New solid block geometry")
        bf = QFormLayout(self.block_box)
        self.ox = spin(0.0, -1e9, 1e9, UNITS.length_decimals, UNITS.length(500.0), UNITS.length_unit)
        self.oy = spin(0.0, -1e9, 1e9, UNITS.length_decimals, UNITS.length(500.0), UNITS.length_unit)
        self.oz = spin(0.0, -1e9, 1e9, UNITS.length_decimals, UNITS.length(500.0), UNITS.length_unit)
        orow = QHBoxLayout()
        orow.addWidget(QLabel("X")); orow.addWidget(self.ox)
        orow.addWidget(QLabel("Y")); orow.addWidget(self.oy)
        orow.addWidget(QLabel("Z")); orow.addWidget(self.oz)
        self.lx = spin(UNITS.length(4000.0), UNITS.length(10.0), UNITS.length(1e8),
                       UNITS.length_decimals, UNITS.length(500.0), UNITS.length_unit)
        self.ly = spin(UNITS.length(2000.0), UNITS.length(10.0), UNITS.length(1e8),
                       UNITS.length_decimals, UNITS.length(500.0), UNITS.length_unit)
        self.lz = spin(UNITS.length(2000.0), UNITS.length(10.0), UNITS.length(1e8),
                       UNITS.length_decimals, UNITS.length(500.0), UNITS.length_unit)
        self.mat = QComboBox()
        for t, m in project.materials.items():
            self.mat.addItem(f"{t}: {m.name}", t)
        bf.addRow("Origin", orow)
        bf.addRow("Length Lx", self.lx)
        bf.addRow("Width Ly", self.ly)
        bf.addRow("Height Lz", self.lz)
        bf.addRow("Material", self.mat)
        self.body.addWidget(self.block_box)

        self.body.addWidget(title_label("OpenSees solid meshing options"))
        form = QFormLayout()
        self._mesh_form = form
        self.method = QComboBox()
        self.method.addItem("Structured Brick — OpenSees block3D (nx × ny × nz)", "block3d")
        self.method.addItem("Tetrahedral — 5-Tet Kuhn (FourNodeTetrahedron)", "tet_kuhn5")
        self.method.addItem("Tetrahedral — 6-Tet Freudenthal (FourNodeTetrahedron)", "tet_freudenthal6")
        self.solid_kind = QComboBox()
        for key in BRICK_KINDS:
            self.solid_kind.addItem(SOLID_LABELS[key], key)
        self.nx = int_spin(2, 1, 50)
        self.ny = int_spin(2, 1, 50)
        self.nz = int_spin(2, 1, 50)
        self.tet_levels = int_spin(1, 1, 3)
        form.addRow("Meshing method", self.method)
        form.addRow("Brick element", self.solid_kind)
        form.addRow("Divisions nx", self.nx)
        form.addRow("Divisions ny", self.ny)
        form.addRow("Divisions nz", self.nz)
        form.addRow("Tet refinement levels (1→8)", self.tet_levels)
        self.body.addLayout(form)

        self._hint = hint("")
        self.body.addWidget(self._hint)
        self.mode_selected.toggled.connect(self._sync)
        self.method.currentIndexChanged.connect(self._sync)
        self._sync()
        self.buttons("Mesh Solid")

    def _sync(self) -> None:
        is_new = self.mode_new.isChecked()
        self.block_box.setVisible(is_new)
        method = str(self.method.currentData() or "block3d")
        is_brick = method == "block3d"
        self._mesh_form.setRowVisible(self.solid_kind, is_brick)
        self._mesh_form.setRowVisible(
            self.tet_levels, (not is_new) and self._has_sel_tets)
        if is_brick:
            self._hint.setText(
                "Uses OpenSees block3D to generate a structured nx × ny × nz mesh "
                "of 8-node hexahedral elements (stdBrick, bbarBrick, or SSPbrick).")
        elif method == "tet_kuhn5":
            self._hint.setText(
                "Decomposes each nx × ny × nz hexahedral cell with alternating "
                "parity into 5 conforming positive-volume FourNodeTetrahedron elements.")
        else:
            self._hint.setText(
                "Decomposes each nx × ny × nz hexahedral cell along the main diagonal "
                "into 6 conforming positive-volume FourNodeTetrahedron elements.")

    def spec(self) -> dict:
        ox = UNITS.length_base(self.ox.value())
        oy = UNITS.length_base(self.oy.value())
        oz = UNITS.length_base(self.oz.value())
        lx = UNITS.length_base(self.lx.value())
        ly = UNITS.length_base(self.ly.value())
        lz = UNITS.length_base(self.lz.value())
        corners8 = [
            (ox, oy, oz), (ox + lx, oy, oz),
            (ox + lx, oy + ly, oz), (ox, oy + ly, oz),
            (ox, oy, oz + lz), (ox + lx, oy, oz + lz),
            (ox + lx, oy + ly, oz + lz), (ox, oy + ly, oz + lz),
        ]
        return {
            "mode": "selected" if self.mode_selected.isChecked() else "new",
            "method": str(self.method.currentData() or "block3d"),
            "solid_kind": str(self.solid_kind.currentData() or "brick"),
            "nx": int(self.nx.value()),
            "ny": int(self.ny.value()),
            "nz": int(self.nz.value()),
            "tet_levels": int(self.tet_levels.value()),
            "corners8": corners8,
            "mat": int(self.mat.currentData() or 1),
        }


class SupportDialog(BaseDialog):
    LABELS = ("DX", "DY", "DZ", "RX", "RY", "RZ")

    def __init__(self, project: Project, selected: List[int], parent=None) -> None:
        super().__init__("Assign Supports", parent, 430)
        self.project = project
        self.selected = selected

        self.body.addWidget(title_label("Restrained degrees of freedom"))
        grid = QGridLayout()
        self.boxes: List[QCheckBox] = []
        for i, name in enumerate(self.LABELS):
            cb = QCheckBox(name)
            self.boxes.append(cb)
            grid.addWidget(cb, i // 3, i % 3)
        self.body.addLayout(grid)

        quick = QHBoxLayout()
        for text, code in (("Fixed", [1] * 6), ("Pinned", [1, 1, 1, 0, 0, 0]),
                           ("Roller Z", [1, 1, 0, 0, 0, 0]), ("Clear", [0] * 6)):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, c=code: [cb.setChecked(bool(v)) for cb, v in zip(self.boxes, c)])
            quick.addWidget(b)
        self.body.addLayout(quick)

        self.all_nodes = QRadioButton("All nodes")
        self.sel_nodes = QRadioButton(f"Selected nodes ({len(selected)})")
        if selected:
            self.sel_nodes.setChecked(True)
        else:
            self.all_nodes.setChecked(True)
            self.sel_nodes.setEnabled(False)
        self.body.addWidget(self.sel_nodes)
        self.body.addWidget(self.all_nodes)
        self.buttons("Assign")

    def support(self) -> List[bool]:
        return [cb.isChecked() for cb in self.boxes]

    def target(self) -> List[int]:
        return list(self.project.nodes) if self.all_nodes.isChecked() else self.selected


class CopyMoveDialog(BaseDialog):
    def __init__(self, title: str, parent=None) -> None:
        super().__init__(title, parent, 430)
        self.body.addWidget(title_label("Operation"))
        row0 = QHBoxLayout()
        self.copy_mode = QRadioButton("Copy")
        self.move_mode = QRadioButton("Move")
        self.copy_mode.setChecked(True)
        row0.addWidget(self.copy_mode)
        row0.addWidget(self.move_mode)
        row0.addStretch(1)
        self.body.addLayout(row0)
        self.body.addWidget(title_label("Translation"))
        grid = QGridLayout()
        self.dx = spin(UNITS.length(1000.0), -1e12, 1e12, UNITS.length_decimals,
                        UNITS.length(100.0), UNITS.length_unit)
        self.dy = spin(0.0, -1e12, 1e12, UNITS.length_decimals,
                         UNITS.length(100.0), UNITS.length_unit)
        self.dz = spin(0.0, -1e12, 1e12, UNITS.length_decimals,
                         UNITS.length(100.0), UNITS.length_unit)
        grid.addWidget(QLabel("ΔX"), 0, 0); grid.addWidget(self.dx, 0, 1)
        grid.addWidget(QLabel("ΔY"), 1, 0); grid.addWidget(self.dy, 1, 1)
        grid.addWidget(QLabel("ΔZ"), 2, 0); grid.addWidget(self.dz, 2, 1)
        self.body.addLayout(grid)

        self.body.addWidget(title_label("Repetition"))
        row = QHBoxLayout()
        row.addWidget(QLabel("Number of copies"))
        self.count = int_spin(1, 1, 200)
        row.addWidget(self.count)
        row.addStretch(1)
        self.body.addLayout(row)
        self.body.addWidget(hint("Copy n creates n new sets at 1×, 2× … n× the translation."))

        self.with_elements = QCheckBox("Also duplicate elements connected to the nodes")
        self.with_elements.setChecked(True)
        self.body.addWidget(self.with_elements)
        self.keep_selection = QCheckBox("Select the newly created nodes")
        self.keep_selection.setChecked(True)
        self.body.addWidget(self.keep_selection)
        self.move_mode.toggled.connect(self._sync_mode)
        self.buttons("Apply")

    def _sync_mode(self) -> None:
        move = self.move_mode.isChecked()
        self.count.setEnabled(not move)
        self.keep_selection.setEnabled(not move)

    def is_copy(self) -> bool:
        return self.copy_mode.isChecked()

    def delta(self):
        return (UNITS.length_base(self.dx.value()),
                UNITS.length_base(self.dy.value()),
                UNITS.length_base(self.dz.value()))


class MirrorDialog(BaseDialog):
    previewChanged = Signal(int, float)

    def __init__(self, parent=None) -> None:
        super().__init__("Mirror", parent, 430)
        self.body.addWidget(title_label("Mirror plane"))
        self.plane = QComboBox()
        self.plane.addItems(["XZ plane (mirror Y)", "XY plane (mirror Z)",
                             "YZ plane (mirror X)"])
        self.body.addWidget(self.plane)
        grid = QGridLayout()
        self.coordinate_label = QLabel("Plane X coordinate")
        self.coordinate = spin(UNITS.length(0.0), -1e12, 1e12,
                               UNITS.length_decimals, UNITS.length(100.0),
                               UNITS.length_unit)
        grid.addWidget(self.coordinate_label, 0, 0)
        grid.addWidget(self.coordinate, 0, 1)
        self.body.addLayout(grid)
        self.body.addWidget(hint("The plane is normal to the selected global axis. "
                                 "Its position is previewed in the viewport."))
        self.body.addWidget(title_label("Options"))
        self.copy = QCheckBox("Keep original (copy)")
        self.copy.setChecked(True)
        self.with_elements = QCheckBox("Mirror connected elements")
        self.with_elements.setChecked(True)
        self.body.addWidget(self.copy)
        self.body.addWidget(self.with_elements)
        self.plane.currentIndexChanged.connect(self._sync)
        self.coordinate.valueChanged.connect(self._sync)
        self._sync()
        self.buttons("Apply")

    def _axis(self) -> int:
        return {0: 1, 1: 2, 2: 0}[self.plane.currentIndex()]

    def _sync(self, *_args) -> None:
        axis = self._axis()
        self.coordinate_label.setText(f"Plane {('X', 'Y', 'Z')[axis]} coordinate")
        self.previewChanged.emit(axis, self.offset())

    def offset(self) -> float:
        return UNITS.length_base(self.coordinate.value())

    def refresh_preview(self) -> None:
        self._sync()

    def spec(self):
        return (self._axis(), self.offset(), self.copy.isChecked(),
                self.with_elements.isChecked())


# --------------------------------------------------------------------------- #
# materials / sections
# --------------------------------------------------------------------------- #
class MaterialDialog(BaseDialog):
    def __init__(self, project: Project, parent=None) -> None:
        super().__init__("Material Library", parent, 700)
        self.project = project
        self.materials: Dict[int, Material] = copy.deepcopy(project.materials)
        self.current: Optional[Material] = None

        row = QHBoxLayout()
        left = QVBoxLayout()
        self.list = QListWidget()
        self.list.setMinimumWidth(215)
        self.list.currentRowChanged.connect(self._select)
        left.addWidget(self.list)
        btns = QHBoxLayout()
        self.add_btn = QPushButton("New")
        self.add_btn.setToolTip("Create a new material from a template")
        self.add_menu = QMenu(self)
        for label, cat in (
            ("Steel  (fy = 350 MPa, fu = 480 MPa, E = 200 GPa)", "Steel"),
            ("Concrete  (f'c = 35 MPa, Ec = 26.6 GPa)", "Concrete"),
            ("Aluminum  (6061-T6, Fy = 240 MPa, E = 70 GPa)", "Aluminum"),
            ("Timber  (CSA S6-19 D.Fir-L No. 1)", "Timber"),
            ("Rebar  (400W, fy = 400 MPa, fu = 540 MPa)", "Rebar"),
            ("Custom  (User-defined properties)", "Custom"),
        ):
            act = self.add_menu.addAction(label)
            act.setData(cat)
            act.triggered.connect(lambda _checked=False, c=cat: self._add_template(c))
        self.add_btn.setMenu(self.add_menu)
        rem = QPushButton("Delete")
        rem.clicked.connect(self._remove)
        btns.addWidget(self.add_btn)
        btns.addWidget(rem)
        left.addLayout(btns)
        row.addLayout(left, 1)

        right = QVBoxLayout()
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self._form = form

        self.name = QLineEdit()
        self.category_label = QLabel("Steel")
        self.category_label.setStyleSheet(f"font-weight: 600; color: {theme.ACCENT_DARK};")
        self.kind = QComboBox()
        self.kind.addItems(MATERIAL_KINDS)

        self.fc = spin(UNITS.stress(0.035), 0.0, 1e18, 2, UNITS.stress(0.005),
                       UNITS.stress_unit)
        self.E = spin(UNITS.stress(200.0), 0, 1e18, 2, UNITS.stress(10.0),
                      UNITS.stress_unit)

        self.nu = spin(0.30, 0.0, 0.499, 2, 0.01)
        self.G_display = QLineEdit()
        self.G_display.setReadOnly(True)
        self.G_display.setStyleSheet(
            f"background: #f3f5f8; color: {theme.MUTED};"
        )
        rho_value = UNITS.density(7.85e-9)
        rho_decimals = 2 if abs(rho_value) >= 0.01 else 9
        self.rho = spin(rho_value, 0, UNITS.density(1e-3), rho_decimals,
                        UNITS.density(1e-10), UNITS.density_unit)

        self.fy = spin(UNITS.stress(0.350), 0, 1e18, 2, UNITS.stress(0.01),
                       UNITS.stress_unit)
        self.fu = spin(UNITS.stress(0.480), 0, 1e18, 2, UNITS.stress(0.01),
                       UNITS.stress_unit)
        self.b = spin(0.01, 0, 1, 3, 0.005)
        self.eps_su = spin(0.10, 0.001, 0.50, 3, 0.01)

        self.ft = spin(UNITS.stress(0.00237), 0, 1e18, 2, UNITS.stress(0.0005),
                       UNITS.stress_unit)
        self.epsc0 = spin(-0.002, -1, 0, 5, 0.0005)
        self.fpcu = spin(UNITS.stress(-0.007), -1e18, 1e18, 2, UNITS.stress(0.001),
                         UNITS.stress_unit)
        self.epsU = spin(-0.0035, -1, 0, 5, 0.0005)

        self._e_label = QLabel("Modulus E")
        self._fy_label = QLabel("Yield strength fy")
        self._fu_label = QLabel("Ultimate strength fu")

        form.addRow("Name", self.name)
        form.addRow("Material", self.category_label)
        form.addRow("OpenSees model", self.kind)
        form.addRow("Compressive strength f'c", self.fc)
        form.addRow(self._e_label, self.E)
        form.addRow("Poisson's ratio ν", self.nu)
        form.addRow("Shear modulus G (auto)", self.G_display)
        form.addRow("Density ρ", self.rho)
        form.addRow(self._fy_label, self.fy)
        form.addRow(self._fu_label, self.fu)
        form.addRow("Hardening ratio b", self.b)
        form.addRow("Ultimate strain εsu", self.eps_su)
        form.addRow("Tensile cracking fcr", self.ft)
        form.addRow("Peak strain εc0", self.epsc0)
        form.addRow("Crushing strength f'cu", self.fpcu)
        form.addRow("Ultimate strain εU", self.epsU)
        right.addLayout(form)

        # CSA S6-19 Section 17 Aluminum alloy & HAZ properties box
        from .aluminum_design import ALUMINUM_ALLOYS
        self._aluminum_alloys = ALUMINUM_ALLOYS
        self.aluminum_box = QGroupBox("CSA S6-19 Section 17 Aluminum Alloy & HAZ Properties")
        al_lay = QVBoxLayout(self.aluminum_box)
        al_lay.setContentsMargins(8, 8, 8, 8)
        al_lay.setSpacing(5)
        al_preset_row = QHBoxLayout()
        self.al_preset = QComboBox()
        self.al_preset.addItem("Custom / Manual", None)
        for aname, aspec in self._aluminum_alloys.items():
            self.al_preset.addItem(f"{aname}  (Fy={aspec.Fy:.0f}, Fu={aspec.Fu:.0f} MPa)", aspec)
        al_apply_btn = QPushButton("Apply Alloy")
        al_apply_btn.clicked.connect(self._apply_aluminum_preset)
        al_preset_row.addWidget(self.al_preset, 1)
        al_preset_row.addWidget(al_apply_btn)
        al_lay.addLayout(al_preset_row)

        al_grid = QGridLayout()
        self.al_fwy = spin(UNITS.stress(0.105), 0, 1e18, 2, UNITS.stress(0.005),
                           UNITS.stress_unit)
        self.al_fwu = spin(UNITS.stress(0.165), 0, 1e18, 2, UNITS.stress(0.005),
                           UNITS.stress_unit)
        self.al_heat_treated = QCheckBox(
            "Heat-treated alloy (α = 0.2 unwelded; non-heat-treated α = 0.4)"
        )
        self.al_heat_treated.setChecked(True)
        al_grid.addWidget(QLabel("Welded HAZ Fwy"), 0, 0)
        al_grid.addWidget(self.al_fwy, 0, 1)
        al_grid.addWidget(QLabel("Welded HAZ Fwu"), 0, 2)
        al_grid.addWidget(self.al_fwu, 0, 3)
        al_lay.addLayout(al_grid)
        al_lay.addWidget(self.al_heat_treated)
        right.addWidget(self.aluminum_box)
        self.aluminum_box.setVisible(False)

        # CSA S6-19 Section 9 Timber properties box
        from .timber_design import list_timber_presets
        self._timber_presets = list_timber_presets()
        self.timber_box = QGroupBox("CSA S6-19 Section 9 Timber Properties")
        t_lay = QVBoxLayout(self.timber_box)
        t_lay.setContentsMargins(8, 8, 8, 8)
        t_lay.setSpacing(5)
        preset_row = QHBoxLayout()
        self.timber_preset = QComboBox()
        self.timber_preset.addItem("Custom / Manual", None)
        for lbl, spec in self._timber_presets:
            self.timber_preset.addItem(lbl, spec)
        apply_preset_btn = QPushButton("Apply Preset")
        apply_preset_btn.clicked.connect(self._apply_timber_preset)
        preset_row.addWidget(self.timber_preset, 1)
        preset_row.addWidget(apply_preset_btn)
        t_lay.addLayout(preset_row)

        t_grid = QGridLayout()
        self.t_fb = spin(15.8, 0.1, 200.0, 2, 0.5, "MPa")
        self.t_fb_neg = spin(15.8, 0.1, 200.0, 2, 0.5, "MPa")
        self.t_fv = spin(1.5, 0.1, 50.0, 2, 0.1, "MPa")
        self.t_fc = spin(11.0, 0.1, 200.0, 2, 0.5, "MPa")
        self.t_fcp = spin(7.0, 0.1, 100.0, 2, 0.5, "MPa")
        self.t_ft = spin(7.0, 0.1, 200.0, 2, 0.5, "MPa")
        self.t_E05 = spin(8000.0, 500.0, 50000.0, 0, 500.0, "MPa")
        t_grid.addWidget(QLabel("fb (+)"), 0, 0); t_grid.addWidget(self.t_fb, 0, 1)
        t_grid.addWidget(QLabel("fb (-)"), 0, 2); t_grid.addWidget(self.t_fb_neg, 0, 3)
        t_grid.addWidget(QLabel("fv (shear)"), 1, 0); t_grid.addWidget(self.t_fv, 1, 1)
        t_grid.addWidget(QLabel("fc (∥ grain)"), 1, 2); t_grid.addWidget(self.t_fc, 1, 3)
        t_grid.addWidget(QLabel("fcp (⊥ bearing)"), 2, 0); t_grid.addWidget(self.t_fcp, 2, 1)
        t_grid.addWidget(QLabel("ft (∥ tension)"), 2, 2); t_grid.addWidget(self.t_ft, 2, 3)
        t_grid.addWidget(QLabel("E05 (stability)"), 3, 0); t_grid.addWidget(self.t_E05, 3, 1)
        t_lay.addLayout(t_grid)
        t_lay.addWidget(hint("Tables 9.16–9.20 specified strengths (dry, standard term). "
                             "OpenSees uses linear-elastic E50 with G = 0.065·E50 (Cl. 9.5.1, 9.7.4)."))
        right.addWidget(self.timber_box)
        self.timber_box.setVisible(False)

        right.addStretch(1)
        right.addWidget(hint(f"Display units: {UNITS.force_name}, {UNITS.length_name}, "
                             f"kg (density in {UNITS.density_unit}). Model values are stored in kN, mm, tonne. "
                             f"Self weight uses g = 9806.65 mm/s²."))
        row.addLayout(right, 2)
        self.body.addLayout(row)

        for w in (self.name,):
            w.textChanged.connect(self._store)
        for w in (self.E, self.nu, self.rho, self.fy, self.fu, self.b, self.eps_su,
                  self.fc, self.ft, self.epsc0, self.fpcu, self.epsU,
                  self.al_fwy, self.al_fwu,
                  self.t_fb, self.t_fb_neg, self.t_fv,
                  self.t_fc, self.t_fcp, self.t_ft, self.t_E05):
            w.valueChanged.connect(self._store)
        self.al_heat_treated.toggled.connect(self._store)
        self.kind.currentIndexChanged.connect(self._kind_changed)

        self._reload()
        self.buttons("Save")

    def _reload(self) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for m in self.materials.values():
            self.list.addItem(QListWidgetItem(f"{m.tag}   {m.name}"))
        self.list.blockSignals(False)
        if self.materials:
            self.list.setCurrentRow(0)

    def _populate_kind_combo(self, cat: str, selected_kind: str) -> None:
        allowed = CATEGORY_OPENSEES_KINDS.get(cat, MATERIAL_KINDS)
        self.kind.blockSignals(True)
        self.kind.clear()
        self.kind.addItems(allowed)
        if selected_kind in allowed:
            self.kind.setCurrentText(selected_kind)
        else:
            self.kind.setCurrentIndex(0)
        self.kind.blockSignals(False)

    def _select(self, row: int) -> None:
        keys = list(self.materials)
        if 0 <= row < len(keys):
            self.current = self.materials[keys[row]]
            m = self.current
            cat = m.effective_category()
            self.name.blockSignals(True)
            self.name.setText(m.name)
            self.name.blockSignals(False)
            self.category_label.setText(cat)
            self._populate_kind_combo(cat, m.kind)
            for w, v in (
                (self.E, UNITS.stress(m.E)),
                (self.nu, m.nu),
                (self.rho, UNITS.density(m.rho)),
                (self.fy, UNITS.stress(m.fy)),
                (self.fu, UNITS.stress(m.fu)),
                (self.b, m.b),
                (self.eps_su, m.eps_su),
                (self.fc, UNITS.stress(abs(m.fc))),
                (self.ft, UNITS.stress(m.ft)),
                (self.epsc0, m.epsc0),
                (self.fpcu, UNITS.stress(m.fpcu)),
                (self.epsU, m.epsU),
                (self.al_fwy, UNITS.stress(m.fwy)),
                (self.al_fwu, UNITS.stress(m.fwu)),
                (self.t_fb, m.fb * 1000.0),
                (self.t_fb_neg, m.fb_neg * 1000.0),
                (self.t_fv, m.fv * 1000.0),
                (self.t_fc, m.fc_par * 1000.0),
                (self.t_fcp, m.fcp * 1000.0),
                (self.t_ft, m.ft_par * 1000.0),
                (self.t_E05, m.E05 * 1000.0),
            ):
                w.blockSignals(True)
                w.setValue(v)
                w.blockSignals(False)
            self.al_heat_treated.blockSignals(True)
            self.al_heat_treated.setChecked(bool(m.heat_treated))
            self.al_heat_treated.blockSignals(False)
            self._sync_aluminum_preset_combo(m)
            self._sync_timber_preset_combo(m)
            self._sync_fields()
            self._update_auto_g()

    def _sync_aluminum_preset_combo(self, m: Material) -> None:
        self.al_preset.blockSignals(True)
        matched = 0
        for idx in range(1, self.al_preset.count()):
            sp = self.al_preset.itemData(idx)
            if sp is not None and sp.name == m.alloy:
                matched = idx
                break
        self.al_preset.setCurrentIndex(matched)
        self.al_preset.blockSignals(False)

    def _sync_timber_preset_combo(self, m: Material) -> None:
        self.timber_preset.blockSignals(True)
        matched = 0
        for idx in range(1, self.timber_preset.count()):
            sp = self.timber_preset.itemData(idx)
            if (sp is not None and sp.timber_type == m.timber_type
                    and sp.category == m.timber_category
                    and sp.species == m.timber_species
                    and sp.grade == m.timber_grade):
                matched = idx
                break
        self.timber_preset.setCurrentIndex(matched)
        self.timber_preset.blockSignals(False)

    def _kind_changed(self, *_args) -> None:
        self._store()
        self._sync_fields()
        self._update_auto_g()

    def _apply_aluminum_preset(self) -> None:
        if not self.current:
            return
        spec = self.al_preset.currentData()
        if spec is None:
            return
        m = self.current
        m.category = "Aluminum"
        m.alloy = spec.name
        m.E = 70.0
        m.nu = 0.33
        m.rho = 2.70e-9
        m.fy = spec.Fy * 1e-3
        m.fu = spec.Fu * 1e-3
        m.fwy = spec.Fwy * 1e-3
        m.fwu = spec.Fwu * 1e-3
        m.heat_treated = bool(spec.heat_treated)
        m.name = f"Aluminum {spec.name.split(' (')[0]}"
        self._select(self.list.currentRow())
        row = self.list.currentRow()
        if row >= 0:
            self.list.item(row).setText(f"{m.tag}   {m.name}")

    def _apply_timber_preset(self) -> None:
        if not self.current:
            return
        spec = self.timber_preset.currentData()
        if spec is None:
            return
        from .timber_design import apply_timber_spec_to_material
        apply_timber_spec_to_material(self.current, spec)
        self.current.name = f"Timber ({spec.species} {spec.grade})"
        self._select(self.list.currentRow())
        row = self.list.currentRow()
        if row >= 0:
            self.list.item(row).setText(f"{self.current.tag}   {self.current.name}")

    def _update_auto_g(self) -> None:
        cat = self.current.effective_category() if self.current else "Steel"
        e_base = UNITS.stress_base(self.E.value())
        if cat == "Timber":
            g_base = 0.065 * e_base
            formula = "0.065·E50"
        else:
            nu = self.nu.value()
            g_base = e_base / (2.0 * (1.0 + nu)) if (1.0 + nu) > 1e-9 else 0.0
            formula = "E / 2(1+ν)"
        self.G_display.setText(f"{UNITS.stress(g_base):,.2f} {UNITS.stress_unit}   ({formula})")

    def _sync_fields(self) -> None:
        cat = self.current.effective_category() if self.current else "Steel"
        k = self.kind.currentText()

        is_steel = (cat == "Steel")
        is_conc = (cat == "Concrete")
        is_alum = (cat == "Aluminum")
        is_timber = (cat == "Timber")
        is_rebar = (cat == "Rebar")
        is_custom = (cat == "Custom")
        is_metal = is_steel or is_alum or is_rebar or is_custom

        if is_conc:
            self._e_label.setText("Modulus Ec")
        elif is_timber:
            self._e_label.setText("Modulus E50")
        elif is_rebar:
            self._e_label.setText("Modulus Es")
        else:
            self._e_label.setText("Modulus E")

        if is_alum:
            self._fy_label.setText("Yield strength Fy")
            self._fu_label.setText("Ultimate strength Fu")
        else:
            self._fy_label.setText("Yield strength fy")
            self._fu_label.setText("Ultimate strength fu")

        f = self._form
        f.setRowVisible(self.kind, not is_timber)
        f.setRowVisible(self.fc, is_conc)
        f.setRowVisible(self.E, True)
        f.setRowVisible(self.nu, not is_timber)
        f.setRowVisible(self.G_display, True)
        f.setRowVisible(self.rho, True)
        f.setRowVisible(self.fy, is_metal)
        f.setRowVisible(self.fu, is_metal)
        f.setRowVisible(self.b, is_metal and k == "Steel02")
        f.setRowVisible(self.eps_su, is_rebar)
        f.setRowVisible(self.ft, is_conc)
        f.setRowVisible(self.epsc0, is_conc and k == "Concrete02")
        f.setRowVisible(self.fpcu, is_conc and k == "Concrete02")
        f.setRowVisible(self.epsU, is_conc and k == "Concrete02")

        self.aluminum_box.setVisible(is_alum)
        self.timber_box.setVisible(is_timber)

    def _store(self, *args) -> None:
        if not self.current:
            return
        m = self.current
        cat = m.effective_category()
        m.name = self.name.text() or "Material"
        m.category = cat
        m.kind = self.kind.currentText() or CATEGORY_OPENSEES_KINDS.get(cat, ("Elastic",))[0]
        m.E = UNITS.stress_base(self.E.value())
        m.nu = self.nu.value()
        m.rho = UNITS.density_base(self.rho.value())
        if cat in ("Steel", "Aluminum", "Rebar", "Custom"):
            m.fy = UNITS.stress_base(self.fy.value())
            m.fu = UNITS.stress_base(self.fu.value())
            m.b = self.b.value()
        if cat == "Rebar":
            m.eps_su = self.eps_su.value()
        if cat == "Concrete":
            m.fc = UNITS.stress_base(self.fc.value())
            m.ft = UNITS.stress_base(self.ft.value())
            m.epsc0 = self.epsc0.value()
            m.fpcu = UNITS.stress_base(self.fpcu.value())
            m.epsU = self.epsU.value()
        if cat == "Aluminum":
            m.fwy = UNITS.stress_base(self.al_fwy.value())
            m.fwu = UNITS.stress_base(self.al_fwu.value())
            m.heat_treated = bool(self.al_heat_treated.isChecked())
        if cat == "Timber":
            m.kind = "Timber"
            m.fb = self.t_fb.value() * 1e-3
            m.fb_neg = self.t_fb_neg.value() * 1e-3
            m.fv = self.t_fv.value() * 1e-3
            m.fc_par = self.t_fc.value() * 1e-3
            m.fcp = self.t_fcp.value() * 1e-3
            m.ft_par = self.t_ft.value() * 1e-3
            m.ftn = m.ft_par
            m.E05 = self.t_E05.value() * 1e-3
        self._update_auto_g()
        row = self.list.currentRow()
        if row >= 0:
            self.list.item(row).setText(f"{m.tag}   {m.name}")

    def _add_template(self, category: str) -> None:
        tag = max(self.materials, default=0) + 1
        m = create_material_template(tag, category)
        self.materials[tag] = m
        self._reload()
        self.list.setCurrentRow(len(self.materials) - 1)

    def _add(self) -> None:
        self._add_template("Steel")

    def _add_timber(self) -> None:
        self._add_template("Timber")

    def _remove(self) -> None:
        row = self.list.currentRow()
        keys = list(self.materials)
        if 0 <= row < len(keys) and len(keys) > 1:
            used = [e.mat for e in self.project.elements.values() if e.mat == keys[row]]
            if used:
                QMessageBox.warning(self, "Material in use",
                                    f"Material {keys[row]} is used by {len(used)} element(s).")
                return
            del self.materials[keys[row]]
            self.current = None
            self._reload()
            self.list.setCurrentRow(min(row, len(self.materials) - 1))


def _section_properties_text(s: Optional[Section]) -> str:
    """Format unit-aware engineering section properties for preview panels."""
    if s is None:
        return "No section selected"
    source = (f"{s.catalog} {s.designation}" if s.is_standard
              else ("User value" if s.shape == "User" else f"Custom ({SHAPE_LABELS.get(s.shape, s.shape)})"))
    ry = math.sqrt(s.Iy / s.A) if s.A > 1e-9 and s.Iy > 0 else 0.0
    rz = math.sqrt(s.Iz / s.A) if s.A > 1e-9 and s.Iz > 0 else 0.0
    if s.shape in ("Circle", "Pipe", "Hexagon", "Octagon", "HollowDodecagon"):
        half_z = 0.5 * max(s.d, 1e-6)
        half_y = half_z
    else:
        half_z = 0.5 * max(s.h, 1e-6)
        half_y = 0.5 * max(s.b, 1e-6)
    sy_mm3 = s.Iy / half_z if s.shape != "User" and half_z > 1e-6 else 0.0
    sz_mm3 = s.Iz / half_y if s.shape != "User" and half_y > 1e-6 else 0.0

    lines = [
        f"A    = {fmt(UNITS.area(s.A), 2)} {UNITS.area_unit}",
        f"mass = {fmt(s.mass_per_length, 2)} kg/m",
        f"Iy   = {fmt(UNITS.inertia(s.Iy), 2)} {UNITS.inertia_unit}   (ry = {fmt(UNITS.length(ry), 2)} {UNITS.length_unit})",
        f"Iz   = {fmt(UNITS.inertia(s.Iz), 2)} {UNITS.inertia_unit}   (rz = {fmt(UNITS.length(rz), 2)} {UNITS.length_unit})",
        f"J    = {fmt(UNITS.inertia(s.J), 2)} {UNITS.inertia_unit}",
    ]
    if sy_mm3 > 0 or sz_mm3 > 0:
        lines.append(f"Sy   = {fmt(sy_mm3, 1)} mm³   Sz = {fmt(sz_mm3, 1)} mm³")
    if s.shape == "HollowDodecagon" and s.d > 0 and s.t > 0:
        c_rad = s.d / (2.0 * math.cos(math.pi / 12.0))
        sec_mod = s.Iy / c_rad if c_rad > 0 else 0.0
        b_over_t = math.tan(math.pi / 12.0) * max(s.d - 2.0 * s.t, 0.0) / s.t
        lines.append(f"c    = {fmt(UNITS.length(c_rad), 2)} {UNITS.length_unit}   "
                     f"S = {fmt(sec_mod, 1)} mm³   b'/t = {b_over_t:.2f}")
    lines.append(f"Source: {source}")
    return "\n".join(lines)


class SectionPreview(QWidget):
    """Scalable dimensioned drawing of a section cross-section."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.section: Optional[Section] = None
        self.setMinimumSize(270, 220)

    def set_section(self, section: Optional[Section]) -> None:
        self.section = section
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(self.rect(), QBrush(QColor("#f8fbfe")))
        p.setPen(QPen(QColor(theme.BORDER), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        sec = self.section
        if sec is None:
            p.setPen(QPen(QColor(theme.MUTED)))
            p.drawText(self.rect(), Qt.AlignCenter, "No section")
            p.end()
            return
        outer, inner = sec.outline()
        all_pts = list(outer) + list(inner or [])
        if len(all_pts) < 3:
            p.setPen(QPen(QColor(theme.MUTED)))
            p.drawText(self.rect(), Qt.AlignCenter, "User-defined properties")
            p.end()
            return
        ys = [pt[0] for pt in all_pts]
        zs = [pt[1] for pt in all_pts]
        y0, y1, z0, z1 = min(ys), max(ys), min(zs), max(zs)
        w = max(y1 - y0, 1e-6)
        h = max(z1 - z0, 1e-6)
        pad_l, pad_r, pad_t, pad_b = 54, 34, 34, 32
        avail_w = max(self.width() - pad_l - pad_r, 20)
        avail_h = max(self.height() - pad_t - pad_b, 20)
        scale = min(avail_w / w, avail_h / h)
        cy, cz = (y0 + y1) / 2.0, (z0 + z1) / 2.0
        cx_px = pad_l + avail_w / 2.0
        cz_px = pad_t + avail_h / 2.0

        def pt_px(y: float, z: float) -> QPointF:
            return QPointF(cx_px + (y - cy) * scale, cz_px - (z - cz) * scale)

        def mapped(points):
            return QPolygonF([pt_px(y, z) for y, z in points])

        # Centroidal axes (local y horizontal, local z vertical)
        origin = pt_px(0.0, 0.0)
        p.setPen(QPen(QColor(theme.ACCENT), 1.0, Qt.DashLine))
        p.drawLine(QPointF(origin.x(), 14), QPointF(origin.x(), self.height() - 22))
        p.drawLine(QPointF(16, origin.y()), QPointF(self.width() - 16, origin.y()))
        p.setFont(QFont("Segoe UI", 8, QFont.Bold))
        p.drawText(QPointF(self.width() - 14, origin.y() - 3), "y")
        p.drawText(QPointF(origin.x() + 4, 22), "z")

        # Cross-section fill & outline
        p.setBrush(QBrush(QColor("#dcebf9")))
        p.setPen(QPen(QColor(theme.ACCENT_DARK), 1.6))
        p.drawPolygon(mapped(outer))
        if inner:
            p.setBrush(QBrush(QColor("#f8fbfe")))
            p.drawPolygon(mapped(inner))

        # Dimension callouts
        top_l = pt_px(y0, z1)
        top_r = pt_px(y1, z1)
        bot_l = pt_px(y0, z0)
        dim_pen = QPen(QColor("#4a627a"), 1.0)
        p.setPen(dim_pen)
        p.setFont(QFont("Segoe UI", 8))

        u_len = UNITS.length_unit
        if sec.shape != "User":
            if sec.shape in ("Circle", "Pipe", "Hexagon", "Octagon", "HollowDodecagon"):
                d_txt = f"D={fmt(UNITS.length(sec.d), 2)} {u_len}"
                y_dim = max(top_l.y() - 12, 14)
                p.drawLine(QPointF(top_l.x(), y_dim), QPointF(top_r.x(), y_dim))
                p.drawLine(QPointF(top_l.x(), y_dim - 3), QPointF(top_l.x(), y_dim + 3))
                p.drawLine(QPointF(top_r.x(), y_dim - 3), QPointF(top_r.x(), y_dim + 3))
                p.drawText(QRectF(top_l.x() - 30, y_dim - 15, (top_r.x() - top_l.x()) + 60, 14),
                           Qt.AlignCenter, d_txt)
            else:
                b_txt = f"b={fmt(UNITS.length(sec.b), 2)}"
                h_txt = f"h={fmt(UNITS.length(sec.h), 2)}"
                y_dim = max(top_l.y() - 12, 14)
                p.drawLine(QPointF(top_l.x(), y_dim), QPointF(top_r.x(), y_dim))
                p.drawLine(QPointF(top_l.x(), y_dim - 3), QPointF(top_l.x(), y_dim + 3))
                p.drawLine(QPointF(top_r.x(), y_dim - 3), QPointF(top_r.x(), y_dim + 3))
                p.drawText(QRectF(top_l.x() - 25, y_dim - 15, (top_r.x() - top_l.x()) + 50, 14),
                           Qt.AlignCenter, b_txt)
                x_dim = max(top_l.x() - 12, 34)
                p.drawLine(QPointF(x_dim, top_l.y()), QPointF(x_dim, bot_l.y()))
                p.drawLine(QPointF(x_dim - 3, top_l.y()), QPointF(x_dim + 3, top_l.y()))
                p.drawLine(QPointF(x_dim - 3, bot_l.y()), QPointF(x_dim + 3, bot_l.y()))
                p.drawText(QRectF(2, (top_l.y() + bot_l.y()) / 2.0 - 8, x_dim - 4, 16),
                           Qt.AlignRight | Qt.AlignVCenter, h_txt)

            # Secondary thickness callout in bottom-right corner
            sec_note = ""
            if sec.shape in ("I-Shape", "T-Shape"):
                sec_note = f"tw={fmt(UNITS.length(sec.tw), 3)}  tf={fmt(UNITS.length(sec.tf), 3)} {u_len}"
            elif sec.shape in ("Box", "Pipe", "HollowDodecagon", "L-Shape"):
                sec_note = f"t={fmt(UNITS.length(sec.t), 3)} {u_len}"
            if sec_note:
                p.drawText(QRectF(8, self.height() - 34, self.width() - 16, 14),
                           Qt.AlignCenter, sec_note)

        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(theme.MUTED)))
        p.setFont(QFont("Segoe UI", 8))
        p.drawText(QRectF(8, self.height() - 19, self.width() - 16, 16),
                   Qt.AlignCenter, sec.name or sec.designation or sec.shape)
        p.end()


CUSTOM_PARAMETRIC_SHAPES: Tuple[Tuple[str, str], ...] = (
    ("I-Shape", "I / H-Section (W / I)"),
    ("Box", "Rectangular HSS / Box"),
    ("Pipe", "Round HSS / Pipe"),
    ("Rectangle", "Solid Rectangle"),
    ("Circle", "Solid Circle"),
    ("T-Shape", "Tee Section (T)"),
    ("L-Shape", "Angle Section (L)"),
    ("HollowDodecagon", "Hollow Dodecagon (12-sided pole)"),
    ("Hexagon", "Solid Hexagon"),
    ("Octagon", "Solid Octagon"),
)


class SectionEditorDialog(BaseDialog):
    """Tabbed Add / Modify Section popup with Standard DB, Custom, and Value tabs."""

    def __init__(self, section: Optional[Section] = None, next_tag: int = 1,
                 mode: str = "add",
                 on_apply: Optional[Callable[[Section], int]] = None,
                 parent=None) -> None:
        title = "Add Section" if mode == "add" else "Modify Section"
        super().__init__(title, parent, 860)
        self.mode = mode
        self._on_apply = on_apply
        self._loading = False
        self._custom_name_edited = (mode == "modify")
        self._kind = "i"
        self._entries: List[tuple] = []
        self._entry_by_name: Dict[str, tuple] = {}
        self._shown: Dict[str, float] = {}

        if section is not None:
            self.current = copy.deepcopy(section)
        else:
            self.current = Section(next_tag, "W610x82", "I-Shape",
                                   b=178.0, h=599.0, d=599.0, tw=10.0, tf=12.8)
            self.current.compute()

        self.resize(900, 580)

        # Header row: ID + Section Name
        hdr = QHBoxLayout()
        self.id_label = QLabel(f"ID: {self.current.tag}")
        self.id_label.setStyleSheet(
            f"font-weight: 600; color: {theme.ACCENT_DARK}; padding: 2px 8px;"
            f"background: #eef4fa; border: 1px solid {theme.BORDER}; border-radius: 3px;"
        )
        self.name = QLineEdit(self.current.name)
        self.name.setPlaceholderText("Section name")
        hdr.addWidget(self.id_label)
        hdr.addWidget(QLabel("Section Name:"))
        hdr.addWidget(self.name, 1)
        self.body.addLayout(hdr)

        # Main split: Left = Tabs (Standard DB / Custom / Value), Right = Preview + Properties
        split = QHBoxLayout()
        self.tabs = QTabWidget()
        self._build_standard_tab()
        self._build_custom_tab()
        self._build_value_tab()
        split.addWidget(self.tabs, 3)

        right = QVBoxLayout()
        right.addWidget(title_label("Section Preview & Properties"))
        self.preview = SectionPreview()
        self.preview.setMinimumSize(290, 230)
        right.addWidget(self.preview, 1)
        self.props = QLabel()
        self.props.setStyleSheet(
            f"background:#f4f8fc; border:1px solid {theme.BORDER}; border-radius:4px;"
            "padding:8px; font-family: Consolas; font-size: 11px;"
        )
        self.props.setAlignment(Qt.AlignTop)
        self.props.setWordWrap(True)
        right.addWidget(self.props, 1)
        right.addWidget(hint("A, Iy, Iz and J are passed to the OpenSees solver. "
                             "Unit mass assumes steel density 7850 kg/m³."))
        split.addLayout(right, 2)
        self.body.addLayout(split, 1)

        # Footer buttons (Apply + OK + Cancel in Add mode)
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)
        if mode == "add" and on_apply is not None:
            self.apply_btn = QPushButton("Apply")
            self.apply_btn.setToolTip("Add this section and keep the window open to add another")
            self.apply_btn.clicked.connect(self._apply_and_continue)
            btn_row.addWidget(self.apply_btn)
        else:
            self.apply_btn = None
        self.ok_btn = QPushButton("OK")
        self.ok_btn.setDefault(True)
        self.ok_btn.clicked.connect(self.accept)
        btn_row.addWidget(self.ok_btn)
        self.body.addLayout(btn_row)

        self.name.textEdited.connect(self._name_edited)
        self.tabs.currentChanged.connect(self._tab_changed)

        self._load_section(self.current, initial=(section is None))

    # ------------------------------------------------------------ tab builders
    def _build_standard_tab(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self.db = QComboBox()
        for key, (label, _families) in steelsections.DATABASES.items():
            self.db.addItem(label, key)
        self.family = QComboBox()
        self.std_section = QComboBox()
        self.std_section.setEditable(True)
        self.std_section.setInsertPolicy(QComboBox.NoInsert)
        self.std_section.setMaxVisibleItems(18)
        self.std_section.lineEdit().setPlaceholderText(
            "Select or type designation (e.g. W310x39, W12X26, HSS203x152x9.5)"
        )
        completer = self.std_section.completer()
        if completer is not None:
            completer.setFilterMode(Qt.MatchContains)
            completer.setCaseSensitivity(Qt.CaseInsensitive)
            completer.setCompletionMode(QCompleter.PopupCompletion)

        form.addRow("Database", self.db)
        form.addRow("Section Type", self.family)
        form.addRow("Standard Section", self.std_section)
        lay.addLayout(form)

        self.standard_count = QLabel()
        self.standard_count.setStyleSheet(f"color:{theme.MUTED}; font-size: 11px;")
        lay.addWidget(self.standard_count)

        # Read-only relevant dimensions box (shows only dimensions relevant to selected family)
        self.std_dims_group = QGroupBox("Standard Section Dimensions")
        self._std_dims_form = QFormLayout(self.std_dims_group)
        self._std_dims_form.setLabelAlignment(Qt.AlignRight)
        self._std_dim_rows: Dict[str, Tuple[QLabel, QLineEdit]] = {}
        for key, lbl_text in (
            ("d", "Depth d"),
            ("bf", "Flange width bf"),
            ("tw", "Web thickness tw"),
            ("tf", "Flange thickness tf"),
            ("t", "Wall thickness t"),
        ):
            lbl = QLabel(lbl_text)
            val = QLineEdit()
            val.setReadOnly(True)
            val.setStyleSheet(f"background: #f3f5f8; color: {theme.MUTED};")
            self._std_dims_form.addRow(lbl, val)
            self._std_dim_rows[key] = (lbl, val)
        lay.addWidget(self.std_dims_group)

        lay.addWidget(hint(
            "Select a standard database (AISC / CISC) and section type (W, HP, S, M, HSS, Pipe), "
            "then pick an industry designation from the dropdown (or type to filter). "
            "Published area and moments of inertia are preserved."
        ))
        lay.addStretch(1)

        self.db.currentIndexChanged.connect(self._database_changed)
        self.family.currentIndexChanged.connect(self._family_changed)
        self.std_section.currentIndexChanged.connect(self._standard_combo_changed)
        self.std_section.currentTextChanged.connect(self._standard_text_changed)
        self.tabs.addTab(page, "Standard (DB)")

    def _build_custom_tab(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self._custom_form = form
        self.shape = QComboBox()
        for key, label in CUSTOM_PARAMETRIC_SHAPES:
            self.shape.addItem(label, key)
        form.addRow("Section Type", self.shape)

        self.dodecagon_preset_label = QLabel("Pole preset")
        self.dodecagon_preset = QComboBox()
        self.dodecagon_preset.addItem("Custom", None)
        for label, d_val, t_val in (
                ("400 A/F x 9.5 mm", 400.0, 9.5),
                ("350 A/F x 9.5 mm", 350.0, 9.5),
                ("350 A/F x 8.0 mm", 350.0, 8.0),
                ("200 A/F x 8.0 mm", 200.0, 8.0),
                ("160 A/F x 8.0 mm", 160.0, 8.0)):
            self.dodecagon_preset.addItem(label, (d_val, t_val))
        form.addRow(self.dodecagon_preset_label, self.dodecagon_preset)

        self._dim_labels: Dict[str, QLabel] = {}
        self._dim_widgets: Dict[str, QDoubleSpinBox] = {}
        defaults = {"h": 600.0, "b": 300.0, "d": 400.0, "t": 12.0,
                    "tw": 10.0, "tf": 15.0}
        for key in ("h", "b", "d", "t", "tw", "tf"):
            label = QLabel("")
            decimals = 2 if key in ("b", "h", "d") else 4
            widget = spin(UNITS.length(defaults[key]), UNITS.length(0.001),
                          UNITS.length(1e7), decimals,
                          UNITS.length(10.0), UNITS.length_unit)
            setattr(self, key, widget)
            self._dim_labels[key] = label
            self._dim_widgets[key] = widget
            form.addRow(label, widget)

        lay.addLayout(form)
        lay.addWidget(hint(
            "Choose a section shape (I/H, HSS Box, HSS Pipe, Rectangle, Circle, T, L, "
            "Hollow Dodecagon, Hexagon, Octagon) and enter its dimensions. "
            "Section properties (A, Iy, Iz, J) are calculated automatically."
        ))
        lay.addStretch(1)

        self.shape.currentIndexChanged.connect(self._shape_changed)
        self.dodecagon_preset.currentIndexChanged.connect(self._dodecagon_preset_changed)
        for widget in (self.b, self.h, self.d, self.t, self.tw, self.tf):
            widget.valueChanged.connect(self._store_custom)
        self.tabs.addTab(page, "Custom (User)")

    def _build_value_tab(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self.A = spin(UNITS.area(10000.0), 0.0, UNITS.area(1e14), 3,
                      UNITS.area(100.0), UNITS.area_unit)
        self.Iy = spin(UNITS.inertia(5e8), 0.0, UNITS.inertia(1e20), 3,
                       UNITS.inertia(1e7), UNITS.inertia_unit)
        self.Iz = spin(UNITS.inertia(5e7), 0.0, UNITS.inertia(1e20), 3,
                       UNITS.inertia(1e7), UNITS.inertia_unit)
        self.J = spin(UNITS.inertia(1e6), 0.0, UNITS.inertia(1e20), 3,
                      UNITS.inertia(1e6), UNITS.inertia_unit)
        form.addRow("Area A", self.A)
        form.addRow("Strong-axis inertia Iy", self.Iy)
        form.addRow("Weak-axis inertia Iz", self.Iz)
        form.addRow("Torsional constant J", self.J)
        lay.addLayout(form)
        lay.addWidget(hint(
            "Enter section stiffness properties directly (Value tab). "
            "A, Iy, Iz and J are passed directly to OpenSees without recomputation."
        ))
        lay.addStretch(1)

        for widget in (self.A, self.Iy, self.Iz, self.J):
            widget.valueChanged.connect(self._store_value)
        self.tabs.addTab(page, "Value (General)")

    # ------------------------------------------------------------ standard DB
    def _fill_families(self, preferred: str = "") -> None:
        key = self.db.currentData() or "AISC"
        _label, families = steelsections.DATABASES[key]
        current = preferred or (self.family.currentData() or "W")
        self.family.blockSignals(True)
        self.family.clear()
        for family in families:
            self.family.addItem(steelsections.FAMILY_LABELS[family], family)
        index = self.family.findData(current)
        self.family.setCurrentIndex(index if index >= 0 else 0)
        self.family.blockSignals(False)

    def _populate_standard(self, preferred_designation: str = "") -> None:
        key = self.db.currentData() or "AISC"
        family = self.family.currentData() or "W"
        kind, entries = steelsections.get_sections(key, family)
        self._kind = kind
        self._entries = list(entries)
        self._entry_by_name = {e[0]: e for e in self._entries}
        self.std_section.blockSignals(True)
        self.std_section.clear()
        for entry in entries:
            self.std_section.addItem(entry[0], entry[0])
        if preferred_designation:
            idx = self.std_section.findText(preferred_designation)
            self.std_section.setCurrentIndex(idx if idx >= 0 else 0)
        elif self.std_section.count() > 0:
            self.std_section.setCurrentIndex(0)
        self.std_section.blockSignals(False)
        self.standard_count.setText(
            f"{len(entries)} standard sections · {key} · {steelsections.FAMILY_LABELS.get(family, family)}"
        )

    def _database_changed(self, *_args) -> None:
        if self._loading:
            return
        self._fill_families()
        self._populate_standard()
        if self.std_section.count() > 0:
            self._apply_standard(self.std_section.currentText())

    def _family_changed(self, *_args) -> None:
        if self._loading:
            return
        self._populate_standard()
        if self.std_section.count() > 0:
            self._apply_standard(self.std_section.currentText())

    def _standard_combo_changed(self, _index: int) -> None:
        if self._loading:
            return
        self._apply_standard(self.std_section.currentText())

    def _standard_text_changed(self, text: str) -> None:
        if self._loading:
            return
        if text in self._entry_by_name:
            self._apply_standard(text)

    def _update_std_dims_display(self) -> None:
        s = self.current
        u_len = UNITS.length_unit
        show_mm = (UNITS.length_name != "mm")

        def _fmt_dim(mm_val: float, dec: int = 2) -> str:
            disp = f"{fmt(UNITS.length(mm_val), dec)} {u_len}"
            return f"{disp}  ({mm_val:.1f} mm)" if show_mm else disp

        f = self._std_dims_form
        if self._kind == "i":
            self._std_dim_rows["d"][0].setText("Depth d")
            self._std_dim_rows["bf"][0].setText("Flange width bf")
            self._std_dim_rows["d"][1].setText(_fmt_dim(s.h, 2))
            self._std_dim_rows["bf"][1].setText(_fmt_dim(s.b, 2))
            self._std_dim_rows["tw"][1].setText(_fmt_dim(s.tw, 4))
            self._std_dim_rows["tf"][1].setText(_fmt_dim(s.tf, 4))
            for k, vis in (("d", True), ("bf", True), ("tw", True), ("tf", True), ("t", False)):
                f.setRowVisible(self._std_dim_rows[k][1], vis)
        elif self._kind == "rhs":
            self._std_dim_rows["d"][0].setText("Depth H")
            self._std_dim_rows["bf"][0].setText("Width B")
            self._std_dim_rows["d"][1].setText(_fmt_dim(s.h, 2))
            self._std_dim_rows["bf"][1].setText(_fmt_dim(s.b, 2))
            self._std_dim_rows["t"][1].setText(_fmt_dim(s.t, 4))
            for k, vis in (("d", True), ("bf", True), ("tw", False), ("tf", False), ("t", True)):
                f.setRowVisible(self._std_dim_rows[k][1], vis)
        else:
            self._std_dim_rows["d"][0].setText("Outside diameter OD")
            self._std_dim_rows["d"][1].setText(_fmt_dim(s.d, 2))
            self._std_dim_rows["t"][1].setText(_fmt_dim(s.t, 4))
            for k, vis in (("d", True), ("bf", False), ("tw", False), ("tf", False), ("t", True)):
                f.setRowVisible(self._std_dim_rows[k][1], vis)

    def _apply_standard(self, name: str) -> None:
        entry = self._entry_by_name.get(name)
        if entry is None or self.current is None:
            return
        s = self.current
        key = self.db.currentData() or "AISC"
        family = self.family.currentData() or "W"
        if self._kind == "i":
            _n, depth, width, tw, tf, area, ix, iy, j = entry
            s.shape = "I-Shape"
            s.b, s.h, s.d = width, depth, depth
            s.tw, s.tf, s.t = tw, tf, 0.0
            s.A, s.Iy, s.Iz, s.J = area, ix, iy, j
        elif self._kind == "rhs":
            _n, depth, width, t, area, ix, iy, j = entry
            s.shape = "Box"
            s.b, s.h, s.d = width, depth, depth
            s.t, s.tw, s.tf = t, 0.0, 0.0
            s.A, s.Iy, s.Iz, s.J = area, ix, iy, j
        else:
            _n, diameter, t, area, i, j = entry
            s.shape = "Pipe"
            s.b = s.h = s.d = diameter
            s.t, s.tw, s.tf = t, 0.0, 0.0
            s.A, s.Iy, s.Iz, s.J = area, i, i, j
        s.catalog = key
        s.designation = name
        s.family = family
        s.cy = s.cz = 0.0
        s.outline_outer = []
        s.outline_inner = []
        if not self._custom_name_edited:
            s.name = name
            self.name.blockSignals(True)
            self.name.setText(s.name)
            self.name.blockSignals(False)
        self._loading = True
        idx = self.shape.findData(s.shape)
        if idx >= 0:
            self.shape.setCurrentIndex(idx)
        self._set_custom_values(s)
        self._sync_custom_fields()
        self._loading = False
        self._update_std_dims_display()
        self._update_props()

    # ------------------------------------------------------------ custom shape
    def _ensure_shape_defaults(self, shape: str) -> None:
        """Ensure required dimensions for *shape* have realistic positive values."""
        s = self.current
        if s is None:
            return
        defaults = {"b": 300.0, "h": 500.0, "d": 400.0, "t": 12.0, "tw": 10.0, "tf": 15.0}
        used = {
            "Rectangle": ("b", "h"),
            "Circle": ("d",),
            "Hexagon": ("d",),
            "Octagon": ("d",),
            "Box": ("b", "h", "t"),
            "Pipe": ("d", "t"),
            "HollowDodecagon": ("d", "t"),
            "I-Shape": ("b", "h", "tw", "tf"),
            "L-Shape": ("b", "h", "t"),
            "T-Shape": ("b", "h", "tw", "tf"),
        }.get(shape, ())
        changed = False
        for key in used:
            if getattr(s, key, 0.0) <= 0.5:
                setattr(s, key, defaults[key])
                changed = True
        if shape in ("Box", "Pipe", "HollowDodecagon"):
            lim = 0.45 * (min(s.b, s.h) if shape == "Box" else s.d)
            if s.t >= lim and lim > 1.0:
                s.t = max(round(lim * 0.25, 1), 1.0)
                changed = True
        if changed:
            self._loading = True
            self._set_custom_values(s)
            self._loading = False

    def _shape_changed(self, *_args) -> None:
        self._sync_custom_fields()
        if not self._loading:
            shape = self.shape.currentData() or "I-Shape"
            self._ensure_shape_defaults(shape)
            if not self._custom_name_edited:
                self.current.name = SHAPE_LABELS.get(shape, shape)
                self.name.blockSignals(True)
                self.name.setText(self.current.name)
                self.name.blockSignals(False)
            self._store_custom()

    def _sync_custom_fields(self) -> None:
        shape = self.shape.currentData() or "I-Shape"
        used = {
            "Rectangle": {"b", "h"},
            "Circle": {"d"},
            "Hexagon": {"d"},
            "Octagon": {"d"},
            "Box": {"b", "h", "t"},
            "Pipe": {"d", "t"},
            "HollowDodecagon": {"d", "t"},
            "I-Shape": {"b", "h", "tw", "tf"},
            "L-Shape": {"b", "h", "t"},
            "T-Shape": {"b", "h", "tw", "tf"},
        }.get(shape, {"b", "h"})
        labels = {
            "Rectangle": {"b": "Width b", "h": "Depth h"},
            "Circle": {"d": "Diameter d"},
            "Hexagon": {"d": "Diameter across corners d"},
            "Octagon": {"d": "Diameter across corners d"},
            "Box": {"h": "Depth H", "b": "Width B", "t": "Wall thickness t"},
            "Pipe": {"d": "Outside diameter D", "t": "Wall thickness t"},
            "HollowDodecagon": {"d": "Across-flats diameter D", "t": "Wall thickness t"},
            "I-Shape": {"h": "Depth h", "b": "Flange width b",
                        "tw": "Web thickness tw", "tf": "Flange thickness tf"},
            "L-Shape": {"h": "Leg h", "b": "Leg b", "t": "Thickness t"},
            "T-Shape": {"h": "Depth h", "b": "Flange width b",
                        "tw": "Web thickness tw", "tf": "Flange thickness tf"},
        }.get(shape, {})
        f = self._custom_form
        for key in ("h", "b", "d", "t", "tw", "tf"):
            self._dim_labels[key].setText(labels.get(key, key))
            f.setRowVisible(self._dim_widgets[key], key in used)
        f.setRowVisible(self.dodecagon_preset, shape == "HollowDodecagon")

    def _dodecagon_preset_changed(self, *_args) -> None:
        if self._loading or self.current is None:
            return
        data = self.dodecagon_preset.currentData()
        if not data:
            return
        d_val, t_val = data
        self._loading = True
        self.d.setValue(UNITS.length(d_val))
        self.t.setValue(UNITS.length(t_val))
        preset_text = self.dodecagon_preset.currentText()
        if not self._custom_name_edited or "A/F" in self.current.name or "dodec" in self.current.name.lower():
            self.current.name = f"Dodec {preset_text}"
            self.name.blockSignals(True)
            self.name.setText(self.current.name)
            self.name.blockSignals(False)
        self._loading = False
        self._store_custom()

    def _set_custom_values(self, s: Section) -> None:
        for key, widget, value in (
                ("b", self.b, s.b), ("h", self.h, s.h), ("d", self.d, s.d),
                ("t", self.t, s.t), ("tw", self.tw, s.tw), ("tf", self.tf, s.tf)):
            widget.blockSignals(True)
            widget.setValue(UNITS.length(value))
            widget.blockSignals(False)
        for widget, value, conv in ((self.A, s.A, UNITS.area),
                                    (self.Iy, s.Iy, UNITS.inertia),
                                    (self.Iz, s.Iz, UNITS.inertia),
                                    (self.J, s.J, UNITS.inertia)):
            widget.blockSignals(True)
            widget.setValue(conv(value))
            widget.blockSignals(False)
        self._remember_shown()

    def _remember_shown(self) -> None:
        self._shown = {key: self._dim_widgets[key].value()
                       for key in ("b", "h", "d", "t", "tw", "tf")}
        self._shown.update({"A": self.A.value(), "Iy": self.Iy.value(),
                            "Iz": self.Iz.value(), "J": self.J.value()})

    def _changed(self, key: str) -> bool:
        widget = (self._dim_widgets[key] if key in self._dim_widgets
                  else getattr(self, key))
        return abs(widget.value() - self._shown.get(key, widget.value())) > 1e-12

    def _store_custom(self, *_args) -> None:
        if self._loading or self.current is None:
            return
        if self.tabs.currentIndex() != 1:
            return
        s = self.current
        s.shape = self.shape.currentData() or "I-Shape"
        for key in ("b", "h", "d", "t", "tw", "tf"):
            if self._changed(key):
                setattr(s, key, UNITS.length_base(self._dim_widgets[key].value()))
        s.outline_outer = []
        s.outline_inner = []
        s.compute()
        s.catalog = "Custom"
        s.designation = ""
        s.family = ""
        self._loading = True
        for widget, value, conv in ((self.A, s.A, UNITS.area),
                                    (self.Iy, s.Iy, UNITS.inertia),
                                    (self.Iz, s.Iz, UNITS.inertia),
                                    (self.J, s.J, UNITS.inertia)):
            widget.setValue(conv(value))
        self._loading = False
        self._remember_shown()
        self._update_props()

    def _store_value(self, *_args) -> None:
        if self._loading or self.current is None:
            return
        if self.tabs.currentIndex() != 2:
            return
        s = self.current
        s.shape = "User"
        s.A = UNITS.area_base(self.A.value())
        s.Iy = UNITS.inertia_base(self.Iy.value())
        s.Iz = UNITS.inertia_base(self.Iz.value())
        s.J = UNITS.inertia_base(self.J.value())
        s.cy = s.cz = 0.0
        s.catalog = "Custom"
        s.designation = ""
        s.family = ""
        self._remember_shown()
        self._update_props()

    def _tab_changed(self, idx: int) -> None:
        if self._loading or self.current is None:
            return
        if idx == 0:
            if self.std_section.count() > 0:
                self._apply_standard(self.std_section.currentText())
        elif idx == 1:
            if not self._custom_name_edited:
                shape = self.shape.currentData() or "I-Shape"
                self.current.name = SHAPE_LABELS.get(shape, shape)
                self.name.blockSignals(True)
                self.name.setText(self.current.name)
                self.name.blockSignals(False)
            self._store_custom()
        elif idx == 2:
            if not self._custom_name_edited:
                self.current.name = f"User Section {self.current.tag}"
                self.name.blockSignals(True)
                self.name.setText(self.current.name)
                self.name.blockSignals(False)
            self._store_value()

    def _name_edited(self, text: str) -> None:
        if self._loading or self.current is None:
            return
        self._custom_name_edited = True
        self.current.name = text.strip() or "Section"
        self._update_props()

    def _load_section(self, s: Section, initial: bool = False) -> None:
        self._loading = True
        self.id_label.setText(f"ID: {s.tag}")
        self.name.setText(s.name)
        if initial:
            self.db.setCurrentIndex(max(0, self.db.findData("CISC")))
            self._fill_families("W")
            self._populate_standard("W610x82")
            self.tabs.setCurrentIndex(0)
            self._loading = False
            self._apply_standard(self.std_section.currentText())
            return

        if s.is_standard:
            database = "CISC" if s.catalog.upper().startswith("CISC") else "AISC"
            self.db.setCurrentIndex(max(0, self.db.findData(database)))
            family = s.family or ("W" if s.shape == "I-Shape"
                                  else "HSS Rect" if s.shape == "Box" else "HSS Rnd")
            self._fill_families(family)
            self._populate_standard(s.designation)
            self.tabs.setCurrentIndex(0)
            idx = self.shape.findData(s.shape)
            self.shape.setCurrentIndex(idx if idx >= 0 else 0)
            self._set_custom_values(s)
            self._sync_custom_fields()
            self._update_std_dims_display()
        elif s.shape == "User":
            self._fill_families("W")
            self._populate_standard()
            self.tabs.setCurrentIndex(2)
            self._set_custom_values(s)
            self._sync_custom_fields()
        else:
            self._fill_families("W")
            self._populate_standard()
            self.tabs.setCurrentIndex(1)
            idx = self.shape.findData(s.shape)
            self.shape.setCurrentIndex(idx if idx >= 0 else 0)
            self._set_custom_values(s)
            self._sync_custom_fields()
        self._loading = False
        self._update_props()

    def _update_props(self) -> None:
        self.props.setText(_section_properties_text(self.current))
        self.preview.set_section(self.current)

    def _apply_and_continue(self) -> None:
        if self._on_apply is None or self.current is None:
            return
        next_tag = self._on_apply(copy.deepcopy(self.current))
        self.current = copy.deepcopy(self.current)
        self.current.tag = next_tag
        self.id_label.setText(f"ID: {next_tag}")
        self._custom_name_edited = False

    def result_section(self) -> Section:
        s = copy.deepcopy(self.current)
        s.name = self.name.text().strip() or s.name or f"Section {s.tag}"
        return s


class SectionDialog(BaseDialog):
    """Section Properties manager showing current sections with Add/Modify popup."""

    def __init__(self, project: Project, parent=None,
                 select_tag: Optional[int] = None) -> None:
        super().__init__("Section Properties", parent, 860)
        self.project = project
        self.sections: Dict[int, Section] = copy.deepcopy(project.sections)
        self.current: Optional[Section] = None
        self._editor: Optional[SectionEditorDialog] = None
        if not self.sections:
            s = Section(1, "Section 1", "I-Shape",
                        b=300.0, h=600.0, d=600.0, t=12.0, tw=10.0, tf=15.0)
            s.compute()
            self.sections[1] = s
        self.resize(900, 540)

        split = QHBoxLayout()

        # Left: table of sections currently in the model
        left = QVBoxLayout()
        left.addWidget(title_label("Sections in Model"))
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["ID", "Name", "Shape", "Source", f"Area ({UNITS.area_unit})"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        for col, w in enumerate((46, 155, 105, 115, 95)):
            self.table.setColumnWidth(col, w)
        self.table.itemSelectionChanged.connect(self._select_row)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self.open_modify_dialog())
        left.addWidget(self.table, 1)

        btn_bar = QHBoxLayout()
        self.add_button = QPushButton("Add...")
        self.add_button.setToolTip("Open the Add Section dialog (Standard DB, Custom, or Value)")
        self.add_button.clicked.connect(self.open_add_dialog)
        self.modify_button = QPushButton("Modify...")
        self.modify_button.setToolTip("Edit the selected section")
        self.modify_button.clicked.connect(self.open_modify_dialog)
        self.dup_button = QPushButton("Copy")
        self.dup_button.setToolTip("Duplicate the selected section")
        self.dup_button.clicked.connect(self._duplicate)
        self.del_button = QPushButton("Delete")
        self.del_button.setToolTip("Delete the selected section")
        self.del_button.clicked.connect(self._remove)
        btn_bar.addWidget(self.add_button)
        btn_bar.addWidget(self.modify_button)
        btn_bar.addWidget(self.dup_button)
        btn_bar.addWidget(self.del_button)
        btn_bar.addStretch(1)
        left.addLayout(btn_bar)
        split.addLayout(left, 3)

        # Right: live preview + properties of the selected section
        right = QVBoxLayout()
        right.addWidget(title_label("Selected Section Preview"))
        self.preview = SectionPreview()
        self.preview.setMinimumSize(270, 220)
        right.addWidget(self.preview, 1)
        self.props = QLabel()
        self.props.setStyleSheet(
            f"background:#f4f8fc; border:1px solid {theme.BORDER}; border-radius:4px;"
            "padding:8px; font-family: Consolas; font-size: 11px;"
        )
        self.props.setAlignment(Qt.AlignTop)
        self.props.setWordWrap(True)
        right.addWidget(self.props, 1)
        right.addWidget(hint("Double-click a section or click Modify... to edit it. "
                             "Click Add... to create a Standard, Custom, or Value section."))
        split.addLayout(right, 2)

        self.body.addLayout(split, 1)
        self._reload(select_tag=select_tag)
        self.buttons("Save", "Cancel")

    def _reload(self, select_tag: Optional[int] = None) -> None:
        prev_tag = self.current.tag if self.current is not None else None
        keys = list(self.sections)
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        self.table.setRowCount(len(keys))
        for row, tag in enumerate(keys):
            s = self.sections[tag]
            src = (f"{s.catalog} {s.designation}" if s.is_standard
                   else ("Value" if s.shape == "User" else "Custom"))
            vals = [str(s.tag), s.name, SHAPE_LABELS.get(s.shape, s.shape),
                    src, fmt(UNITS.area(s.A), 2)]
            for col, text in enumerate(vals):
                item = QTableWidgetItem(text)
                if col in (0, 4):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if col == 0:
                    item.setData(Qt.UserRole, tag)
                self.table.setItem(row, col, item)
        target_tag = select_tag if (select_tag in self.sections) else prev_tag
        target_row = keys.index(target_tag) if target_tag in keys else (0 if keys else -1)
        if target_row >= 0:
            self.table.selectRow(target_row)
        self.table.blockSignals(False)
        self._select_row()

    def _select_row(self) -> None:
        row = self.table.currentRow()
        keys = list(self.sections)
        if 0 <= row < len(keys):
            self.current = self.sections[keys[row]]
        else:
            self.current = None
        has_sel = self.current is not None
        self.modify_button.setEnabled(has_sel)
        self.dup_button.setEnabled(has_sel)
        self.del_button.setEnabled(has_sel and len(self.sections) > 1)
        self.props.setText(_section_properties_text(self.current))
        self.preview.set_section(self.current)

    def _unique_name(self, name: str, exclude_tag: Optional[int] = None) -> str:
        base = name.strip() or "Section"
        existing = {s.name for t, s in self.sections.items() if t != exclude_tag}
        if base not in existing:
            return base
        index = 2
        while f"{base} {index}" in existing:
            index += 1
        return f"{base} {index}"

    def _add_from_editor(self, sec: Section) -> int:
        tag = max(self.sections, default=0) + 1
        s = copy.deepcopy(sec)
        s.tag = tag
        s.name = self._unique_name(s.name)
        self.sections[tag] = s
        self._reload(select_tag=tag)
        return max(self.sections, default=0) + 1

    def create_add_editor(self) -> SectionEditorDialog:
        """Instantiate the Add Section popup dialog (useful for interactive and test flows)."""
        next_tag = max(self.sections, default=0) + 1
        editor = SectionEditorDialog(
            section=None,
            next_tag=next_tag,
            mode="add",
            on_apply=self._add_from_editor,
            parent=self,
        )
        self._editor = editor
        return editor

    def create_modify_editor(self) -> Optional[SectionEditorDialog]:
        """Instantiate the Modify Section popup dialog for the currently selected section."""
        if self.current is None:
            return None
        editor = SectionEditorDialog(
            section=self.current,
            next_tag=self.current.tag,
            mode="modify",
            parent=self,
        )
        self._editor = editor
        return editor

    def open_add_dialog(self) -> None:
        editor = self.create_add_editor()
        if editor.exec():
            self._add_from_editor(editor.result_section())

    def open_modify_dialog(self) -> None:
        editor = self.create_modify_editor()
        if editor is None:
            return
        if editor.exec():
            updated = editor.result_section()
            updated.name = self._unique_name(updated.name, exclude_tag=updated.tag)
            self.sections[updated.tag] = updated
            self._reload(select_tag=updated.tag)

    def start_new(self) -> None:
        """Schedule the Add Section popup to open immediately when the manager opens."""
        QTimer.singleShot(0, self.open_add_dialog)

    def _duplicate(self) -> None:
        if self.current is None:
            return
        tag = max(self.sections, default=0) + 1
        s = copy.deepcopy(self.current)
        s.tag = tag
        s.name = self._unique_name(f"{s.name} copy")
        self.sections[tag] = s
        self._reload(select_tag=tag)

    def _remove(self) -> None:
        if self.current is None or len(self.sections) <= 1:
            return
        tag = self.current.tag
        used = [e.sec for e in self.project.elements.values() if e.sec == tag]
        if used:
            QMessageBox.warning(self, "Section in use",
                                f"Section {tag} is used by {len(used)} element(s).")
            return
        del self.sections[tag]
        self.current = None
        self._reload()


# --------------------------------------------------------------------------- #
# load cases / combinations
# --------------------------------------------------------------------------- #
class LoadCaseDialog(BaseDialog):
    def __init__(self, project: Project, parent=None) -> None:
        super().__init__("Load Cases", parent, 560)
        self.cases = copy.deepcopy(project.cases)
        self.original_names: List[str] = list(project.cases)
        self.rename_map: Dict[str, str] = {}

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Case name", "Type", "Description"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.body.addWidget(self.table)

        row = QHBoxLayout()
        add = QPushButton("Add case")
        add.clicked.connect(self._add)
        rem = QPushButton("Delete")
        rem.clicked.connect(self._remove)
        row.addWidget(add); row.addWidget(rem); row.addStretch(1)
        self.body.addLayout(row)
        self.body.addWidget(hint("Load cases group nodal and element loads. "
                                 "Every case becomes a separate OpenSees load pattern."))

        self._reload()
        self.buttons("Save")

    def _reload(self) -> None:
        self.table.setRowCount(len(self.cases))
        for i, c in enumerate(self.cases.values()):
            self.table.setItem(i, 0, QTableWidgetItem(c.name))
            combo = QComboBox()
            combo.addItems(LOADCASE_KINDS)
            combo.setCurrentText(c.kind if c.kind in LOADCASE_KINDS else "Other")
            self.table.setCellWidget(i, 1, combo)
            self.table.setItem(i, 2, QTableWidgetItem(c.note))

    def _add(self) -> None:
        n = 1
        while f"LC{n}" in [c.name for c in self.cases.values()]:
            n += 1
        self.cases[f"LC{n}"] = LoadCase(f"LC{n}", "Other")
        self._reload()

    def _remove(self) -> None:
        row = self.table.currentRow()
        names = list(self.cases)
        if 0 <= row < len(names) and len(names) > 1:
            del self.cases[names[row]]
            self._reload()

    def collect(self) -> Dict[str, LoadCase]:
        out: Dict[str, LoadCase] = {}
        new_names: List[str] = []
        for i in range(self.table.rowCount()):
            name_item = self.table.item(i, 0)
            if not name_item or not name_item.text().strip():
                continue
            name = name_item.text().strip()
            new_names.append(name)
            combo = self.table.cellWidget(i, 1)
            note = self.table.item(i, 2).text() if self.table.item(i, 2) else ""
            out[name] = LoadCase(name, combo.currentText() if combo else "Other", note)
        if len(new_names) == len(self.original_names):
            self.rename_map = {o: n for o, n in zip(self.original_names, new_names) if o != n}
        return out


class ComboDialog(BaseDialog):
    def __init__(self, project: Project, parent=None) -> None:
        super().__init__("Load Combinations", parent, 620)
        self.project = project
        self.combos = copy.deepcopy(project.combos)
        self._keys = list(self.combos)
        self._loading = False

        row = QHBoxLayout()
        self.list = QListWidget()
        self.list.setMaximumWidth(200)
        self.list.currentRowChanged.connect(self._select)
        row.addWidget(self.list)
        right = QVBoxLayout()
        form = QFormLayout()
        self.name = QLineEdit()
        self.kind = QComboBox()
        self.kind.addItems(COMBINATION_KINDS)
        form.addRow("Name", self.name)
        form.addRow("Type", self.kind)
        right.addLayout(form)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Case", "Factor", "Include"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        right.addWidget(self.table)
        row.addLayout(right, 1)
        self.body.addLayout(row)

        b = QHBoxLayout()
        add = QPushButton("New combination")
        add.clicked.connect(self._add)
        rem = QPushButton("Delete")
        rem.clicked.connect(self._remove)
        b.addWidget(add); b.addWidget(rem); b.addStretch(1)
        self.body.addLayout(b)
        self.body.addWidget(hint("Factors may be negative. Combinations are applied as "
                                 "the sum of the factored cases."))
        self.name.textChanged.connect(self._store)
        self.kind.currentTextChanged.connect(self._store)
        self.table.itemChanged.connect(self._store)
        self._reload()
        self.buttons("Save")

    def _reload(self) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for c in self.combos.values():
            self.list.addItem(QListWidgetItem(c.name))
        self.list.blockSignals(False)
        self._keys = list(self.combos)
        if self.combos:
            self.list.setCurrentRow(0)

    def _select(self, row: int) -> None:
        if not (0 <= row < len(self._keys)):
            return
        self._loading = True
        c = self.combos[self._keys[row]]
        self.name.setText(c.name)
        self.kind.setCurrentText(c.kind)
        factors = dict(c.factors)
        cases = list(self.project.cases)
        self.table.setRowCount(len(cases))
        for i, case in enumerate(cases):
            self.table.setItem(i, 0, QTableWidgetItem(case))
            self.table.setItem(i, 1, QTableWidgetItem(fmt(factors.get(case, 0.0), 3)))
            self.table.setItem(i, 2, QTableWidgetItem("Yes" if case in factors else ""))
        self._loading = False

    def _store(self) -> None:
        if self._loading:
            return
        row = self.list.currentRow()
        if not (0 <= row < len(self._keys)):
            return
        c = self.combos[self._keys[row]]
        c.name = self.name.text().strip() or c.name
        c.kind = self.kind.currentText()
        factors = []
        for i in range(self.table.rowCount()):
            case = self.table.item(i, 0).text()
            include = (self.table.item(i, 2).text().strip().lower() in ("yes", "y", "1", "true", "✓"))
            try:
                f = float(self.table.item(i, 1).text())
            except (TypeError, ValueError):
                f = 0.0
            if include and abs(f) > 1e-12:
                factors.append((case, f))
        c.factors = factors
        self.list.item(row).setText(c.name)

    def _add(self) -> None:
        n = 1
        while f"COMB{n}" in [c.name for c in self.combos.values()]:
            n += 1
        self.combos[f"COMB{n}"] = LoadCombination(f"COMB{n}", [(list(self.project.cases)[0], 1.0)]
                                                  if self.project.cases else [])
        self._reload()
        self.list.setCurrentRow(len(self.combos) - 1)

    def _remove(self) -> None:
        row = self.list.currentRow()
        keys = list(self.combos)
        if 0 <= row < len(keys):
            del self.combos[keys[row]]
            self._reload()

    def accept(self) -> None:
        self._store()
        super().accept()


# --------------------------------------------------------------------------- #
# loads
# --------------------------------------------------------------------------- #
class NodalLoadDialog(BaseDialog):
    def __init__(self, project: Project, selected: List[int], parent=None) -> None:
        super().__init__("Nodal Loads", parent, 470)
        self.project = project
        self.selected = selected
        self.body.addWidget(title_label("Load case"))
        self.case = QComboBox()
        self.case.addItems(list(project.cases))
        self.body.addWidget(self.case)

        self.body.addWidget(title_label("Forces and moments"))
        grid = QGridLayout()
        self.spins: List[QDoubleSpinBox] = []
        labels = ("FX", "FY", "FZ", "MX", "MY", "MZ")
        units = (UNITS.force_unit, UNITS.force_unit, UNITS.force_unit,
                 UNITS.moment_unit, UNITS.moment_unit, UNITS.moment_unit)
        for i, (lab, unit) in enumerate(zip(labels, units)):
            if i < 3:
                w = spin(0.0, UNITS.force(-1e12), UNITS.force(1e12), 3,
                         UNITS.force(10.0), unit)
            else:
                w = spin(0.0, UNITS.moment(-1e12), UNITS.moment(1e12), 3,
                         UNITS.moment(10.0), unit)
            self.spins.append(w)
            grid.addWidget(QLabel(lab), i // 3, (i % 3) * 2)
            grid.addWidget(w, i // 3, (i % 3) * 2 + 1)
        self.body.addLayout(grid)

        self.body.addWidget(title_label("Apply to"))
        box = QVBoxLayout()
        self.sel = QRadioButton(f"Selected nodes ({len(selected)})")
        self.one = QRadioButton("Node")
        self.node = QLineEdit()
        self.node.setMaximumWidth(120)
        self.all = QRadioButton("All nodes")
        if selected:
            self.sel.setChecked(True)
        else:
            self.all.setChecked(True)
            self.sel.setEnabled(False)
        row = QHBoxLayout()
        row.addWidget(self.one); row.addWidget(self.node); row.addStretch(1)
        box.addWidget(self.sel)
        box.addLayout(row)
        box.addWidget(self.all)
        self.body.addLayout(box)

        self.replace = QCheckBox("Replace existing nodal loads of this case on the target nodes")
        self.replace.setChecked(True)
        self.body.addWidget(self.replace)

        self.one.toggled.connect(lambda on: self.node.setEnabled(on))
        self.node.setEnabled(False)
        self.buttons("Apply")

    def values(self) -> List[float]:
        return ([UNITS.force_base(w.value()) for w in self.spins[:3]] +
                [UNITS.moment_base(w.value()) for w in self.spins[3:]])

    def target(self) -> List[int]:
        if self.sel.isChecked():
            return self.selected
        if self.one.isChecked():
            try:
                return parse_tags(self.node.text())
            except ValueError:
                return []
        return list(self.project.nodes)


class ElementLoadDialog(BaseDialog):
    def __init__(self, project: Project, selected: List[int], parent=None) -> None:
        super().__init__("Element Loads", parent, 500)
        self.project = project
        self.selected = selected
        form = QFormLayout()
        self._form = form
        self.case = QComboBox(); self.case.addItems(list(project.cases))
        self.kind = QComboBox()
        self.kind.addItems(["Uniform load", "Trapezoidal load", "Point load"])
        self.direction = QComboBox(); self.direction.addItems(LOAD_DIRECTIONS)
        self.value = spin(0.0, UNITS.dist(-1e9), UNITS.dist(1e9), 2,
                          UNITS.dist(1.0), UNITS.dist_unit)
        self.value2 = spin(0.0, UNITS.dist(-1e9), UNITS.dist(1e9), 2,
                           UNITS.dist(1.0), UNITS.dist_unit)
        self.position = spin(0.5, 0.0, 1.0, 2, 0.05)
        self._value_label = QLabel("Load w")
        self._value2_label = QLabel("End load w2")
        self._position_label = QLabel("Point position x/L")
        form.addRow("Load case", self.case)
        form.addRow("Type", self.kind)
        form.addRow("Direction", self.direction)
        form.addRow(self._value_label, self.value)
        form.addRow(self._value2_label, self.value2)
        form.addRow(self._position_label, self.position)
        self.body.addLayout(form)

        self.body.addWidget(title_label("Apply to"))
        self.sel = QRadioButton(f"Selected elements ({len(selected)})")
        self.one = QRadioButton("Element")
        self.elem = QLineEdit(); self.elem.setMaximumWidth(120)
        self.all = QRadioButton("All elements")
        if selected:
            self.sel.setChecked(True)
        else:
            self.sel.setEnabled(False)
            self.all.setChecked(True)
        row = QHBoxLayout(); row.addWidget(self.one); row.addWidget(self.elem); row.addStretch(1)
        self.body.addWidget(self.sel)
        self.body.addLayout(row)
        self.body.addWidget(self.all)

        self.replace = QCheckBox("Replace existing loads of this case on the target elements")
        self.replace.setChecked(True)
        self.body.addWidget(self.replace)

        self.one.toggled.connect(lambda on: self.elem.setEnabled(on))
        self.elem.setEnabled(False)
        self._hint = hint("")
        self.body.addWidget(self._hint)
        self.kind.currentIndexChanged.connect(self._sync)
        self._sync()
        self.buttons("Apply")

    def _sync(self) -> None:
        i = self.kind.currentIndex()
        is_trap = i == 1
        is_point = i == 2
        unit = UNITS.force_unit if is_point else UNITS.dist_unit
        self.value.setSuffix(" " + unit)
        self.value2.setSuffix(" " + unit)
        if is_point:
            self._value_label.setText("Point load P")
            self._hint.setText(
                f"Point load units are {UNITS.force_unit} along the chosen "
                "local/global direction at relative position x/L "
                "(0 = start node, 1 = end node).")
        elif is_trap:
            self._value_label.setText("Start load w1")
            self._hint.setText(
                f"Trapezoidal load varies linearly from w1 (start node) to w2 "
                f"(end node) in {UNITS.dist_unit} along the chosen direction.")
        else:
            self._value_label.setText("Load w")
            self._hint.setText(
                f"Uniform load units are {UNITS.dist_unit} along the chosen "
                f"local/global direction. A 10 kN/m load is "
                f"{fmt(UNITS.dist(0.01), 5)} {UNITS.dist_unit}.")
        self.value2.setEnabled(is_trap)
        self.position.setEnabled(is_point)
        self._form.setRowVisible(self.value2, is_trap)
        self._form.setRowVisible(self.position, is_point)

    def spec(self) -> dict:
        i = self.kind.currentIndex()
        if i == 2:
            value = UNITS.force_base(self.value.value())
            value2 = UNITS.force_base(self.value2.value())
        else:
            value = UNITS.dist_base(self.value.value())
            value2 = UNITS.dist_base(self.value2.value())
        return {"kind": {0: "uniform", 1: "uniform", 2: "point"}[i],
                "trapezoid": i == 1,
                "direction": self.direction.currentText(),
                "value": value,
                "value2": value2,
                "position": self.position.value()}

    def target(self) -> List[int]:
        if self.sel.isChecked():
            return self.selected
        if self.one.isChecked():
            try:
                return parse_tags(self.elem.text())
            except ValueError:
                return []
        return list(self.project.elements)


class SelfWeightDialog(BaseDialog):
    def __init__(self, project: Project, parent=None) -> None:
        super().__init__("Self Weight", parent, 420)
        self.project = project
        form = QFormLayout()
        self.case = QComboBox(); self.case.addItems(list(project.cases))
        self.factor = spin(1.0, -10, 10, 4, 0.1)
        form.addRow("Load case", self.case)
        form.addRow("Factor", self.factor)
        self.body.addLayout(form)
        self.body.addWidget(hint("Self weight is applied to every element using ρ·A·g from "
                                 "the material density and section area (g = 9806.65 mm/s²)."))
        self.buttons("Apply")


class PushoverDialog(BaseDialog):
    """Setup for a displacement-controlled pushover with lumped hinges."""

    def __init__(self, project: Project, selected_node: Optional[int] = None,
                 parent=None) -> None:
        super().__init__("Pushover Analysis", parent, 520)
        self.project = project
        cfg = project.pushover_settings()
        self.body.addWidget(title_label("Loading"))
        form = QFormLayout()
        self.gravity = QComboBox()
        self.gravity.addItem("(none)", "")
        for name in project.scenario_names():
            self.gravity.addItem(name, name)
        self.lateral = QComboBox()
        for name in project.scenario_names():
            self.lateral.addItem(name, name)
        form.addRow("Gravity case / combo", self.gravity)
        form.addRow("Lateral case / combo", self.lateral)
        self.control_node = int_spin(1, 1, max(project.nodes, default=1))
        self.control_dof = QComboBox()
        self.control_dof.addItem("UX", 1)
        self.control_dof.addItem("UY", 2)
        self.control_dof.addItem("UZ", 3)
        self.target = spin(UNITS.length(100.0), -UNITS.length(1e8),
                           UNITS.length(1e8), UNITS.length_decimals,
                           UNITS.length(5.0), UNITS.length_unit)
        self.steps = int_spin(20, 2, 5000)
        form.addRow("Control node", self.control_node)
        form.addRow("Control DOF", self.control_dof)
        form.addRow("Target displacement", self.target)
        form.addRow("Steps", self.steps)
        self.body.addLayout(form)

        self.body.addWidget(title_label("Lumped plastic hinges"))
        self.hinge_summary = QLabel()
        self.hinge_summary.setWordWrap(True)
        self.body.addWidget(self.hinge_summary)
        hform = QFormLayout()
        self.preview_model = QComboBox()
        if project.hinge_defs:
            for h in sorted(project.hinge_defs.values(), key=lambda d: d.tag):
                material = HINGE_MATERIALS.get(h.material)
                label = material.label if material else h.material
                self.preview_model.addItem(
                    f"H{h.tag}  {h.name}  —  {label}", h.tag)
        else:
            for key in ("Steel01", "Hysteretic", "HystereticSM", "Pinching4",
                        "BoucWen", "FlagShape", "SelfCentering"):
                spec = HINGE_MATERIALS[key]
                self.preview_model.addItem(spec.label, key)
        hform.addRow("Preview hinge", self.preview_model)
        self.body.addLayout(hform)
        self.preview_btn = QPushButton("Hysteresis Diagram…")
        self.preview_btn.clicked.connect(self._show_hysteresis)
        self.body.addWidget(self.preview_btn)
        self.body.addWidget(hint(
            "Hinge definitions are created in Pushover > Define Hinges or with "
            "Tools > Moment Curvature and assigned to beam elements in Pushover > "
            "Assign Hinges. Fibre definitions build beamWithHinges; MomentBackbone "
            "definitions add rotational spring hinges at both member ends for "
            "pushover and nonlinear time history. Unassigned elements remain elastic."))

        # defaults
        gravity = cfg.get("gravity_case") or ("DL" if "DL" in project.cases else "")
        self.gravity.setCurrentIndex(max(0, self.gravity.findData(gravity)))
        lateral = cfg.get("lateral_case")
        if not lateral:
            for preferred in ("WIND", "EQ", "LAT", "LL"):
                if preferred in project.cases:
                    lateral = preferred
                    break
        if not lateral and project.scenario_names():
            lateral = project.scenario_names()[0]
        if lateral:
            self.lateral.setCurrentIndex(max(0, self.lateral.findData(lateral)))
        node = selected_node or cfg.get("control_node") or 0
        if node not in project.nodes:
            node = max(project.nodes, key=lambda t: project.nodes[t].z,
                       default=1) if project.nodes else 1
        self.control_node.setValue(int(node))
        self.control_dof.setCurrentIndex(max(0, self.control_dof.findData(
            int(cfg.get("control_dof", 1)))))
        if project.nodes:
            zs = [n.z for n in project.nodes.values()]
            height = max(zs) - min(zs)
            target = float(project.settings.get("pushover", {}).get(
                "target_displacement", 0.0) or 0.0)
            if target <= 0:
                target = max(0.02 * height, 10.0)
            self.target.setValue(UNITS.length(target))
        self.steps.setValue(int(cfg.get("steps", 20)))
        self._update_hinge_summary()
        self.buttons("Run Pushover")

    def _update_hinge_summary(self) -> None:
        n_defs = len(self.project.hinge_defs)
        usable_defs = {h.tag for h in self.project.hinge_defs.values()
                       if h.material in HINGE_MATERIALS
                       and (HINGE_MATERIALS[h.material].kind == "fiber"
                            or (HINGE_MATERIALS[h.material].kind == "spring"
                                and h.material in SPRING_HINGE_MATERIALS
                                and h.curve))}
        total = sum(1 for e in self.project.elements.values() if e.kind == "beam")
        n = sum(1 for e, h in self.project.hinge_assignments.items()
                if h in usable_defs
                and e in self.project.elements
                and self.project.elements[e].kind == "beam")
        if n:
            self.hinge_summary.setText(
                f"{n_defs} hinge definition(s); {n} of {total} beam elements "
                "are assigned to fibre or spring hinges.")
            self.hinge_summary.setStyleSheet(f"color:{theme.ACCENT_DARK};")
        elif usable_defs:
            self.hinge_summary.setText(
                f"{n_defs} hinge definition(s), but none are assigned. "
                "Use Pushover > Assign Hinges.")
            self.hinge_summary.setStyleSheet("color:#c92a2a; font-weight:600;")
        elif n_defs:
            self.hinge_summary.setText(
                "The hinge definitions have no usable fibre model or spring "
                "backbone. Create a MomentBackbone with Tools > Moment Curvature "
                "or add a fibre model, then assign it.")
            self.hinge_summary.setStyleSheet("color:#c92a2a; font-weight:600;")
        else:
            self.hinge_summary.setText(
                "No hinge definitions yet. Use Pushover > Define Hinges, then "
                "Pushover > Assign Hinges.")
            self.hinge_summary.setStyleSheet("color:#c92a2a; font-weight:600;")

    def _show_hysteresis(self) -> None:
        from .hysteresis import HysteresisDialog

        data = self.preview_model.currentData()
        if isinstance(data, int) and data in self.project.hinge_defs:
            h = self.project.hinge_defs[data]
            material = h.material
            params = h.params
            element = next((e for e, hinge in self.project.hinge_assignments.items()
                            if hinge == data and e in self.project.elements), None)
            image = hinge_image(material)
        else:
            material = str(data or "Steel01")
            spec = HINGE_MATERIALS.get(material)
            params = ({p.key: p.default for p in spec.params} if spec else {})
            element = next((tag for tag, e in self.project.elements.items()
                            if e.kind == "beam"), None)
            image = hinge_image(material)
        E = (self.project.material_of(self.project.elements[element]).E
             if element is not None else 200.0)
        note = (HINGE_MATERIALS[material].note
                if material in HINGE_MATERIALS else "")
        HysteresisDialog(material, params, self, initial_stiffness=E,
                         image_path=image, note=note).exec()

    def spec(self) -> dict:
        return {
            "gravity_case": self.gravity.currentData() or "",
            "lateral_case": self.lateral.currentData() or "",
            "control_node": self.control_node.value(),
            "control_dof": self.control_dof.currentData() or 1,
            "target_displacement": UNITS.length_base(self.target.value()),
            "steps": self.steps.value(),
        }


class AnalysisDialog(BaseDialog):
    def __init__(self, project: Project, parent=None) -> None:
        super().__init__("Analysis Settings", parent, 460)
        self.tabs = QTabWidget()

        static_page = QWidget()
        static_form = QFormLayout(static_page)
        self.steps = spin(float(project.settings.get("static_steps", 1.0)),
                          1e-6, 1e6, 6, 0.1)
        static_form.addRow("Static load steps", self.steps)
        static_form.addRow("", QLabel(
            "Applied as LoadControl steps in the static analysis."))
        self.tabs.addTab(static_page, "Static")

        modal_page = QWidget()
        modal_form = QFormLayout(modal_page)
        self.modes = int_spin(int(project.settings.get("modal_modes", 6)), 1, 200)
        self.solver = QComboBox()
        for label, key in (("GenBandArpack (sparse)", "genBandArpack"),
                           ("SymmBandLapack (symmetric band)", "symmBandLapack"),
                           ("FullGenLapack (dense)", "fullGenLapack")):
            self.solver.addItem(label, key)
        index = self.solver.findData(
            project.settings.get("eigen_solver", "fullGenLapack"))
        self.solver.setCurrentIndex(index if index >= 0 else 2)
        self.mass = QCheckBox("Build lumped masses from material densities")
        self.mass.setChecked(bool(project.settings.get("mass_from_density", True)))
        modal_form.addRow("Number of modes", self.modes)
        modal_form.addRow("Eigen solver", self.solver)
        modal_form.addRow("", self.mass)
        self.tabs.addTab(modal_page, "Modal")
        self.body.addWidget(self.tabs)
        self.body.addWidget(hint(
            "Static analysis uses LoadControl with the load step. Modal analysis "
            "needs non-zero mass; if the selected eigen solver fails, the full "
            "LAPACK solver is used as a fallback."))
        self.buttons("Save")

    def show_tab(self, name: str) -> None:
        index = 1 if name.lower() == "modal" else 0
        self.tabs.setCurrentIndex(index)

    def values(self) -> dict:
        return {"static_steps": self.steps.value(),
                "modal_modes": self.modes.value(),
                "mass_from_density": self.mass.isChecked(),
                "eigen_solver": str(self.solver.currentData())}


class TimeHistoryDialog(BaseDialog):
    """Define a uniform-excitation time-history case."""

    def __init__(self, project: Project, parent=None) -> None:
        super().__init__("Time History Analysis", parent, 660)
        self.project = project
        self.case = copy.deepcopy(project.time_history)
        self._case = self.case
        self._probe_info = ""

        self.body.addWidget(title_label("Ground motion"))
        form = QFormLayout()
        self.name = QLineEdit(self.case.name)
        form.addRow("Case name", self.name)
        self.source = QComboBox()
        self.source.addItem("Sine wave (generated)", "sine")
        self.source.addItem("Ground-motion file", "file")
        self.source.addItem("Catalog record", "catalog")
        form.addRow("Source", self.source)
        self.body.addLayout(form)

        self.file_box = QWidget()
        file_form = QFormLayout(self.file_box)
        file_form.setContentsMargins(0, 0, 0, 0)
        path_row = QHBoxLayout()
        self.path = QLineEdit(self.case.path)
        self.path.setPlaceholderText("AT2, two-column or single-column record")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        path_row.addWidget(self.path, 1)
        path_row.addWidget(browse)
        path_host = QWidget()
        path_host.setLayout(path_row)
        file_form.addRow("File", path_host)
        self.format = QComboBox()
        for label, key in (("Auto detect", "auto"), ("PEER AT2 / NGA", "at2"),
                           ("Time + acceleration", "two_column"),
                           ("Acceleration only", "single_column")):
            self.format.addItem(label, key)
        file_form.addRow("Format", self.format)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.info.setStyleSheet(f"color:{theme.MUTED}; font-size:11px;")
        file_form.addRow("", self.info)
        self.body.addWidget(self.file_box)

        self.sine_box = QWidget()
        sine_form = QFormLayout(self.sine_box)
        sine_form.setContentsMargins(0, 0, 0, 0)
        self.amplitude = spin(self.case.sine_amplitude, 0.0, 10.0, 4, 0.01, "g")
        self.period = spin(self.case.sine_period, 0.01, 60.0, 4, 0.1, "s")
        sine_form.addRow("Amplitude", self.amplitude)
        sine_form.addRow("Period", self.period)
        self.body.addWidget(self.sine_box)

        self.catalog_box = QWidget()
        catalog_form = QFormLayout(self.catalog_box)
        catalog_form.setContentsMargins(0, 0, 0, 0)
        self.record = QComboBox()
        for rec in sorted(project.ground_motions.values(), key=lambda r: r.tag):
            self.record.addItem(
                f"#{rec.tag}  {rec.name}  ({rec.format}, dt={rec.dt:g} s, "
                f"{rec.npts} pts)", rec.tag)
        if self.record.count() == 0:
            self.record.addItem("No catalog records — use Tools > Ground Motion Catalog",
                                0)
        catalog_form.addRow("Record", self.record)
        self.catalog_info = QLabel("")
        self.catalog_info.setWordWrap(True)
        self.catalog_info.setStyleSheet(f"color:{theme.MUTED}; font-size:11px;")
        catalog_form.addRow("", self.catalog_info)
        self.body.addWidget(self.catalog_box)

        self.body.addWidget(title_label("Time stepping and excitation"))
        common = QFormLayout()
        self.dt = spin(self.case.dt, 0.0001, 1.0, 5, 0.005, "s")
        self.steps = int_spin(self.case.n_steps, 0, 1_000_000)
        self.direction = QComboBox()
        for label, key in (("Global X", 1), ("Global Y", 2), ("Global Z", 3)):
            self.direction.addItem(label, key)
        self.scale = spin(self.case.scale, 0.0, 100.0, 4, 0.1)
        self.damping = spin(self.case.damping_ratio, 0.0, 0.5, 4, 0.01)
        self.mode = int_spin(self.case.damping_mode, 1, 100)
        self.gravity = QComboBox()
        self.gravity.addItem("None", "")
        for name in project.cases:
            self.gravity.addItem(name, name)
        common.addRow("Time step", self.dt)
        common.addRow("Steps (0 = whole record)", self.steps)
        common.addRow("Direction", self.direction)
        common.addRow("Record scale", self.scale)
        common.addRow("Damping ratio", self.damping)
        common.addRow("Damping mode", self.mode)
        common.addRow("Gravity preload", self.gravity)
        self.body.addLayout(common)
        self.summary = hint("")
        self.body.addWidget(self.summary)
        self.buttons("Save")

        # Restore the stored selection.
        for widget, value in (
                (self.source, self.case.source),
                (self.format, self.case.format),
                (self.record, self.case.record),
                (self.direction, self.case.direction),
                (self.gravity, self.case.gravity_case)):
            index = widget.findData(value)
            if index >= 0:
                widget.setCurrentIndex(index)

        self.source.currentIndexChanged.connect(self._source_changed)
        self.path.editingFinished.connect(self._probe)
        self.format.currentIndexChanged.connect(self._probe)
        self.record.currentIndexChanged.connect(self._probe)
        self.dt.valueChanged.connect(self._update_summary)
        self.steps.valueChanged.connect(self._update_summary)
        self.amplitude.valueChanged.connect(self._update_summary)
        self.period.valueChanged.connect(self._update_summary)
        self._source_changed()

    def _source_changed(self, *_args) -> None:
        source = self.source.currentData()
        file_mode = source == "file"
        catalog_mode = source == "catalog"
        self.file_box.setVisible(file_mode)
        self.catalog_box.setVisible(catalog_mode)
        self.sine_box.setVisible(not file_mode and not catalog_mode)
        if file_mode or catalog_mode:
            self.steps.setValue(0)
        elif self.steps.value() == 0:
            self.steps.setValue(1000)
        self._probe()

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open ground motion", self.path.text() or "",
            "Ground motions (*.txt *.dat *.at2 *.csv);;All files (*)")
        if path:
            self.path.setText(path)
            self._probe()

    def _probe(self) -> None:
        source = self.source.currentData()
        if source == "sine":
            self.info.setText("Generated sine motion; no file needed.")
            self._probe_info = ""
            self._update_summary()
            return
        if source == "catalog":
            tag = int(self.record.currentData() or 0)
            rec = self.project.ground_motions.get(tag)
            if rec is None:
                self.catalog_info.setText("Choose a catalog record.")
                self.catalog_info.setStyleSheet(
                    "color:#c92a2a; font-size:11px;")
                self._probe_info = ""
                self._update_summary()
                return
            probe = copy.deepcopy(self._case)
            probe.source = "catalog"
            probe.record = tag
            probe.n_steps = 0
            try:
                motion = load_ground_motion(probe,
                                            self.project.ground_motions)
            except Exception as exc:
                self.catalog_info.setText(f"⚠ {exc}")
                self.catalog_info.setStyleSheet(
                    "color:#c92a2a; font-size:11px;")
                self._probe_info = ""
                self._update_summary()
                return
            self.catalog_info.setStyleSheet(
                f"color:{theme.MUTED}; font-size:11px;")
            self._probe_info = (f"{motion.note}; {motion.npts} points, "
                                f"duration {motion.duration:g} s")
            self.catalog_info.setText(self._probe_info)
            self._update_summary()
            return

        text = self.path.text().strip()
        if not text:
            self.info.setText("Choose a ground-motion file.")
            self._probe_info = ""
            self._update_summary()
            return
        probe = copy.deepcopy(self._case)
        probe.source = "file"
        probe.path = text
        probe.format = self.format.currentData() or "auto"
        probe.dt = self.dt.value()
        probe.n_steps = 0
        try:
            motion = load_ground_motion(probe, self.project.ground_motions)
        except Exception as exc:
            self.info.setText(f"⚠ {exc}")
            self.info.setStyleSheet("color:#c92a2a; font-size:11px;")
            self._probe_info = ""
            self._update_summary()
            return
        self.info.setStyleSheet(f"color:{theme.MUTED}; font-size:11px;")
        self._probe_info = (f"{motion.note}; {motion.npts} points, "
                            f"duration {motion.duration:g} s")
        self.info.setText(self._probe_info)
        self._update_summary()

    def _update_summary(self, *_args) -> None:
        source = self.source.currentData()
        if source == "catalog":
            duration = ""
            if self._probe_info:
                try:
                    duration = f"; {self._probe_info.split('duration ')[-1]}"
                except Exception:
                    duration = ""
            self.summary.setText(
                "The catalog record's own dt is used; steps = 0 uses the whole "
                "record. Record scale × case scale applies." + duration)
        elif source == "file":
            duration = ""
            if self._probe_info:
                try:
                    duration = f"; {self._probe_info.split('duration ')[-1]}"
                except Exception:
                    duration = ""
            self.summary.setText(
                "The record's own dt is used for AT2 and two-column files. "
                "Steps = 0 uses the whole record." + duration)
        else:
            duration = self.steps.value() * self.dt.value()
            self.summary.setText(
                f"Sine duration = {duration:g} s at dt = {self.dt.value():g} s. "
                "The analysis starts from rest; a gravity preload is optional.")

    def _build_case(self) -> TimeHistoryCase:
        return TimeHistoryCase(
            name=self.name.text().strip() or "TH1",
            source=self.source.currentData() or "sine",
            path=self.path.text().strip(),
            format=self.format.currentData() or "auto",
            record=int(self.record.currentData() or 0),
            dt=self.dt.value(),
            n_steps=self.steps.value(),
            direction=int(self.direction.currentData() or 1),
            scale=self.scale.value(),
            damping_ratio=self.damping.value(),
            damping_mode=self.mode.value(),
            gravity_case=self.gravity.currentData() or "",
            sine_amplitude=self.amplitude.value(),
            sine_period=self.period.value())

    def accept(self) -> None:
        case = self._build_case()
        try:
            load_ground_motion(case, self.project.ground_motions)
        except Exception as exc:
            QMessageBox.warning(self, "Ground motion", str(exc))
            return
        self._case = case
        super().accept()

    def spec(self) -> TimeHistoryCase:
        return self._case
