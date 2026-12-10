"""Interactive 3D viewport (custom software renderer, QPainter based)."""

from __future__ import annotations

import json
import math
from typing import Dict, List, Optional, Sequence, Set, Tuple

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPolygonF)
from PySide6.QtWidgets import QWidget

from . import theme
from .beamdiagram import (COMPONENTS, MOMENT_COMPONENTS, beam_load_records,
                          diagram_series, series_extreme)
from .dnd import MODEL_ITEM_MIME
from .model import BRICK_KINDS, SOLID_KINDS, TET_KINDS, Project, fmt
from .opsgen import auto_vecxz, local_axes, ModalResults, StaticResults
from .units import UNITS

Vec3 = Tuple[float, float, float]

_BRICK_FACES = ((0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4),
                (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7))
_BRICK_EDGES = ((0, 1), (1, 2), (2, 3), (3, 0),
                (4, 5), (5, 6), (6, 7), (7, 4),
                (0, 4), (1, 5), (2, 6), (3, 7))
_TET_FACES = ((0, 1, 2), (0, 1, 3), (1, 2, 3), (2, 0, 3))
_TET_EDGES = ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3))


def _solid_topology(kind: str, n_pts: int):
    if kind in BRICK_KINDS and n_pts >= 8:
        return _BRICK_FACES, _BRICK_EDGES
    if kind in TET_KINDS and n_pts >= 4:
        return _TET_FACES, _TET_EDGES
    return (), ()


def _draw_solid(p: QPainter, pts, kind: str, pen: QPen,
                fill_color: Optional[QColor]) -> None:
    faces, edges = _solid_topology(kind, len(pts))
    if not faces:
        return
    if fill_color is not None:
        ordered = sorted(
            faces,
            key=lambda face: -sum(pts[idx][2] for idx in face) / len(face),
        )
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(fill_color))
        for face in ordered:
            p.drawPolygon(QPolygonF([QPointF(pts[idx][0], pts[idx][1])
                                     for idx in face]))
        p.setBrush(Qt.NoBrush)
    p.setPen(pen)
    for a, b in edges:
        p.drawLine(QPointF(pts[a][0], pts[a][1]),
                   QPointF(pts[b][0], pts[b][1]))


DIAGRAM_COLORS = {
    "Fx": QColor("#2f9e5f"),
    "Vy": QColor("#0f6fb8"),
    "Vz": QColor("#7c5cbf"),
    "Mx": QColor("#e8622c"),
    "My": QColor("#c92a2a"),
    "Mz": QColor("#0d9488"),
}


# --------------------------------------------------------------------------- #
# math helpers
# --------------------------------------------------------------------------- #
def _sub(a, b) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _mul(a, s) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def _norm(a) -> Vec3:
    l = math.sqrt(_dot(a, a))
    return (a[0] / l, a[1] / l, a[2] / l) if l > 1e-12 else (0.0, 0.0, 0.0)


class Camera:
    def __init__(self) -> None:
        self.target = [0.0, 0.0, 0.0]
        self.distance = 8000.0
        self.yaw = math.radians(-58.0)
        self.pitch = math.radians(26.0)
        self.fov = math.radians(38.0)

    # ------------------------------------------------------------------ #
    def basis(self):
        cp, sp = math.cos(self.pitch), math.sin(self.pitch)
        d = (cp * math.cos(self.yaw), cp * math.sin(self.yaw), sp)   # target -> eye
        eye = (self.target[0] + d[0] * self.distance,
               self.target[1] + d[1] * self.distance,
               self.target[2] + d[2] * self.distance)
        f = (-d[0], -d[1], -d[2])
        r = _cross(f, (0.0, 0.0, 1.0))
        if _dot(r, r) < 1e-9:
            r = (1.0, 0.0, 0.0)
        r = _norm(r)
        u = _cross(r, f)
        return eye, f, r, u

    def project(self, p: Vec3, w: int, h: int):
        eye, f, r, u = self.basis()
        d = _sub(p, eye)
        z = _dot(d, f)
        if z < 1e-6:
            return None
        focal = 0.5 * h / math.tan(self.fov / 2.0)
        sx = 0.5 * w + focal * _dot(d, r) / z
        sy = 0.5 * h - focal * _dot(d, u) / z
        return sx, sy, z

    def world_per_pixel(self, h: int) -> float:
        return 2.0 * math.tan(self.fov / 2.0) * self.distance / max(h, 1)

    def fit(self, points: Sequence[Vec3], aspect: float = 1.0) -> None:
        if not points:
            self.target = [0.0, 0.0, 0.0]
            self.distance = 8000.0
            return
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        zs = [p[2] for p in points]
        c = [(min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, (min(zs) + max(zs)) / 2]
        radius = max(0.5 * math.dist((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))), 1.0)
        self.target = c
        f = math.tan(self.fov / 2.0)
        dist_v = radius / f
        dist_h = radius / (f * max(aspect, 1e-3))
        self.distance = max(dist_v, dist_h) * 1.35


def dc_color(ratio: float) -> QColor:
    """Color ramp for structural utilization (D/C) ratios."""
    if ratio < 0.50:
        return QColor("#0284c7")   # cyan/blue
    if ratio < 0.70:
        return QColor("#16a34a")   # green
    if ratio < 0.90:
        return QColor("#ca8a04")   # amber/yellow
    if ratio <= 1.00:
        return QColor("#ea580c")   # orange
    return QColor("#dc2626")       # red (overstressed)


