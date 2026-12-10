"""Data model for OpenSees Studio.

Units used throughout the application: kN, mm, tonne, s.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

G_ACC = 9806.65  # mm/s^2


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _f(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def fmt(v: float, digits: int = 3) -> str:
    if v is None:
        return ""
    if abs(v) >= 1e5 or (abs(v) < 1e-3 and v != 0):
        return f"{v:.{digits}e}"
    s = f"{v:.{digits}f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


# --------------------------------------------------------------------------- #
# entities
# --------------------------------------------------------------------------- #
@dataclass
class Node:
    tag: int
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    support: List[bool] = field(default_factory=lambda: [False] * 6)
    spring: List[float] = field(default_factory=lambda: [0.0] * 6)

    @property
    def xyz(self) -> Tuple[float, float, float]:
        return (self.x, self.y, self.z)

    @property
    def fixed(self) -> bool:
        return any(self.support)

    def support_code(self) -> str:
        return "".join("1" if b else "0" for b in self.support)

    def to_dict(self) -> dict:
        return {"tag": self.tag, "x": self.x, "y": self.y, "z": self.z,
                "support": list(self.support), "spring": list(self.spring)}

    @staticmethod
    def from_dict(d: dict) -> "Node":
        return Node(int(d["tag"]), _f(d.get("x")), _f(d.get("y")), _f(d.get("z")),
                    [bool(b) for b in d.get("support", [False] * 6)],
                    [_f(s) for s in d.get("spring", [0.0] * 6)])


LANE_DIRECTIONS = ("both", "forward", "backward")
LANE_DISTRIBUTION_MODES = (
    "auto",
    "lever_rule",
    "cross_beam",
    "direct_3d",
    "spine_eccentric",
    "1d_beam",
)
CSA_S6_19_MPF: Tuple[float, ...] = (1.00, 0.90, 0.80, 0.70, 0.60, 0.55)


def _norm3(v: Tuple[float, float, float]) -> Tuple[float, float, float]:
    n = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if n <= 1e-12:
        return (1.0, 0.0, 0.0)
    return (v[0] / n, v[1] / n, v[2] / n)


def _cross3(a: Tuple[float, float, float],
            b: Tuple[float, float, float]) -> Tuple[float, float, float]:
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


@dataclass
class Lane:
    """3D traffic lane (straight, curved in plan, or following a vertical curve).

    Start/end and vertices are model coordinates (mm).  ``offset`` (eccentricity)
    is a lateral shift in mm, positive to the left of the start -> end direction.
    ``width`` is the design lane width (mm, default 3000 mm clearance envelope),
    ``wheel_spacing`` is the transverse wheel gauge (mm, 1800 mm for CL-625/800),
    ``direction_mode`` is ``"both" | "forward" | "backward"``, and
    ``distribution_mode`` selects transverse load transfer to 3D bridge elements.
    """

    tag: int
    name: str = "Lane 1"
    start: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    end: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    offset: float = 0.0
    width: float = 3000.0
    points: List[Tuple[float, float, float]] = field(default_factory=list)
    element_tags: List[int] = field(default_factory=list)
    wheel_spacing: float = 1800.0
    direction_mode: str = "both"
    distribution_mode: str = "auto"
    distribution_elements: List[int] = field(default_factory=list)
    superelevation: float = 0.0  # cross-slope ratio (+ tilts left edge up)

    @property
    def path(self) -> List[Tuple[float, float, float]]:
        if len(self.points) >= 2:
            return list(self.points)
        return [self.start, self.end]

    @property
    def length(self) -> float:
        pts = self.path
        return sum(math.dist(a, b) for a, b in zip(pts[:-1], pts[1:]))

    @property
    def plan_length(self) -> float:
        pts = self.path
        return sum(math.hypot(b[0] - a[0], b[1] - a[1])
                   for a, b in zip(pts[:-1], pts[1:]))

    @property
    def direction(self) -> Tuple[float, float, float]:
        pts = self.path
        length = math.dist(pts[0], pts[-1])
        if length <= 1e-12:
            return (1.0, 0.0, 0.0)
        return ((pts[-1][0] - pts[0][0]) / length,
                (pts[-1][1] - pts[0][1]) / length,
                (pts[-1][2] - pts[0][2]) / length)

    @property
    def lateral_axis(self) -> Tuple[float, float, float]:
        """Unit horizontal vector 90 deg left of the lane direction."""
        dx, dy, _dz = self.direction
        length = math.hypot(dx, dy)
        if length <= 1e-12:
            return (0.0, 1.0, 0.0)
        return (-dy / length, dx / length, 0.0)

    def _vertex_frames(self) -> List[Tuple[Tuple[float, float, float],
                                           Tuple[float, float, float],
                                           Tuple[float, float, float]]]:
        """Return (T, N_lat, N_up) orthonormal 3D frames at every path vertex.

        ``T`` follows the 3D vertical/horizontal roadway alignment; ``N_lat`` lies
        horizontally 90 deg left of ``T`` (tilted by ``superelevation`` if set);
        ``N_up = T x N_lat`` is the local deck normal.
        """
        pts = self.path
        frames = []
        sup = float(self.superelevation or 0.0)
        cos_a = 1.0 / math.sqrt(1.0 + sup * sup) if abs(sup) > 1e-9 else 1.0
        sin_a = sup * cos_a
        for i in range(len(pts)):
            if i == 0:
                d = (pts[1][0] - pts[0][0], pts[1][1] - pts[0][1], pts[1][2] - pts[0][2])
            elif i == len(pts) - 1:
                d = (pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1], pts[-1][2] - pts[-2][2])
            else:
                d = (pts[i + 1][0] - pts[i - 1][0],
                     pts[i + 1][1] - pts[i - 1][1],
                     pts[i + 1][2] - pts[i - 1][2])
            t_vec = _norm3(d)
            plan = math.hypot(t_vec[0], t_vec[1])
            if plan <= 1e-12:
                n_horiz = (0.0, 1.0, 0.0)
            else:
                n_horiz = (-t_vec[1] / plan, t_vec[0] / plan, 0.0)
            n_up0 = _norm3(_cross3(t_vec, n_horiz))
            if abs(sup) > 1e-9:
                n_lat = _norm3((
                    n_horiz[0] * cos_a + n_up0[0] * sin_a,
                    n_horiz[1] * cos_a + n_up0[1] * sin_a,
                    n_horiz[2] * cos_a + n_up0[2] * sin_a,
                ))
                n_up = _norm3(_cross3(t_vec, n_lat))
            else:
                n_lat = n_horiz
                n_up = n_up0
            frames.append((t_vec, n_lat, n_up))
        return frames

    def _vertex_normals(self) -> List[Tuple[float, float, float]]:
        return [f[1] for f in self._vertex_frames()]

    def station_distances(self) -> List[float]:
        """Cumulative 3D arc-length stations (mm) along the reference path."""
        pts = self.path
        out = [0.0]
        total = 0.0
        for a, b in zip(pts[:-1], pts[1:]):
            total += math.dist(a, b)
            out.append(total)
        return out

    def sample_at_station(self, s_mm: float
                          ) -> Tuple[Tuple[float, float, float],
                                     Tuple[float, float, float],
                                     Tuple[float, float, float],
                                     Tuple[float, float, float]]:
        """Interpolate ``(point_xyz, T, N_lat, N_up)`` at 3D arc length ``s_mm``."""
        pts = self.path
        dists = self.station_distances()
        frames = self._vertex_frames()
        if not pts:
            return ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
        if s_mm <= 0.0 or dists[-1] <= 1e-12:
            return (pts[0], *frames[0])
        if s_mm >= dists[-1]:
            return (pts[-1], *frames[-1])
        for i in range(len(dists) - 1):
            if dists[i] <= s_mm <= dists[i + 1]:
                seg = max(dists[i + 1] - dists[i], 1e-12)
                u = (s_mm - dists[i]) / seg
                a, b = pts[i], pts[i + 1]
                pt = (a[0] + (b[0] - a[0]) * u,
                      a[1] + (b[1] - a[1]) * u,
                      a[2] + (b[2] - a[2]) * u)
                t_vec = _norm3((b[0] - a[0], b[1] - a[1], b[2] - a[2]))
                plan = math.hypot(t_vec[0], t_vec[1])
                n_h = (0.0, 1.0, 0.0) if plan <= 1e-12 else (-t_vec[1] / plan, t_vec[0] / plan, 0.0)
                n_up0 = _norm3(_cross3(t_vec, n_h))
                sup = float(self.superelevation or 0.0)
                if abs(sup) > 1e-9:
                    ca = 1.0 / math.sqrt(1.0 + sup * sup)
                    sa = sup * ca
                    n_lat = _norm3((n_h[0] * ca + n_up0[0] * sa,
                                    n_h[1] * ca + n_up0[1] * sa,
                                    n_h[2] * ca + n_up0[2] * sa))
                    n_up = _norm3(_cross3(t_vec, n_lat))
                else:
                    n_lat, n_up = n_h, n_up0
                return (pt, t_vec, n_lat, n_up)
        return (pts[-1], *frames[-1])

    def point_at_station(self, s_mm: float, lateral: Optional[float] = None,
                         lift_mm: float = 0.0) -> Tuple[float, float, float]:
        shift = self.offset if lateral is None else float(lateral)
        pt, _t, n_lat, n_up = self.sample_at_station(s_mm)
        return (pt[0] + n_lat[0] * shift + n_up[0] * lift_mm,
                pt[1] + n_lat[1] * shift + n_up[1] * lift_mm,
                pt[2] + n_lat[2] * shift + n_up[2] * lift_mm)

    def shifted_points(self, lateral: Optional[float] = None,
                       lift_mm: float = 0.0) -> List[Tuple[float, float, float]]:
        shift = self.offset if lateral is None else float(lateral)
        pts = self.path
        frames = self._vertex_frames()
        return [(p[0] + n_lat[0] * shift + n_up[0] * lift_mm,
                 p[1] + n_lat[1] * shift + n_up[1] * lift_mm,
                 p[2] + n_lat[2] * shift + n_up[2] * lift_mm)
                for p, (_t, n_lat, n_up) in zip(pts, frames)]

    def shifted_point(self, point: Tuple[float, float, float],
                      lateral: float) -> Tuple[float, float, float]:
        ax, ay, az = self.lateral_axis
        return (point[0] + ax * lateral, point[1] + ay * lateral, point[2] + az * lateral)

    @property
    def shifted_start(self) -> Tuple[float, float, float]:
        return self.shifted_points()[0]

    @property
    def shifted_end(self) -> Tuple[float, float, float]:
        return self.shifted_points()[-1]

    def wheel_paths(self, gauge: Optional[float] = None, lift_mm: float = 0.0):
        g = self.wheel_spacing if gauge is None else float(gauge)
        half = max(g, 0.0) / 2.0
        return (self.shifted_points(self.offset + half, lift_mm=lift_mm),
                self.shifted_points(self.offset - half, lift_mm=lift_mm))

    def ribbon_edges(self, width: Optional[float] = None, lift_mm: float = 0.0):
        w = (self.width if self.width > 1e-6 else 3000.0) if width is None else float(width)
        half = max(w, 0.0) / 2.0
        return (self.shifted_points(self.offset + half, lift_mm=lift_mm),
                self.shifted_points(self.offset - half, lift_mm=lift_mm))

    def wheel_lines(self, gauge: Optional[float] = None) -> Tuple[
            Tuple[Tuple[float, float, float], Tuple[float, float, float]],
            Tuple[Tuple[float, float, float], Tuple[float, float, float]]]:
        left, right = self.wheel_paths(gauge)
        return (left[0], left[-1]), (right[0], right[-1])

    def to_dict(self) -> dict:
        return {
            "tag": self.tag,
            "name": self.name,
            "start": [float(v) for v in self.start],
            "end": [float(v) for v in self.end],
            "offset": float(self.offset),
            "width": float(self.width),
            "points": [[float(v) for v in p] for p in self.points],
            "element_tags": [int(t) for t in self.element_tags],
            "wheel_spacing": float(self.wheel_spacing),
            "direction_mode": str(self.direction_mode),
            "distribution_mode": str(self.distribution_mode),
            "distribution_elements": [int(t) for t in self.distribution_elements],
            "superelevation": float(self.superelevation),
        }

    @staticmethod
    def from_dict(d: dict) -> "Lane":
        start = d.get("start", [0.0, 0.0, 0.0])
        end = d.get("end", [0.0, 0.0, 0.0])
        points = [tuple(float(v) for v in p) for p in d.get("points", [])]
        if len(points) >= 2:
            start, end = points[0], points[-1]
        d_mode = str(d.get("direction_mode", "both"))
        if d_mode not in LANE_DIRECTIONS:
            d_mode = "both"
        dist_mode = str(d.get("distribution_mode", "auto"))
        if dist_mode not in LANE_DISTRIBUTION_MODES:
            dist_mode = "auto"
        return Lane(
            int(d["tag"]),
            str(d.get("name", "Lane")),
            (float(start[0]), float(start[1]), float(start[2])),
            (float(end[0]), float(end[1]), float(end[2])),
            _f(d.get("offset")),
            _f(d.get("width", 3000.0)),
            points,
            [int(t) for t in d.get("element_tags", [])],
            _f(d.get("wheel_spacing", 1800.0), 1800.0),
            d_mode,
            dist_mode,
            [int(t) for t in d.get("distribution_elements", [])],
            _f(d.get("superelevation", 0.0)),
        )


MATERIAL_KINDS = ("Elastic", "ElasticPP", "Steel02", "Concrete02", "Timber")
MATERIAL_CATEGORIES = ("Steel", "Concrete", "Aluminum", "Timber", "Rebar", "Custom")
CATEGORY_OPENSEES_KINDS: Dict[str, Tuple[str, ...]] = {
    "Steel": ("Elastic", "ElasticPP", "Steel02"),
    "Concrete": ("Elastic", "Concrete02"),
    "Aluminum": ("Elastic", "ElasticPP", "Steel02"),
    "Timber": ("Timber",),
    "Rebar": ("Steel02", "ElasticPP", "Elastic"),
    "Custom": ("Elastic", "ElasticPP", "Steel02"),
}


@dataclass
class Vehicle:
    """Saved moving-load vehicle definition (CSA S6 CL-625, BCL-625, CL-800, or Custom)."""

    tag: int
    name: str = "CL-625"
    model: str = "CL-625"
    axles: List[Tuple[float, float]] = field(default_factory=list)
    bcl_subdivision: float = 1.0
    wheel_gauge: float = 1800.0       # mm, transverse centre-to-centre wheel spacing
    clearance_width: float = 3000.0   # mm, CSA S6-19 Fig. 3.2 clearance envelope
    lane_udl: float = 9.0             # kN/m, accompanying uniform lane load
    lane_truck_factor: float = 0.80   # fraction of truck axles in lane load (0.80 CL-W)
    variable_axle: Optional[int] = None   # 0-based axle index with variable spacing
    variable_min: float = 6.6         # m
    variable_max: float = 18.0        # m

    def to_dict(self) -> dict:
        return {
            "tag": self.tag,
            "name": self.name,
            "model": self.model,
            "axles": [[float(a), float(s)] for a, s in self.axles],
            "bcl_subdivision": float(self.bcl_subdivision),
            "wheel_gauge": float(self.wheel_gauge),
            "clearance_width": float(self.clearance_width),
            "lane_udl": float(self.lane_udl),
            "lane_truck_factor": float(self.lane_truck_factor),
            "variable_axle": None if self.variable_axle is None else int(self.variable_axle),
            "variable_min": float(self.variable_min),
            "variable_max": float(self.variable_max),
        }

    @staticmethod
    def from_dict(d: dict) -> "Vehicle":
        model = str(d.get("model", "CL-625"))
        va = d.get("variable_axle")
        if va is None and model == "BCL-625":
            va = 2
        return Vehicle(
            int(d["tag"]),
            str(d.get("name", "Vehicle")),
            model,
            [(float(a), float(s)) for a, s in d.get("axles", [])],
            _f(d.get("bcl_subdivision", 1.0), 1.0),
            _f(d.get("wheel_gauge", 1800.0), 1800.0),
            _f(d.get("clearance_width", 3000.0), 3000.0),
            _f(d.get("lane_udl", 9.0), 9.0),
            _f(d.get("lane_truck_factor", 0.80), 0.80),
            None if va is None else int(va),
            _f(d.get("variable_min", 6.6), 6.6),
            _f(d.get("variable_max", 18.0), 18.0),
        )


@dataclass
class LiveLoadSubCase:
    """One sub-load case combining a vehicle class with one or more traffic lanes."""

    vehicle_tag: int = 1
    lane_tags: List[int] = field(default_factory=list)
    scale_factor: float = 1.0
    min_loaded: int = 1
    max_loaded: int = 1

    def to_dict(self) -> dict:
        return {
            "vehicle_tag": int(self.vehicle_tag),
            "lane_tags": [int(t) for t in self.lane_tags],
            "scale_factor": float(self.scale_factor),
            "min_loaded": int(self.min_loaded),
            "max_loaded": int(self.max_loaded),
        }

    @staticmethod
    def from_dict(d: dict) -> "LiveLoadSubCase":
        return LiveLoadSubCase(
            int(d.get("vehicle_tag", 1) or 1),
            [int(t) for t in d.get("lane_tags", [])],
            _f(d.get("scale_factor", 1.0), 1.0),
            max(0, int(d.get("min_loaded", 1) or 0)),
            max(1, int(d.get("max_loaded", 1) or 1)),
        )


@dataclass
class LiveLoadCase:
    """Named moving-load case combining vehicles, traffic lanes, DLA, and MPF."""

    name: str
    vehicle_tag: int = 0
    lane_tag: int = 0
    lane_udl: float = 9.0
    dla_override: Optional[float] = None
    dla_multiplier: float = 1.0
    subcases: List[LiveLoadSubCase] = field(default_factory=list)
    mpf_table: List[float] = field(default_factory=lambda: list(CSA_S6_19_MPF))
    load_mode: str = "envelope"          # truck | lane | envelope
    scale_factor: float = 1.0
    solver_mode: str = "auto"            # auto | 3d_opensees | 1d_beam
    sweep_increment: float = 0.25        # m
    wood_dla_reduction: bool = False     # CSA S6-19 Cl. 3.8.4.5.4 (0.70x)

    def effective_subcases(self) -> List[LiveLoadSubCase]:
        if self.subcases:
            return list(self.subcases)
        if self.vehicle_tag > 0 and self.lane_tag > 0:
            return [LiveLoadSubCase(self.vehicle_tag, [self.lane_tag], self.scale_factor, 1, 1)]
        return []

    def mpf_for(self, n_lanes: int) -> float:
        if n_lanes <= 0:
            return 0.0
        table = self.mpf_table or list(CSA_S6_19_MPF)
        idx = min(n_lanes - 1, len(table) - 1)
        return float(table[idx])

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "vehicle_tag": int(self.vehicle_tag),
            "lane_tag": int(self.lane_tag),
            "lane_udl": float(self.lane_udl),
            "dla_override": (None if self.dla_override is None
                             else float(self.dla_override)),
            "dla_multiplier": float(self.dla_multiplier),
            "subcases": [sc.to_dict() for sc in self.subcases],
            "mpf_table": [float(v) for v in self.mpf_table],
            "load_mode": str(self.load_mode),
            "scale_factor": float(self.scale_factor),
            "solver_mode": str(self.solver_mode),
            "sweep_increment": float(self.sweep_increment),
            "wood_dla_reduction": bool(self.wood_dla_reduction),
        }

    @staticmethod
    def from_dict(d: dict) -> "LiveLoadCase":
        override = d.get("dla_override")
        mpf = d.get("mpf_table")
        subcases = [LiveLoadSubCase.from_dict(sc) for sc in d.get("subcases", [])]
        return LiveLoadCase(
            str(d.get("name", "LL")),
            int(d.get("vehicle_tag", 0) or 0),
            int(d.get("lane_tag", 0) or 0),
            _f(d.get("lane_udl", 9.0), 9.0),
            None if override is None else _f(override),
            _f(d.get("dla_multiplier", 1.0), 1.0),
            subcases,
            [_f(v, 1.0) for v in mpf] if mpf else list(CSA_S6_19_MPF),
            str(d.get("load_mode", "envelope")),
            _f(d.get("scale_factor", 1.0), 1.0),
            str(d.get("solver_mode", "auto")),
            _f(d.get("sweep_increment", 0.25), 0.25),
            bool(d.get("wood_dla_reduction", False)),
        )


def default_vehicles() -> Dict[int, Vehicle]:
    return {
        1: Vehicle(1, "CL-625", "CL-625", [
            (50.0, 3.6), (125.0, 1.2), (125.0, 6.6),
            (175.0, 6.6), (150.0, 0.0)],
            1.0, 1800.0, 3000.0, 9.0, 0.80, None, 6.6, 6.6),
        2: Vehicle(2, "BCL-625", "BCL-625", [
            (50.0, 3.6), (140.0, 1.2), (140.0, 6.6),
            (175.0, 6.6), (120.0, 0.0)],
            1.0, 1800.0, 3000.0, 9.0, 0.80, 2, 6.6, 18.0),
        3: Vehicle(3, "CL-800", "CL-800", [
            (64.0, 3.6), (160.0, 1.2), (160.0, 6.6),
            (224.0, 6.6), (192.0, 0.0)],
            1.0, 1800.0, 3000.0, 9.0, 0.80, None, 6.6, 6.6),
    }




@dataclass
class Material:
    tag: int
    name: str = "Steel"
    kind: str = "Elastic"
    E: float = 200.0          # kN/mm^2
    nu: float = 0.3
    rho: float = 7.85e-9      # tonne/mm^3
    fy: float = 0.350         # kN/mm^2
    b: float = 0.01
    fc: float = 0.035         # kN/mm^2
    epsc0: float = -0.002
    fpcu: float = -0.007
    epsU: float = -0.0035
    timber_type: str = "Sawn Lumber"
    timber_category: str = "Beam and Stringer"
    timber_species: str = "Douglas Fir-Larch"
    timber_grade: str = "No. 1"
    fb: float = 0.0158        # kN/mm^2 (15.8 MPa)
    fb_neg: float = 0.0158    # kN/mm^2
    fv: float = 0.0015        # kN/mm^2
    fc_par: float = 0.0110    # kN/mm^2
    fcp: float = 0.0070       # kN/mm^2
    ft_par: float = 0.0070    # kN/mm^2
    ftn: float = 0.0070       # kN/mm^2
    E05: float = 8.0          # kN/mm^2
    category: str = ""        # "Steel" | "Concrete" | "Aluminum" | "Timber" | "Rebar"
    fu: float = 0.480         # kN/mm^2 (ultimate tensile strength)
    ft: float = 0.00237       # kN/mm^2 (concrete tensile/cracking strength fcr)
    eps_su: float = 0.10      # ultimate strain (Rebar)
    alloy: str = "6061-T6 (Extrusion)"
    fwy: float = 0.105        # kN/mm^2 (Aluminum welded HAZ yield)
    fwu: float = 0.165        # kN/mm^2 (Aluminum welded HAZ ultimate)
    heat_treated: bool = True

    def effective_category(self) -> str:
        if self.category in MATERIAL_CATEGORIES:
            return self.category
        nm = (self.name or "").lower()
        if self.kind == "Timber" or any(
            k in nm for k in ("timber", "wood", "glulam", "lumber", "d.fir", "spruce")
        ):
            return "Timber"
        if self.kind == "Concrete02" or any(
            k in nm for k in ("conc", "c25", "c30", "c35", "c40", "c45", "c50")
        ):
            return "Concrete"
        if any(k in nm for k in ("rebar", "reinforc", "400w", "400r", "500w")):
            return "Rebar"
        if any(k in nm for k in ("alumin", "6061", "6063", "6082", "5083", "5086", "5052", "5456")):
            return "Aluminum"
        if 15.0 <= self.E <= 55.0:
            return "Concrete"
        if 55.0 < self.E <= 85.0:
            return "Aluminum"
        return "Steel"

    @property
    def G(self) -> float:
        if self.kind == "Timber" or self.effective_category() == "Timber":
            return 0.065 * self.E
        return self.E / (2.0 * (1.0 + self.nu))

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @staticmethod
    def from_dict(d: dict) -> "Material":
        m = Material(int(d["tag"]))
        for k, v in d.items():
            if hasattr(m, k) and k != "tag":
                setattr(m, k, v)
        return m


def apply_material_template(m: Material, category: str,
                            rename: bool = False) -> Material:
    """Populate *m* in base units (kN, mm, tonne) with defaults for *category*."""
    cat = category if category in MATERIAL_CATEGORIES else "Steel"
    m.category = cat
    if cat == "Steel":
        if rename:
            m.name = "Steel 350W"
        m.kind = "Elastic"
        m.E = 200.0
        m.nu = 0.30
        m.rho = 7.85e-9
        m.fy = 0.350
        m.fu = 0.480
        m.b = 0.01
    elif cat == "Concrete":
        fc_mpa = 35.0
        if rename:
            m.name = "Concrete 35 MPa"
        m.kind = "Concrete02"
        m.fc = fc_mpa * 1e-3
        m.E = 4500.0 * math.sqrt(fc_mpa) * 1e-3  # CSA S6-19 Cl. 8.4.1.7 (~26.62 GPa)
        m.nu = 0.20
        m.rho = 2.40e-9
        m.ft = 0.4 * math.sqrt(fc_mpa) * 1e-3    # CSA S6-19 Cl. 8.4.1.8.1 (~2.37 MPa)
        m.epsc0 = -0.002
        m.fpcu = -0.2 * fc_mpa * 1e-3
        m.epsU = -0.0035
    elif cat == "Aluminum":
        if rename:
            m.name = "Aluminum 6061-T6"
        m.kind = "Elastic"
        m.alloy = "6061-T6 (Extrusion)"
        m.E = 70.0
        m.nu = 0.33
        m.rho = 2.70e-9
        m.fy = 0.240
        m.fu = 0.260
        m.fwy = 0.105
        m.fwu = 0.165
        m.heat_treated = True
        m.b = 0.01
    elif cat == "Timber":
        if rename:
            m.name = "Timber D.Fir-L No. 1"
        m.kind = "Timber"
        try:
            from .timber_design import apply_timber_spec_to_material, lookup_timber_spec
            spec = lookup_timber_spec("Sawn Lumber", "Beam and Stringer",
                                      "Douglas Fir-Larch", "No. 1")
            if spec is not None:
                apply_timber_spec_to_material(m, spec)
                m.category = "Timber"
                return m
        except Exception:
            pass
        m.E = 12.0
        m.E05 = 8.0
        m.nu = 0.30
        m.rho = 5.5e-10
    elif cat == "Rebar":
        if rename:
            m.name = "Rebar 400W"
        m.kind = "Steel02"
        m.E = 200.0
        m.nu = 0.30
        m.rho = 7.85e-9
        m.fy = 0.400
        m.fu = 0.540
        m.b = 0.01
        m.eps_su = 0.10
    elif cat == "Custom":
        if rename:
            m.name = f"Custom Material {m.tag}"
        m.kind = "Elastic"
        m.E = 200.0
        m.nu = 0.30
        m.rho = 7.85e-9
        m.fy = 0.350
        m.fu = 0.480
        m.b = 0.01
    return m


def create_material_template(tag: int, category: str,
                             name: Optional[str] = None) -> Material:
    """Create a new Material initialized from a standard template."""
    m = Material(tag)
    apply_material_template(m, category, rename=True)
    if name:
        m.name = name
    return m


SECTION_SHAPES = ("Rectangle", "Circle", "Hexagon", "Octagon", "Box", "Pipe",
                  "HollowDodecagon", "I-Shape", "L-Shape", "T-Shape", "User")

SHAPE_LABELS = {
    "Rectangle": "Solid rectangle",
    "Circle": "Solid circle",
    "Hexagon": "Solid hexagon",
    "Octagon": "Solid octagon",
    "Box": "Rectangular hollow",
    "Pipe": "Circular hollow / pipe",
    "HollowDodecagon": "Hollow dodecagon (12-sided, across-flats)",
    "I-Shape": "I / H section",
    "L-Shape": "Angle (L)",
    "T-Shape": "Tee (T)",
    "User": "User-defined properties",
}


@dataclass
class Section:
    tag: int
    name: str = "Section"
    shape: str = "Rectangle"
    b: float = 300.0      # width, local y
    h: float = 600.0      # depth, local z
    d: float = 400.0      # diameter
    t: float = 12.0       # wall / flange thickness
    tw: float = 10.0      # web thickness
    tf: float = 15.0      # flange thickness
    A: float = 0.0
    Iy: float = 0.0
    Iz: float = 0.0
    J: float = 0.0
    catalog: str = "Custom"
    designation: str = ""
    family: str = ""
    cy: float = 0.0
    cz: float = 0.0
    outline_outer: List[List[float]] = field(default_factory=list)
    outline_inner: List[List[float]] = field(default_factory=list)

    @property
    def is_standard(self) -> bool:
        return bool(self.designation) and self.catalog not in ("", "Custom")

    @property
    def mass_per_length(self) -> float:
        """Approximate steel mass in kg/m (rho = 7.85 t/m3)."""
        return self.A * 7.85e-3

    # ------------------------------------------------------------------ #
    def compute(self) -> None:
        b, h, d, t, tw, tf = self.b, self.h, self.d, self.t, self.tw, self.tf
        self.cy = self.cz = 0.0
        if self.shape == "Rectangle":
            self.A = b * h
            self.Iy = b * h ** 3 / 12.0
            self.Iz = h * b ** 3 / 12.0
            self.J = _rect_torsion(max(b, h), min(b, h))
        elif self.shape == "Circle":
            self.A = math.pi * d ** 2 / 4.0
            self.Iy = self.Iz = math.pi * d ** 4 / 64.0
            self.J = math.pi * d ** 4 / 32.0
        elif self.shape == "Pipe":
            di = max(d - 2 * t, 1e-6)
            self.A = math.pi * (d ** 2 - di ** 2) / 4.0
            self.Iy = self.Iz = math.pi * (d ** 4 - di ** 4) / 64.0
            self.J = 2.0 * self.Iy
        elif self.shape == "HollowDodecagon":
            n = 12
            d_af = max(d, 1e-6)
            t_eff = min(max(t, 1e-6), 0.499 * d_af)
            di_af = max(d_af - 2.0 * t_eff, 0.0)
            cos_p = math.cos(math.pi / n)
            ro = d_af / (2.0 * cos_p)
            ri = di_af / (2.0 * cos_p)
            sin_2p = math.sin(2.0 * math.pi / n)
            cos_2p = math.cos(2.0 * math.pi / n)
            k_a = 0.5 * n * sin_2p
            k_i = (n / 24.0) * sin_2p * (2.0 + cos_2p)
            self.A = k_a * (ro ** 2 - ri ** 2)
            self.Iy = self.Iz = k_i * (ro ** 4 - ri ** 4)
            d_mean = max(d_af - t_eff, 1e-6)
            self.J = n * math.tan(math.pi / n) * (d_mean ** 3) * t_eff / 4.0
        elif self.shape == "Hexagon" or self.shape == "Octagon":
            n = 6 if self.shape == "Hexagon" else 8
            pts = _regular_polygon(n, max(d, 1e-6))
            area, cy, cz, iy, iz = _polygon_props(pts)
            self.A, self.cy, self.cz = area, cy, cz
            self.Iy, self.Iz = iy, iz
            self.J = 0.75 * (iy + iz)
        elif self.shape == "Box":
            bi = max(b - 2 * t, 1e-6)
            hi = max(h - 2 * t, 1e-6)
            self.A = b * h - bi * hi
            self.Iy = (b * h ** 3 - bi * hi ** 3) / 12.0
            self.Iz = (h * b ** 3 - hi * bi ** 3) / 12.0
            self.J = _rect_torsion(max(b, h), min(b, h)) - _rect_torsion(max(bi, hi), min(bi, hi))
        elif self.shape == "I-Shape":
            hw = max(h - 2 * tf, 1e-6)
            self.A = 2 * b * tf + hw * tw
            self.Iy = (b * h ** 3 - (b - tw) * hw ** 3) / 12.0
            self.Iz = (2 * tf * b ** 3 + hw * tw ** 3) / 12.0
            self.J = (2 * b * tf ** 3 + hw * tw ** 3) / 3.0
        elif self.shape == "L-Shape":
            leg_b = max(b, t)
            leg_h = max(h, t)
            pts = [(0.0, 0.0), (leg_b, 0.0), (leg_b, t),
                   (t, t), (t, leg_h), (0.0, leg_h)]
            area, cy, cz, iy, iz = _polygon_props(pts)
            self.A, self.cy, self.cz = area, cy, cz
            self.Iy, self.Iz = iy, iz
            self.J = (_rect_torsion(max(leg_b, t), min(leg_b, t)) +
                      _rect_torsion(max(leg_h - t, t), min(leg_h - t, t)))
        elif self.shape == "T-Shape":
            flange_t = min(max(tf, 1e-6), h)
            web_t = min(max(tw, 1e-6), b)
            web_h = max(h - flange_t, 1e-6)
            pts = [(-web_t / 2, 0.0), (web_t / 2, 0.0),
                   (web_t / 2, web_h), (b / 2, web_h),
                   (b / 2, h), (-b / 2, h),
                   (-b / 2, web_h), (-web_t / 2, web_h)]
            area, cy, cz, iy, iz = _polygon_props(pts)
            self.A, self.cy, self.cz = area, cy, cz
            self.Iy, self.Iz = iy, iz
            self.J = (_rect_torsion(max(b, flange_t), min(b, flange_t)) +
                      _rect_torsion(max(web_h, web_t), min(web_h, web_t)))
        # "User" keeps the values entered by the user

    def outline(self):
        """Return (outer, inner) section outlines in local (y, z) mm."""
        b, h, d, t, tw, tf = self.b, self.h, self.d, self.t, self.tw, self.tf
        if self.shape == "Circle":
            return [_regular_polygon(24, max(d, 1.0)), None]
        if self.shape == "Pipe":
            ro = max(d / 2.0, 0.5)
            ri = max(ro - t, 0.0)
            inner = (_regular_polygon(24, 2.0 * ri) if ri > 0.5 else None)
            return [_regular_polygon(24, max(d, 1.0)), inner]
        if self.shape == "HollowDodecagon":
            cos_p = math.cos(math.pi / 12.0)
            d_out = max(d, 1.0) / cos_p
            d_in = max(d - 2.0 * t, 0.0) / cos_p
            inner = _regular_polygon(12, d_in) if d_in > 1.0 else None
            return [_regular_polygon(12, d_out), inner]
        if self.shape == "Hexagon":
            return [_regular_polygon(6, max(d, 1.0)), None]
        if self.shape == "Octagon":
            return [_regular_polygon(8, max(d, 1.0)), None]
        if self.shape == "I-Shape":
            tw = min(max(tw, 1.0), b)
            tf = min(max(tf, 1.0), 0.49 * h)
            outer = [(-b / 2, h / 2), (b / 2, h / 2), (b / 2, h / 2 - tf),
                     (tw / 2, h / 2 - tf), (tw / 2, -h / 2 + tf), (b / 2, -h / 2 + tf),
                     (b / 2, -h / 2), (-b / 2, -h / 2), (-b / 2, -h / 2 + tf),
                     (-tw / 2, -h / 2 + tf), (-tw / 2, h / 2 - tf), (-b / 2, h / 2 - tf)]
            return [outer, None]
        if self.shape == "Box":
            outer = [(-b / 2, -h / 2), (b / 2, -h / 2), (b / 2, h / 2), (-b / 2, h / 2)]
            bi, hi = b - 2 * t, h - 2 * t
            inner = ([(-bi / 2, -hi / 2), (bi / 2, -hi / 2),
                      (bi / 2, hi / 2), (-bi / 2, hi / 2)] if bi > 1 and hi > 1 else None)
            return [outer, inner]
        if self.shape == "L-Shape":
            leg_b = max(b, t)
            leg_h = max(h, t)
            pts = [(0.0, 0.0), (leg_b, 0.0), (leg_b, t),
                   (t, t), (t, leg_h), (0.0, leg_h)]
            return [[(y - self.cy, z - self.cz) for y, z in pts], None]
        if self.shape == "T-Shape":
            flange_t = min(max(tf, 1e-6), h)
            web_t = min(max(tw, 1e-6), b)
            web_h = max(h - flange_t, 1e-6)
            pts = [(-web_t / 2, 0.0), (web_t / 2, 0.0),
                   (web_t / 2, web_h), (b / 2, web_h),
                   (b / 2, h), (-b / 2, h),
                   (-b / 2, web_h), (-web_t / 2, web_h)]
            return [[(y - self.cy, z - self.cz) for y, z in pts], None]
        if self.shape == "User" and self.A > 0:
            if len(self.outline_outer) >= 3:
                outer = [(float(pt[0]), float(pt[1])) for pt in self.outline_outer]
                inner = ([(float(pt[0]), float(pt[1])) for pt in self.outline_inner]
                         if len(self.outline_inner) >= 3 else None)
                return [outer, inner]
            side = math.sqrt(self.A)
            b = h = max(side, 1.0)
        return [[(-b / 2, -h / 2), (b / 2, -h / 2),
                 (b / 2, h / 2), (-b / 2, h / 2)], None]

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @staticmethod
    def from_dict(d: dict) -> "Section":
        s = Section(int(d["tag"]))
        for k, v in d.items():
            if hasattr(s, k) and k != "tag":
                setattr(s, k, v)
        return s


def _regular_polygon(n: int, diameter: float,
                     rotation: Optional[float] = None) -> List[Tuple[float, float]]:
    """Vertices of a regular polygon centred on the origin."""
    radius = max(diameter, 1e-9) / 2.0
    start = math.pi / n if rotation is None else rotation
    return [(radius * math.cos(start + i * 2.0 * math.pi / n),
             radius * math.sin(start + i * 2.0 * math.pi / n))
            for i in range(n)]


def _polygon_props(points: List[Tuple[float, float]]):
    """Area, centroid and centroidal second moments of a polygon.

    ``points`` are (y, z) pairs.  Returns (A, cy, cz, Iy, Iz), where Iy is
    the integral of z^2 and Iz the integral of y^2 over the area.
    """
    if len(points) < 3:
        return 0.0, 0.0, 0.0, 0.0, 0.0
    a2 = cy = cz = iy0 = iz0 = 0.0
    for (y0, z0), (y1, z1) in zip(points, points[1:] + points[:1]):
        cross = y0 * z1 - y1 * z0
        a2 += cross
        cy += (y0 + y1) * cross
        cz += (z0 + z1) * cross
        iy0 += (z0 * z0 + z0 * z1 + z1 * z1) * cross
        iz0 += (y0 * y0 + y0 * y1 + y1 * y1) * cross
    area = 0.5 * a2
    if abs(area) < 1e-12:
        return 0.0, 0.0, 0.0, 0.0, 0.0
    cy /= 6.0 * area
    cz /= 6.0 * area
    iy = iy0 / 12.0 - area * cz * cz
    iz = iz0 / 12.0 - area * cy * cy
    return abs(area), cy, cz, abs(iy), abs(iz)


def _rect_torsion(a: float, b: float) -> float:
    """Torsion constant of a solid rectangle (a >= b)."""
    if a <= 0 or b <= 0:
        return 0.0
    r = b / a
    return a * b ** 3 * (1.0 / 3.0 - 0.21 * r * (1.0 - r ** 4 / 12.0))


SHELL_QUAD_TYPES = ("ShellMITC4", "ShellDKGQ", "ShellNLDKGQ")
SHELL_TRI_TYPES = ("ShellDKGT", "ShellNLDKGT")
SHELL_TYPES = SHELL_QUAD_TYPES + SHELL_TRI_TYPES
SHELL_LABELS = {
    "ShellMITC4": "4-node MITC4 (ShellMITC4)",
    "ShellDKGQ": "4-node DKGQ (ShellDKGQ)",
    "ShellNLDKGQ": "4-node Nonlinear DKGQ (ShellNLDKGQ)",
    "ShellDKGT": "3-node DKGT (ShellDKGT)",
    "ShellNLDKGT": "3-node Nonlinear DKGT (ShellNLDKGT)",
}
BRICK_KINDS = ("brick", "bbar_brick", "ssp_brick")
TET_KINDS = ("tet",)
SOLID_KINDS = BRICK_KINDS + TET_KINDS
SOLID_OPENSEES = {
    "brick": "stdBrick",
    "bbar_brick": "bbarBrick",
    "ssp_brick": "SSPbrick",
    "tet": "FourNodeTetrahedron",
}
SOLID_LABELS = {
    "brick": "3D Brick (stdBrick)",
    "bbar_brick": "3D Brick (bbarBrick)",
    "ssp_brick": "3D Brick (SSPbrick)",
    "tet": "3D Tetrahedron (FourNodeTetrahedron)",
}
ELEMENT_KINDS = ("beam", "truss", "cable", "shell",
                 "force_beam", "disp_beam", "bearing", "isolator", "damper",
                 *SOLID_KINDS)
DEVICE_KINDS = ("bearing", "isolator", "damper")


def flip_solid_nodes(kind: str, nodes: List[int]) -> List[int]:
    """Reverse orientation of a brick or tetrahedron (e.g. on mirror)."""
    if kind in BRICK_KINDS and len(nodes) == 8:
        return [nodes[0], nodes[3], nodes[2], nodes[1],
                nodes[4], nodes[7], nodes[6], nodes[5]]
    if kind in TET_KINDS and len(nodes) == 4:
        return [nodes[0], nodes[2], nodes[1], nodes[3]]
    return list(nodes)


def _signed_tet_volume(p0: Tuple[float, float, float],
                       p1: Tuple[float, float, float],
                       p2: Tuple[float, float, float],
                       p3: Tuple[float, float, float]) -> float:
    ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    cx, cy, cz = p3[0] - p0[0], p3[1] - p0[1], p3[2] - p0[2]
    cross_x = by * cz - bz * cy
    cross_y = bz * cx - bx * cz
    cross_z = bx * cy - by * cx
    return (ax * cross_x + ay * cross_y + az * cross_z) / 6.0


@dataclass
class Element:
    tag: int
    kind: str = "beam"
    nodes: List[int] = field(default_factory=list)
    mat: int = 1
    sec: int = 1
    vecxz: Optional[List[float]] = None   # None = automatic local z axis
    thickness: float = 100.0
    group: str = ""
    behavior: str = ""                    # "", tension, compression (truss)
    device: Dict = field(default_factory=dict)   # bearing/isolator/damper data
    integration: str = "Lobatto"          # force/disp beam integration
    integration_points: int = 5
    shell_type: str = "ShellMITC4"        # ShellMITC4|ShellDKGQ|ShellNLDKGQ|ShellDKGT|ShellNLDKGT

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @staticmethod
    def from_dict(d: dict) -> "Element":
        e = Element(int(d["tag"]))
        for k, v in d.items():
            if hasattr(e, k) and k != "tag":
                setattr(e, k, v)
        return e


@dataclass
class HingeDefinition:
    """A reusable OpenSees uniaxial material definition for a hinge."""

    tag: int
    name: str = "Hinge"
    material: str = "Steel01"
    family: str = "Steel"
    length_ratio: float = 0.10
    params: Dict[str, float] = field(default_factory=dict)
    curve: List[List[float]] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"tag": self.tag, "name": self.name, "material": self.material,
                "family": self.family, "length_ratio": self.length_ratio,
                "params": dict(self.params),
                "curve": [list(pt) for pt in self.curve]}

    @staticmethod
    def from_dict(d: dict) -> "HingeDefinition":
        # New format.
        if "material" in d:
            h = HingeDefinition(int(d["tag"]), str(d.get("name", "Hinge")),
                                str(d["material"]), str(d.get("family", "")),
                                _f(d.get("length_ratio", 0.10)))
            h.params = {str(k): _f(v) for k, v in (d.get("params") or {}).items()}
            h.curve = [[_f(pt[0]), _f(pt[1])] for pt in (d.get("curve") or [])
                       if isinstance(pt, (list, tuple)) and len(pt) >= 2]
            return h
        # Legacy GUI format (Bilinear/Trilinear/Takeda/Flag) -> OpenSees material.
        old = str(d.get("model", "Trilinear"))
        mapping = {"Bilinear": "Steel01", "Trilinear": "Hysteretic",
                   "Takeda": "Hysteretic", "Flag": "FlagShape"}
        material = mapping.get(old, "Hysteretic")
        params = {
            "fy": _f(d.get("fy", 0.235)),
            "b": _f(d.get("post_yield_ratio", 0.02)),
            "ductility": _f(d.get("ductility", 10.0)),
            "pinch": _f(d.get("pinching", 0.8)),
            "pinchX": _f(d.get("pinching", 0.8)),
            "pinchY": _f(d.get("pinching", 0.8)),
            "damage": _f(d.get("damage", 0.02)),
            "damage1": _f(d.get("damage", 0.02)),
            "damage2": 0.0,
            "beta": _f(d.get("beta", 0.4)),
        }
        if old == "Bilinear":
            params = {"fy": params["fy"], "b": params["b"]}
        elif old == "Flag":
            params = {"fy": params["fy"], "b": params["b"],
                      "beta": params["beta"]}
        return HingeDefinition(int(d["tag"]), str(d.get("name", "Hinge")),
                               material, "Steel" if material == "Steel01"
                               else "Hysteretic" if material == "Hysteretic"
                               else "Flag / Self-centering",
                               _f(d.get("length_ratio", 0.10)), params)


LOAD_DIRECTIONS = ("local-y", "local-z", "Global X", "Global Y", "Global Z")

SPRING_DOFS = ("UX", "UY", "UZ", "RX", "RY", "RZ")
SPRING_KINDS = ("linear", "multilinear", "py")


@dataclass
class SpringSupport:
    """A zeroLength point spring connecting a node to a fixed ground point."""

    tag: int
    node: int
    dof: int = 1                 # 1..6, global DOF of the zeroLength element
    kind: str = "linear"         # linear | multilinear | py
    k: float = 10.0              # linear stiffness (force/length or moment/rad)
    curve: List[List[float]] = field(
        default_factory=lambda: [[0.0, 0.0], [1.0, 10.0]])
    pult: float = 100.0          # PySimple1 ultimate force
    y50: float = 10.0            # PySimple1 displacement at 50% capacity
    cd: float = 0.5              # PySimple1 drag coefficient
    soil_type: int = 1           # PySimple1 soil type (1 sand, 2 clay)
    behavior: str = ""           # "", tension, compression
    note: str = ""

    def to_dict(self) -> dict:
        return {"tag": self.tag, "node": self.node, "dof": self.dof,
                "kind": self.kind, "k": self.k, "curve": [list(p) for p in self.curve],
                "pult": self.pult, "y50": self.y50, "cd": self.cd,
                "soil_type": self.soil_type, "behavior": self.behavior,
                "note": self.note}

    @staticmethod
    def from_dict(d: dict) -> "SpringSupport":
        s = SpringSupport(int(d.get("tag", 0)), int(d.get("node", 0)))
        for key, value in (d or {}).items():
            if key in ("tag", "node"):
                continue
            if key == "dof":
                s.dof = int(value)
            elif key == "soil_type":
                s.soil_type = int(value)
            elif key in ("k", "pult", "y50", "cd"):
                setattr(s, key, _f(value))
            elif key == "kind":
                s.kind = str(value)
            elif key == "note":
                s.note = str(value)
            elif key == "behavior":
                s.behavior = str(value)
            elif key == "curve":
                s.curve = [[_f(v) for v in pair] for pair in value]
        return s


CONSTRAINT_KINDS = ("rigid_beam", "rigid_bar", "equal_dof", "rigid_diaphragm")


@dataclass
class BoundaryConstraint:
    """A rigid link, equalDOF or rigid diaphragm between nodes."""

    tag: int
    kind: str = "rigid_beam"
    master: int = 0
    slaves: List[int] = field(default_factory=list)
    dofs: List[int] = field(default_factory=lambda: [1, 2, 3])
    perp: int = 3
    note: str = ""

    def to_dict(self) -> dict:
        return {"tag": self.tag, "kind": self.kind, "master": self.master,
                "slaves": list(self.slaves), "dofs": list(self.dofs),
                "perp": self.perp, "note": self.note}

    @staticmethod
    def from_dict(d: dict) -> "BoundaryConstraint":
        c = BoundaryConstraint(int(d.get("tag", 0)), str(d.get("kind", "rigid_beam")),
                               int(d.get("master", 0)))
        c.slaves = [int(v) for v in d.get("slaves", [])]
        c.dofs = [int(v) for v in d.get("dofs", [1, 2, 3])]
        c.perp = int(d.get("perp", 3))
        c.note = str(d.get("note", ""))
        return c

PUSHOVER_DEFAULTS = {
    "gravity_case": "",
    "lateral_case": "",
    "control_node": 0,
    "control_dof": 1,
    "target_displacement": 100.0,     # mm
    "steps": 20,
}


@dataclass
class GroundMotionRecord:
    """A ground-motion file in the project catalog."""

    tag: int = 0
    name: str = "Record"
    path: str = ""
    format: str = "auto"             # auto | at2 | two_column | single_column
    dt: float = 0.01
    npts: int = 0
    scale: float = 1.0
    note: str = ""

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @staticmethod
    def from_dict(d: dict) -> "GroundMotionRecord":
        rec = GroundMotionRecord()
        for key, value in (d or {}).items():
            if not hasattr(rec, key):
                continue
            if key in ("tag", "npts"):
                setattr(rec, key, int(value))
            elif key in ("name", "path", "format", "note"):
                setattr(rec, key, str(value))
            else:
                setattr(rec, key, _f(value))
        return rec


@dataclass
class TimeHistoryCase:
    """Settings for a uniform-excitation time-history analysis."""

    name: str = "TH1"
    source: str = "sine"             # sine | file | catalog
    path: str = ""
    format: str = "auto"             # auto | at2 | two_column | single_column
    record: int = 0                  # catalog record tag when source = catalog
    dt: float = 0.01                 # s
    n_steps: int = 1000              # 0 = use the full record
    direction: int = 1               # 1=X, 2=Y, 3=Z
    scale: float = 1.0               # applied to the record values (g)
    damping_ratio: float = 0.05
    damping_mode: int = 1
    gravity_case: str = ""
    sine_amplitude: float = 0.10     # g
    sine_period: float = 1.0         # s

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @staticmethod
    def from_dict(d: dict) -> "TimeHistoryCase":
        case = TimeHistoryCase()
        for key, value in (d or {}).items():
            if not hasattr(case, key):
                continue
            if key in ("n_steps", "direction", "damping_mode", "record"):
                setattr(case, key, int(value))
            elif key == "name" or key in ("source", "path", "format",
                                          "gravity_case"):
                setattr(case, key, str(value))
            else:
                setattr(case, key, _f(value))
        return case


DEFAULT_SPECTRUM_PERIODS = [0.0, 0.1, 0.3, 0.6, 1.0, 2.0, 3.0, 4.0]
DEFAULT_SPECTRUM_SA = [0.40, 0.80, 0.80, 0.80, 0.48, 0.24, 0.16, 0.12]


@dataclass
class ResponseSpectrumCase:
    """A user-defined acceleration response spectrum case."""

    name: str = "RS1"
    direction: int = 1               # 1=X, 2=Y, 3=Z
    damping_ratio: float = 0.05
    combination: str = "SRSS"        # SRSS | CQC
    n_modes: int = 12
    scale: float = 1.0
    record: int = 0                  # optional catalog record used to generate
    periods: List[float] = field(
        default_factory=lambda: list(DEFAULT_SPECTRUM_PERIODS))
    accelerations: List[float] = field(
        default_factory=lambda: list(DEFAULT_SPECTRUM_SA))

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "direction": self.direction,
            "damping_ratio": self.damping_ratio,
            "combination": self.combination,
            "n_modes": self.n_modes,
            "scale": self.scale,
            "record": self.record,
            "periods": list(self.periods),
            "accelerations": list(self.accelerations),
        }

    @staticmethod
    def from_dict(d: dict) -> "ResponseSpectrumCase":
        case = ResponseSpectrumCase()
        for key, value in (d or {}).items():
            if not hasattr(case, key):
                continue
            if key in ("direction", "n_modes", "record"):
                setattr(case, key, int(value))
            elif key in ("name", "combination"):
                setattr(case, key, str(value))
            elif key in ("periods", "accelerations"):
                setattr(case, key, [_f(v) for v in value])
            else:
                setattr(case, key, _f(value))
        return case


@dataclass
class LoadCase:
    name: str = "DL"
    kind: str = "Dead"
    note: str = ""

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @staticmethod
    def from_dict(d: dict) -> "LoadCase":
        return LoadCase(str(d.get("name", "DL")), str(d.get("kind", "Dead")), str(d.get("note", "")))


LOADCASE_KINDS = ("Dead", "Live", "Wind", "Seismic", "Snow", "Temperature", "Other")


@dataclass
class NodalLoad:
    tag: int
    node: int
    case: str
    values: List[float] = field(default_factory=lambda: [0.0] * 6)

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @staticmethod
    def from_dict(d: dict) -> "NodalLoad":
        return NodalLoad(int(d["tag"]), int(d["node"]), str(d["case"]),
                         [_f(v) for v in d.get("values", [0.0] * 6)])


@dataclass
class ElementLoad:
    tag: int
    elem: int
    case: str
    kind: str = "uniform"          # uniform | point
    direction: str = "local-z"
    value: float = 0.0             # kN/mm for uniform, kN for point
    value2: float = 0.0            # optional end value for trapezoidal
    position: float = 0.5          # point-load location, fraction of length
    trapezoid: bool = False

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @staticmethod
    def from_dict(d: dict) -> "ElementLoad":
        e = ElementLoad(int(d["tag"]), int(d["elem"]), str(d["case"]))
        for k, v in d.items():
            if hasattr(e, k) and k != "tag":
                setattr(e, k, v)
        return e


@dataclass
class LoadCombination:
    name: str = "COMB1"
    factors: List[Tuple[str, float]] = field(default_factory=list)
    kind: str = "Add"

    def to_dict(self) -> dict:
        return {"name": self.name, "kind": self.kind,
                "factors": [[c, f] for c, f in self.factors]}

    @staticmethod
    def from_dict(d: dict) -> "LoadCombination":
        return LoadCombination(str(d.get("name", "COMB1")),
                               [(str(c), _f(f)) for c, f in d.get("factors", [])],
                               str(d.get("kind", "Add")))


COMBINATION_KINDS = ("Add", "SRSS", "ABS", "Envelope")


# --------------------------------------------------------------------------- #
# project
# --------------------------------------------------------------------------- #
DEFAULT_SETTINGS = {
    "static_steps": 1.0,
    "modal_modes": 6,
    "mass_from_density": True,
    "eigen_solver": "fullGenLapack",
    "last_case": "DL",
    "last_combo": "",
    "deformed_scale": None,   # None = auto
    "force_unit": "kN",       # display only; model data is always kN-mm-t
    "length_unit": "m",
}


class Project:
    def __init__(self) -> None:
        self.nodes: Dict[int, Node] = {}
        self.elements: Dict[int, Element] = {}
        self.materials: Dict[int, Material] = {}
        self.sections: Dict[int, Section] = {}
        self.cases: Dict[str, LoadCase] = {}
        self.nodal_loads: List[NodalLoad] = []
        self.elem_loads: List[ElementLoad] = []
        self.self_weight: Dict[str, float] = {}
        self.combos: Dict[str, LoadCombination] = {}
        self.hinge_defs: Dict[int, HingeDefinition] = {}
        self.hinge_assignments: Dict[int, int] = {}
        self.springs: Dict[int, SpringSupport] = {}
        self.constraints: Dict[int, BoundaryConstraint] = {}
        self.ground_motions: Dict[int, GroundMotionRecord] = {}
        self.time_history: TimeHistoryCase = TimeHistoryCase()
        self.response_spectrum: ResponseSpectrumCase = ResponseSpectrumCase()
        self.lanes: Dict[int, Lane] = {}
        self.vehicles: Dict[int, Vehicle] = default_vehicles()
        self.live_load_cases: Dict[str, LiveLoadCase] = {}
        self.structure_groups: Dict[str, List[int]] = {}
        self.boundary_groups: Dict[str, List[int]] = {}
        self.settings: dict = dict(DEFAULT_SETTINGS)
        self.title: str = "Untitled"
        self.path: str = ""

    # ---------------------------------------------------------------- tags
    @staticmethod
    def _next(tags) -> int:
        return max(tags, default=0) + 1

    def next_node(self) -> int:
        return self._next(self.nodes.keys())

    def next_element(self) -> int:
        return self._next(self.elements.keys())

    def next_material(self) -> int:
        return self._next(self.materials.keys())

    def next_section(self) -> int:
        return self._next(self.sections.keys())

    def next_hinge(self) -> int:
        return self._next(self.hinge_defs.keys())

    def next_spring(self) -> int:
        return self._next(self.springs.keys())

    def next_constraint(self) -> int:
        return self._next(self.constraints.keys())

    def next_ground_motion(self) -> int:
        return self._next(self.ground_motions.keys())

    def next_lane(self) -> int:
        return self._next(self.lanes.keys())

    def next_vehicle(self) -> int:
        return self._next(self.vehicles.keys())

    def next_load(self) -> int:
        return max([l.tag for l in self.nodal_loads] + [l.tag for l in self.elem_loads] + [0]) + 1

    def prune_groups(self) -> None:
        """Drop group members that no longer exist in the model."""
        self.structure_groups = {
            str(name): sorted({int(tag) for tag in tags
                               if int(tag) in self.elements})
            for name, tags in self.structure_groups.items()}
        self.boundary_groups = {
            str(name): sorted({int(tag) for tag in tags
                               if int(tag) in self.nodes})
            for name, tags in self.boundary_groups.items()}

    def subdivide_elements(self, tags: List[int],
                           divisions: int) -> Tuple[List[int], List[int]]:
        """Split two-node beam/truss elements into equal-length parts.

        Intermediate nodes are created or reused, and element loads are
        redistributed onto the new segments.  Returns (new_nodes, new_elements).
        """
        if divisions < 2:
            raise ValueError("divisions must be at least 2")
        targets = []
        for tag in tags:
            e = self.elements.get(tag)
            if (e is not None and len(e.nodes) == 2
                    and e.kind in ("beam", "truss", "force_beam", "disp_beam")
                    and all(n in self.nodes for n in e.nodes)
                    and self.element_length(e) > 1e-9):
                targets.append(tag)

        coords = {(round(n.x, 3), round(n.y, 3), round(n.z, 3)): tag
                  for tag, n in self.nodes.items()}
        new_nodes: List[int] = []
        new_elements: List[int] = []

        for tag in targets:
            e = self.elements[tag]
            p0 = self.node_xyz(e.nodes[0])
            p1 = self.node_xyz(e.nodes[1])
            chain = [e.nodes[0]]
            for i in range(1, divisions):
                f = i / divisions
                xyz = tuple(a + (b - a) * f for a, b in zip(p0, p1))
                key = tuple(round(v, 3) for v in xyz)
                node_tag = coords.get(key)
                if node_tag is None:
                    node_tag = self.next_node()
                    self.nodes[node_tag] = Node(node_tag, *xyz)
                    coords[key] = node_tag
                    new_nodes.append(node_tag)
                chain.append(node_tag)
            chain.append(e.nodes[1])

            loads = [loader for loader in self.elem_loads if loader.elem == tag]
            new_tags: List[int] = []
            for i in range(divisions):
                new_tag = self.next_element()
                self.elements[new_tag] = Element(
                    new_tag, e.kind, [chain[i], chain[i + 1]], e.mat, e.sec,
                    list(e.vecxz) if e.vecxz else None, e.thickness, e.group,
                    e.behavior, dict(e.device), e.integration,
                    e.integration_points)
                new_tags.append(new_tag)
            self.elements.pop(tag, None)
            self.elem_loads = [loader for loader in self.elem_loads
                               if loader.elem != tag]

            for load in loads:
                if load.kind == "point":
                    pos = min(max(float(load.position), 0.0), 1.0)
                    idx = min(int(pos * divisions), divisions - 1)
                    local = pos * divisions - idx
                    self.elem_loads.append(ElementLoad(
                        self.next_load(), new_tags[idx], load.case, "point",
                        load.direction, load.value, load.value2, local, False))
                    continue
                trapezoid = bool(load.trapezoid and abs(load.value2) > 0)
                for i, new_tag in enumerate(new_tags):
                    start = load.value
                    end = load.value2
                    if trapezoid:
                        f0, f1 = i / divisions, (i + 1) / divisions
                        start = load.value + (load.value2 - load.value) * f0
                        end = load.value + (load.value2 - load.value) * f1
                    self.elem_loads.append(ElementLoad(
                        self.next_load(), new_tag, load.case, "uniform",
                        load.direction, start, end, load.position, trapezoid))
            new_elements.extend(new_tags)

        return new_nodes, new_elements

    # ------------------------------------------------------------ queries
    def node_xyz(self, tag: int) -> Tuple[float, float, float]:
        n = self.nodes.get(tag)
        if n is None:
            return (0.0, 0.0, 0.0)
        return n.xyz

    def element_length(self, e: Element) -> float:
        if len(e.nodes) < 2:
            return 0.0
        p = self.node_xyz(e.nodes[0])
        q = self.node_xyz(e.nodes[1])
        return math.dist(p, q)

    def element_signed_volume(self, e: Element) -> float:
        if e.kind in TET_KINDS and len(e.nodes) >= 4:
            pts = [self.node_xyz(t) for t in e.nodes[:4]]
            return _signed_tet_volume(pts[0], pts[1], pts[2], pts[3])
        if e.kind in BRICK_KINDS and len(e.nodes) >= 8:
            pts = [self.node_xyz(t) for t in e.nodes[:8]]
            tets = ((0, 1, 3, 4), (1, 2, 3, 6), (1, 4, 5, 6),
                    (3, 4, 6, 7), (1, 3, 4, 6))
            return sum(_signed_tet_volume(pts[a], pts[b], pts[c], pts[d])
                       for a, b, c, d in tets)
        return 0.0

    def element_volume(self, e: Element) -> float:
        return abs(self.element_signed_volume(e))

    def material_of(self, e: Element) -> Material:
        return self.materials.get(e.mat) or Material(e.mat)

    def section_of(self, e: Element) -> Section:
        return self.sections.get(e.sec) or Section(e.sec)

    def case_names(self) -> List[str]:
        return list(self.cases.keys())

    def scenario_names(self) -> List[str]:
        return list(self.cases.keys()) + list(self.combos.keys())

    def pushover_settings(self) -> dict:
        settings = dict(PUSHOVER_DEFAULTS)
        settings.update(self.settings.get("pushover", {}))
        return settings

    def loads_of_case(self, case: str):
        return ([l for l in self.nodal_loads if l.case == case],
                [l for l in self.elem_loads if l.case == case])

    def bbox(self):
        if not self.nodes:
            return (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)
        xs = [n.x for n in self.nodes.values()]
        ys = [n.y for n in self.nodes.values()]
        zs = [n.z for n in self.nodes.values()]
        return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))

    # -------------------------------------------------------- serialization
    def to_dict(self) -> dict:
        return {
            "format": "OpenSeesStudio",
            "version": 1,
            "title": self.title,
            "units": "kN-mm-t",
            "nodes": [n.to_dict() for n in self.nodes.values()],
            "elements": [e.to_dict() for e in self.elements.values()],
            "materials": [m.to_dict() for m in self.materials.values()],
            "sections": [s.to_dict() for s in self.sections.values()],
            "cases": [c.to_dict() for c in self.cases.values()],
            "nodal_loads": [l.to_dict() for l in self.nodal_loads],
            "elem_loads": [l.to_dict() for l in self.elem_loads],
            "self_weight": self.self_weight,
            "combos": [c.to_dict() for c in self.combos.values()],
            "hinge_defs": [h.to_dict() for h in self.hinge_defs.values()],
            "hinge_assignments": [
                {"element": element, "hinge": hinge}
                for element, hinge in self.hinge_assignments.items()],
            "springs": [s.to_dict() for s in self.springs.values()],
            "constraints": [c.to_dict() for c in self.constraints.values()],
            "ground_motions": [g.to_dict() for g in self.ground_motions.values()],
            "time_history": self.time_history.to_dict(),
            "response_spectrum": self.response_spectrum.to_dict(),
            "lanes": [lane.to_dict() for lane in self.lanes.values()],
            "vehicles": [vehicle.to_dict() for vehicle in self.vehicles.values()],
            "live_load_cases": [case.to_dict()
                                for case in self.live_load_cases.values()],
            "structure_groups": {
                name: sorted(tags)
                for name, tags in self.structure_groups.items()},
            "boundary_groups": {
                name: sorted(tags)
                for name, tags in self.boundary_groups.items()},
            "settings": self.settings,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Project":
        p = cls()
        p.title = d.get("title", "Untitled")
        p.nodes = {n.tag: n for n in (Node.from_dict(x) for x in d.get("nodes", []))}
        p.elements = {e.tag: e for e in (Element.from_dict(x) for x in d.get("elements", []))}
        p.materials = {m.tag: m for m in (Material.from_dict(x) for x in d.get("materials", []))}
        p.sections = {s.tag: s for s in (Section.from_dict(x) for x in d.get("sections", []))}
        p.cases = {c.name: c for c in (LoadCase.from_dict(x) for x in d.get("cases", []))}
        p.nodal_loads = [NodalLoad.from_dict(x) for x in d.get("nodal_loads", [])]
        p.elem_loads = [ElementLoad.from_dict(x) for x in d.get("elem_loads", [])]
        p.self_weight = {str(k): _f(v) for k, v in d.get("self_weight", {}).items()}
        p.combos = {c.name: c for c in (LoadCombination.from_dict(x) for x in d.get("combos", []))}
        p.hinge_defs = {h.tag: h for h in (
            HingeDefinition.from_dict(x) for x in d.get("hinge_defs", []))}
        for item in d.get("hinge_assignments", []):
            try:
                element = int(item["element"])
                hinge = int(item["hinge"])
            except (KeyError, TypeError, ValueError):
                continue
            if hinge in p.hinge_defs:
                p.hinge_assignments[element] = hinge
        p.springs = {s.tag: s for s in (
            SpringSupport.from_dict(x) for x in d.get("springs", []))}
        p.constraints = {c.tag: c for c in (
            BoundaryConstraint.from_dict(x) for x in d.get("constraints", []))}
        p.time_history = TimeHistoryCase.from_dict(d.get("time_history", {}))
        p.ground_motions = {
            g.tag: g for g in (
                GroundMotionRecord.from_dict(x)
                for x in d.get("ground_motions", []))
            if g.tag > 0
        }
        p.response_spectrum = ResponseSpectrumCase.from_dict(
            d.get("response_spectrum", {}))
        p.lanes = {lane.tag: lane for lane in (
            Lane.from_dict(x) for x in d.get("lanes", []))}
        p.vehicles = {vehicle.tag: vehicle for vehicle in (
            Vehicle.from_dict(x) for x in d.get("vehicles", []))}
        if not p.vehicles:
            p.vehicles = default_vehicles()
        p.live_load_cases = {case.name: case for case in (
            LiveLoadCase.from_dict(x) for x in d.get("live_load_cases", []))}
        p.structure_groups = {
            str(name): sorted({int(tag) for tag in tags})
            for name, tags in d.get("structure_groups", {}).items()}
        p.boundary_groups = {
            str(name): sorted({int(tag) for tag in tags})
            for name, tags in d.get("boundary_groups", {}).items()}
        p.prune_groups()
        legacy = d.get("hinges", [])
        if legacy and not p.hinge_defs:
            grouped = {}
            for raw in legacy:
                try:
                    element = int(raw["element"])
                except (KeyError, TypeError, ValueError):
                    continue
                key = (
                    str(raw.get("model", "Trilinear")),
                    round(float(raw.get("length_ratio", 0.10)), 9),
                    round(float(raw.get("fy", 0.235)), 9),
                    round(float(raw.get("post_yield_ratio", 0.02)), 9),
                    round(float(raw.get("ductility", 10.0)), 9),
                    round(float(raw.get("pinching", 0.8)), 9),
                    round(float(raw.get("damage", 0.02)), 9),
                    round(float(raw.get("beta", 0.4)), 9),
                )
                tag = grouped.get(key)
                if tag is None:
                    tag = p.next_hinge()
                    grouped[key] = tag
                    old_model = key[0]
                    material = {"Bilinear": "Steel01", "Trilinear": "Hysteretic",
                                "Takeda": "Hysteretic", "Flag": "FlagShape"}.get(
                                    old_model, "Hysteretic")
                    family = ("Steel" if material == "Steel01"
                              else "Flag / Self-centering"
                              if material == "FlagShape" else "Hysteretic")
                    params = {
                        "fy": key[2], "b": key[3], "ductility": key[4],
                        "pinch": key[5], "pinchX": key[5], "pinchY": key[5],
                        "damage": key[6], "damage1": key[6], "damage2": 0.0,
                        "beta": key[7]}
                    if material == "Steel01":
                        params = {"fy": key[2], "b": key[3]}
                    elif material == "FlagShape":
                        params = {"fy": key[2], "b": key[3], "beta": key[7]}
                    p.hinge_defs[tag] = HingeDefinition(
                        tag, f"Hinge {tag}", material, family, key[1], params)
                p.hinge_assignments[element] = tag
        p.settings = dict(DEFAULT_SETTINGS)
        p.settings.update(d.get("settings", {}))
        return p

    def save(self, path: str) -> None:
        self.path = path
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, indent=2)

    @classmethod
    def load(cls, path: str) -> "Project":
        with open(path, "r", encoding="utf-8") as fh:
            p = cls.from_dict(json.load(fh))
        p.path = path
        p.title = p.title or "Untitled"
        return p

    def clone(self) -> "Project":
        c = Project.from_dict(self.to_dict())
        c.path = self.path
        return c


def default_project() -> Project:
    p = Project()
    p.title = "Untitled"
    p.materials[1] = Material(1, "Steel (S355)", "Elastic", E=200.0, nu=0.3,
                              rho=7.85e-9, fy=0.350, fu=0.480, category="Steel")
    p.materials[2] = Material(2, "Concrete C30", "Elastic", E=30.0, nu=0.2,
                              rho=2.5e-9, fc=0.030, category="Concrete")
    w1 = Section(1, "W610x82", "I-Shape", b=178.0, h=599.0, d=599.0,
                 t=0.0, tw=10.0, tf=12.8)
    w1.A, w1.Iy, w1.Iz, w1.J = 10400.0, 560.0e6, 12.1e6, 488.0e3
    w1.catalog, w1.designation, w1.family = "CISC", "W610x82", "W"
    p.sections[1] = w1
    w2 = Section(2, "W610x92", "I-Shape", b=179.0, h=603.0, d=603.0,
                 t=0.0, tw=10.9, tf=15.0)
    w2.A, w2.Iy, w2.Iz, w2.J = 11800.0, 646.0e6, 14.4e6, 710.0e3
    w2.catalog, w2.designation, w2.family = "CISC", "W610x92", "W"
    p.sections[2] = w2
    s2 = Section(3, "Rect 300x600", "Rectangle", b=300.0, h=600.0)
    s2.compute()
    p.sections[3] = s2
    p.cases["DL"] = LoadCase("DL", "Dead")
    p.cases["LL"] = LoadCase("LL", "Live")
    p.combos["COMB1"] = LoadCombination("COMB1", [("DL", 1.0), ("LL", 1.0)])
    return p