# --------------------------------------------------------------------------- #
# viewport widget
# --------------------------------------------------------------------------- #
class Viewport(QWidget):
    selectionChanged = Signal()
    statusMessage = Signal(str)
    cameraChanged = Signal()
    elementDrawRequested = Signal(int, int)
    multiNodeDrawRequested = Signal(str, object)
    drawModeCancelled = Signal()
    navigationCancelled = Signal()
    modelItemDropped = Signal(str, object)
    contextMenuRequested = Signal(str, int, QPoint)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(420, 300)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.ArrowCursor)
        self.setAcceptDrops(True)

        self.project: Optional[Project] = None
        self.camera = Camera()

        self.sel_nodes: Set[int] = set()
        self.sel_elements: Set[int] = set()
        self.hidden_nodes: Set[int] = set()
        self.hidden_elements: Set[int] = set()

        self.draw_element_mode = False
        self.draw_mode_kind: str = "beam"
        self.draw_required_nodes: int = 2
        self.draw_first_node: Optional[int] = None
        self.draw_nodes: List[int] = []
        self.draw_cursor: Optional[QPoint] = None

        self.show_nodes = True
        self.show_elements = True
        self.show_supports = True
        self.show_constraints = True
        self.show_loads = True
        self.show_node_labels = False
        self.show_element_labels = False
        self.show_grid = True
        self.show_axes = True
        self.wireframe = True
        self.orbit_mode = False
        self.pan_mode = False
        self.show_extruded = False

        self.static_results: Optional[StaticResults] = None
        self.modal_results: Optional[ModalResults] = None
        self.mode_index = 1
        self.show_deformed = True
        self.show_deformation_values = False
        self.deformed_scale: Optional[float] = None
        self.load_scenario: str = ""
        self.display_cases: Set[str] = set()
        self.load_filter_active = False
        self.show_lanes = True

        self.mirror_plane: Optional[Tuple[int, float]] = None

        self.show_diagrams = False
        self.diagram_results: Optional[StaticResults] = None
        self.diagram_scenario: str = ""
        self.diagram_components: Set[str] = {"My", "Mz"}
        self.diagram_scale: float = 0.0
        self.diagram_values = False
        self.diagram_fill = True

        self.show_reactions = False
        self.reaction_results: Optional[StaticResults] = None
        self.reaction_scenario: str = ""
        self.reaction_components: List[str] = ["Fx", "Fy", "Fz", "Mx", "My", "Mz"]
        self.reaction_scale: float = 0.0
        self.reaction_values: bool = True
        self.reaction_legend: bool = True

        self.live_load_envelope = None
        self.live_load_envelopes = {}
        self.live_load_path = []
        self.live_load_3d = None
        self.live_load_3d_components: Tuple[str, ...] = ("My",)
        self.live_load_name = ""
        self.live_load_mode = "both"
        self.live_load_scale = 0.0
        self.live_load_fill = True
        self.lane_preview = None

        self.design_ratios: Dict[int, float] = {}
        self.design_status: Dict[int, str] = {}
        self.show_design_ratios: bool = False
        self.show_design_labels: bool = True
        self.design_code_label: str = "CSA S6-19"

        self._band: Optional[QRect] = None
        self._press: Optional[QPoint] = None
        self._panning = False
        self._orbiting = False
        self._last = QPoint()
        self._hover_node: Optional[int] = None
        self._hover_elem: Optional[int] = None
        self._moved = False
        self._suppress_context = False

        self._anim_phase = 0.0
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(40)
        self._anim_timer.timeout.connect(self._tick)

    # ------------------------------------------------------------------ data
    def set_project(self, project: Project, fit: bool = True) -> None:
        self.project = project
        self.sel_nodes.clear()
        self.sel_elements.clear()
        self.hidden_nodes.clear()
        self.hidden_elements.clear()
        self.set_draw_element_mode(False)
        self.static_results = None
        self.modal_results = None
        if fit:
            self.fit()
        self.selectionChanged.emit()
        self.update()

    # ------------------------------------------------------------- visibility
    def is_node_visible(self, tag: int) -> bool:
        return tag not in self.hidden_nodes

    def is_element_visible(self, tag: int, element=None) -> bool:
        if tag in self.hidden_elements:
            return False
        element = element or (self.project.elements.get(tag) if self.project else None)
        if element is None:
            return False
        return all(node not in self.hidden_nodes for node in element.nodes)

    def show_only_selected(self) -> bool:
        if not self.project or not (self.sel_nodes or self.sel_elements):
            return False
        visible_nodes = set(self.sel_nodes)
        visible_elements = set(self.sel_elements)
        for tag in self.sel_elements:
            element = self.project.elements.get(tag)
            if element:
                visible_nodes.update(element.nodes)
        for tag, element in self.project.elements.items():
            if all(node in visible_nodes for node in element.nodes):
                visible_elements.add(tag)
        self.hidden_nodes = set(self.project.nodes) - visible_nodes
        self.hidden_elements = set(self.project.elements) - visible_elements
        self._hover_node = None
        self._hover_elem = None
        self.update()
        return True

    def hide_selected(self) -> bool:
        if not self.project or not (self.sel_nodes or self.sel_elements):
            return False
        self.hidden_nodes.update(self.sel_nodes)
        self.hidden_elements.update(self.sel_elements)
        self._hover_node = None
        self._hover_elem = None
        self.update()
        return True

    def clear_visibility(self) -> None:
        self.hidden_nodes.clear()
        self.hidden_elements.clear()
        self.update()

    def set_draw_element_mode(self, enabled: bool, mode_kind: str = "beam",
                              required_nodes: int = 2) -> None:
        self.draw_element_mode = bool(enabled)
        self.draw_mode_kind = str(mode_kind or "beam")
        self.draw_required_nodes = max(2, int(required_nodes))
        self.draw_first_node = None
        self.draw_nodes.clear()
        self.draw_cursor = None
        self.setCursor(Qt.CrossCursor if enabled else Qt.ArrowCursor)
        self.update()

    def set_static_results(self, res: Optional[StaticResults]) -> None:
        self.static_results = res
        self.modal_results = None
        self.deformed_scale = None
        self.live_load_envelope = None
        self.live_load_envelopes = {}
        self.live_load_path = []
        self.live_load_3d = None
        self.update()

    def set_modal_results(self, res: Optional[ModalResults], mode: int = 1) -> None:
        self.modal_results = res
        self.static_results = None
        self.mode_index = mode
        self.deformed_scale = None
        self.diagram_results = None
        self.show_diagrams = False
        self.live_load_envelope = None
        self.live_load_envelopes = {}
        self.live_load_path = []
        self.live_load_3d = None
        self.reaction_results = None
        self.reaction_scenario = ""
        self.show_reactions = False
        if res is not None:
            self.design_ratios.clear()
            self.design_status.clear()
            self.show_design_ratios = False
        self.update()

    def set_load_scenario(self, scenario: str) -> None:
        """Draw the loads of one case or combination."""
        self.load_scenario = scenario
        self.display_cases.clear()
        self.load_filter_active = False
        self.update()

    def set_display_cases(self, cases: Sequence[str]) -> None:
        """Draw only the listed load cases (case-by-case Display / Undisplay)."""
        self.display_cases = set(cases)
        self.load_filter_active = True
        self.update()

    def set_diagrams(self, res: Optional[StaticResults], scenario: str = "",
                     components: Sequence[str] = (), scale: float = 0.0,
                     values: bool = False, fill: bool = True) -> None:
        self.diagram_results = res
        self.diagram_scenario = scenario or (res.scenario if res else "")
        self.diagram_components = {c for c in components if c in COMPONENTS}
        self.diagram_scale = max(float(scale), 0.0)
        self.diagram_values = bool(values)
        self.diagram_fill = bool(fill)
        self.show_diagrams = bool(res and self.diagram_components)
        if self.show_diagrams:
            self.design_ratios.clear()
            self.design_status.clear()
            self.show_design_ratios = False
        self.live_load_envelope = None
        self.live_load_envelopes = {}
        self.live_load_path = []
        self.live_load_3d = None
        self.update()

    def clear_diagrams(self) -> None:
        self.diagram_results = None
        self.show_diagrams = False
        self.live_load_envelope = None
        self.live_load_envelopes = {}
        self.live_load_path = []
        self.live_load_3d = None
        self.update()

    def set_live_load_envelope(self, moment, path, name: str = "LL All",
                               mode: str = "both", scale: float = 0.0,
                               fill: bool = True) -> None:
        """Draw one moving-load moment envelope along a model chain."""
        self.set_live_load_envelopes(
            {"My": moment}, path, name, mode, scale, fill)

    def set_live_load_envelopes(self, envelopes, path,
                                name: str = "LL All", mode: str = "both",
                                scale: float = 0.0, fill: bool = True) -> None:
        """Draw moving-load envelopes for one or more force components.

        ``envelopes`` maps component names (My, Vz) to sequences of
        ``(x, max, min)`` in m and model force units. ``path`` is a sequence of
        ``(x, (x, y, z))`` with x in m along the chain.
        """
        self.live_load_envelopes = {
            str(comp): [(float(p[0]), float(p[1]), float(p[2])) for p in points]
            for comp, points in envelopes.items() if points}
        first = next(iter(self.live_load_envelopes.values()), None)
        self.live_load_envelope = first
        self.live_load_path = [
            (float(p[0]), tuple(float(v) for v in p[1])) for p in path]
        self.live_load_name = name
        self.live_load_mode = mode
        self.live_load_scale = max(float(scale), 0.0)
        self.live_load_fill = bool(fill)
        self.show_diagrams = False
        if self.live_load_envelopes:
            self.design_ratios.clear()
            self.design_status.clear()
            self.show_design_ratios = False
        self.update()

    def set_live_load_3d(self, results, components: Sequence[str] = ("My",),
                         mode: str = "both", scale: float = 0.0,
                         fill: bool = True) -> None:
        """Display 3D multi-element moving-load envelopes across all girders."""
        self.live_load_3d = results
        self.live_load_3d_components = tuple(components or ("My",))
        self.live_load_name = getattr(results, "case_name", "LL 3D") if results else ""
        self.live_load_mode = mode
        self.live_load_scale = max(float(scale), 0.0)
        self.live_load_fill = bool(fill)
        self.live_load_envelope = None
        self.live_load_envelopes = {}
        self.live_load_path = []
        self.show_diagrams = False
        if results is not None:
            self.design_ratios.clear()
            self.design_status.clear()
            self.show_design_ratios = False
        self.update()

    def clear_live_load_envelope(self) -> None:
        self.live_load_envelope = None
        self.live_load_envelopes = {}
        self.live_load_path = []
        self.live_load_3d = None
        self.update()

    def set_lane_preview(self, lane) -> None:
        """Show a real-time 3D preview of a lane being created or edited."""
        self.lane_preview = lane
        self.update()

    def clear_lane_preview(self) -> None:
        self.lane_preview = None
        self.update()

    def set_reaction_results(self, res: Optional[StaticResults],
                             scenario: str = "",
                             components: Optional[Sequence[str]] = None,
                             scale: float = 0.0,
                             values: bool = True,
                             legend: bool = True) -> None:
        self.reaction_results = res
        self.reaction_scenario = scenario or (res.scenario if res else "")
        if components is not None:
            self.reaction_components = [str(c) for c in components]
        self.reaction_scale = max(float(scale), 0.0)
        self.reaction_values = bool(values)
        self.reaction_legend = bool(legend)
        self.show_reactions = bool(res and self.reaction_components)
        self.update()

    def clear_reactions(self) -> None:
        self.reaction_results = None
        self.reaction_scenario = ""
        self.show_reactions = False
        self.update()

    def clear_results(self) -> None:
        self.static_results = None
        self.modal_results = None
        self.diagram_results = None
        self.show_diagrams = False
        self.reaction_results = None
        self.reaction_scenario = ""
        self.show_reactions = False
        self.design_ratios.clear()
        self.design_status.clear()
        self.show_design_ratios = False
        self.stop_animation()
        self.update()

    def set_design_ratios(self, ratios: Dict[int, float],
                          statuses: Optional[Dict[int, str]] = None,
                          show_labels: bool = True,
                          title: str = "CSA S6-19") -> None:
        """Display color-coded steel design D/C ratios on undeformed elements."""
        self.design_ratios = {int(k): float(v) for k, v in ratios.items()}
        self.design_status = {int(k): str(v) for k, v in (statuses or {}).items()}
        self.show_design_labels = bool(show_labels)
        self.design_code_label = title or "CSA S6-19"
        self.show_design_ratios = bool(self.design_ratios)
        if self.show_design_ratios:
            self.stop_animation()
            self.show_deformed = False
        self.update()

    def clear_design_ratios(self) -> None:
        self.design_ratios.clear()
        self.design_status.clear()
        self.show_design_ratios = False
        self.update()

    # ------------------------------------------------------------- selection
    def clear_selection(self) -> None:
        self.sel_nodes.clear()
        self.sel_elements.clear()
        self.selectionChanged.emit()
        self.update()

    def select_all(self) -> None:
        if self.project:
            self.sel_nodes = {tag for tag in self.project.nodes
                              if self.is_node_visible(tag)}
            self.sel_elements = {tag for tag, e in self.project.elements.items()
                                 if self.is_element_visible(tag, e)}
            self.selectionChanged.emit()
            self.update()

    def select_nodes(self, tags: Sequence[int], additive: bool = False) -> None:
        if not additive:
            self.sel_nodes.clear()
            self.sel_elements.clear()
        self.sel_nodes.update(tags)
        self.selectionChanged.emit()
        self.update()

    def select_elements(self, tags: Sequence[int], additive: bool = False) -> None:
        if not additive:
            self.sel_nodes.clear()
            self.sel_elements.clear()
        self.sel_elements.update(tags)
        self.selectionChanged.emit()
        self.update()

    # ------------------------------------------------------------------ view
    def fit(self) -> None:
        if not self.project:
            return
        pts = [n.xyz for n in self.project.nodes.values()] or [(0, 0, 0), (1000, 0, 0)]
        aspect = max(self.width(), 200) / max(self.height(), 150)
        self.camera.fit(pts, aspect)
        self.cameraChanged.emit()
        self.update()

    def fit_selection(self) -> None:
        if not self.project:
            return
        display = self._display_node_map()
        pts = [display[t] for t in self.sel_nodes if t in display]
        for t in self.sel_elements:
            e = self.project.elements.get(t)
            if e:
                pts += [display[i] for i in e.nodes if i in display]
        if pts:
            aspect = max(self.width(), 200) / max(self.height(), 150)
            self.camera.fit(pts, aspect)
            self.cameraChanged.emit()
            self.update()

    def set_view(self, name: str) -> None:
        presets = {
            "iso": (-58.0, 26.0),
            "top": (-90.0, 89.0),
            "bottom": (-90.0, -89.0),
            "front": (-90.0, 0.0),
            "back": (90.0, 0.0),
            "left": (180.0, 0.0),
            "right": (0.0, 0.0),
        }
        yaw, pitch = presets.get(name, presets["iso"])
        self.camera.yaw = math.radians(yaw)
        self.camera.pitch = math.radians(pitch)
        self.cameraChanged.emit()
        self.update()

    def zoom(self, factor: float) -> None:
        self.camera.distance = min(max(self.camera.distance / factor, 0.1), 1e12)
        self.cameraChanged.emit()
        self.update()

    def set_show(self, **kwargs) -> None:
        for k, v in kwargs.items():
            if hasattr(self, k):
                setattr(self, k, bool(v))
        if kwargs.get("show_deformed"):
            self.design_ratios.clear()
            self.design_status.clear()
            self.show_design_ratios = False
        self.update()

    def set_mirror_plane(self, axis: int, coordinate: float) -> None:
        self.mirror_plane = (axis, coordinate)
        self.update()

    def clear_mirror_plane(self) -> None:
        self.mirror_plane = None
        self.update()

    def set_orbit_mode(self, on: bool) -> None:
        """AutoCAD-style 3D orbit: left-drag rotates instead of selecting."""
        self.orbit_mode = bool(on)
        if self.orbit_mode:
            self.pan_mode = False
            self._hover_node = None
            self._hover_elem = None
        self.setCursor(Qt.OpenHandCursor if (self.orbit_mode or self.pan_mode)
                       else Qt.ArrowCursor)
        self.statusMessage.emit("Orbit mode: drag to rotate   (Esc to exit)"
                                if self.orbit_mode else "Orbit mode off")
        self.update()

    def set_pan_mode(self, on: bool) -> None:
        """Pan mode: left-drag moves the view instead of selecting."""
        self.pan_mode = bool(on)
        if self.pan_mode:
            self.orbit_mode = False
            self._hover_node = None
            self._hover_elem = None
        self.setCursor(Qt.OpenHandCursor if (self.orbit_mode or self.pan_mode)
                       else Qt.ArrowCursor)
        self.statusMessage.emit("Pan mode: drag to move the view   (Esc to exit)"
                                if self.pan_mode else "Pan mode off")
        self.update()

    # ---------------------------------------------------------- deformation
    def _display_scale(self) -> float:
        if self.deformed_scale is not None and self.deformed_scale > 0:
            return self.deformed_scale
        if not self.project:
            return 1.0
        (x0, y0, z0), (x1, y1, z1) = self.project.bbox()
        diag = max(math.dist((x0, y0, z0), (x1, y1, z1)), 1.0)
        peak = 0.0
        if self.static_results:
            peak = max((max(abs(v) for v in d) for d in self.static_results.displacements.values()),
                       default=0.0)
        elif self.modal_results:
            peak = 1.0
        if peak <= 0:
            return 1.0
        return 0.07 * diag / peak

    def _disp_of(self, node: int) -> List[float]:
        if self.modal_results:
            shape = self.modal_results.shapes.get(self.mode_index, {})
            d = shape.get(node, [0.0] * 6)
            phase = math.sin(self._anim_phase) if self._anim_timer.isActive() else 1.0
            return [v * phase for v in d]
        if self.static_results:
            return self.static_results.displacements.get(node, [0.0] * 6)
        return [0.0] * 6

    def _deformed_points(self) -> Dict[int, Vec3]:
        if not self.project or not (self.static_results or self.modal_results):
            return {}
        s = self._display_scale()
        out: Dict[int, Vec3] = {}
        for tag, n in self.project.nodes.items():
            d = self._disp_of(tag)
            out[tag] = (n.x + s * d[0], n.y + s * d[1], n.z + s * d[2])
        return out

    def _display_node_map(self) -> Dict[int, Vec3]:
        """Node coordinates used for painting and picking."""
        if self.show_deformed:
            deformed = self._deformed_points()
            if deformed:
                return deformed
        return {tag: n.xyz for tag, n in self.project.nodes.items()}

    def start_animation(self) -> None:
        if self.modal_results:
            self.show_deformed = True
            self._anim_timer.start()

    def stop_animation(self) -> None:
        self._anim_timer.stop()
        self._anim_phase = 0.0
        self.update()

    def is_animating(self) -> bool:
        return self._anim_timer.isActive()

    def _tick(self) -> None:
        self._anim_phase += 0.09
        self.update()

    # ----------------------------------------------------------------- paint
    def paintEvent(self, ev) -> None:
        w, h = self.width(), self.height()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        grad = QLinearGradient(0, 0, 0, h)
        grad.setColorAt(0.0, theme.VIEW_TOP)
        grad.setColorAt(1.0, theme.VIEW_BOTTOM)
        p.fillRect(self.rect(), QBrush(grad))

        if not self.project or not self.project.nodes:
            p.setPen(QPen(QColor(theme.MUTED)))
            f = QFont("Segoe UI", 11)
            p.setFont(f)
            p.drawText(self.rect(), Qt.AlignCenter,
                       "Empty model\n\nStructure  >  New Node...   (or press N)")
            p.end()
            return

        if self.show_grid:
            self._draw_grid(p, w, h)
        if self.mirror_plane is not None:
            self._draw_mirror_plane(p, w, h)

        cam = self.camera
        proj = {}
        for tag, n in self.project.nodes.items():
            s = cam.project(n.xyz, w, h)
            if s:
                proj[tag] = s

        deformed = self._deformed_points()
        dproj = {}
        if deformed and self.show_deformed:
            for tag, xyz in deformed.items():
                s = cam.project(xyz, w, h)
                if s:
                    dproj[tag] = s
        deformed_active = bool(dproj and self.show_deformed)
        node_points = (dproj if deformed_active else proj)

        # ---- elements --------------------------------------------------
        if self.show_extruded:
            self._draw_extruded(p, w, h)
        else:
            items = []
            for tag, e in self.project.elements.items():
                if not self.is_element_visible(tag, e):
                    continue
                pts = [proj.get(t) for t in e.nodes]
                if any(s is None for s in pts):
                    continue
                depth = sum(s[2] for s in pts) / len(pts)
                items.append((depth, tag, e, pts))
            items.sort(key=lambda x: -x[0])

            for depth, tag, e, pts in items:
                selected = tag in self.sel_elements
                base = {"beam": theme.ELEM_BEAM, "truss": theme.ELEM_TRUSS,
                        "cable": theme.ELEM_TRUSS,
                        "force_beam": theme.ELEM_BEAM,
                        "disp_beam": theme.ELEM_BEAM,
                        "bearing": theme.ELEM_DEVICE,
                        "isolator": theme.ELEM_ISOLATOR,
                        "damper": theme.ELEM_DAMPER,
                        "shell": theme.ELEM_SHELL,
                        "brick": theme.ELEM_SOLID,
                        "bbar_brick": theme.ELEM_SOLID,
                        "ssp_brick": theme.ELEM_SOLID,
                        "tet": theme.ELEM_SOLID}.get(e.kind, theme.ELEM_BEAM)
                if deformed_active:
                    pen = QPen(QColor("#c3cdd9"), 1.2, Qt.DashLine)
                elif selected:
                    pen = QPen(theme.SELECTED, 3.4)
                elif self.show_design_ratios and self.design_ratios:
                    if tag in self.design_ratios:
                        ratio = self.design_ratios[tag]
                        pen = QPen(dc_color(ratio), 4.4 if ratio > 1.0 else 3.6)
                    else:
                        pen = QPen(QColor("#c5d0dc"), 1.2)
                else:
                    pen = QPen(base, 2.6 if e.kind in (
                        "beam", "force_beam", "disp_beam") else 1.9)
                if e.kind in SOLID_KINDS:
                    if deformed_active:
                        fill = None
                    else:
                        fill = QColor(base.red(), base.green(), base.blue(),
                                      64 if selected else 26)
                        if selected:
                            fill = QColor(theme.SELECTED.red(),
                                          theme.SELECTED.green(),
                                          theme.SELECTED.blue(), 64)
                    _draw_solid(p, pts, e.kind, pen, fill)
                    continue
                p.setPen(pen)
                poly = QPolygonF([QPointF(s[0], s[1]) for s in pts])
                if e.kind == "shell" and len(pts) >= 3:
                    if not deformed_active:
                        p.setBrush(QBrush(QColor(113, 136, 165, 28)))
                    p.drawPolygon(poly)
                    p.setBrush(Qt.NoBrush)
                else:
                    p.drawPolyline(poly)
                if not self.show_elements:
                    continue

        # ---- deformed shape -------------------------------------------
        if deformed_active and not self.show_extruded:
            items2 = []
            for tag, e in self.project.elements.items():
                if not self.is_element_visible(tag, e):
                    continue
                pts = [dproj.get(t) for t in e.nodes]
                if any(s is None for s in pts):
                    continue
                items2.append((sum(s[2] for s in pts) / len(pts), tag, e, pts))
            items2.sort(key=lambda x: -x[0])
            for depth, tag, e, pts in items2:
                selected = tag in self.sel_elements
                if e.kind in SOLID_KINDS:
                    if selected:
                        dpen = QPen(theme.SELECTED, 3.4)
                        dfill = QColor(theme.SELECTED.red(),
                                       theme.SELECTED.green(),
                                       theme.SELECTED.blue(), 64)
                    else:
                        dpen = QPen(theme.DEFORMED, 2.0)
                        dfill = QColor(theme.DEFORMED.red(),
                                       theme.DEFORMED.green(),
                                       theme.DEFORMED.blue(), 28)
                    _draw_solid(p, pts, e.kind, dpen, dfill)
                    continue
                if selected:
                    pen = QPen(theme.SELECTED, 3.4)
                elif self.show_design_ratios and self.design_ratios:
                    if tag in self.design_ratios:
                        ratio = self.design_ratios[tag]
                        pen = QPen(dc_color(ratio), 4.4 if ratio > 1.0 else 3.6)
                    else:
                        pen = QPen(QColor("#c5d0dc"), 1.2)
                else:
                    pen = QPen(theme.DEFORMED, 2.8 if e.kind in (
                        "beam", "force_beam", "disp_beam") else 2.0)
                p.setPen(pen)
                poly = QPolygonF([QPointF(s[0], s[1]) for s in pts])
                if e.kind == "shell" and len(pts) >= 3:
                    c = theme.SELECTED if selected else theme.DEFORMED
                    p.setBrush(QBrush(QColor(c.red(), c.green(), c.blue(),
                                             64 if selected else 28)))
                    p.drawPolygon(poly)
                    p.setBrush(Qt.NoBrush)
                else:
                    p.drawPolyline(poly)

        # ---- beam force diagrams --------------------------------------
        if self.show_diagrams and self.diagram_results:
            self._draw_diagrams(p, w, h)

        # ---- traffic lanes ---------------------------------------------
        if self.show_lanes or self.lane_preview is not None:
            self._draw_lanes(p, w, h)

        # ---- moving-load envelope --------------------------------------
        if self.live_load_3d is not None:
            self._draw_live_load_3d_envelope(p, w, h)
        elif self.live_load_envelope and self.live_load_path:
            self._draw_live_load_envelope(p, w, h)

        # ---- loads -----------------------------------------------------
        if self.show_loads:
            self._draw_loads(p, w, h, proj)

        # ---- reactions -------------------------------------------------
        if self.show_reactions and self.reaction_results:
            self._draw_reactions(p, w, h, node_points)

        # ---- supports --------------------------------------------------
        if self.show_supports:
            for tag, n in self.project.nodes.items():
                if not self.is_node_visible(tag):
                    continue
                if not any(n.support):
                    continue
                s = node_points.get(tag)
                if not s:
                    continue
                self._draw_support(p, s[0], s[1], all(n.support))
            self._draw_springs(p, w, h, proj)
        if self.show_constraints:
            self._draw_constraints(p, w, h, proj)

        # ---- nodes -----------------------------------------------------
        if self.show_nodes:
            nodes_sorted = sorted(node_points.items(), key=lambda kv: -kv[1][2])
            for tag, s in nodes_sorted:
                if not self.is_node_visible(tag):
                    continue
                selected = tag in self.sel_nodes
                hover = tag == self._hover_node
                r = 5.2 if selected else (4.6 if hover else 3.9)
                if self.show_extruded:
                    r = 4.2 if selected else (3.2 if hover else 1.8)
                if selected:
                    p.setBrush(QBrush(theme.SELECTED))
                    p.setPen(QPen(QColor("#ffffff"), 1.6))
                else:
                    p.setBrush(QBrush(QColor("#ffffff") if hover else theme.NODE_COLOR))
                    p.setPen(QPen(QColor(theme.NODE_COLOR), 1.4 if hover else 1.2))
                p.drawEllipse(QPointF(s[0], s[1]), r, r)

        # ---- labels ----------------------------------------------------
        if self.show_node_labels and len(node_points) <= 900:
            p.setFont(QFont("Segoe UI", 7))
            p.setPen(QPen(QColor("#41566e")))
            for tag, s in node_points.items():
                if not self.is_node_visible(tag):
                    continue
                p.drawText(QPointF(s[0] + 6, s[1] - 5), str(tag))
        if (self.show_deformation_values and self.show_deformed
                and self.static_results and not self.modal_results
                and len(node_points) <= 400):
            self._draw_deformation_values(p, node_points)
        if self.show_element_labels and len(self.project.elements) <= 600:
            p.setFont(QFont("Segoe UI", 7))
            p.setPen(QPen(QColor("#7b8ea3")))
            for tag, e in self.project.elements.items():
                if not self.is_element_visible(tag, e):
                    continue
                pts = [node_points.get(t) for t in e.nodes]
                if any(s is None for s in pts) or not pts:
                    continue
                mx = sum(s[0] for s in pts) / len(pts)
                my = sum(s[1] for s in pts) / len(pts)
                p.drawText(QPointF(mx + 3, my + 12), str(tag))

        # ---- element drawing preview ----------------------------------
        if (self.draw_element_mode and self.project
                and self.draw_required_nodes == 2
                and self.draw_first_node in self.project.nodes):
            start = proj.get(self.draw_first_node)
            if start:
                if self.draw_cursor is not None:
                    p.setPen(QPen(QColor(theme.ORANGE), 1.6, Qt.DashLine))
                    p.drawLine(QPointF(start[0], start[1]),
                               QPointF(self.draw_cursor.x(), self.draw_cursor.y()))
                p.setPen(QPen(QColor(theme.ORANGE), 2.2))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(QPointF(start[0], start[1]), 7, 7)
        elif (self.draw_element_mode and self.project
                and self.draw_required_nodes > 2 and self.draw_nodes):
            picked_pts = [proj.get(t) for t in self.draw_nodes if proj.get(t) is not None]
            if len(picked_pts) >= 3:
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(QColor(232, 98, 44, 42)))
                p.drawPolygon(QPolygonF([QPointF(s[0], s[1]) for s in picked_pts[:4]]))
            if len(picked_pts) >= 7:
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(QColor(232, 98, 44, 42)))
                p.drawPolygon(QPolygonF([QPointF(s[0], s[1]) for s in picked_pts[4:]]))
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(theme.ORANGE), 1.8, Qt.DashLine))
            if len(picked_pts) >= 2:
                for i in range(min(3, len(picked_pts) - 1)):
                    p.drawLine(QPointF(picked_pts[i][0], picked_pts[i][1]),
                               QPointF(picked_pts[i + 1][0], picked_pts[i + 1][1]))
                if len(picked_pts) >= 4:
                    p.drawLine(QPointF(picked_pts[3][0], picked_pts[3][1]),
                               QPointF(picked_pts[0][0], picked_pts[0][1]))
                for i in range(4, len(picked_pts) - 1):
                    p.drawLine(QPointF(picked_pts[i][0], picked_pts[i][1]),
                               QPointF(picked_pts[i + 1][0], picked_pts[i + 1][1]))
                if len(picked_pts) == 8:
                    p.drawLine(QPointF(picked_pts[7][0], picked_pts[7][1]),
                               QPointF(picked_pts[4][0], picked_pts[4][1]))
                for i in range(4):
                    if i + 4 < len(picked_pts):
                        p.drawLine(QPointF(picked_pts[i][0], picked_pts[i][1]),
                                   QPointF(picked_pts[i + 4][0], picked_pts[i + 4][1]))
            if self.draw_cursor is not None and picked_pts:
                last = picked_pts[-1]
                p.drawLine(QPointF(last[0], last[1]),
                           QPointF(self.draw_cursor.x(), self.draw_cursor.y()))
            p.setFont(QFont("Segoe UI", 8, QFont.Bold))
            for idx, s in enumerate(picked_pts, start=1):
                p.setPen(QPen(QColor(theme.ORANGE), 2.2))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(QPointF(s[0], s[1]), 7, 7)
                p.drawText(QPointF(s[0] + 8, s[1] - 6), str(idx))

        if self.show_design_ratios and self.design_ratios and self.show_design_labels:
            self._draw_design_labels(p, proj)

        # ---- triad, HUD, band -----------------------------------------
        if self.show_axes:
            self._draw_triad(p, w, h)
        self._draw_hud(p, w, h)
        if self.show_reactions and self.reaction_results and self.reaction_legend:
            self._draw_reaction_legend(p, w, h, _expand_reaction_components(self.reaction_components))
        if self.show_design_ratios and self.design_ratios:
            self._draw_design_legend(p, w, h)
        if self._band is not None:
            p.setPen(QPen(QColor(theme.ACCENT), 1.2, Qt.DashLine))
            p.setBrush(QBrush(QColor(15, 111, 184, 28)))
            p.drawRect(self._band.normalized())
        p.end()

    # ------------------------------------------------------------- paint bits
    def _draw_extruded(self, p: QPainter, w: int, h: int) -> None:
        """Draw beam members as extruded solids using their section sizes."""
        if not self.project or not self.project.elements:
            return
        cam = self.camera
        deformed = self._deformed_points()
        pts3 = deformed if (self.show_deformed and deformed) else \
            {tag: n.xyz for tag, n in self.project.nodes.items()}

        items = []
        for tag, e in self.project.elements.items():
            if not self.is_element_visible(tag, e):
                continue
            base = [pts3.get(t) for t in e.nodes]
            if any(pt is None for pt in base):
                continue
            screen = [cam.project(pt, w, h) for pt in base]
            if any(s is None for s in screen):
                continue
            depth = sum(s[2] for s in screen) / len(screen)
            items.append((depth, tag, e, base, screen))
        items.sort(key=lambda x: -x[0])

        for _depth, tag, e, base, screen in items:
            selected = tag in self.sel_elements
            hover = tag == self._hover_elem
            base_color = (theme.ELEM_SOLID if e.kind in SOLID_KINDS
                          else (theme.ELEM_TRUSS if e.kind == "truss" else theme.ELEM_BEAM))
            dc_active = self.show_design_ratios and bool(self.design_ratios)
            if dc_active and not selected and not hover:
                if tag in self.design_ratios:
                    color = dc_color(self.design_ratios[tag])
                else:
                    color = QColor("#b8c4d0")
            else:
                color = QColor(theme.SELECTED if selected else
                               (theme.ACCENT if hover else base_color))
            if e.kind in SOLID_KINDS:
                pen = QPen(color, 2.4 if selected else 1.4)
                fill = QColor(color.red(), color.green(), color.blue(),
                              75 if selected else 42)
                _draw_solid(p, screen, e.kind, pen, fill)
                continue
            if e.kind == "shell" and len(screen) >= 3:
                p.setPen(QPen(color, 2.2 if selected else 1.4))
                p.setBrush(QBrush(QColor(color.red(), color.green(), color.blue(), 55)))
                p.drawPolygon(QPolygonF([QPointF(s[0], s[1]) for s in screen]))
                p.setBrush(Qt.NoBrush)
                continue
            if e.kind not in ("beam", "truss", "force_beam", "disp_beam") or len(base) < 2:
                p.setPen(QPen(color, 3.4 if selected else 2.0))
                p.drawPolyline(QPolygonF([QPointF(s[0], s[1]) for s in screen]))
                continue

            p0, p1 = base[0], base[1]
            if math.dist(p0, p1) < 1e-6:
                continue
            vec = e.vecxz or auto_vecxz(p0, p1)
            axes = local_axes(p0, p1, vec)
            if axes is None:
                continue
            _x, uy, uz = axes
            outer, inner = _section_profiles(self.project.section_of(e))

            def offset_point(pt, oy, oz):
                return (pt[0] + oy * uy[0] + oz * uz[0],
                        pt[1] + oy * uy[1] + oz * uz[1],
                        pt[2] + oy * uy[2] + oz * uz[2])

            def project_profile(pt, profile):
                out = []
                for oy, oz in profile:
                    s = cam.project(offset_point(pt, oy, oz), w, h)
                    if s is None:
                        return None
                    out.append(s)
                return out

            ep0 = project_profile(p0, outer)
            ep1 = project_profile(p1, outer)
            if not ep0 or not ep1:
                continue

            fill = QColor(color.red(), color.green(), color.blue(),
                          34 if selected else 16)
            for i in range(len(ep0)):
                j = (i + 1) % len(ep0)
                side = QPolygonF([QPointF(ep0[i][0], ep0[i][1]),
                                  QPointF(ep0[j][0], ep0[j][1]),
                                  QPointF(ep1[j][0], ep1[j][1]),
                                  QPointF(ep1[i][0], ep1[i][1])])
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(fill))
                p.drawPolygon(side)

            p.setPen(QPen(color, 1.7 if selected else 1.0))
            p.setBrush(QBrush(QColor(color.red(), color.green(), color.blue(),
                                     46 if selected else 28)))
            p.drawPolygon(QPolygonF([QPointF(s[0], s[1]) for s in ep0]))
            p.drawPolygon(QPolygonF([QPointF(s[0], s[1]) for s in ep1]))
            p.setBrush(Qt.NoBrush)

            p.setPen(QPen(color, 1.15 if selected else 0.8))
            for i in range(len(ep0)):
                p.drawLine(QPointF(ep0[i][0], ep0[i][1]),
                           QPointF(ep1[i][0], ep1[i][1]))

            if inner:
                ip0 = project_profile(p0, inner)
                ip1 = project_profile(p1, inner)
                if ip0 and ip1:
                    p.setPen(QPen(QColor(255, 255, 255, 190), 0.9))
                    p.drawPolygon(QPolygonF([QPointF(s[0], s[1]) for s in ip0]))
                    p.drawPolygon(QPolygonF([QPointF(s[0], s[1]) for s in ip1]))
                    for i in range(len(ip0)):
                        p.drawLine(QPointF(ip0[i][0], ip0[i][1]),
                                   QPointF(ip1[i][0], ip1[i][1]))

    def _draw_diagrams(self, p: QPainter, w: int, h: int) -> None:
        """Draw beam force diagrams for the selected result components."""
        if not self.project or not self.diagram_results:
            return
        comps = [c for c in COMPONENTS if c in self.diagram_components]
        if not comps:
            return
        scenario = self.diagram_scenario or self.diagram_results.scenario
        loads = beam_load_records(self.project, scenario)
        cam = self.camera
        deformed = self._deformed_points() if self.show_deformed else {}
        pts3 = deformed or {tag: n.xyz for tag, n in self.project.nodes.items()}

        entries = []
        max_abs = 0.0
        for tag, e in self.project.elements.items():
            if not self.is_element_visible(tag, e):
                continue
            if e.kind not in ("beam", "truss"):
                continue
            base = [pts3.get(t) for t in e.nodes]
            if any(pt is None for pt in base):
                continue
            screen = [cam.project(pt, w, h) for pt in base]
            if any(s is None for s in screen):
                continue
            depth = sum(s[2] for s in screen) / len(screen)
            for comp in comps:
                if e.kind == "truss" and comp != "Fx":
                    continue
                series = diagram_series(self.project, self.diagram_results, e,
                                        scenario, comp, loads.get(tag, []))
                if not series:
                    continue
                peak = max(abs(v) for _x, v in series)
                max_abs = max(max_abs, peak)
                entries.append((depth, tag, e, comp, series, base))
        if not entries or max_abs <= 0:
            return

        (x0, y0, z0), (x1, y1, z1) = self.project.bbox()
        diag = max(math.dist((x0, y0, z0), (x1, y1, z1)), 1.0)
        user_scale = self.diagram_scale if self.diagram_scale > 0 else 1.0
        factor = 0.10 * diag / max_abs * user_scale
        entries.sort(key=lambda item: -item[0])

        for _depth, tag, e, comp, series, base in entries:
            color = DIAGRAM_COLORS.get(comp, QColor(theme.ACCENT))
            axis = None
            if len(base) >= 2:
                p0, p1 = base[0], base[1]
                if math.dist(p0, p1) > 1e-9:
                    _x, uy, uz = local_axes(p0, p1, e.vecxz or auto_vecxz(p0, p1))
                    axis = uz if comp in ("Vz", "My") else uy
            zero, curve = [], []
            if axis is None:
                continue
            for x, value in series:
                wpt = _lerp(base[0], base[-1], x)
                s0 = cam.project(wpt, w, h)
                if s0 is None:
                    continue
                wv = _add(wpt, _mul(axis, value * factor))
                s1 = cam.project(wv, w, h)
                if s1 is None:
                    continue
                zero.append(s0)
                curve.append(s1)
            if len(curve) < 2:
                continue

            poly = QPolygonF([QPointF(s[0], s[1]) for s in zero] +
                             [QPointF(s[0], s[1]) for s in reversed(curve)])
            if self.diagram_fill:
                fill = QColor(color.red(), color.green(), color.blue(), 46)
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(fill))
                p.drawPolygon(poly)
                p.setBrush(Qt.NoBrush)
            p.setPen(QPen(color, 2.0))
            p.drawPolyline(QPolygonF([QPointF(s[0], s[1]) for s in curve]))
            p.setPen(QPen(color, 0.9, Qt.DashLine))
            p.drawPolyline(QPolygonF([QPointF(s[0], s[1]) for s in zero]))

            if self.diagram_values and len(entries) <= 120:
                value, _pos = series_extreme(series)
                index = min(range(len(series)),
                            key=lambda i: abs(abs(series[i][1]) - abs(value)))
                if index < len(curve):
                    point = curve[index]
                    txt = fmt(UNITS.moment(value) if comp in MOMENT_COMPONENTS
                              else UNITS.force(value), 1)
                    p.setFont(QFont("Segoe UI", 7))
                    p.setPen(QPen(color))
                    p.drawText(QPointF(point[0] + 5, point[1] - 5), txt)

        self._draw_diagram_legend(p, w, h, comps, scenario)

    def _draw_live_load_envelope(self, p: QPainter, w: int, h: int) -> None:
        """Draw LL Max/Min/All envelopes for the selected components."""
        envelopes = self.live_load_envelopes
        if not envelopes and self.live_load_envelope:
            envelopes = {"My": self.live_load_envelope}
        path = self.live_load_path
        if not envelopes or not path:
            return
        mode = self.live_load_mode
        (x0, y0, z0), (x1, y1, z1) = self.project.bbox()
        diag = max(math.dist((x0, y0, z0), (x1, y1, z1)), 1.0)
        user_scale = self.live_load_scale if self.live_load_scale > 0 else 1.0
        cam = self.camera

        def point_at(x: float):
            if x <= path[0][0]:
                return path[0][1]
            if x >= path[-1][0]:
                return path[-1][1]
            for i in range(1, len(path)):
                xa, pa = path[i - 1]
                xb, pb = path[i]
                if x <= xb:
                    t = 0.0 if xb == xa else (x - xa) / (xb - xa)
                    return tuple(a + (b - a) * t for a, b in zip(pa, pb))
            return path[-1][1]

        zero = []
        for _x, point in path:
            s = cam.project(point, w, h)
            if s:
                zero.append(s)
        if len(zero) < 2:
            return
        p.setPen(QPen(QColor("#9aa9b9"), 1.0, Qt.DashLine))
        p.drawPolyline(QPolygonF([QPointF(s[0], s[1]) for s in zero]))

        colors = {
            "My": ("#0f6fb8", "#c92a2a"),
            "Vz": ("#7c5cbf", "#e8622c"),
            "Vy": ("#7c5cbf", "#e8622c"),
        }
        legend_rows = []
        for comp in ("My", "Vz", "Vy"):
            env = envelopes.get(comp)
            if not env:
                continue
            values = []
            if mode in ("max", "both"):
                values.extend(abs(v[1]) for v in env)
            if mode in ("min", "both"):
                values.extend(abs(v[2]) for v in env)
            max_abs = max(values, default=0.0)
            if max_abs <= 0:
                continue
            factor = 0.10 * diag / max_abs * user_scale
            max_color, min_color = colors.get(comp, ("#0f6fb8", "#c92a2a"))
            mx, mn = [], []
            for x, hi, lo in env:
                base = point_at(x)
                if mode in ("max", "both"):
                    s = cam.project(
                        (base[0], base[1], base[2] + hi * factor), w, h)
                    if s:
                        mx.append(s)
                if mode in ("min", "both"):
                    s = cam.project(
                        (base[0], base[1], base[2] + lo * factor), w, h)
                    if s:
                        mn.append(s)
            if self.live_load_fill and mode == "both" and len(mx) == len(mn) >= 2:
                poly = QPolygonF([QPointF(s[0], s[1]) for s in mx] +
                                 [QPointF(s[0], s[1]) for s in reversed(mn)])
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(QColor(15, 111, 184, 22)))
                p.drawPolygon(poly)
                p.setBrush(Qt.NoBrush)
            if len(mx) >= 2:
                p.setPen(QPen(QColor(max_color), 2.2))
                p.drawPolyline(QPolygonF([QPointF(s[0], s[1]) for s in mx]))
            if len(mn) >= 2:
                p.setPen(QPen(QColor(min_color), 2.2, Qt.DashLine))
                p.drawPolyline(QPolygonF([QPointF(s[0], s[1]) for s in mn]))
            legend_rows.append((comp, max_color, min_color))

        title = f"{self.live_load_name} envelope"
        p.setFont(QFont("Segoe UI", 8))
        fm = p.fontMetrics()
        rows = [title] + [f"{comp} max/min" for comp, _a, _b in legend_rows]
        bw = max(fm.horizontalAdvance(s) for s in rows) + 46
        bh = 10 + len(rows) * (fm.height() + 3) + 4
        bx = w - bw - 12
        p.setPen(QPen(QColor(theme.BORDER), 1.0))
        p.setBrush(QBrush(QColor(255, 255, 255, 225)))
        p.drawRoundedRect(QRectF(bx, 10, bw, bh), 4, 4)
        p.setPen(QPen(QColor(theme.ACCENT_DARK)))
        p.drawText(QPointF(bx + 10, 24), title)
        y = 24 + fm.height() + 3
        for comp, max_color, min_color in legend_rows:
            p.setPen(QPen(QColor(max_color), 2.2))
            p.drawLine(QPointF(bx + 10, y - 4), QPointF(bx + 24, y - 4))
            p.setPen(QPen(QColor(min_color), 2.2, Qt.DashLine))
            p.drawLine(QPointF(bx + 28, y - 4), QPointF(bx + 42, y - 4))
            p.setPen(QPen(QColor("#41566e")))
            p.drawText(QPointF(bx + 48, y), f"{comp} max/min")
            y += fm.height() + 3

    def _draw_diagram_legend(self, p: QPainter, w: int, h: int,
                             comps: Sequence[str], scenario: str) -> None:
        p.setFont(QFont("Segoe UI", 8))
        fm = p.fontMetrics()
        title = f"Beam diagrams · {scenario}"
        rows = [title] + [
            f"{c}   {UNITS.moment_unit if c in MOMENT_COMPONENTS else UNITS.force_unit}"
            for c in comps]
        bw = max(fm.horizontalAdvance(s) for s in rows) + 34
        bh = 10 + len(rows) * (fm.height() + 3) + 4
        x = w - bw - 12
        p.setPen(QPen(QColor(theme.BORDER), 1.0))
        p.setBrush(QBrush(QColor(255, 255, 255, 225)))
        p.drawRoundedRect(QRectF(x, 10, bw, bh), 4, 4)
        p.setPen(QPen(QColor(theme.ACCENT_DARK)))
        p.drawText(QPointF(x + 10, 24), title)
        y = 24 + fm.height() + 3
        for c in comps:
            color = DIAGRAM_COLORS.get(c, QColor(theme.ACCENT))
            p.setPen(QPen(color, 2.2))
            p.drawLine(QPointF(x + 10, y - 4), QPointF(x + 26, y - 4))
            p.setPen(QPen(QColor("#41566e")))
            p.drawText(QPointF(x + 31, y), c)
            p.setPen(QPen(QColor(theme.MUTED)))
            p.drawText(QPointF(x + 54, y),
                       UNITS.moment_unit if c in MOMENT_COMPONENTS else UNITS.force_unit)
            y += fm.height() + 3

    def _draw_live_load_3d_envelope(self, p: QPainter, w: int, h: int) -> None:
        """Draw 3D multi-element moving-load max/min envelopes across all beams."""
        res = self.live_load_3d
        if not self.project or res is None or not res.element_max:
            return
        mode = self.live_load_mode
        (x0, y0, z0), (x1, y1, z1) = self.project.bbox()
        diag = max(math.dist((x0, y0, z0), (x1, y1, z1)), 1.0)
        user_scale = self.live_load_scale if self.live_load_scale > 0 else 1.0
        cam = self.camera
        stations = list(res.stations)
        comps = [c for c in self.live_load_3d_components if c in ("My", "Mz", "Vz", "Vy", "Fx", "Mx")]
        if not comps:
            comps = ["My"]

        colors = {
            "My": ("#0f6fb8", "#c92a2a"),
            "Mz": ("#0284c7", "#dc2626"),
            "Vz": ("#7c5cbf", "#e8622c"),
            "Vy": ("#6d28d9", "#ea580c"),
            "Fx": ("#059669", "#b91c1c"),
            "Mx": ("#0d9488", "#be123c"),
        }
        legend_rows = []
        for comp in comps:
            max_abs = 0.0
            for et, cmap in res.element_max.items():
                vals_hi = cmap.get(comp)
                vals_lo = res.element_min.get(et, {}).get(comp)
                if not vals_hi or not vals_lo:
                    continue
                if mode in ("max", "both"):
                    max_abs = max(max_abs, max(abs(v) for v in vals_hi))
                if mode in ("min", "both"):
                    max_abs = max(max_abs, max(abs(v) for v in vals_lo))
            if max_abs <= 1e-12:
                continue
            factor = 0.10 * diag / max_abs * user_scale
            max_color, min_color = colors.get(comp, ("#0f6fb8", "#c92a2a"))
            for et, cmap in res.element_max.items():
                e = self.project.elements.get(et)
                if e is None or not self.is_element_visible(et, e) or len(e.nodes) < 2:
                    continue
                vals_hi = cmap.get(comp)
                vals_lo = res.element_min.get(et, {}).get(comp)
                if not vals_hi or not vals_lo:
                    continue
                pa = self.project.node_xyz(e.nodes[0])
                pb = self.project.node_xyz(e.nodes[1])
                n_pts = min(len(stations), len(vals_hi), len(vals_lo))
                if n_pts < 2:
                    continue
                mx_pts, mn_pts = [], []
                for idx in range(n_pts):
                    u = stations[idx]
                    bx = pa[0] + u * (pb[0] - pa[0])
                    by = pa[1] + u * (pb[1] - pa[1])
                    bz = pa[2] + u * (pb[2] - pa[2])
                    if mode in ("max", "both"):
                        s = cam.project((bx, by, bz + vals_hi[idx] * factor), w, h)
                        if s:
                            mx_pts.append(s)
                    if mode in ("min", "both"):
                        s = cam.project((bx, by, bz + vals_lo[idx] * factor), w, h)
                        if s:
                            mn_pts.append(s)
                if self.live_load_fill and mode == "both" and len(mx_pts) == len(mn_pts) >= 2:
                    poly = QPolygonF([QPointF(s[0], s[1]) for s in mx_pts]
                                     + [QPointF(s[0], s[1]) for s in reversed(mn_pts)])
                    p.setPen(Qt.NoPen)
                    p.setBrush(QBrush(QColor(15, 111, 184, 24)))
                    p.drawPolygon(poly)
                    p.setBrush(Qt.NoBrush)
                if len(mx_pts) >= 2:
                    p.setPen(QPen(QColor(max_color), 2.0))
                    p.drawPolyline(QPolygonF([QPointF(s[0], s[1]) for s in mx_pts]))
                if len(mn_pts) >= 2:
                    p.setPen(QPen(QColor(min_color), 2.0, Qt.DashLine))
                    p.drawPolyline(QPolygonF([QPointF(s[0], s[1]) for s in mn_pts]))
            legend_rows.append((comp, max_color, min_color))

        if not legend_rows:
            return
        title = f"{self.live_load_name} (3D envelope)"
        p.setFont(QFont("Segoe UI", 8))
        fm = p.fontMetrics()
        rows = [title] + [f"{comp} max/min" for comp, _a, _b in legend_rows]
        bw = max(fm.horizontalAdvance(s) for s in rows) + 46
        bh = 10 + len(rows) * (fm.height() + 3) + 4
        bx = w - bw - 12
        p.setPen(QPen(QColor(theme.BORDER), 1.0))
        p.setBrush(QBrush(QColor(255, 255, 255, 225)))
        p.drawRoundedRect(QRectF(bx, 10, bw, bh), 4, 4)
        p.setPen(QPen(QColor(theme.ACCENT_DARK)))
        p.drawText(QPointF(bx + 10, 24), title)
        y = 24 + fm.height() + 3
        for comp, max_color, min_color in legend_rows:
            p.setPen(QPen(QColor(max_color), 2.2))
            p.drawLine(QPointF(bx + 10, y - 4), QPointF(bx + 24, y - 4))
            p.setPen(QPen(QColor(min_color), 2.2, Qt.DashLine))
            p.drawLine(QPointF(bx + 28, y - 4), QPointF(bx + 42, y - 4))
            p.setPen(QPen(QColor("#41566e")))
            p.drawText(QPointF(bx + 48, y), f"{comp} max/min")
            y += fm.height() + 3

    def _draw_one_lane(self, p: QPainter, w: int, h: int, lane,
                       is_preview: bool = False) -> None:
        """Render a single traffic lane in true 3D (ribbon, wheel tracks, arrows)."""
        cam = self.camera
        lift_ribbon = 25.0
        lift_center = 32.0
        lift_wheel = 35.0

        # 1. Shaded 3D lane width ribbon footprint
        width = max(float(getattr(lane, "width", 3000.0) or 3000.0), 500.0)
        edge_l, edge_r = lane.ribbon_edges(width, lift_mm=lift_ribbon)
        scr_el = [cam.project(pt, w, h) for pt in edge_l]
        scr_er = [cam.project(pt, w, h) for pt in edge_r]
        if (len(scr_el) >= 2 and len(scr_er) == len(scr_el)
                and all(s is not None for s in scr_el)
                and all(s is not None for s in scr_er)):
            fill_col = QColor(14, 165, 233, 52) if is_preview else QColor(22, 163, 74, 34)
            edge_col = QColor("#0284c7") if is_preview else QColor(22, 163, 74, 150)
            poly = QPolygonF(
                [QPointF(s[0], s[1]) for s in scr_el]
                + [QPointF(s[0], s[1]) for s in reversed(scr_er)]
            )
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(fill_col))
            p.drawPolygon(poly)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(edge_col, 1.2, Qt.DotLine))
            p.drawPolyline(QPolygonF([QPointF(s[0], s[1]) for s in scr_el]))
            p.drawPolyline(QPolygonF([QPointF(s[0], s[1]) for s in scr_er]))

        # 2. True 3D centerline
        pts = lane.shifted_points(lift_mm=lift_center)
        projected = [cam.project(point, w, h) for point in pts]
        if len(projected) < 2 or any(s is None for s in projected):
            return
        center_col = QColor("#0284c7") if is_preview else QColor("#16a34a")
        p.setPen(QPen(center_col, 2.8 if is_preview else 2.4))
        p.drawPolyline(QPolygonF([QPointF(s[0], s[1]) for s in projected]))
        for pt in (projected[0], projected[-1]):
            p.setBrush(QBrush(center_col))
            p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(pt[0], pt[1]), 3.5, 3.5)
        p.setBrush(Qt.NoBrush)

        # 3. Direction chevron arrow(s) on centerline
        dmode = str(getattr(lane, "direction_mode", "both") or "both").lower()
        mid_idx = max(0, len(projected) // 2 - 1)
        pa, pb = projected[mid_idx], projected[mid_idx + 1]
        dx, dy = pb[0] - pa[0], pb[1] - pa[1]
        seg_l = math.hypot(dx, dy)
        if seg_l > 8.0:
            ux, uy = dx / seg_l, dy / seg_l
            px, py = -uy, ux
            mx, my = 0.5 * (pa[0] + pb[0]), 0.5 * (pa[1] + pb[1])
            p.setPen(QPen(center_col, 2.0))
            if dmode in ("forward", "both"):
                tip_x, tip_y = mx + ux * 8.0, my + uy * 8.0
                p.drawLine(QPointF(tip_x, tip_y),
                           QPointF(tip_x - ux * 7.0 + px * 4.5, tip_y - uy * 7.0 + py * 4.5))
                p.drawLine(QPointF(tip_x, tip_y),
                           QPointF(tip_x - ux * 7.0 - px * 4.5, tip_y - uy * 7.0 - py * 4.5))
            if dmode in ("backward", "both"):
                tip_x, tip_y = mx - ux * 8.0, my - uy * 8.0
                p.drawLine(QPointF(tip_x, tip_y),
                           QPointF(tip_x + ux * 7.0 + px * 4.5, tip_y + uy * 7.0 + py * 4.5))
                p.drawLine(QPointF(tip_x, tip_y),
                           QPointF(tip_x + ux * 7.0 - px * 4.5, tip_y + uy * 7.0 - py * 4.5))

        # 4. True 3D left & right wheel tracks
        gauge = float(getattr(lane, "wheel_spacing", 1800.0) or 1800.0)
        if gauge > 10.0:
            left, right = lane.wheel_paths(gauge, lift_mm=lift_wheel)
            wheel_col = QColor("#0369a1") if is_preview else QColor("#7c5cbf")
            for line in (left, right):
                screen = [cam.project(point, w, h) for point in line]
                if len(screen) >= 2 and all(s is not None for s in screen):
                    p.setPen(QPen(wheel_col, 1.6, Qt.DashLine))
                    p.drawPolyline(QPolygonF([QPointF(s[0], s[1]) for s in screen]))

        # 5. Lane label
        arrow_sym = {"forward": "→", "backward": "←", "both": "↔"}.get(dmode, "↔")
        label = f"{lane.name} {arrow_sym}"
        if abs(lane.offset) > 1e-9:
            label += f"  (e={lane.offset / 1000.0:+.2f} m)"
        if is_preview:
            label = f"[Preview] {label}"
        p.setFont(QFont("Segoe UI", 7, QFont.Bold if is_preview else QFont.Normal))
        p.setPen(QPen(QColor("#0369a1") if is_preview else QColor("#166534")))
        p.drawText(QPointF(projected[0][0] + 6, projected[0][1] - 6), label)

    def _draw_lanes(self, p: QPainter, w: int, h: int) -> None:
        """Draw traffic lane 3D ribbons, centerlines, direction arrows, and wheel tracks."""
        if self.project and self.project.lanes and self.show_lanes:
            preview_tag = getattr(self.lane_preview, "tag", None)
            for lane in self.project.lanes.values():
                if preview_tag is not None and lane.tag == preview_tag:
                    continue
                self._draw_one_lane(p, w, h, lane, is_preview=False)
        if self.lane_preview is not None:
            self._draw_one_lane(p, w, h, self.lane_preview, is_preview=True)

    def _draw_design_labels(self, p: QPainter, proj) -> None:
        if not self.project or not self.design_ratios:
            return
        if len(self.design_ratios) > 500:
            return
        p.setFont(QFont("Segoe UI", 7, QFont.Bold))
        fm = p.fontMetrics()
        for tag, ratio in self.design_ratios.items():
            e = self.project.elements.get(tag)
            if e is None or not self.is_element_visible(tag, e):
                continue
            pts = [proj.get(t) for t in e.nodes[:2]]
            if len(pts) < 2 or any(s is None for s in pts):
                continue
            mx = 0.5 * (pts[0][0] + pts[1][0])
            my = 0.5 * (pts[0][1] + pts[1][1])
            txt = f"{ratio:.2f}"
            tw = fm.horizontalAdvance(txt) + 8
            th = fm.height() + 2
            rect = QRectF(mx - 0.5 * tw, my - 0.5 * th, tw, th)
            col = dc_color(ratio)
            p.setPen(QPen(col, 1.0))
            p.setBrush(QBrush(QColor(255, 255, 255, 228)))
            p.drawRoundedRect(rect, 3, 3)
            p.setPen(QPen(col))
            p.drawText(rect, Qt.AlignCenter, txt)
        p.setBrush(Qt.NoBrush)

    def _draw_design_legend(self, p: QPainter, w: int, h: int) -> None:
        bands = (
            ("< 0.50", "#0284c7"),
            ("0.50 – 0.70", "#16a34a"),
            ("0.70 – 0.90", "#ca8a04"),
            ("0.90 – 1.00", "#ea580c"),
            ("> 1.00 (Fail)", "#dc2626"),
        )
        max_dc = max(self.design_ratios.values())
        fails = sum(1 for v in self.design_ratios.values() if v > 1.0)
        title = f"{self.design_code_label} D/C Ratio"
        summary = f"Max: {max_dc:.2f} · Fail: {fails}/{len(self.design_ratios)}"
        p.setFont(QFont("Segoe UI", 8))
        fm = p.fontMetrics()
        bw = max(fm.horizontalAdvance(title), fm.horizontalAdvance(summary),
                 *(fm.horizontalAdvance(lbl) + 26 for lbl, _ in bands)) + 20
        row_h = fm.height() + 3
        bh = 12 + (len(bands) + 2) * row_h + 4
        bx = w - bw - 12
        by = 10
        if self.show_diagrams and self.diagram_results:
            by += 130
        p.setPen(QPen(QColor(theme.BORDER), 1.0))
        p.setBrush(QBrush(QColor(255, 255, 255, 232)))
        p.drawRoundedRect(QRectF(bx, by, bw, bh), 4, 4)
        p.setPen(QPen(QColor(theme.ACCENT_DARK)))
        p.drawText(QPointF(bx + 10, by + 16), title)
        y = by + 16 + row_h
        for lbl, hex_col in bands:
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(QColor(hex_col)))
            p.drawRoundedRect(QRectF(bx + 10, y - 9, 14, 9), 2, 2)
            p.setPen(QPen(QColor("#334155")))
            p.drawText(QPointF(bx + 30, y), lbl)
            y += row_h
        p.setPen(QPen(QColor("#dc2626" if fails else "#16a34a")))
        p.drawText(QPointF(bx + 10, y + 2), summary)
        p.setBrush(Qt.NoBrush)

    def _draw_mirror_plane(self, p: QPainter, w: int, h: int) -> None:
        if self.project is None or not self.project.nodes or self.mirror_plane is None:
            return
        axis, coordinate = self.mirror_plane
        pts = [n.xyz for n in self.project.nodes.values()]
        mins = [min(pt[i] for pt in pts) for i in range(3)]
        maxs = [max(pt[i] for pt in pts) for i in range(3)]
        span = max(max(maxs[i] - mins[i] for i in range(3)), 1.0)
        pad = span * 0.12
        others = [i for i in range(3) if i != axis]
        lo = [mins[i] - pad for i in range(3)]
        hi = [maxs[i] + pad for i in range(3)]
        corners = []
        for a, b in ((lo, lo), (hi, lo), (hi, hi), (lo, hi)):
            corner = [0.0, 0.0, 0.0]
            corner[axis] = coordinate
            corner[others[0]] = a[others[0]]
            corner[others[1]] = b[others[1]]
            corners.append(tuple(corner))
        screen = [self.camera.project(corner, w, h) for corner in corners]
        if any(s is None for s in screen):
            return
        poly = QPolygonF([QPointF(s[0], s[1]) for s in screen])
        p.setPen(QPen(QColor("#e8622c"), 1.6, Qt.DashLine))
        p.setBrush(QBrush(QColor(232, 98, 44, 34)))
        p.drawPolygon(poly)
        p.setBrush(Qt.NoBrush)
        label = (f"Mirror plane {('X', 'Y', 'Z')[axis]} = "
                 f"{fmt(UNITS.length(coordinate), 3)} {UNITS.length_unit}")
        center = poly.boundingRect().center()
        p.setFont(QFont("Segoe UI", 8, QFont.Bold))
        fm = p.fontMetrics()
        box = QRectF(center.x() - fm.horizontalAdvance(label) / 2.0 - 7,
                     center.y() - fm.height() / 2.0 - 3,
                     fm.horizontalAdvance(label) + 14, fm.height() + 6)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(QColor(255, 255, 255, 225)))
        p.drawRoundedRect(box, 3, 3)
        p.setPen(QPen(QColor("#b34700")))
        p.drawText(box, Qt.AlignCenter, label)

    def _draw_grid(self, p: QPainter, w: int, h: int) -> None:
        ext = self.camera.distance * math.tan(self.camera.fov / 2) * 1.25
        step = _nice_step(ext / 7.0)
        cx, cy = self.camera.target[0], self.camera.target[1]
        n = int(ext / step) + 1
        p.setRenderHint(QPainter.Antialiasing, False)
        for i in range(-n, n + 1):
            major = abs(i) % 5 == 0
            p.setPen(QPen(theme.GRID_MAJOR if major else theme.GRID_MINOR, 1.0))
            x = cx + i * step
            a = self.camera.project((x, cy - n * step, 0), w, h)
            b = self.camera.project((x, cy + n * step, 0), w, h)
            if a and b:
                p.drawLine(QPointF(a[0], a[1]), QPointF(b[0], b[1]))
            y = cy + i * step
            a = self.camera.project((cx - n * step, y, 0), w, h)
            b = self.camera.project((cx + n * step, y, 0), w, h)
            if a and b:
                p.drawLine(QPointF(a[0], a[1]), QPointF(b[0], b[1]))
        p.setRenderHint(QPainter.Antialiasing, True)

    def _draw_support(self, p: QPainter, sx: float, sy: float, full: bool) -> None:
        p.setPen(QPen(QColor("#ffffff"), 1.2))
        p.setBrush(QBrush(theme.SUPPORT_COLOR))
        if full:
            p.drawRect(QRectF(sx - 4.5, sy + 2.5, 9, 9))
        else:
            p.drawPolygon(QPolygonF([QPointF(sx, sy + 3), QPointF(sx - 5.5, sy + 11),
                                     QPointF(sx + 5.5, sy + 11)]))

    def _draw_triad(self, p: QPainter, w: int, h: int) -> None:
        ox, oy = 62.0, h - 56.0
        _eye, _f, r, u = self.camera.basis()
        axes = [("X", (1, 0, 0), theme.AXIS_X),
                ("Y", (0, 1, 0), theme.AXIS_Y),
                ("Z", (0, 0, 1), theme.AXIS_Z)]
        p.setFont(QFont("Segoe UI", 7, QFont.Bold))
        for label, a, color in axes:
            dx = _dot(a, r) * 34
            dy = -_dot(a, u) * 34
            p.setPen(QPen(color, 2.0))
            p.drawLine(QPointF(ox, oy), QPointF(ox + dx, oy + dy))
            p.setBrush(QBrush(color))
            p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(ox + dx, oy + dy), 2.0, 2.0)
            p.setPen(QPen(color))
            p.drawText(QPointF(ox + dx * 1.22 - 3, oy + dy * 1.22 + 4), label)

    def _draw_hud(self, p: QPainter, w: int, h: int) -> None:
        lines = [f"Nodes {len(self.project.nodes)}   Elements {len(self.project.elements)}"]
        if self.show_extruded:
            lines.append("Extruded sections")
        if self.show_loads:
            cases = self._load_case_factors()
            if len(cases) > 1:
                lines.append("Loads: " + ", ".join(cases))
        if self.show_diagrams and self.diagram_results:
            comps = "  ".join(c for c in COMPONENTS if c in self.diagram_components)
            lines.append(f"Diagram: {self.diagram_scenario}    {comps}")
        if self.show_reactions and self.reaction_results:
            scen = self.reaction_scenario or self.reaction_results.scenario
            rcomps = "  ".join(self.reaction_components)
            lines.append(f"Reactions: {scen}    {rcomps}" if rcomps else f"Reactions: {scen}")
        if self.show_design_ratios and self.design_ratios:
            max_dc = max(self.design_ratios.values())
            fails = sum(1 for v in self.design_ratios.values() if v > 1.0)
            lines.append(
                f"{self.design_code_label} D/C: {len(self.design_ratios)} elems"
                f"   max {max_dc:.2f}" + (f"   ({fails} fail)" if fails else "   (all pass)"))
        if self.static_results and self.show_deformed:
            sc = self._display_scale()
            lines.append(f"Case: {self.static_results.scenario}    Deformed shape ×{sc:,.1f}")
        elif self.modal_results and self.modal_results.modes:
            m = self.modal_results.modes[min(self.mode_index - 1, len(self.modal_results.modes) - 1)]
            lines.append(f"Mode {self.mode_index}    T = {m.period:.4f} s    f = {m.frequency:.4f} Hz")
        p.setFont(QFont("Segoe UI", 8))
        fm = p.fontMetrics()
        bw = max(fm.horizontalAdvance(s) for s in lines) + 18
        bh = 10 + len(lines) * (fm.height() + 2) + 4
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(QColor(255, 255, 255, 214)))
        p.drawRoundedRect(QRectF(10, 10, bw, bh), 4, 4)
        p.setPen(QPen(QColor("#4a617a")))
        y = 24
        for s in lines:
            p.drawText(QPointF(19, y), s)
            y += fm.height() + 2

    # --------------------------------------------------------------- loads
    def _load_case_factors(self) -> Dict[str, float]:
        if not self.project:
            return {}
        if self.load_filter_active:
            return {c: 1.0 for c in self.project.cases if c in self.display_cases}
        return {c: float(f) for c, f in _scenario_cases(self.project, self.load_scenario)
                if c in self.project.cases and abs(f) > 1e-12}

    def _draw_loads(self, p: QPainter, w: int, h: int, proj) -> None:
        if not self.project or not self.show_loads:
            return
        proj_ = self.project
        case_map = self._load_case_factors()
        if not case_map:
            return
        multiple = len(case_map) > 1
        palette = ("#0f6fb8", "#e8622c", "#2f9e5f", "#7c5cbf", "#c92a2a", "#0d9488")
        colors = {case: QColor(palette[i % len(palette)] if multiple
                               else theme.LOAD_COLOR)
                  for i, case in enumerate(case_map)}

        # ---- gather element loads ------------------------------------
        element_items = []
        peak_w = 0.0
        peak_p = 0.0
        for el in proj_.elem_loads:
            if el.case not in case_map:
                continue
            e = proj_.elements.get(el.elem)
            if e is None or len(e.nodes) < 2:
                continue
            if not self.is_element_visible(el.elem, e):
                continue
            world_dir = _load_world_dir(proj_, e, el.direction)
            if world_dir is None:
                continue
            fac = case_map[el.case]
            if el.kind == "point":
                value = el.value * fac
                if abs(value) < 1e-15:
                    continue
                peak_p = max(peak_p, abs(value))
                element_items.append((el, e, world_dir, value, 0.0, el.case))
            else:
                v1 = el.value * fac
                v2 = el.value2 * fac if el.trapezoid else v1
                if abs(v1) < 1e-15 and abs(v2) < 1e-15:
                    continue
                peak_w = max(peak_w, abs(v1), abs(v2))
                element_items.append((el, e, world_dir, v1, v2, el.case))

        labels = len(element_items) <= 80
        label_items = []
        udl_items = []
        for el, e, world_dir, v1, v2, case in element_items:
            pts = [proj.get(t) for t in e.nodes[:2]]
            if any(s is None for s in pts):
                continue
            color = colors.get(case, QColor(theme.LOAD_COLOR))
            prefix = f"{case}: " if multiple else ""
            p0 = proj_.node_xyz(e.nodes[0])
            p1 = proj_.node_xyz(e.nodes[1])
            if el.kind == "point":
                sd = self._screen_dir(world_dir, v1)
                if sd is None:
                    continue
                base = self.camera.project(_lerp(p0, p1, min(max(el.position, 0.0), 1.0)),
                                           w, h)
                if base is None:
                    continue
                ln = 18.0 + 26.0 * abs(v1) / max(peak_p, 1e-9)
                tail = (base[0] - sd[0] * ln, base[1] - sd[1] * ln)
                p.setPen(QPen(color, 1.8))
                p.drawLine(QPointF(*tail), QPointF(base[0], base[1]))
                self._head(p, base[0], base[1], sd[0], sd[1], 5.0, color)
                if labels:
                    label_items.append(
                        (tail, f"{prefix}{fmt(UNITS.force(v1), 1)}", color))
            else:
                a = proj.get(e.nodes[0])
                b = proj.get(e.nodes[-1])
                if a is None or b is None:
                    continue
                self._draw_udl(p, a, b, world_dir, v1, v2, color)
                udl_items.append((el, e, world_dir, v1, v2, case))

        if labels and udl_items:
            label_items.extend(self._udl_labels(udl_items, w, h, peak_w,
                                                multiple, colors))

        # ---- nodal loads ---------------------------------------------
        arrows = []
        peak_f = 0.0
        for nl in proj_.nodal_loads:
            if nl.case not in case_map:
                continue
            f = [v * case_map[nl.case] for v in nl.values]
            mag = math.sqrt(sum(v * v for v in f[:3]))
            peak_f = max(peak_f, mag)
            if mag > 0:
                arrows.append((nl, f, mag, nl.case))
        for nl, f, mag, case in arrows:
            if not self.is_node_visible(nl.node):
                continue
            s = proj.get(nl.node)
            if s is None:
                continue
            color = colors.get(case, QColor(theme.LOAD_COLOR))
            sd = self._screen_dir((f[0], f[1], f[2]), 1.0)
            if sd is None:
                p.setPen(QPen(color, 1.6))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(QPointF(s[0], s[1]), 6, 6)
                continue
            length = 22.0 + 26.0 * (mag / max(peak_f, 1e-9))
            tail = (s[0] - sd[0] * length, s[1] - sd[1] * length)
            p.setPen(QPen(color, 1.8))
            p.drawLine(QPointF(*tail), QPointF(s[0], s[1]))
            self._head(p, s[0], s[1], sd[0], sd[1], 6.0, color)
            if labels:
                prefix = f"{case}: " if multiple else ""
                label_items.append(
                    (tail, f"{prefix}{fmt(UNITS.force(mag), 1)}", color))

        # ---- nodal moments -------------------------------------------
        for nl in proj_.nodal_loads:
            if nl.case not in case_map:
                continue
            f = [v * case_map[nl.case] for v in nl.values]
            if max(abs(v) for v in f[3:]) <= 0:
                continue
            s = proj.get(nl.node)
            if s is None:
                continue
            color = colors.get(nl.case, QColor(theme.LOAD_COLOR))
            p.setPen(QPen(color, 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawArc(QRectF(s[0] - 9, s[1] - 9, 18, 18), 30 * 16, 300 * 16)
            self._head(p, s[0] + 7, s[1] - 5, 1, -1, 4.5, color)

        for pos, text, color in label_items:
            self._draw_load_label(p, pos, text, color)

    def _draw_reactions(self, p: QPainter, w: int, h: int, proj) -> None:
        """Draw selected support reaction arrows separately in world space."""
        res = self.reaction_results
        active_comps = _expand_reaction_components(self.reaction_components)
        if not self.project or res is None or not res.reactions or not active_comps:
            return
        cam = self.camera
        deformed = self._deformed_points()
        pts3 = deformed if (self.show_deformed and deformed) else \
            {tag: n.xyz for tag, n in self.project.nodes.items()}
        (x0, y0, z0), (x1, y1, z1) = self.project.bbox()
        diag = max(math.dist((x0, y0, z0), (x1, y1, z1)), 1.0)
        user_scale = self.reaction_scale if self.reaction_scale > 0.0 else 1.0

        force_defs = (
            ("Fx", 0, (1.0, 0.0, 0.0)),
            ("Fy", 1, (0.0, 1.0, 0.0)),
            ("Fz", 2, (0.0, 0.0, 1.0)),
        )
        moment_defs = (
            ("Mx", 3, (1.0, 0.0, 0.0)),
            ("My", 4, (0.0, 1.0, 0.0)),
            ("Mz", 5, (0.0, 0.0, 1.0)),
        )

        active_set = set(active_comps)
        force_items = []
        moment_items = []
        peak_f = 0.0
        peak_m = 0.0
        for tag, r in res.reactions.items():
            if not self.is_node_visible(tag):
                continue
            s = proj.get(tag)
            pt3 = pts3.get(tag)
            if s is None or pt3 is None:
                continue
            vals = [float(r[i]) if i < len(r) else 0.0 for i in range(6)]
            for name, idx, axis in force_defs:
                if name not in active_set:
                    continue
                val = vals[idx]
                if abs(val) > 1e-9:
                    peak_f = max(peak_f, abs(val))
                    sign = 1.0 if val >= 0.0 else -1.0
                    udir = (sign * axis[0], sign * axis[1], sign * axis[2])
                    force_items.append((tag, pt3, s, name, udir, abs(val), val))

            for name, idx, axis in moment_defs:
                if name not in active_set:
                    continue
                val = vals[idx]
                if abs(val) > 1e-9:
                    peak_m = max(peak_m, abs(val))
                    sign = 1.0 if val >= 0.0 else -1.0
                    udir = (sign * axis[0], sign * axis[1], sign * axis[2])
                    moment_items.append((tag, pt3, s, name, udir, abs(val), val))

        force_color = QColor(theme.SUPPORT_COLOR)
        moment_color = QColor("#7c5cbf")
        max_world = 0.14 * diag * user_scale
        min_world = 0.025 * diag * min(user_scale, 1.0)
        max_px = 90.0 * max(user_scale, 1.0)
        f_tol = max(1e-9, 1e-5 * peak_f)
        m_tol = max(1e-9, 1e-5 * peak_m)

        p.setFont(QFont("Segoe UI", 7))
        fm = p.fontMetrics()
        label_items = []

        for _tag, pt3, s, name, udir, mag, disp_val in force_items:
            if mag < f_tol:
                continue
            ratio = mag / max(peak_f, 1e-9)
            wlen = max(min_world, max_world * ratio)
            tail3 = (pt3[0] - udir[0] * wlen,
                     pt3[1] - udir[1] * wlen,
                     pt3[2] - udir[2] * wlen)
            t = cam.project(tail3, w, h)
            if t is None:
                continue
            vx, vy = s[0] - t[0], s[1] - t[1]
            slen = math.hypot(vx, vy)
            if slen < 2.0:
                continue
            ux, uy = vx / slen, vy / slen
            if slen > max_px:
                slen = max_px
                tx, ty = s[0] - ux * slen, s[1] - uy * slen
            else:
                tx, ty = t[0], t[1]
            pen_w = min(2.2, max(1.0, slen * 0.05))
            head_sz = min(6.5, max(2.5, slen * 0.25))
            p.setPen(QPen(force_color, pen_w))
            p.drawLine(QPointF(tx, ty), QPointF(s[0], s[1]))
            self._head(p, s[0], s[1], ux, uy, head_sz, force_color)
            if self.reaction_values and slen >= 10.0:
                text = f"{name}={fmt(UNITS.force(disp_val), 2)} {UNITS.force_unit}"
                tw = fm.horizontalAdvance(text)
                th = fm.height()
                pad = abs(ux) * (tw * 0.5) + abs(uy) * (th * 0.5) + 6.0
                cx = tx - ux * pad
                cy = ty - uy * pad
                label_items.append((cx, cy, tw, th, uy, text, force_color))

        for _tag, pt3, s, name, udir, mag, disp_val in moment_items:
            if mag < m_tol:
                continue
            ratio = mag / max(peak_m, 1e-9)
            wlen = max(min_world, max_world * ratio)
            tip3 = (pt3[0] + udir[0] * wlen,
                    pt3[1] + udir[1] * wlen,
                    pt3[2] + udir[2] * wlen)
            t = cam.project(tip3, w, h)
            if t is None:
                continue
            vx, vy = t[0] - s[0], t[1] - s[1]
            slen = math.hypot(vx, vy)
            if slen < 2.0:
                continue
            ux, uy = vx / slen, vy / slen
            if slen > max_px:
                slen = max_px
                tx, ty = s[0] + ux * slen, s[1] + uy * slen
            else:
                tx, ty = t[0], t[1]
            pen_w = min(2.2, max(1.0, slen * 0.05))
            head_sz = min(6.0, max(2.4, slen * 0.22))
            p.setPen(QPen(moment_color, pen_w))
            p.drawLine(QPointF(s[0], s[1]), QPointF(tx, ty))
            self._head(p, tx, ty, ux, uy, head_sz, moment_color)
            self._head(p, tx - ux * head_sz * 0.95, ty - uy * head_sz * 0.95,
                       ux, uy, head_sz, moment_color)
            if self.reaction_values and slen >= 10.0:
                text = f"{name}={fmt(UNITS.moment(disp_val), 2)} {UNITS.moment_unit}"
                tw = fm.horizontalAdvance(text)
                th = fm.height()
                pad = abs(ux) * (tw * 0.5) + abs(uy) * (th * 0.5) + 6.0
                cx = tx + ux * pad
                cy = ty + uy * pad
                label_items.append((cx, cy, tw, th, -uy, text, moment_color))

        placed: list[QRectF] = []
        p.setFont(QFont("Segoe UI", 7))
        for cx, cy, tw, th, uy, text, color in label_items:
            rect = QRectF(cx - tw * 0.5 - 2.0, cy - th * 0.5 - 1.0,
                          tw + 4.0, th + 2.0)
            step = (th + 3.0) * (1.0 if uy <= 0.0 else -1.0)
            for _ in range(6):
                if not any(rect.intersects(other) for other in placed):
                    break
                rect.translate(0.0, step)
            placed.append(rect)
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(QColor(255, 255, 255, 210)))
            p.drawRoundedRect(rect, 2.0, 2.0)
            p.setPen(QPen(color.darker(130)))
            p.drawText(QPointF(rect.left() + 2.0, rect.top() + 1.0 + fm.ascent()),
                       text)

    def _draw_reaction_legend(self, p: QPainter, w: int, h: int,
                              active_comps: Sequence[str]) -> None:
        """Draw right-side max/min reaction summary overlay with case and node tags."""
        res = self.reaction_results
        if not self.project or res is None or not res.reactions or not active_comps:
            return
        idx_map = {"Fx": 0, "Fy": 1, "Fz": 2, "Mx": 3, "My": 4, "Mz": 5}
        support_nodes = []
        for tag in sorted(res.reactions):
            if not self.is_node_visible(tag):
                continue
            r = res.reactions[tag]
            node = self.project.nodes.get(tag)
            if node is not None and (any(node.support) or any(abs(v) > 1e-9 for v in r)):
                support_nodes.append((tag, r))
        if not support_nodes:
            return

        p.setFont(QFont("Segoe UI", 8))
        fm = p.fontMetrics()
        scenario = self.reaction_scenario or res.scenario
        title = f"Reactions · {scenario}" if scenario else "Reactions"
        entries = []
        for comp in active_comps:
            idx = idx_map.get(comp)
            if idx is None:
                continue
            is_moment = idx >= 3
            conv = UNITS.moment if is_moment else UNITS.force
            unit = UNITS.moment_unit if is_moment else UNITS.force_unit
            max_tag, max_r = max(support_nodes, key=lambda item: float(item[1][idx]))
            min_tag, min_r = min(support_nodes, key=lambda item: float(item[1][idx]))
            max_v = conv(float(max_r[idx]))
            min_v = conv(float(min_r[idx]))
            line = (f"{comp}   Max: {fmt(max_v, 2)} {unit} (N{max_tag})"
                    f"   Min: {fmt(min_v, 2)} {unit} (N{min_tag})")
            col = QColor("#7c5cbf") if is_moment else QColor(theme.SUPPORT_COLOR)
            entries.append((comp, col, line))

        if not entries:
            return
        bw = max([fm.horizontalAdvance(title)] +
                 [fm.horizontalAdvance(line) + 22 for _c, _col, line in entries]) + 24
        row_h = fm.height() + 4
        bh = 12 + (1 + len(entries)) * row_h + 4
        top = 10
        if self.show_diagrams and self.diagram_results and self.diagram_components:
            top += 10 + (1 + len(self.diagram_components)) * (fm.height() + 3) + 12
        x = max(10, w - bw - 12)
        p.setPen(QPen(QColor(theme.BORDER), 1.0))
        p.setBrush(QBrush(QColor(255, 255, 255, 232)))
        p.drawRoundedRect(QRectF(x, top, bw, bh), 4, 4)

        p.setPen(QPen(QColor(theme.ACCENT_DARK)))
        y = top + 6 + fm.ascent()
        p.drawText(QPointF(x + 10, y), title)
        y += row_h
        for _comp, col, line in entries:
            p.setPen(QPen(col, 2.4))
            p.drawLine(QPointF(x + 10, y - 4), QPointF(x + 24, y - 4))
            p.setPen(QPen(QColor("#33475f")))
            p.drawText(QPointF(x + 30, y), line)
            y += row_h

    def _udl_labels(self, items, w: int, h: int, peak: float,
                    multiple: bool, colors) -> list:
        """One label per continuous run of equal uniform load."""
        tol = 1e-9
        n = len(items)
        parent = list(range(n))

        def find(index: int) -> int:
            while parent[index] != index:
                parent[index] = parent[parent[index]]
                index = parent[index]
            return index

        def union(a: int, b: int) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        def same_run(a, b) -> bool:
            if a[5] != b[5]:
                return False
            if abs(a[3] - a[4]) > tol or abs(b[3] - b[4]) > tol:
                return False
            if abs(a[3] - b[3]) > tol * max(abs(a[3]), 1.0):
                return False
            if _dot(a[2], b[2]) < 0.999:
                return False
            if not (set(a[1].nodes[:2]) & set(b[1].nodes[:2])):
                return False
            p0 = self.project.node_xyz(a[1].nodes[0])
            p1 = self.project.node_xyz(a[1].nodes[1])
            q0 = self.project.node_xyz(b[1].nodes[0])
            q1 = self.project.node_xyz(b[1].nodes[1])
            da = _norm(_sub(p1, p0))
            db = _norm(_sub(q1, q0))
            return abs(_dot(da, db)) > 0.999

        for i in range(n):
            for j in range(i + 1, n):
                if same_run(items[i], items[j]):
                    union(i, j)

        groups = {}
        for index in range(n):
            groups.setdefault(find(index), []).append(index)

        labels = []
        for indices in groups.values():
            first = items[indices[0]]
            el, e, world_dir, v1, v2, case = first
            if len(indices) > 1:
                p0 = self.project.node_xyz(e.nodes[0])
                p1 = self.project.node_xyz(e.nodes[1])
                axis = _norm(_sub(p1, p0))
                positions = []
                for index in indices:
                    item = items[index]
                    q0 = self.project.node_xyz(item[1].nodes[0])
                    q1 = self.project.node_xyz(item[1].nodes[1])
                    positions.extend((_dot(q0, axis), _dot(q1, axis)))
                mid_axis = 0.5 * (min(positions) + max(positions))
                base_axis = _dot(p0, axis)
                mid = tuple(p0[axis_index] + axis[axis_index]
                            * (mid_axis - base_axis)
                            for axis_index in range(3))
            else:
                p0 = self.project.node_xyz(e.nodes[0])
                p1 = self.project.node_xyz(e.nodes[1])
                mid = _lerp(p0, p1, 0.5)
            screen = self.camera.project(mid, w, h)
            if screen is None:
                continue
            sd = self._screen_dir(world_dir, v1)
            if sd is None:
                continue
            offset = 14.0 + 24.0 * abs(v1) / max(peak, 1e-9)
            pos = (screen[0] - sd[0] * offset, screen[1] - sd[1] * offset)
            prefix = f"{case}: " if multiple else ""
            if abs(v1 - v2) < tol:
                text = f"{prefix}{fmt(UNITS.dist(v1), 2)}"
            else:
                text = (f"{prefix}{fmt(UNITS.dist(v1), 2)} / "
                        f"{fmt(UNITS.dist(v2), 2)}")
            labels.append((pos, text, colors.get(case, QColor(theme.LOAD_COLOR))))
        return labels

    def _draw_load_label(self, p: QPainter, pos, text: str, color: QColor) -> None:
        p.setFont(QFont("Segoe UI", 7))
        fm = p.fontMetrics()
        width = fm.horizontalAdvance(text)
        height = fm.height()
        x = pos[0] - width / 2.0
        y = pos[1] - height
        p.setPen(QPen(color.darker(130)))
        p.drawText(QPointF(x, y + fm.ascent()), text)

    def _draw_deformation_values(self, p: QPainter, node_points) -> None:
        if not self.static_results:
            return
        p.setFont(QFont("Segoe UI", 7))
        p.setPen(QPen(QColor("#8a4b08")))
        for tag, screen in node_points.items():
            if not self.is_node_visible(tag):
                continue
            d = self.static_results.displacements.get(tag)
            if d is None:
                continue
            mag = math.sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2])
            text = "0" if mag < 1e-12 else (
                f"{fmt(UNITS.length(mag), 3)} {UNITS.length_unit}")
            p.drawText(QPointF(screen[0] + 7, screen[1] + 13), text)

    def _screen_dir(self, world_dir, signed_value: float):
        _eye, _f, r, u = self.camera.basis()
        vx = _dot(world_dir, r)
        vy = -_dot(world_dir, u)
        norm = math.hypot(vx, vy)
        if norm < 1e-7:
            return None
        sign = -1.0 if signed_value < 0 else 1.0
        return vx / norm * sign, vy / norm * sign

    def _draw_udl(self, p, a, b, world_dir, v1: float, v2: float,
                  color: QColor) -> None:
        """Draw a uniform or trapezoidal beam load envelope."""
        dx, dy = b[0] - a[0], b[1] - a[1]
        px_len = math.hypot(dx, dy)
        n = max(2, min(13, int(px_len / 38.0) + 1))
        peak = max(abs(v1), abs(v2), 1e-9)
        tails = []
        bases = []
        for i in range(n):
            t = i / (n - 1)
            value = v1 + (v2 - v1) * t
            sd = self._screen_dir(world_dir, value)
            if sd is None:
                continue
            bx, by = a[0] + dx * t, a[1] + dy * t
            ln = 12.0 + 24.0 * abs(value) / peak
            tx, ty = bx - sd[0] * ln, by - sd[1] * ln
            tails.append((tx, ty))
            bases.append((bx, by))
            p.setPen(QPen(color, 1.1))
            p.drawLine(QPointF(tx, ty), QPointF(bx, by))
            self._head(p, bx, by, sd[0], sd[1], 3.8, color)
        if len(tails) < 2:
            return
        p.setPen(QPen(color, 1.2))
        p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in tails]))
        fill = QColor(color.red(), color.green(), color.blue(), 22)
        poly = QPolygonF([QPointF(x, y) for x, y in tails] +
                         [QPointF(x, y) for x, y in reversed(bases)])
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(fill))
        p.drawPolygon(poly)
        p.setBrush(Qt.NoBrush)

    def _draw_springs(self, p: QPainter, w: int, h: int, proj) -> None:
        for spring in getattr(self.project, "springs", {}).values():
            if spring.node not in proj or not self.is_node_visible(spring.node):
                continue
            sx, sy, _ = proj[spring.node]
            color = QColor("#7c5cbf")
            p.setBrush(Qt.NoBrush)
            if 1 <= int(spring.dof) <= 3:
                axis = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0),
                        (0.0, 0.0, 1.0))[int(spring.dof) - 1]
                direction = self._screen_dir(axis, 1.0)
                if direction is None:
                    continue
                dx, dy = direction
                px, py = -dy, dx
                start = (sx + dx * 6.0, sy + dy * 6.0)
                points = [QPointF(sx, sy), QPointF(*start)]
                for i in range(4):
                    side = 1.0 if i % 2 == 0 else -1.0
                    t = (i + 1) / 4.0
                    points.append(QPointF(
                        start[0] + dx * 18.0 * t + px * 3.2 * side,
                        start[1] + dy * 18.0 * t + py * 3.2 * side))
                p.setPen(QPen(color, 1.5))
                p.drawPolyline(QPolygonF(points))
                end = (start[0] + dx * 18.0, start[1] + dy * 18.0)
                p.setPen(QPen(color.darker(125), 1.2))
                p.drawLine(QPointF(end[0] - px * 5, end[1] - py * 5),
                           QPointF(end[0] + px * 5, end[1] + py * 5))
            else:
                p.setPen(QPen(color, 1.5))
                p.drawArc(QRectF(sx - 9, sy - 9, 18, 18), 30 * 16, 300 * 16)
                p.drawLine(QPointF(sx - 6, sy + 9), QPointF(sx + 6, sy + 9))
            p.setFont(QFont("Segoe UI", 7))
            p.setPen(QPen(color.darker(130)))
            p.drawText(QPointF(sx + 7, sy + 15), f"S{spring.tag}")

    def _draw_constraints(self, p: QPainter, w: int, h: int, proj) -> None:
        for constraint in getattr(self.project, "constraints", {}).values():
            master = proj.get(constraint.master)
            if master is None or not self.is_node_visible(constraint.master):
                continue
            slaves = [proj.get(t) for t in constraint.slaves
                      if t in proj and self.is_node_visible(t)]
            slaves = [s for s in slaves if s is not None]
            if not slaves:
                continue
            color = QColor("#e8622c")
            p.setPen(QPen(color, 1.2, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            for slave in slaves:
                p.drawLine(QPointF(master[0], master[1]),
                           QPointF(slave[0], slave[1]))
            if constraint.kind == "rigid_diaphragm" and len(slaves) >= 2:
                poly = QPolygonF([QPointF(master[0], master[1])] +
                                 [QPointF(s[0], s[1]) for s in slaves])
                p.drawPolygon(poly)
            p.setPen(QPen(color, 1.6))
            p.drawRect(QRectF(master[0] - 2.5, master[1] - 2.5, 5, 5))

    @staticmethod
    def _head(p, x, y, vx, vy, size, color) -> None:
        ang = math.atan2(vy, vx)
        a1, a2 = ang + 2.6, ang - 2.6
        pts = [QPointF(x, y),
               QPointF(x - size * math.cos(a1), y - size * math.sin(a1)),
               QPointF(x - size * math.cos(a2), y - size * math.sin(a2))]
        p.setBrush(QBrush(color))
        p.setPen(Qt.NoPen)
        p.drawPolygon(QPolygonF(pts))
        p.setBrush(Qt.NoBrush)

    # --------------------------------------------------------------- picking
    def _hit(self, pos: QPoint):
        if not self.project:
            return None, None
        w, h = self.width(), self.height()
        display = self._display_node_map()
        best_node, best_nd = None, 9.0
        for tag, n in self.project.nodes.items():
            if not self.is_node_visible(tag):
                continue
            s = self.camera.project(display[tag], w, h)
            if not s:
                continue
            d = math.hypot(s[0] - pos.x(), s[1] - pos.y())
            if d < best_nd:
                best_node, best_nd = tag, d
        if best_node is not None:
            return best_node, None
        best_elem, best_ed = None, 7.0
        solid_faces = []
        for tag, e in self.project.elements.items():
            if not self.is_element_visible(tag, e):
                continue
            pts = [self.camera.project(display[t], w, h) for t in e.nodes]
            if any(s is None for s in pts):
                continue
            if e.kind in SOLID_KINDS:
                faces, edges = _solid_topology(e.kind, len(pts))
                for ia, ib in edges:
                    a, b = pts[ia], pts[ib]
                    d = _point_segment_distance(pos.x(), pos.y(), a[0], a[1], b[0], b[1])
                    if d < best_ed:
                        best_elem, best_ed = tag, d
                for face in faces:
                    fdepth = sum(pts[idx][2] for idx in face) / len(face)
                    solid_faces.append((fdepth, tag,
                                        QPolygonF([QPointF(pts[idx][0], pts[idx][1])
                                                   for idx in face])))
                continue
            for a, b in zip(pts, pts[1:]):
                d = _point_segment_distance(pos.x(), pos.y(), a[0], a[1], b[0], b[1])
                if d < best_ed:
                    best_elem, best_ed = tag, d
            if e.kind == "shell" and len(pts) >= 3:
                d = _point_segment_distance(pos.x(), pos.y(),
                                            pts[-1][0], pts[-1][1],
                                            pts[0][0], pts[0][1])
                if d < best_ed:
                    best_elem, best_ed = tag, d
                fdepth = sum(s[2] for s in pts) / len(pts)
                solid_faces.append((fdepth, tag,
                                    QPolygonF([QPointF(s[0], s[1]) for s in pts])))
        if best_elem is not None:
            return None, best_elem
        if solid_faces:
            solid_faces.sort(key=lambda item: item[0])
            pt = QPointF(pos.x(), pos.y())
            for _depth, tag, poly in solid_faces:
                if poly.containsPoint(pt, Qt.OddEvenFill):
                    return None, tag
        return None, None

    def _rubber_select(self, rect: QRect, additive: bool) -> None:
        if not self.project:
            return
        w, h = self.width(), self.height()
        display = self._display_node_map()
        if not additive:
            self.sel_nodes.clear()
            self.sel_elements.clear()
        for tag, n in self.project.nodes.items():
            if not self.is_node_visible(tag):
                continue
            s = self.camera.project(display[tag], w, h)
            if s and rect.contains(QPoint(int(s[0]), int(s[1]))):
                self.sel_nodes.add(tag)
        for tag, e in self.project.elements.items():
            if not self.is_element_visible(tag, e):
                continue
            pts = [self.camera.project(display[t], w, h) for t in e.nodes]
            if any(s is None for s in pts):
                continue
            mx = sum(s[0] for s in pts) / len(pts)
            my = sum(s[1] for s in pts) / len(pts)
            if rect.contains(QPoint(int(mx), int(my))):
                self.sel_elements.add(tag)
        self.selectionChanged.emit()
        self.update()

    # ---------------------------------------------------------------- events
    def _handle_draw_click(self, pos: QPoint) -> None:
        node, _elem = self._hit(pos)
        if node is None:
            self.statusMessage.emit("Draw element: click an existing node.")
            return
        if self.draw_required_nodes > 2:
            if node in self.draw_nodes:
                self.statusMessage.emit(
                    f"Node {node} already picked; choose a different node "
                    "(Backspace removes last).")
                return
            self.draw_nodes.append(node)
            if len(self.draw_nodes) < self.draw_required_nodes:
                self.statusMessage.emit(
                    f"Draw {self.draw_mode_kind}: picked "
                    f"{len(self.draw_nodes)}/{self.draw_required_nodes} nodes "
                    f"{self.draw_nodes}; click next node (Backspace undoes, Esc finishes).")
                self.update()
                return
            picked = list(self.draw_nodes)
            self.draw_nodes.clear()
            self.multiNodeDrawRequested.emit(self.draw_mode_kind, picked)
            self.update()
            return
        if self.draw_first_node is None:
            self.draw_first_node = node
            self.statusMessage.emit(
                f"Draw element: start node {node}; click the end node.")
            self.update()
            return
        if node == self.draw_first_node:
            self.statusMessage.emit(
                "Draw element: choose a different end node.")
            return
        start = self.draw_first_node
        self.elementDrawRequested.emit(start, node)
        self.draw_first_node = node
        self.statusMessage.emit(
            f"Draw element: {start}-{node}; continue from node {node} or press Esc.")
        self.update()

    # ---------------------------------------------------------------- drop
    def dragEnterEvent(self, ev) -> None:
        if ev.mimeData().hasFormat(MODEL_ITEM_MIME):
            ev.acceptProposedAction()
        else:
            super().dragEnterEvent(ev)

    def dragMoveEvent(self, ev) -> None:
        if ev.mimeData().hasFormat(MODEL_ITEM_MIME):
            ev.acceptProposedAction()
        else:
            super().dragMoveEvent(ev)

    def dropEvent(self, ev) -> None:
        if not ev.mimeData().hasFormat(MODEL_ITEM_MIME):
            super().dropEvent(ev)
            return
        raw = bytes(ev.mimeData().data(MODEL_ITEM_MIME)).decode("utf-8")
        try:
            payload = json.loads(raw)
        except ValueError:
            return
        self.modelItemDropped.emit(str(payload.get("kind", "")),
                                   payload.get("value"))
        ev.acceptProposedAction()

    def mousePressEvent(self, ev) -> None:
        self.setFocus()
        if self.draw_element_mode and ev.button() == Qt.RightButton:
            self.set_draw_element_mode(False)
            self.drawModeCancelled.emit()
            self.statusMessage.emit("Draw element finished.")
            self._press = None
            self._band = None
            self._moved = False
            self._suppress_context = True
            self.update()
            return
        if ev.button() == Qt.LeftButton and self.draw_element_mode:
            self._handle_draw_click(ev.position().toPoint())
            self._press = None
            self._band = None
            self._moved = False
            return
        self._press = ev.position().toPoint()
        self._last = self._press
        self._moved = False
        if ev.button() == Qt.LeftButton:
            if self.pan_mode:
                self._panning = True
                self.setCursor(Qt.ClosedHandCursor)
            elif self.orbit_mode or bool(ev.modifiers() & Qt.ShiftModifier):
                self._orbiting = True
                self.setCursor(Qt.ClosedHandCursor)
            else:
                self._band = QRect(self._press, self._press)
        elif ev.button() == Qt.MiddleButton:
            if bool(ev.modifiers() & Qt.ShiftModifier):     # AutoCAD-style orbit
                self._orbiting = True
                self.setCursor(Qt.ClosedHandCursor)
            else:
                self._panning = True
                self.setCursor(Qt.ClosedHandCursor)
        elif ev.button() == Qt.RightButton:
            self._orbiting = True
            self._suppress_context = False
            self.setCursor(Qt.SizeAllCursor)
        self.update()

    def mouseMoveEvent(self, ev) -> None:
        pos = ev.position().toPoint()
        if self._press is not None and (pos - self._press).manhattanLength() > 3:
            self._moved = True
        if self._band is not None:
            self._band = QRect(self._press, pos)
            self.update()
            return
        if self._panning:
            dx = pos.x() - self._last.x()
            dy = pos.y() - self._last.y()
            scale = self.camera.world_per_pixel(self.height())
            _eye, _f, r, u = self.camera.basis()
            self.camera.target[0] -= (r[0] * dx - u[0] * dy) * scale
            self.camera.target[1] -= (r[1] * dx - u[1] * dy) * scale
            self.camera.target[2] -= (r[2] * dx - u[2] * dy) * scale
            self._last = pos
            self.update()
            return
        if self._orbiting:
            dx = pos.x() - self._last.x()
            dy = pos.y() - self._last.y()
            self.camera.yaw -= dx * 0.008
            self.camera.pitch = max(-math.radians(89.5),
                                    min(math.radians(89.5), self.camera.pitch + dy * 0.008))
            self._last = pos
            self.update()
            return
        if self.draw_element_mode:
            self.draw_cursor = pos
            node, _elem = self._hit(pos)
            self._hover_node = node
            self._hover_elem = None
            self.setCursor(Qt.CrossCursor)
            self.update()
            return
        if self.orbit_mode:
            self.setCursor(Qt.OpenHandCursor)
            return
        if self.pan_mode:
            self.setCursor(Qt.OpenHandCursor)
            return

        node, elem = self._hit(pos)
        if node != self._hover_node or elem != self._hover_elem:
            self._hover_node, self._hover_elem = node, elem
            self.setCursor(Qt.PointingHandCursor if (node or elem) else Qt.ArrowCursor)
            self.update()
            if node:
                n = self.project.nodes[node]
                self.statusMessage.emit(f"Node {node}   ({fmt(UNITS.length(n.x), 1)}, "
                                        f"{fmt(UNITS.length(n.y), 1)}, "
                                        f"{fmt(UNITS.length(n.z), 1)}) {UNITS.length_unit}   "
                                        f"support {n.support_code()}")
            elif elem:
                e = self.project.elements[elem]
                self.statusMessage.emit(f"Element {elem}   {e.kind}   nodes {e.nodes}")

    def mouseReleaseEvent(self, ev) -> None:
        if (ev.button() == Qt.RightButton and not self._moved
                and not self.draw_element_mode and not self._suppress_context):
            pos = ev.position().toPoint()
            node, elem = self._hit(pos)
            if node is not None:
                self.select_nodes([node])
                self.contextMenuRequested.emit("node", node,
                                                self.mapToGlobal(pos))
            elif elem is not None:
                self.select_elements([elem])
                self.contextMenuRequested.emit("element", elem,
                                                self.mapToGlobal(pos))
            self._panning = False
            self._orbiting = False
            self._press = None
            self._moved = False
            self.setCursor(Qt.OpenHandCursor if (self.orbit_mode or self.pan_mode)
                           else Qt.ArrowCursor)
            self.update()
            return
        if self._band is not None:
            rect = self._band.normalized()
            self._band = None
            additive = bool(ev.modifiers() & Qt.ControlModifier)
            if self._moved and rect.width() > 4 and rect.height() > 4:
                self._rubber_select(rect, additive)
            else:
                node, elem = self._hit(ev.position().toPoint())
                if not additive:
                    self.sel_nodes.clear()
                    self.sel_elements.clear()
                if node is not None:
                    if additive and node in self.sel_nodes:
                        self.sel_nodes.discard(node)
                    else:
                        self.sel_nodes.add(node)
                elif elem is not None:
                    if additive and elem in self.sel_elements:
                        self.sel_elements.discard(elem)
                    else:
                        self.sel_elements.add(elem)
                self.selectionChanged.emit()
            self.update()
        self._panning = False
        self._orbiting = False
        self._press = None
        self._moved = False
        self._suppress_context = False
        if self.draw_element_mode:
            self.setCursor(Qt.CrossCursor)
        else:
            self.setCursor(Qt.OpenHandCursor if (self.orbit_mode or self.pan_mode)
                           else Qt.ArrowCursor)
        self.update()

    def wheelEvent(self, ev) -> None:
        steps = ev.angleDelta().y() / 120.0
        factor = math.pow(1.18, steps)
        # zoom towards cursor
        pos = ev.position().toPoint()
        self.zoom(factor)
        ev.accept()

    def keyPressEvent(self, ev) -> None:
        if ev.key() == Qt.Key_Backspace and self.draw_element_mode and self.draw_nodes:
            removed = self.draw_nodes.pop()
            self.statusMessage.emit(
                f"Removed node {removed} ({len(self.draw_nodes)}/{self.draw_required_nodes} picked).")
            self.update()
            return
        if ev.key() == Qt.Key_Escape:
            if self.draw_element_mode:
                self.set_draw_element_mode(False)
                self.drawModeCancelled.emit()
                self.statusMessage.emit("Draw element finished.")
            elif self.orbit_mode:
                self.set_orbit_mode(False)
                self.navigationCancelled.emit()
            elif self.pan_mode:
                self.set_pan_mode(False)
                self.navigationCancelled.emit()
            else:
                self.clear_selection()
        elif (ev.key() == Qt.Key_A
              and ev.modifiers() & Qt.ControlModifier):
            self.select_all()
        elif ev.key() == Qt.Key_F:
            self.fit()
        else:
            super().keyPressEvent(ev)


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #
def _lerp(a, b, t):
    return (a[0] + (b[0] - a[0]) * t,
            a[1] + (b[1] - a[1]) * t,
            a[2] + (b[2] - a[2]) * t)


def _nice_step(x: float) -> float:
    if x <= 0:
        return 1.0
    e = math.floor(math.log10(x))
    base = 10 ** e
    for m in (1, 2, 5, 10):
        if x <= m * base:
            return m * base
    return 10 * base


def _expand_reaction_components(components: Sequence[str]) -> List[str]:
    """Expand Fxyz/Mxyz into separate primary reaction components in order."""
    selected = set(components or ())
    if "Fxyz" in selected:
        selected.update(("Fx", "Fy", "Fz"))
    if "Mxyz" in selected:
        selected.update(("Mx", "My", "Mz"))
    return [c for c in ("Fx", "Fy", "Fz", "Mx", "My", "Mz") if c in selected]


def _section_profiles(sec) -> list:
    """Return (outer, inner) cross-section outlines in local (y, z) mm."""
    return sec.outline()


def _point_segment_distance(px, py, x0, y0, x1, y1) -> float:
    dx, dy = x1 - x0, y1 - y0
    if dx == 0 and dy == 0:
        return math.hypot(px - x0, py - y0)
    t = ((px - x0) * dx + (py - y0) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.hypot(px - (x0 + t * dx), py - (y0 + t * dy))


def _scenario_cases(project: Project, scenario: str):
    combo = project.combos.get(scenario)
    if combo is not None:
        return [(c, f) for c, f in combo.factors]
    return [(scenario, 1.0)]


def _load_world_dir(project: Project, e, direction: str):
    if direction == "local-y" or direction == "local-z":
        p = project.node_xyz(e.nodes[0])
        q = project.node_xyz(e.nodes[1])
        _x, y, z = local_axes(p, q, e.vecxz or auto_vecxz(p, q))
        return y if direction == "local-y" else z
    return {"Global X": (1.0, 0.0, 0.0),
            "Global Y": (0.0, 1.0, 0.0),
            "Global Z": (0.0, 0.0, 1.0)}.get(direction, (0.0, 0.0, 1.0))
