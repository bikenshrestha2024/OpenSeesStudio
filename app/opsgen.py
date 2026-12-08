"""Bridge between the application model and the OpenSees solver.

Every analysis rebuilds a fresh OpenSees domain from the :class:`Project`.
Units: kN, mm, tonne, s.
"""

from __future__ import annotations

import math
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
import openseespy.opensees as ops

from .model import (Element, ElementLoad, Material, Node, Project, Section,
                    ResponseSpectrumCase, TimeHistoryCase, G_ACC,
                    DEVICE_KINDS, BRICK_KINDS, TET_KINDS, SOLID_KINDS,
                    SOLID_OPENSEES)
from .groundmotion import load_ground_motion
from .hinge_catalog import MATERIALS, SPRING_HINGE_MATERIALS, build_command

_EPS = 1e-12


# --------------------------------------------------------------------------- #
# geometry helpers
# --------------------------------------------------------------------------- #
def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _norm(a):
    l = math.sqrt(_dot(a, a))
    if l < _EPS:
        return (0.0, 0.0, 0.0)
    return (a[0] / l, a[1] / l, a[2] / l)


def local_axes(p, q, vecxz) -> Tuple[Tuple[float, ...], ...]:
    """Return (x, y, z) unit vectors of an element's local system."""
    x = _norm(_sub(q, p))
    v = (float(vecxz[0]), float(vecxz[1]), float(vecxz[2]))
    z = _norm(_sub(v, tuple(_dot(v, x) * c for c in x)))
    if _dot(z, z) < 0.5:            # v parallel to the member -> pick fallback
        v = (1.0, 0.0, 0.0) if abs(x[0]) < 0.9 else (0.0, 1.0, 0.0)
        z = _norm(_sub(v, tuple(_dot(v, x) * c for c in x)))
    y = _cross(z, x)
    return x, y, z


def auto_vecxz(p, q) -> List[float]:
    """Default local-z: global Z, unless the member is vertical."""
    x = _norm(_sub(q, p))
    if abs(x[2]) > 0.98:
        return [1.0, 0.0, 0.0]
    return [0.0, 0.0, 1.0]


# --------------------------------------------------------------------------- #
# results containers
# --------------------------------------------------------------------------- #
@dataclass
class StaticResults:
    scenario: str = ""
    displacements: Dict[int, List[float]] = field(default_factory=dict)
    reactions: Dict[int, List[float]] = field(default_factory=dict)
    element_forces: Dict[int, List[float]] = field(default_factory=dict)
    element_kind: Dict[int, str] = field(default_factory=dict)
    max_disp: float = 0.0
    log: str = ""


@dataclass
class ModeResult:
    mode: int = 1
    eigenvalue: float = 0.0
    omega: float = 0.0
    period: float = 0.0
    frequency: float = 0.0


@dataclass
class ModalResults:
    modes: List[ModeResult] = field(default_factory=list)
    shapes: Dict[int, Dict[int, List[float]]] = field(default_factory=dict)
    log: str = ""


@dataclass
class PushoverStep:
    step: int = 0
    displacement: float = 0.0
    base_shear: float = 0.0
    displacements: Dict[int, List[float]] = field(default_factory=dict)
    hinge_rotations: Dict[int, List[float]] = field(default_factory=dict)
    hinge_moments: Dict[int, List[float]] = field(default_factory=dict)


@dataclass
class PushoverResults:
    gravity_case: str = ""
    lateral_case: str = ""
    control_node: int = 0
    control_dof: int = 1
    hinge_model: str = ""
    steps: List[PushoverStep] = field(default_factory=list)
    hinge_yield: Dict[int, float] = field(default_factory=dict)
    log: str = ""

    def static_at(self, index: int = -1) -> StaticResults:
        step = self.steps[index]
        return StaticResults(
            scenario=f"Pushover step {step.step}",
            displacements={t: list(v) for t, v in step.displacements.items()},
            max_disp=max((max(abs(v) for v in d) for d in step.displacements.values()),
                         default=0.0),
            log=self.log)

    def max_hinge_rotation(self, step: PushoverStep) -> float:
        return max((abs(v) for vals in step.hinge_rotations.values() for v in vals),
                   default=0.0)


@dataclass
class TimeHistoryResults:
    case_name: str = ""
    ground_motion: str = ""
    direction: int = 1
    dt: float = 0.0
    n_steps: int = 0
    n_steps_requested: int = 0
    time: List[float] = field(default_factory=list)
    node_disp: Dict[int, List[List[float]]] = field(default_factory=dict)
    node_vel: Dict[int, List[List[float]]] = field(default_factory=dict)
    node_accel: Dict[int, List[List[float]]] = field(default_factory=dict)
    element_forces: Dict[int, List[List[float]]] = field(default_factory=dict)
    peak_disp: float = 0.0
    peak_vel: float = 0.0
    peak_accel: float = 0.0
    log: str = ""

    @property
    def early_stop(self) -> bool:
        return self.n_steps < self.n_steps_requested

    def history(self, node: int, kind: str = "disp") -> List[List[float]]:
        table = {"disp": self.node_disp, "vel": self.node_vel,
                 "accel": self.node_accel}.get(kind, {})
        return table.get(int(node), [])

    def element_history(self, element: int) -> List[List[float]]:
        return self.element_forces.get(int(element), [])


@dataclass
class ResponseSpectrumResults:
    case_name: str = ""
    direction: int = 1
    damping_ratio: float = 0.05
    combination: str = "SRSS"
    n_modes: int = 0
    periods: List[float] = field(default_factory=list)
    accelerations: List[float] = field(default_factory=list)
    modal_periods: List[float] = field(default_factory=list)
    modal_mass_ratios: List[float] = field(default_factory=list)
    modal_cumulative_ratios: List[float] = field(default_factory=list)
    node_disp: Dict[int, List[float]] = field(default_factory=dict)
    element_forces: Dict[int, List[float]] = field(default_factory=dict)
    element_kind: Dict[int, str] = field(default_factory=dict)
    peak_disp: float = 0.0
    log: str = ""

    def static_at(self) -> StaticResults:
        return StaticResults(
            scenario=f"Response spectrum {self.case_name}",
            displacements={tag: list(values)
                           for tag, values in self.node_disp.items()},
            element_forces={tag: list(values)
                            for tag, values in self.element_forces.items()},
            element_kind=dict(self.element_kind),
            max_disp=self.peak_disp,
            log=self.log)


# --------------------------------------------------------------------------- #
# model construction
# --------------------------------------------------------------------------- #
def _material_command(m: Material):
    if m.kind == "ElasticPP":
        return ("uniaxialMaterial", "ElasticPP", m.tag, m.E, m.fy)
    if m.kind == "Steel02":
        return ("uniaxialMaterial", "Steel02", m.tag, m.fy, m.E, m.b)
    if m.kind == "Concrete02":
        return ("uniaxialMaterial", "Concrete02", m.tag, m.fc, m.epsc0, m.fpcu, m.epsU)
    return ("uniaxialMaterial", "Elastic", m.tag, m.E)


def _ensure_section(s: Section) -> Section:
    if s.A <= 0.0 or s.Iy <= 0.0 or s.Iz <= 0.0:
        s.compute()
    return s


def _point_in_polygon(y: float, z: float, poly) -> bool:
    inside = False
    j = len(poly) - 1
    for i, (yi, zi) in enumerate(poly):
        yj, zj = poly[j]
        if ((zi > z) != (zj > z)) and (y < (yj - yi) * (z - zi) / (zj - zi) + yi):
            inside = not inside
        j = i
    return inside


def _rect_fibers(y0: float, y1: float, z0: float, z1: float,
                 ny: int, nz: int):
    ny = max(2, ny)
    nz = max(2, nz)
    dy = (y1 - y0) / ny
    dz = (z1 - z0) / nz
    area = abs((y1 - y0) * (z1 - z0)) / (ny * nz)
    return [(y0 + (i + 0.5) * dy, z0 + (j + 0.5) * dz, area)
            for i in range(ny) for j in range(nz)]


def _section_fiber_mesh(sec: Section):
    """Return fibers that capture thin walls of standard section shapes."""
    b = max(float(getattr(sec, "b", 0.0) or 0.0), 1.0)
    h = max(float(getattr(sec, "h", 0.0) or 0.0), 1.0)
    t = max(float(getattr(sec, "t", 0.0) or 0.0), 0.0)
    tw = max(float(getattr(sec, "tw", 0.0) or 0.0), 0.0)
    tf = max(float(getattr(sec, "tf", 0.0) or 0.0), 0.0)
    shape = getattr(sec, "shape", "Rectangle")
    fibers = []
    if shape in ("Circle", "Pipe", "Hexagon", "Octagon"):
        b = h = max(float(getattr(sec, "d", 0.0) or 0.0), 1.0)
    elif shape == "HollowDodecagon":
        d_af = max(float(getattr(sec, "d", 0.0) or 0.0), 1.0)
        t_w = max(min(t, 0.45 * d_af), 0.5)
        n = 12
        cos_p = math.cos(math.pi / n)
        r_mid = 0.5 * (d_af - t_w) / cos_p
        side_mid = 2.0 * r_mid * math.sin(math.pi / n)
        nsub = 3
        for i in range(n):
            a0 = 2.0 * math.pi * i / n + math.pi / n
            a1 = 2.0 * math.pi * (i + 1) / n + math.pi / n
            y0, z0 = r_mid * math.cos(a0), r_mid * math.sin(a0)
            y1, z1 = r_mid * math.cos(a1), r_mid * math.sin(a1)
            seg_area = side_mid * t_w / nsub
            for k in range(nsub):
                frac = (k + 0.5) / nsub
                fibers.append((y0 + frac * (y1 - y0), z0 + frac * (z1 - z0), seg_area))
        return fibers

    def subdiv(length: float, minimum: float, cap: int = 12) -> int:
        return max(2, min(cap, int(round(length / max(minimum, 1.0)))))

    if shape == "I-Shape":
        tw = max(min(tw, b), 2.0)
        tf = max(min(tf, 0.45 * h), 1.0)
        fibers += _rect_fibers(-b / 2, b / 2, h / 2 - tf, h / 2,
                               subdiv(b, 40.0), subdiv(tf, 10.0))
        fibers += _rect_fibers(-tw / 2, tw / 2, -h / 2 + tf, h / 2 - tf,
                               subdiv(tw, 8.0, 6), subdiv(h - 2 * tf, 40.0, 12))
        fibers += _rect_fibers(-b / 2, b / 2, -h / 2, -h / 2 + tf,
                               subdiv(b, 40.0), subdiv(tf, 10.0))
        return fibers
    if shape == "Box":
        t = max(min(t, 0.45 * min(b, h)), 1.0)
        fibers += _rect_fibers(-b / 2, b / 2, h / 2 - t, h / 2,
                               subdiv(b, 30.0, 10), subdiv(t, 8.0, 4))
        fibers += _rect_fibers(-b / 2, b / 2, -h / 2, -h / 2 + t,
                               subdiv(b, 30.0, 10), subdiv(t, 8.0, 4))
        fibers += _rect_fibers(-b / 2, -b / 2 + t, -h / 2 + t, h / 2 - t,
                               subdiv(t, 8.0, 4), subdiv(h - 2 * t, 30.0, 10))
        fibers += _rect_fibers(b / 2 - t, b / 2, -h / 2 + t, h / 2 - t,
                               subdiv(t, 8.0, 4), subdiv(h - 2 * t, 30.0, 10))
        return fibers
    if shape == "L-Shape":
        t = max(min(t, 0.45 * min(b, h)), 1.0)
        fibers += _rect_fibers(-b / 2, b / 2, -h / 2, -h / 2 + t,
                               subdiv(b, 30.0, 10), subdiv(t, 8.0, 4))
        fibers += _rect_fibers(-b / 2, -b / 2 + t, -h / 2 + t, h / 2,
                               subdiv(t, 8.0, 4), subdiv(h - t, 30.0, 10))
        return fibers
    if shape == "T-Shape":
        tw = max(min(tw, b), 2.0)
        tf = max(min(tf, 0.45 * h), 1.0)
        fibers += _rect_fibers(-b / 2, b / 2, h / 2 - tf, h / 2,
                               subdiv(b, 30.0, 10), subdiv(tf, 8.0, 4))
        fibers += _rect_fibers(-tw / 2, tw / 2, -h / 2, h / 2 - tf,
                               subdiv(tw, 8.0, 5), subdiv(h - tf, 30.0, 10))
        return fibers

    outer, inner = sec.outline()
    if len(outer) < 3:
        return []
    ys = [p[0] for p in outer]
    zs = [p[1] for p in outer]
    y0, y1, z0, z1 = min(ys), max(ys), min(zs), max(zs)
    nx = max(8, min(24, int(round(b / 25.0))))
    ny = max(8, min(24, int(round(h / 25.0))))
    dy, dz = (y1 - y0) / ny, (z1 - z0) / nx
    area = abs((y1 - y0) * (z1 - z0)) / (nx * ny)
    for iy in range(ny):
        y = y0 + (iy + 0.5) * dy
        for iz in range(nx):
            z = z0 + (iz + 0.5) * dz
            if not _point_in_polygon(y, z, outer):
                continue
            if inner and _point_in_polygon(y, z, inner):
                continue
            fibers.append((y, z, area))
    return fibers


def _add_hinge_section(project: Project, sec: Section, mat: Material,
                       config: dict, mat_tag: int, shear_tag: int,
                       base_sec_tag: int, sec_tag: int,
                       log: List[str]) -> bool:
    """Create a fiber hinge section with the selected hysteresis law.

    An elastic shear material is aggregated into the section so that
    distributed beam loads do not produce an ill-conditioned element.
    """
    fibers = _section_fiber_mesh(sec)
    if not fibers:
        log.append(f"Section {sec.tag}: no fibers generated for pushover hinge.")
        return False
    material = str(config.get("material", "Steel01"))
    params = config.get("params") or {}
    if material not in MATERIALS:
        log.append(f"Unknown hinge material {material}.")
        return False
    if MATERIALS[material].kind != "fiber":
        log.append(f"{material} is a moment-rotation material and cannot be "
                   "used in a fibre hinge.")
        return False
    try:
        command, args = build_command(material, mat_tag, params, mat.E)
    except Exception as exc:
        log.append(f"Cannot build hinge material {material}: {exc}")
        return False
    ops.uniaxialMaterial(command, mat_tag, *args)
    ops.section("Fiber", base_sec_tag, "-GJ", max(mat.G * sec.J, 1e-6))
    for y, z, area in fibers:
        ops.fiber(y, z, area, mat_tag)
    shear_stiffness = max(mat.G * sec.A, 1e-6)
    ops.uniaxialMaterial("Elastic", shear_tag, shear_stiffness)
    ops.section("Aggregator", sec_tag, shear_tag, "Vy", shear_tag, "Vz",
                "-section", base_sec_tag)
    log.append(f"Pushover hinge section {sec_tag}: {len(fibers)} fibers, "
               f"{material} material {mat_tag}, elastic shear {shear_tag}.")
    return True


def _add_fiber_section(sec: Section, mat: Material, tag: int,
                       log: List[str]) -> bool:
    """Create a fibre section from the section outline and element material."""
    fibers = _section_fiber_mesh(sec)
    if not fibers:
        log.append(f"Section {sec.tag}: no fibers generated for the nonlinear member.")
        return False
    ops.section("Fiber", tag, "-GJ", max(mat.G * sec.J, 1e-6))
    for y, z, area in fibers:
        ops.fiber(y, z, area, mat.tag)
    log.append(f"Fibre section {tag}: {len(fibers)} fibers, material {mat.tag}.")
    return True


def _device_orientation(project: Project, e: Element):
    """Return local x and y vectors for a zero- or finite-length device."""
    p = project.node_xyz(e.nodes[0])
    q = project.node_xyz(e.nodes[1])
    dx, dy, dz = q[0] - p[0], q[1] - p[1], q[2] - p[2]
    length = math.sqrt(dx * dx + dy * dy + dz * dz)
    x = (dx / length, dy / length, dz / length) if length > 1e-9 else (0.0, 0.0, 1.0)
    trial = (0.0, 0.0, 1.0) if abs(x[2]) < 0.9 else (0.0, 1.0, 0.0)
    y = _cross(trial, x)
    norm = math.sqrt(_dot(y, y))
    if norm < 1e-9:
        y = (1.0, 0.0, 0.0)
    else:
        y = (y[0] / norm, y[1] / norm, y[2] / norm)
    return x, y


def _add_spring_hinge(project: Project, element, sec: Section, mat: Material,
                      hinge, transf_tag: int,
                      material_cache: Dict[tuple, int],
                      log: List[str]) -> bool:
    """Build a zeroLength moment-rotation spring at both beam ends.

    The elastic beam spans two internal nodes.  Translations are tied to the
    original nodes with equalDOF; rotations pass through the spring material.
    This keeps the original element tag for element loads and result queries.
    """
    from .hinge_catalog import MATERIALS as _MATERIALS
    spec = _MATERIALS.get(hinge.material)
    if spec is None or spec.kind != "spring":
        return False
    key = (hinge.material,
           tuple(sorted((str(k), round(float(v), 9))
                        for k, v in hinge.params.items())),
           tuple((round(float(a), 12), round(float(b), 6))
                 for a, b in hinge.curve))
    mat_tag = material_cache.get(key)
    if mat_tag is None:
        mat_tag = 2_500_000 + len(material_cache) * 2
        try:
            command, args = build_command(hinge.material, mat_tag,
                                          hinge.params, 1.0, hinge.curve)
            ops.uniaxialMaterial(command, mat_tag, *args)
        except Exception as exc:
            log.append(f"Spring hinge {hinge.name}: cannot build "
                       f"{hinge.material}: {exc}")
            return False
        material_cache[key] = mat_tag
    length = max(project.element_length(element), 1e-6)
    torsion_k = max(float(mat.G) * float(sec.J) / length, 1e-9)
    torsion_tag = 2_600_000 + element.tag * 2
    ops.uniaxialMaterial("Elastic", torsion_tag, torsion_k)
    node_i = 20_000_000 + element.tag * 4
    node_j = node_i + 2
    ops.node(node_i, *project.node_xyz(element.nodes[0]))
    ops.node(node_j, *project.node_xyz(element.nodes[1]))
    ops.equalDOF(element.nodes[0], node_i, 1, 2, 3)
    ops.equalDOF(element.nodes[1], node_j, 1, 2, 3)
    ops.element("zeroLength", 30_000_000 + element.tag * 4,
                element.nodes[0], node_i,
                "-mat", torsion_tag, mat_tag, mat_tag,
                "-dir", 4, 5, 6)
    ops.element("zeroLength", 30_000_000 + element.tag * 4 + 1,
                element.nodes[1], node_j,
                "-mat", torsion_tag, mat_tag, mat_tag,
                "-dir", 4, 5, 6)
    ops.element("elasticBeamColumn", element.tag, node_i, node_j,
                sec.A, mat.E, mat.G, sec.J, sec.Iy, sec.Iz, transf_tag)
    log.append(f"Spring hinge on element {element.tag}: {hinge.name} "
               f"[{hinge.material}], end moments from the stored backbone.")
    return True


def _node_dof_layout(project: Project) -> Tuple[Dict[int, int], Dict[int, int]]:
    """Determine nodal DOF count (3 for pure-solid nodes, 6 otherwise) and
    shadow 3-DOF companion tags for nodes shared between solids and 6-DOF items.
    """
    solid_nodes = set()
    other_nodes = set()
    for e in project.elements.values():
        if e.kind in SOLID_KINDS:
            solid_nodes.update(e.nodes)
        else:
            other_nodes.update(e.nodes)
    for c in project.constraints.values():
        if c.kind in ("rigid_beam", "rigid_diaphragm"):
            other_nodes.add(c.master)
            other_nodes.update(c.slaves)
    for s in project.springs.values():
        if int(s.dof) > 3:
            other_nodes.add(s.node)

    shadow_base = max(50_000_000, max(project.nodes, default=0) + 1_000_000)
    node_ndf: Dict[int, int] = {}
    solid_shadow: Dict[int, int] = {}
    for tag in project.nodes:
        if tag in solid_nodes and tag not in other_nodes:
            node_ndf[tag] = 3
        else:
            node_ndf[tag] = 6
            if tag in solid_nodes:
                solid_shadow[tag] = shadow_base + tag
    return node_ndf, solid_shadow


def _pad6(vals) -> List[float]:
    out = [float(v) for v in (vals or ())]
    if len(out) < 6:
        out.extend([0.0] * (6 - len(out)))
    return out[:6]


def _node_disp6(tag: int) -> List[float]:
    return _pad6(ops.nodeDisp(tag))


def _node_reaction6(tag: int) -> List[float]:
    return _pad6(ops.nodeReaction(tag))


def _node_eigen6(tag: int, mode: int) -> List[float]:
    return _pad6(ops.nodeEigenvector(tag, mode))


def build(project: Project, scenario: Optional[str] = None,
          verbose: bool = False,
          pushover: Optional[dict] = None,
          spring_hinges: bool = False) -> List[str]:
    """Build a fresh OpenSees model.  If *scenario* is given, loads are applied.

    If *pushover* is given, beam elements are built as ``beamWithHinges`` with
    fiber hinge sections using the selected hysteresis law.  Spring hinges are
    added when *spring_hinges* is true, or for pushover when a spring-type
    hinge definition is assigned.
    """
    log: List[str] = []

    nodes = project.nodes
    if not nodes:
        raise ValueError("The model has no nodes.")

    node_ndf, solid_shadow = _node_dof_layout(project)
    has_6 = any(ndf == 6 for ndf in node_ndf.values())
    has_3 = any(ndf == 3 for ndf in node_ndf.values()) or bool(solid_shadow)

    ops.wipe()
    ops.model("BasicBuilder", "-ndm", 3, "-ndf", 6)

    # ---- materials ----------------------------------------------------
    for m in project.materials.values():
        getattr(ops, _material_command(m)[0])(*_material_command(m)[1:])
    if not project.materials:
        ops.uniaxialMaterial("Elastic", 1, 200000.0)

    # ---- nodes --------------------------------------------------------
    for n in nodes.values():
        if node_ndf[n.tag] == 6:
            ops.node(n.tag, n.x, n.y, n.z)
    if has_3:
        ops.model("BasicBuilder", "-ndm", 3, "-ndf", 3)
        for n in nodes.values():
            if node_ndf[n.tag] == 3:
                ops.node(n.tag, n.x, n.y, n.z)
        for tag, stag in solid_shadow.items():
            n = nodes[tag]
            ops.node(stag, n.x, n.y, n.z)
        if has_6:
            ops.model("BasicBuilder", "-ndm", 3, "-ndf", 6)

    # ---- supports -----------------------------------------------------
    for n in nodes.values():
        ndf = node_ndf[n.tag]
        if any(n.support[:ndf]):
            ops.fix(n.tag, *[1 if b else 0 for b in n.support[:ndf]])

    # ---- point springs (zeroLength to fixed ground nodes) -------------
    current_ndf = 6 if (has_6 or not has_3) else 3
    for index, spring in enumerate(sorted(project.springs.values(),
                                          key=lambda s: s.tag)):
        if spring.node not in nodes:
            log.append(f"Spring {spring.tag} skipped: missing node {spring.node}")
            continue
        ndf = node_ndf[spring.node]
        if not 1 <= int(spring.dof) <= ndf:
            log.append(f"Spring {spring.tag} skipped: invalid DOF {spring.dof} for {ndf}-DOF node")
            continue
        if ndf != current_ndf:
            ops.model("BasicBuilder", "-ndm", 3, "-ndf", ndf)
            current_ndf = ndf
        ground_tag = 10_000_000 + index
        xyz = project.node_xyz(spring.node)
        ops.node(ground_tag, *xyz)
        ops.fix(ground_tag, *([1] * ndf))
        base_tag = 6_000_000 + index * 2
        mat_tag = base_tag
        behavior = str(getattr(spring, "behavior", "") or "")
        if spring.kind == "linear":
            if behavior == "compression":
                ops.uniaxialMaterial("ENT", base_tag,
                                     max(float(spring.k), 1e-12))
            else:
                ops.uniaxialMaterial("Elastic", base_tag,
                                     max(float(spring.k), 1e-12))
                if behavior == "tension":
                    ops.uniaxialMaterial("TensionOnly", base_tag + 1, base_tag)
                    mat_tag = base_tag + 1
        elif spring.kind == "multilinear":
            if behavior == "compression":
                log.append(f"Spring {spring.tag} skipped: a compression-only "
                           "multi-linear wrapper is not available in OpenSees")
                continue
            points = sorted(([float(u), float(f)] for u, f in spring.curve
                             if float(u) > _EPS), key=lambda pair: pair[0])
            if not points:
                points = [[1.0, max(float(spring.k), 1e-12)],
                          [2.0, 2.0 * max(float(spring.k), 1e-12)]]
            elif len(points) == 1:
                u0, f0 = points[0]
                points.append([2.0 * u0, 2.0 * f0])
            args = []
            for u, f in points:
                args.extend([u, f])
            ops.uniaxialMaterial("MultiLinear", base_tag, *args)
            if behavior == "tension":
                ops.uniaxialMaterial("TensionOnly", base_tag + 1, base_tag)
                mat_tag = base_tag + 1
        elif spring.kind == "py":
            if behavior:
                log.append(f"Spring {spring.tag} skipped: P-Y springs do not "
                           "use a tension/compression wrapper")
                continue
            if int(spring.dof) > 3:
                log.append(f"Spring {spring.tag} skipped: PySimple1 needs a "
                           "translational DOF")
                continue
            ops.uniaxialMaterial("PySimple1", base_tag,
                                 int(spring.soil_type), float(spring.pult),
                                 float(spring.y50), float(spring.cd))
        else:
            log.append(f"Spring {spring.tag} skipped: unknown kind {spring.kind}")
            continue
        ops.element("zeroLength", 7_000_000 + index, spring.node, ground_tag,
                    "-mat", mat_tag, "-dir", int(spring.dof))

    if current_ndf != 6 and has_6:
        ops.model("BasicBuilder", "-ndm", 3, "-ndf", 6)

    # ---- mixed-DOF solid shadow equalDOF ------------------------------
    for tag, stag in solid_shadow.items():
        ops.equalDOF(tag, stag, 1, 2, 3)

    # ---- rigid links, equalDOF and rigid diaphragms -------------------
    for constraint in sorted(project.constraints.values(), key=lambda c: c.tag):
        if constraint.master not in nodes:
            log.append(f"Constraint {constraint.tag} skipped: missing master "
                       f"node {constraint.master}")
            continue
        slaves = [s for s in constraint.slaves if s in nodes]
        missing = [s for s in constraint.slaves if s not in nodes]
        if missing:
            log.append(f"Constraint {constraint.tag}: missing slaves {missing}")
        if not slaves:
            continue
        if constraint.kind in ("rigid_beam", "rigid_bar"):
            link = "beam" if constraint.kind == "rigid_beam" else "bar"
            for slave in slaves:
                ops.rigidLink(link, constraint.master, slave)
        elif constraint.kind == "equal_dof":
            max_dof = min(
                node_ndf.get(constraint.master, 6),
                min(node_ndf.get(s, 6) for s in slaves),
            )
            dofs = [d for d in constraint.dofs if 1 <= int(d) <= max_dof]
            if not dofs:
                log.append(f"Constraint {constraint.tag}: no valid DOFs")
                continue
            for slave in slaves:
                ops.equalDOF(constraint.master, slave, *dofs)
        elif constraint.kind == "rigid_diaphragm":
            ops.rigidDiaphragm(int(constraint.perp), constraint.master, *slaves)
        else:
            log.append(f"Constraint {constraint.tag}: unknown kind "
                       f"{constraint.kind}")

    # ---- elements -----------------------------------------------------
    transf_cache: Dict[Tuple[float, float, float], int] = {}
    transf_tag = 1
    shell_sec = 900000
    hinge_cache: Dict[tuple, int] = {}
    hinge_mat_tag = 2_000_000
    hinge_sec_tag = 1_000_000
    spring_material_cache: Dict[tuple, int] = {}
    fiber_sections: Dict[Tuple[int, int], int] = {}
    integrations: Dict[Tuple[int, str, int], int] = {}

    solid_ndmats: Dict[int, int] = {}

    for e in project.elements.values():
        if len(e.nodes) < 2 or any(t not in nodes for t in e.nodes):
            log.append(f"Element {e.tag} skipped: missing nodes {e.nodes}")
            continue
        mat = project.material_of(e)
        sec = _ensure_section(project.section_of(e))

        if e.kind in SOLID_KINDS:
            need = 8 if e.kind in BRICK_KINDS else 4
            if len(e.nodes) < need:
                log.append(f"Element {e.tag} skipped: {e.kind} needs {need} nodes")
                continue
            nmat_tag = solid_ndmats.get(mat.tag)
            if nmat_tag is None:
                nmat_tag = 14_000_000 + mat.tag
                ops.nDMaterial("ElasticIsotropic", nmat_tag, mat.E, mat.nu, mat.rho)
                solid_ndmats[mat.tag] = nmat_tag
            mapped = [solid_shadow.get(t, t) for t in e.nodes[:need]]
            ops.element(SOLID_OPENSEES[e.kind], e.tag, *mapped, nmat_tag)
            continue

        if e.kind == "cable":
            wrapper = 4_000_000 + e.tag
            ops.uniaxialMaterial("TensionOnly", wrapper, mat.tag)
            ops.element("corotTruss", e.tag, e.nodes[0], e.nodes[1],
                        sec.A, wrapper)
            continue

        if e.kind in ("truss", "cable"):
            truss_mat = mat.tag
            if e.kind == "cable":
                wrapper = 4_000_000 + e.tag
                ops.uniaxialMaterial("TensionOnly", wrapper, mat.tag)
                truss_mat = wrapper
            elif e.behavior == "tension":
                wrapper = 4_000_000 + e.tag
                ops.uniaxialMaterial("TensionOnly", wrapper, mat.tag)
                truss_mat = wrapper
            elif e.behavior == "compression":
                wrapper = 4_000_000 + e.tag
                ops.uniaxialMaterial("ENT", wrapper, mat.E)
                truss_mat = wrapper
            ops.element("truss", e.tag, e.nodes[0], e.nodes[1], sec.A, truss_mat)
            continue

        if e.kind == "shell":
            st_name = str(getattr(e, "shell_type", "") or "ShellMITC4")
            if st_name not in ("ShellMITC4", "ShellDKGQ", "ShellNLDKGQ",
                               "ShellDKGT", "ShellNLDKGT"):
                st_name = "ShellDKGT" if len(e.nodes) == 3 else "ShellMITC4"
            need = 3 if st_name in ("ShellDKGT", "ShellNLDKGT") else 4
            if len(e.nodes) < need:
                log.append(f"Element {e.tag} skipped: {st_name} needs {need} nodes")
                continue
            st = shell_sec + e.tag
            ops.nDMaterial("ElasticIsotropic", st, mat.E, mat.nu, mat.rho)
            ops.section("PlateFiber", st, st, e.thickness)
            ops.element(st_name, e.tag, *e.nodes[:need], st)
            continue

        if e.kind in DEVICE_KINDS:
            d = e.device or {}
            x, y = _device_orientation(project, e)
            if e.kind == "bearing":
                base = 12_000_000 + e.tag * 4
                ops.uniaxialMaterial("Elastic", base,
                                     max(float(d.get("kv", 1000.0)), 1e-9))
                ops.uniaxialMaterial("Elastic", base + 1,
                                     max(float(d.get("kt", 1.0e6)), 1e-9))
                ops.uniaxialMaterial("Elastic", base + 2,
                                     max(float(d.get("kry", 1.0e8)), 1e-9))
                ops.uniaxialMaterial("Elastic", base + 3,
                                     max(float(d.get("krz", 1.0e8)), 1e-9))
                ops.element("elastomericBearingBoucWen", e.tag,
                            e.nodes[0], e.nodes[1],
                            float(d.get("k_init", 2.0)),
                            float(d.get("qd", 100.0)),
                            float(d.get("alpha1", 0.02)),
                            float(d.get("alpha2", 0.05)),
                            float(d.get("mu", 2.0)),
                            float(d.get("eta", 1.0)),
                            float(d.get("beta", 0.5)),
                            float(d.get("gamma", 0.5)),
                            "-P", base, "-T", base + 1,
                            "-My", base + 2, "-Mz", base + 3,
                            "-orient", *x, *y)
                continue
            if e.kind == "isolator":
                ops.element("LeadRubberX", e.tag, e.nodes[0], e.nodes[1],
                            float(d.get("fy", 500.0)),
                            float(d.get("alpha", 0.1)),
                            float(d.get("gr", 4.0e-4)),
                            float(d.get("kbulk", 2.0)),
                            float(d.get("d1", 200.0)),
                            float(d.get("d2", 400.0)),
                            float(d.get("ts", 3.0)),
                            float(d.get("tr", 8.0)),
                            int(d.get("n", 10)), *x, *y)
                continue
            # damper
            mat_tag = 12_000_000 + e.tag * 4
            dtype = str(d.get("type", "damper_viscous"))
            if dtype == "damper_oil":
                ops.uniaxialMaterial("BilinearOilDamper", mat_tag,
                                     max(float(d.get("k_el", 500.0)), 1e-9),
                                     max(float(d.get("cd", 10.0)), 0.0),
                                     float(d.get("fr", 100.0)),
                                     float(d.get("p", 0.1)),
                                     float(d.get("gap", 0.0)),
                                     int(d.get("nm", 1)),
                                     1e-6, 1e-10, 15)
            else:
                ops.uniaxialMaterial("ViscousDamper", mat_tag,
                                     max(float(d.get("k_el", 500.0)), 1e-9),
                                     max(float(d.get("cd", 10.0)), 0.0),
                                     float(d.get("alpha", 0.5)),
                                     float(d.get("gap", 0.0)),
                                     int(d.get("nm", 1)),
                                     1e-6, 1e-10, 15)
            ops.element("twoNodeLink", e.tag, e.nodes[0], e.nodes[1],
                        "-mat", mat_tag,
                        "-dir", int(d.get("direction", 1)),
                        "-orient", *x, *y)
            continue

        # beam
        p = project.node_xyz(e.nodes[0])
        q = project.node_xyz(e.nodes[1])
        vx = tuple(e.vecxz) if e.vecxz else tuple(auto_vecxz(p, q))
        key = tuple(round(c, 6) for c in vx)
        if key not in transf_cache:
            transf_cache[key] = transf_tag
            ops.geomTransf("Linear", transf_tag, *vx)
            transf_tag += 1

        if e.kind in ("force_beam", "disp_beam"):
            sec_key = (sec.tag, mat.tag)
            sec_tag = fiber_sections.get(sec_key)
            if sec_tag is None:
                sec_tag = 8_000_000 + len(fiber_sections)
                if _add_fiber_section(sec, mat, sec_tag, log):
                    fiber_sections[sec_key] = sec_tag
                else:
                    sec_tag = None
            if sec_tag is None:
                ops.element("elasticBeamColumn", e.tag, e.nodes[0], e.nodes[1],
                            sec.A, mat.E, mat.G, sec.J, sec.Iy, sec.Iz,
                            transf_cache[key])
                continue
            method = str(e.integration or "Lobatto")
            if method not in ("Lobatto", "Legendre", "NewtonCotes", "Radau"):
                method = "Lobatto"
            points = max(2, min(40, int(e.integration_points or 5)))
            int_key = (sec_tag, method, points)
            int_tag = integrations.get(int_key)
            if int_tag is None:
                int_tag = 9_000_000 + len(integrations)
                ops.beamIntegration(method, int_tag, sec_tag, points)
                integrations[int_key] = int_tag
            if e.kind == "force_beam":
                ops.element("forceBeamColumn", e.tag, e.nodes[0], e.nodes[1],
                            transf_cache[key], int_tag)
            else:
                ops.element("dispBeamColumn", e.tag, e.nodes[0], e.nodes[1],
                            transf_cache[key], int_tag)
            continue

        hinge = (project.hinge_defs.get(project.hinge_assignments.get(e.tag))
                 if e.tag in project.hinge_assignments else None)
        if hinge is not None:
            spec = MATERIALS.get(hinge.material)
            if (spring_hinges and spec is not None and spec.kind == "spring"
                    and hinge.material in SPRING_HINGE_MATERIALS and hinge.curve
                    and _add_spring_hinge(project, e, sec, mat, hinge,
                                          transf_cache[key],
                                          spring_material_cache, log)):
                continue
            if pushover is not None and spec is not None and spec.kind == "fiber":
                hp = hinge.to_dict()
                cache_key = (
                    sec.tag, mat.tag, hinge.material,
                    tuple(sorted((str(k), round(float(v), 9))
                                 for k, v in hinge.params.items())))
                hinge_sec = hinge_cache.get(cache_key)
                if hinge_sec is None:
                    slot = len(hinge_cache)
                    hinge_sec = hinge_sec_tag + slot * 2
                    tag = hinge_mat_tag + slot * 3
                    shear_tag = tag + 1
                    base_sec = hinge_sec + 1
                    if _add_hinge_section(project, sec, mat, hp, tag, shear_tag,
                                          base_sec, hinge_sec, log):
                        hinge_cache[cache_key] = hinge_sec
                    else:
                        hinge_sec = None
                if hinge_sec is not None:
                    length = max(project.element_length(e), 1e-6)
                    ratio = max(0.01, min(0.25, float(
                        hp.get("length_ratio", 0.1))))
                    lp = min(length * ratio, 0.2 * length)
                    ops.element("beamWithHinges", e.tag, e.nodes[0], e.nodes[1],
                                hinge_sec, lp, hinge_sec, lp,
                                mat.E, sec.A, sec.Iz, sec.Iy, mat.G, sec.J,
                                transf_cache[key])
                    continue

        ops.element("elasticBeamColumn", e.tag, e.nodes[0], e.nodes[1],
                    sec.A, mat.E, mat.G, sec.J, sec.Iy, sec.Iz,
                    transf_cache[key])

    # ---- lumped masses (for modal analysis) ---------------------------
    if project.settings.get("mass_from_density", True):
        masses: Dict[int, float] = {}
        for e in project.elements.values():
            if len(e.nodes) < 2 or any(t not in nodes for t in e.nodes):
                continue
            mat = project.material_of(e)
            sec = _ensure_section(project.section_of(e))
            if e.kind in DEVICE_KINDS:
                continue
            if e.kind in SOLID_KINDS:
                vol = project.element_volume(e)
                m = mat.rho * vol / max(len(e.nodes), 1) * 1e-3
                for t in e.nodes:
                    masses[t] = masses.get(t, 0.0) + m
            elif e.kind == "shell":
                if len(e.nodes) >= 3:
                    c1 = _cross(_sub(project.node_xyz(e.nodes[1]), project.node_xyz(e.nodes[0])),
                                _sub(project.node_xyz(e.nodes[2]), project.node_xyz(e.nodes[0])))
                    area = 0.5 * math.sqrt(_dot(c1, c1))
                    n_used = 3
                    if len(e.nodes) >= 4:
                        c2 = _cross(_sub(project.node_xyz(e.nodes[2]), project.node_xyz(e.nodes[0])),
                                    _sub(project.node_xyz(e.nodes[3]), project.node_xyz(e.nodes[0])))
                        area += 0.5 * math.sqrt(_dot(c2, c2))
                        n_used = 4
                    # rho [t/mm^3] * volume [mm^3] = t; 1 OpenSees mass unit = 1000 t
                    m = mat.rho * area * e.thickness / float(n_used) * 1e-3
                    for t in e.nodes[:n_used]:
                        masses[t] = masses.get(t, 0.0) + m
            else:
                m = mat.rho * sec.A * project.element_length(e) / 2.0 * 1e-3
                for t in e.nodes[:2]:
                    masses[t] = masses.get(t, 0.0) + m
        mass_3 = [(t, m) for t, m in masses.items()
                  if m > 0 and node_ndf.get(t, 6) == 3]
        shadow_m = [(solid_shadow[t], m) for t, m in masses.items()
                    if m > 0 and t in solid_shadow]
        mass_6 = [(t, m) for t, m in masses.items()
                  if m > 0 and node_ndf.get(t, 6) == 6]
        if mass_3 or shadow_m:
            ops.model("BasicBuilder", "-ndm", 3, "-ndf", 3)
            for t, m in mass_3:
                ops.mass(t, m, m, m)
            for stag, m in shadow_m:
                ops.mass(stag, m, m, m)
        if mass_6:
            ops.model("BasicBuilder", "-ndm", 3, "-ndf", 6)
            for t, m in mass_6:
                ops.mass(t, m, m, m, 0.0, 0.0, 0.0)

    # ---- loads --------------------------------------------------------
    if scenario:
        _apply_scenario(project, scenario, log, verbose, node_ndf=node_ndf)

    return log


def _scenario_factors(project: Project, scenario: str) -> List[Tuple[str, float]]:
    combo = project.combos.get(scenario)
    if combo is not None:
        return [(c, f) for c, f in combo.factors if c in project.cases]
    return [(scenario, 1.0)]


def _apply_scenario(project: Project, scenario: str, log: List[str],
                    verbose: bool = False, ts_base: int = 1,
                    p_base: int = 1,
                    node_ndf: Optional[Dict[int, int]] = None) -> Tuple[int, int]:
    factors = _scenario_factors(project, scenario)
    if not factors:
        raise ValueError(f"Scenario '{scenario}' has no load cases.")
    if node_ndf is None:
        node_ndf, _ = _node_dof_layout(project)

    ts_tag = ts_base
    p_tag = p_base
    for case_name, factor in factors:
        if abs(factor) < 1e-12:
            continue
        ops.timeSeries("Linear", ts_tag)
        ops.pattern("Plain", p_tag, ts_tag, "-fact", factor)
        _apply_case_loads(project, case_name, log, verbose, node_ndf=node_ndf)
        ts_tag += 1
        p_tag += 1
    return ts_tag, p_tag


def _apply_case_loads(project: Project, case: str, log: List[str],
                      verbose: bool = False,
                      node_ndf: Optional[Dict[int, int]] = None) -> None:
    if node_ndf is None:
        node_ndf, _ = _node_dof_layout(project)
    for nl in project.nodal_loads:
        if nl.case != case:
            continue
        ndf = node_ndf.get(nl.node, 6)
        if any(abs(v) > 0 for v in nl.values[:ndf]):
            ops.load(nl.node, *nl.values[:ndf])
        if ndf == 3 and any(abs(v) > 0 for v in nl.values[3:]):
            log.append(f"Nodal load on 3-DOF solid node {nl.node}: rotational moments ignored.")

    for el in project.elem_loads:
        if el.case != case:
            continue
        e = project.elements.get(el.elem)
        if e is None or len(e.nodes) < 2:
            continue
        if e.kind in SOLID_KINDS:
            log.append(f"Element load on solid {e.tag} skipped: apply nodal loads or self weight")
            continue
        if e.kind == "cable":
            log.append(f"Element load on cable {e.tag} skipped: cable loads "
                       "are applied as nodal/self weight")
            continue
        if e.kind in DEVICE_KINDS:
            log.append(f"Element load on device {e.tag} skipped: bearings, "
                       "isolators and dampers do not take beam loads")
            continue
        # --- distributed ------------------------------------------------
        if el.kind == "uniform":
            if e.kind == "shell":
                _shell_pressure(project, el, e)
                continue
            if el.trapezoid and abs(el.value2) > 0:
                _trapezoid_loads(project, e, el, log)
                continue
            wy, wz, _wx = _local_components(project, e, el.direction,
                                            el.value, el.value2, False)
            if abs(wy) > 0 or abs(wz) > 0:
                ops.eleLoad("-ele", e.tag, "-type", "-beamUniform", wy, wz)
            continue

        # --- point ------------------------------------------------------
        py, pz, _px = _local_components(project, e, el.direction, el.value,
                                        el.value2, False)
        if abs(py) > 0 or abs(pz) > 0:
            ops.eleLoad("-ele", e.tag, "-type", "-beamPoint", py, pz,
                        min(max(el.position, 1e-4), 1 - 1e-4))

    sw = project.self_weight.get(case, 0.0)
    if abs(sw) > 1e-12:
        _apply_self_weight(project, sw, log, node_ndf=node_ndf)


def _project_vec(project: Project, e: Element, vec):
    p = project.node_xyz(e.nodes[0])
    q = project.node_xyz(e.nodes[1])
    _x, y, z = local_axes(p, q, e.vecxz or auto_vecxz(p, q))
    return _dot(vec, y), _dot(vec, z), _dot(vec, _x)


def _apply_self_weight(project: Project, factor: float, log: List[str],
                       node_ndf: Optional[Dict[int, int]] = None) -> None:
    """Apply ρ·A·g (and ρ·A·t·g for shells, ρ·V·g for solids) in the global -Z direction."""
    if node_ndf is None:
        node_ndf, _ = _node_dof_layout(project)
    applied = 0
    # 1 t·mm/s² = 1 N = 1e-3 kN
    kn = 1.0e-3
    for e in project.elements.values():
        if len(e.nodes) < 2 or any(t not in project.nodes for t in e.nodes):
            continue
        if e.kind in DEVICE_KINDS:
            continue
        mat = project.material_of(e)
        sec = _ensure_section(project.section_of(e))
        if mat.rho <= 0:
            continue
        w_unit = mat.rho * G_ACC * kn * factor      # kN per mm³ of material
        if e.kind in SOLID_KINDS:
            vol = project.element_volume(e)
            f = -w_unit * vol / max(len(e.nodes), 1)
            for t in e.nodes:
                if node_ndf.get(t, 6) == 3:
                    ops.load(t, 0.0, 0.0, f)
                else:
                    ops.load(t, 0.0, 0.0, f, 0.0, 0.0, 0.0)
            applied += 1
        elif e.kind == "shell":
            if len(e.nodes) < 3:
                continue
            p0 = project.node_xyz(e.nodes[0])
            p1 = project.node_xyz(e.nodes[1])
            p2 = project.node_xyz(e.nodes[2])
            c1 = _cross(_sub(p1, p0), _sub(p2, p0))
            area = 0.5 * math.sqrt(_dot(c1, c1))
            n_used = 3
            if len(e.nodes) >= 4:
                p3 = project.node_xyz(e.nodes[3])
                c2 = _cross(_sub(p2, p0), _sub(p3, p0))
                area += 0.5 * math.sqrt(_dot(c2, c2))
                n_used = 4
            f = -w_unit * area * e.thickness / float(n_used)
            for t in e.nodes[:n_used]:
                ops.load(t, 0.0, 0.0, f, 0.0, 0.0, 0.0)
            applied += 1
        elif e.kind in ("truss", "cable"):
            length = project.element_length(e)
            f = -w_unit * sec.A * length / 2.0
            for t in e.nodes[:2]:
                ops.load(t, 0.0, 0.0, f, 0.0, 0.0, 0.0)
            applied += 1
        else:
            w = -w_unit * sec.A                 # kN/mm, downward
            wy, wz, _wx = _project_vec(project, e, (0.0, 0.0, w))
            ops.eleLoad("-ele", e.tag, "-type", "-beamUniform", wy, wz)
            applied += 1
    if applied:
        log.append(f"Self weight applied to {applied} element(s), factor {factor}.")


def _local_components(project: Project, e: Element, direction: str,
                      v1: float, v2: float, trapezoid: bool):
    """Convert a load value to the element local (y, z, x) components."""
    if direction == "local-y":
        return v1, 0.0, 0.0
    if direction == "local-z":
        return 0.0, v1, 0.0
    gx = {"Global X": v1, "Global Y": 0.0, "Global Z": 0.0}.get(direction, 0.0)
    gy = {"Global X": 0.0, "Global Y": v1, "Global Z": 0.0}.get(direction, 0.0)
    gz = {"Global X": 0.0, "Global Y": 0.0, "Global Z": v1}.get(direction, 0.0)
    p = project.node_xyz(e.nodes[0])
    q = project.node_xyz(e.nodes[1])
    xa, y, z = local_axes(p, q, e.vecxz or auto_vecxz(p, q))
    g = (gx, gy, gz)
    return _dot(g, y), _dot(g, z), _dot(g, xa)


def _trapezoid_loads(project: Project, e: Element, el: ElementLoad,
                     log: List[str]) -> None:
    """Approximate a trapezoidal load by a series of point loads."""
    n = 11
    length = project.element_length(e)
    if length <= 0:
        return
    w1_y, w1_z, _ = _local_components(project, e, el.direction, el.value, el.value2, False)
    w2_y, w2_z, _ = _local_components(project, e, el.direction, el.value2, el.value2, False)
    for i in range(n):
        xL = (i + 0.5) / n
        wy = w1_y + (w2_y - w1_y) * xL
        wz = w1_z + (w2_z - w1_z) * xL
        seg = length / n
        ops.eleLoad("-ele", e.tag, "-type", "-beamPoint", wy * seg,
                    wz * seg, min(max(xL, 1e-4), 1 - 1e-4))
    log.append(f"Element {e.tag}: trapezoidal load approximated by {n} point loads.")


def _shell_pressure(project: Project, el: ElementLoad, e: Element) -> None:
    """Uniform pressure on a shell is applied as equivalent nodal forces."""
    if len(e.nodes) < 3:
        return
    p0 = project.node_xyz(e.nodes[0])
    p1 = project.node_xyz(e.nodes[1])
    p2 = project.node_xyz(e.nodes[2])
    c1 = _cross(_sub(p1, p0), _sub(p2, p0))
    area = 0.5 * math.sqrt(_dot(c1, c1))
    n_used = 3
    if len(e.nodes) >= 4:
        p3 = project.node_xyz(e.nodes[3])
        c2 = _cross(_sub(p2, p0), _sub(p3, p0))
        area += 0.5 * math.sqrt(_dot(c2, c2))
        n_used = 4
    n = _norm(c1)
    f = el.value * area / float(n_used)
    for t in e.nodes[:n_used]:
        ops.load(t, f * n[0], f * n[1], f * n[2], 0.0, 0.0, 0.0)


# --------------------------------------------------------------------------- #
# validation
# --------------------------------------------------------------------------- #
def check_model(project: Project):
    """Return (errors, warnings) for the current model."""
    errors: List[str] = []
    warnings: List[str] = []
    if not project.nodes:
        errors.append("The model has no nodes.")
    if not project.elements:
        errors.append("The model has no elements.")
    if not project.cases:
        errors.append("The model has no load cases.")

    used = set()
    for t, e in project.elements.items():
        if len(e.nodes) < 2:
            errors.append(f"Element {t} has too few nodes.")
            continue
        for n in e.nodes:
            if n not in project.nodes:
                errors.append(f"Element {t} references missing node {n}.")
        used.update(e.nodes)
        if e.mat not in project.materials:
            errors.append(f"Element {t} references missing material {e.mat}.")
        if e.kind not in SOLID_KINDS and e.sec not in project.sections:
            errors.append(f"Element {t} references missing section {e.sec}.")
        if e.kind in SOLID_KINDS:
            need = 8 if e.kind in BRICK_KINDS else 4
            if len(e.nodes) != need:
                errors.append(f"Solid element {t} ({e.kind}) needs {need} nodes.")
            elif len(set(e.nodes)) != need:
                errors.append(f"Solid element {t} cannot reuse the same node.")
            else:
                mat = project.material_of(e)
                if mat.E <= 0.0:
                    errors.append(f"Solid element {t}: material E must be positive.")
                if not (-1.0 < mat.nu < 0.5):
                    errors.append(f"Solid element {t}: Poisson's ratio nu must be in (-1, 0.5).")
                svol = project.element_signed_volume(e)
                if abs(svol) < 1e-9:
                    errors.append(f"Solid element {t} has zero or degenerate volume.")
                elif svol < 0.0:
                    warnings.append(f"Solid element {t} has inverted node ordering (negative Jacobian).")
            continue
        length = project.element_length(e)
        if length < 1e-9 and e.kind not in DEVICE_KINDS:
            errors.append(f"Element {t} has zero length.")
        if e.kind == "truss" and e.behavior not in ("", "tension", "compression"):
            errors.append(f"Element {t} has an invalid truss behaviour.")
        if e.kind == "cable" and len(e.nodes) != 2:
            errors.append(f"Cable {t} needs exactly two nodes.")
        if e.kind in ("force_beam", "disp_beam"):
            if len(e.nodes) != 2:
                errors.append(f"Element {t}: a nonlinear frame member needs "
                              "two nodes.")
            if e.integration not in ("Lobatto", "Legendre", "NewtonCotes", "Radau"):
                errors.append(f"Element {t} has an invalid beam integration.")
            if not 2 <= int(e.integration_points) <= 40:
                errors.append(f"Element {t} needs 2 to 40 integration points.")
        if e.kind in DEVICE_KINDS:
            if len(e.nodes) != 2:
                errors.append(f"Element {t}: a device needs exactly two nodes.")
                continue
            d = e.device or {}
            if e.kind == "bearing":
                if float(d.get("k_init", 0.0)) <= 0:
                    errors.append(f"Bearing {t} needs a positive initial stiffness.")
                if float(d.get("kv", 0.0)) <= 0:
                    errors.append(f"Bearing {t} needs a positive vertical stiffness.")
            elif e.kind == "isolator":
                if float(d.get("fy", 0.0)) <= 0:
                    errors.append(f"Isolator {t} needs a positive yield strength.")
                if float(d.get("gr", 0.0)) <= 0 or float(d.get("kbulk", 0.0)) <= 0:
                    errors.append(f"Isolator {t} needs positive rubber moduli.")
                if float(d.get("d2", 0.0)) <= float(d.get("d1", 0.0)):
                    errors.append(f"Isolator {t} needs D2 > D1.")
                if float(d.get("ts", 0.0)) <= 0 or float(d.get("tr", 0.0)) <= 0:
                    errors.append(f"Isolator {t} needs positive layer thicknesses.")
                if int(d.get("n", 0)) < 1:
                    errors.append(f"Isolator {t} needs at least one rubber layer.")
            else:
                if float(d.get("k_el", 0.0)) <= 0:
                    errors.append(f"Damper {t} needs a positive elastic stiffness.")
                if float(d.get("cd", 0.0)) < 0:
                    errors.append(f"Damper {t} has a negative damping coefficient.")
                if not 0.01 <= float(d.get("alpha", 0.5)) <= 2.0:
                    errors.append(f"Damper {t} velocity exponent must be 0.01-2.0.")
                if not 1 <= int(d.get("direction", 1)) <= 6:
                    errors.append(f"Damper {t} has an invalid direction.")

    used.update(s.node for s in project.springs.values()
                if s.node in project.nodes)
    orphans = [t for t in project.nodes if t not in used]
    if orphans:
        errors.append(f"{len(orphans)} node(s) are not connected to any element "
                      f"(e.g. {orphans[:6]}). Delete them or connect them.")

    supported = [n for n in project.nodes.values() if any(n.support)]
    if project.nodes and not supported and not project.springs:
        warnings.append("No supports are defined - the structure is unstable.")

    for tag, spring in project.springs.items():
        if spring.node not in project.nodes:
            errors.append(f"Spring {tag} references missing node {spring.node}.")
        if not 1 <= int(spring.dof) <= 6:
            errors.append(f"Spring {tag} has an invalid DOF {spring.dof}.")
        if spring.kind == "linear" and spring.k <= 0:
            errors.append(f"Spring {tag} needs a positive stiffness.")
        if spring.kind == "multilinear" and len(spring.curve) < 2:
            errors.append(f"Spring {tag} needs at least two curve points.")
        if spring.kind == "py":
            if int(spring.dof) > 3:
                errors.append(f"Spring {tag}: PySimple1 needs a translational DOF.")
            if spring.pult <= 0 or spring.y50 <= 0:
                errors.append(f"Spring {tag} needs positive pult and y50.")
            if spring.behavior:
                errors.append(f"Spring {tag}: P-Y springs do not use a "
                              "tension/compression wrapper.")
        if spring.behavior not in ("", "tension", "compression"):
            errors.append(f"Spring {tag} has an invalid tension/compression "
                          "behaviour.")
        if spring.behavior == "compression" and spring.kind == "multilinear":
            errors.append(f"Spring {tag}: OpenSees has no compression-only "
                          "wrapper for a multi-linear curve; use linear "
                          "compression-only or ENT.")

    for tag, constraint in project.constraints.items():
        if constraint.master not in project.nodes:
            errors.append(f"Constraint {tag} references missing master node "
                          f"{constraint.master}.")
        if not constraint.slaves:
            errors.append(f"Constraint {tag} has no slave nodes.")
        for slave in constraint.slaves:
            if slave not in project.nodes:
                errors.append(f"Constraint {tag} references missing slave node "
                              f"{slave}.")
            if slave == constraint.master:
                errors.append(f"Constraint {tag} uses the master as a slave.")
        if constraint.kind == "equal_dof" and not any(
                1 <= int(d) <= 6 for d in constraint.dofs):
            errors.append(f"Constraint {tag} has no valid DOFs.")
        if constraint.kind == "rigid_diaphragm" and int(constraint.perp) not in (1, 2, 3):
            errors.append(f"Constraint {tag} has an invalid diaphragm axis.")

    has_loads = bool(project.nodal_loads or project.elem_loads or project.self_weight)
    if not has_loads:
        warnings.append("No loads are applied.")

    return errors, warnings


# --------------------------------------------------------------------------- #
# analysis
# --------------------------------------------------------------------------- #
def run_static(project: Project, scenario: str) -> StaticResults:
    errors, _warnings = check_model(project)
    if errors:
        raise ValueError("Model check failed:\n• " + "\n• ".join(errors))
    node_ndf, solid_shadow = _node_dof_layout(project)
    log: List[str] = []
    log += build(project, scenario)
    ops.wipeAnalysis()
    ops.constraints("Transformation" if (project.constraints or solid_shadow) else "Plain")
    ops.numberer("RCM")
    ops.system("BandGen")
    nonlinear = bool(project.springs) or any(
        e.behavior or e.kind == "cable" or e.kind in ("force_beam", "disp_beam")
        for e in project.elements.values())
    if nonlinear:
        ops.test("NormDispIncr", 1e-8, 25, 0)
        ops.algorithm("Newton")
    else:
        ops.algorithm("Linear")
    steps = float(project.settings.get("static_steps", 1.0) or 1.0)
    ops.integrator("LoadControl", steps)
    ops.analysis("Static")
    code = ops.analyze(1)
    if code != 0:
        raise RuntimeError(f"Static analysis failed (OpenSees return code {code}).")
    ops.reactions()          # compute nodal reactions before reading them

    res = StaticResults(scenario=scenario, log="\n".join(log))
    for tag in project.nodes:
        res.displacements[tag] = _node_disp6(tag)
        res.reactions[tag] = _node_reaction6(tag)
    for tag, e in project.elements.items():
        res.element_kind[tag] = e.kind
        try:
            if e.kind in SOLID_KINDS:
                raw = [float(v) for v in (ops.eleResponse(tag, "stresses") or ())]
                if len(raw) >= 6 and len(raw) % 6 == 0:
                    ngp = len(raw) // 6
                    r = [sum(raw[gp * 6 + comp] for gp in range(ngp)) / ngp
                         for comp in range(6)]
                else:
                    r = []
            elif e.kind == "truss":
                r = ops.eleResponse(tag, "axialForce")
            elif e.kind == "cable":
                r = ops.eleResponse(tag, "axialForce")
            elif e.kind == "shell":
                r = ops.eleResponse(tag, "forces")
            elif e.kind in DEVICE_KINDS:
                r = None
                for response in ("force", "forces", "localForce"):
                    try:
                        r = ops.eleResponse(tag, response)
                    except Exception:
                        r = None
                    if r is not None:
                        break
            else:
                r = ops.eleResponse(tag, "localForce")
            res.element_forces[tag] = [float(v) for v in r] if r is not None else []
        except Exception:
            res.element_forces[tag] = []
    res.max_disp = max((max(abs(v) for v in d) for d in res.displacements.values()),
                       default=0.0)
    return res


def run_pushover(project: Project, config: Optional[dict] = None,
                 progress: Optional[Callable[[int, int], None]] = None
                 ) -> PushoverResults:
    """Run a displacement-controlled pushover with lumped plastic hinges.

    Beam elements are rebuilt as ``beamWithHinges``; the hinge sections are
    fiber sections using the selected bilinear, trilinear, Takeda-like or
    flag-shaped hysteresis law.
    """
    errors, _warnings = check_model(project)
    if errors:
        raise ValueError("Model check failed:\n• " + "\n• ".join(errors))

    cfg = project.pushover_settings()
    if config:
        cfg.update(config)
    hinges = {}
    for element, def_tag in project.hinge_assignments.items():
        e = project.elements.get(element)
        h = project.hinge_defs.get(def_tag)
        if (e is not None and h is not None and e.kind == "beam"
                and len(e.nodes) >= 2
                and MATERIALS.get(h.material) is not None
                and (MATERIALS[h.material].kind == "fiber"
                     or (MATERIALS[h.material].kind == "spring"
                         and h.material in SPRING_HINGE_MATERIALS
                         and h.curve))):
            hinges[element] = h
    if not hinges:
        raise ValueError("No hinges are assigned. Create hinge definitions and "
                         "assign them to beam elements before running pushover.")
    lateral = str(cfg.get("lateral_case") or "")
    gravity = str(cfg.get("gravity_case") or "")
    if not lateral:
        raise ValueError("Select a lateral load case or combination.")
    node = int(cfg.get("control_node") or 0)
    if node not in project.nodes:
        raise ValueError("Select a valid pushover control node.")
    dof = int(cfg.get("control_dof") or 1)
    if dof not in (1, 2, 3):
        raise ValueError("Pushover control DOF must be UX, UY or UZ.")
    target = float(cfg.get("target_displacement") or 0.0)
    if abs(target) < 1e-9:
        raise ValueError("Enter a non-zero target displacement.")
    steps = max(1, int(cfg.get("steps") or 20))

    log: List[str] = []
    log += build(project, None, pushover=cfg, spring_hinges=True)
    ops.wipeAnalysis()

    if gravity:
        _apply_scenario(project, gravity, log)
        ops.constraints("Transformation")
        ops.numberer("RCM")
        ops.system("BandGen")
        ops.test("NormDispIncr", 1e-6, 50, 0)
        ops.algorithm("Newton")
        ops.integrator("LoadControl", 1.0)
        ops.analysis("Static")
        rc = ops.analyze(1)
        if rc != 0:
            raise RuntimeError(
                f"Gravity analysis '{gravity}' failed (OpenSees return code {rc}).")
        ops.loadConst("-time", 0.0)
        log.append(f"Gravity load case '{gravity}' applied and held constant.")
        ops.wipeAnalysis()

    ts_next, p_next = _apply_scenario(project, lateral, log, ts_base=101, p_base=101)
    lateral_cases = {c for c, _f in _scenario_factors(project, lateral)}
    has_control_load = any(
        l.node == node and abs(l.values[dof - 1]) > 1e-12
        for l in project.nodal_loads if l.case in lateral_cases)
    if not has_control_load:
        control = [0.0] * 6
        control[dof - 1] = 1.0e-3
        ops.load(node, *control)
        log.append(f"Added a 0.001 kN control-direction reference load at "
                   f"node {node} DOF {dof}.")

    ops.constraints("Transformation")
    ops.numberer("RCM")
    ops.system("BandGen")
    ops.test("NormDispIncr", 1e-6, 50, 0)
    ops.algorithm("Newton")
    du = target / steps
    ops.integrator("DisplacementControl", node, dof, du)
    ops.analysis("Static")

    hinge_tags = sorted(hinges)
    lp_cache = {}
    spring_extra_nodes: List[int] = []
    for tag in hinge_tags:
        h = hinges[tag]
        if MATERIALS[h.material].kind == "spring":
            e = project.elements[tag]
            for end, original in enumerate(e.nodes[:2]):
                support_node = project.nodes.get(original)
                if support_node is not None and any(support_node.support):
                    spring_extra_nodes.append(20_000_000 + tag * 4 + end * 2)
            continue
        length = project.element_length(project.elements[tag])
        ratio = max(0.01, min(0.25, float(hinges[tag].length_ratio)))
        lp_cache[tag] = min(length * ratio, 0.2 * length)

    result = PushoverResults(
        gravity_case=gravity, lateral_case=lateral,
        control_node=node, control_dof=dof,
        hinge_model=", ".join(sorted({h.material for h in hinges.values()})))
    for tag in hinge_tags:
        e = project.elements[tag]
        sec = _ensure_section(project.section_of(e))
        h = hinges[tag]
        if MATERIALS[h.material].kind == "spring":
            points = sorted(
                (pt for pt in h.curve
                 if len(pt) >= 2 and float(pt[0]) > 0.0 and float(pt[1]) > 0.0),
                key=lambda pt: float(pt[0]))
            result.hinge_yield[tag] = (float(points[0][1]) if points
                                       else abs(float(h.params.get("fy", 1.0))))
            continue
        fy = abs(float(h.params.get("fy")
                      or h.params.get("sigAct")
                      or h.params.get("fpc")
                      or h.params.get("fc")
                      or 0.235))
        my = fy * sec.Iy / max(sec.h / 2.0, 1e-6)
        mz = fy * sec.Iz / max(sec.b / 2.0, 1e-6)
        result.hinge_yield[tag] = max(my, mz)

    def record(step_no: int) -> None:
        ops.reactions()
        displacement = float(ops.nodeDisp(node, dof))
        base_shear = -sum(
            float(ops.nodeReaction(tag, dof))
            for tag, n in project.nodes.items() if any(n.support))
        base_shear -= sum(float(ops.nodeReaction(tag, dof))
                          for tag in spring_extra_nodes)
        displacements = {
            tag: _node_disp6(tag)
            for tag in project.nodes
        }
        rotations: Dict[int, List[float]] = {}
        moments: Dict[int, List[float]] = {}
        for tag in hinge_tags:
            rot = []
            mom = []
            if MATERIALS[hinges[tag].material].kind == "spring":
                for end, zl_offset in ((0, 0), (1, 1)):
                    zl_tag = 30_000_000 + tag * 4 + zl_offset
                    try:
                        deform = [float(v) for v in ops.eleResponse(
                            zl_tag, "deformation")]
                    except Exception:
                        deform = []
                    if deform:
                        value = max(deform[1:3], key=abs) if len(deform) >= 3 else deform[-1]
                        rot.append(abs(value))
                    else:
                        rot.append(0.0)
                try:
                    force = [float(v) for v in ops.eleResponse(tag, "localForce")]
                except Exception:
                    force = []
                if len(force) >= 12:
                    for a, b in ((4, 5), (10, 11)):
                        pair = (force[a], force[b])
                        mom.append(max(pair, key=abs))
                else:
                    mom = [0.0, 0.0]
            else:
                for sec_num in (1, 6):
                    try:
                        force = ops.eleResponse(tag, "section", sec_num, "force")
                        deform = ops.eleResponse(tag, "section", sec_num,
                                                 "deformation")
                    except Exception:
                        force, deform = [], []
                    m = max((abs(float(v)) for v in force[1:3]), default=0.0) \
                        if force else 0.0
                    k = max((abs(float(v)) for v in deform[1:3]), default=0.0) \
                        if deform else 0.0
                    mom.append(m)
                    rot.append(k * lp_cache.get(tag, 0.0))
            rotations[tag] = rot
            moments[tag] = mom
        result.steps.append(PushoverStep(
            step_no, displacement, base_shear, displacements, rotations, moments))

    record(0)
    for step_no in range(1, steps + 1):
        rc = ops.analyze(1)
        if rc != 0:
            raise RuntimeError(
                f"Pushover failed at step {step_no} of {steps} "
                f"(control displacement {result.steps[-1].displacement:.3f} mm, "
                f"OpenSees return code {rc}).")
        record(step_no)
        if progress is not None:
            progress(step_no, steps)

    result.log = "\n".join(log)
    return result


def run_modal(project: Project, nmodes: int = 6) -> ModalResults:
    errors, _warnings = check_model(project)
    if errors:
        raise ValueError("Model check failed:\n• " + "\n• ".join(errors))
    node_ndf, solid_shadow = _node_dof_layout(project)
    log: List[str] = []
    log += build(project, None)
    ops.wipeAnalysis()
    ops.constraints("Transformation" if (project.constraints or solid_shadow) else "Plain")
    ops.numberer("RCM")
    ops.system("BandGen")
    ops.algorithm("Linear")
    ops.analysis("Transient")
    free = sum(
        node_ndf[tag] - sum(1 for b in n.support[:node_ndf[tag]] if b)
        for tag, n in project.nodes.items()
    )
    n = max(1, min(int(nmodes), max(1, free - 1)))
    solver = str(project.settings.get("eigen_solver", "fullGenLapack"))
    solver_flag = {"genBandArpack": "-genBandArpack",
                   "symmBandLapack": "-symmBandLapack",
                   "fullGenLapack": "-fullGenLapack"}.get(solver)
    log.append(f"Requested {nmodes} modes, solving {n} (free DOF: {free}, "
               f"solver: {solver}).")
    try:
        eig = ops.eigen(solver_flag, n) if solver_flag else ops.eigen(n)
        if not eig and solver_flag != "fullGenLapack":
            log.append(f"Eigen solver {solver} returned no modes; using fullGenLapack.")
            eig = ops.eigen("-fullGenLapack", n)
    except Exception:
        log.append(f"Eigen solver {solver} failed; using fullGenLapack.")
        eig = ops.eigen("-fullGenLapack", n)

    res = ModalResults(log="\n".join(log))
    if not eig:
        raise RuntimeError("No eigenvalues were computed - check the model mass.")

    for i, lam in enumerate(eig, start=1):
        lam = float(lam)
        w = math.sqrt(max(lam, 0.0))
        mr = ModeResult(i, lam, w, (2 * math.pi / w) if w > 0 else 0.0,
                        (w / (2 * math.pi)) if w > 0 else 0.0)
        res.modes.append(mr)
        shape: Dict[int, List[float]] = {}
        for tag in project.nodes:
            shape[tag] = _node_eigen6(tag, i)
        peak = max((math.sqrt(sum(v * v for v in s[:3])) for s in shape.values()), default=0.0)
        if peak > 0:
            for tag in shape:
                shape[tag] = [v / peak for v in shape[tag]]
        res.shapes[i] = shape
    return res


# --------------------------------------------------------------------------- #
# Tcl export
# --------------------------------------------------------------------------- #
def _recorder_table(path: Path, steps: int, width: int) -> np.ndarray:
    try:
        data = np.loadtxt(path, ndmin=2)
    except Exception as exc:
        raise RuntimeError(f"Could not read recorder {path.name}: {exc}") from exc
    if data.size == 0:
        return np.zeros((0, width))
    if data.ndim == 1:
        data = data.reshape(1, -1)
    if data.shape[0] < steps:
        steps = data.shape[0]
    data = data[:steps]
    if data.shape[1] != width:
        raise RuntimeError(
            f"Recorder {path.name} has {data.shape[1]} columns, expected {width}.")
    return data


def run_time_history(project: Project,
                     config: Optional[dict] = None,
                     progress: Optional[Callable[[int, int], None]] = None
                     ) -> TimeHistoryResults:
    """Run a uniform-excitation transient analysis.

    The case is stored in ``project.time_history``.  The ground motion is
    either a generated sine or a file read by :mod:`app.groundmotion`.
    Recorders write displacement, velocity and acceleration for every node.
    """
    errors, _warnings = check_model(project)
    if errors:
        raise ValueError("Model check failed:\n• " + "\n• ".join(errors))

    cfg = project.time_history.to_dict()
    if config:
        cfg.update(config)
    case = TimeHistoryCase.from_dict(cfg)
    log: List[str] = []
    log += build(project, None, spring_hinges=True)
    ops.wipeAnalysis()

    # Optional gravity preload, held constant and reset to transient time 0.
    if case.gravity_case:
        if (case.gravity_case not in project.cases
                and case.gravity_case not in project.combos):
            raise ValueError(f"Gravity case '{case.gravity_case}' does not exist.")
        _apply_scenario(project, case.gravity_case, log)
        ops.constraints("Transformation")
        ops.numberer("RCM")
        ops.system("BandGen")
        ops.test("NormDispIncr", 1.0e-6, 50, 0)
        ops.algorithm("Newton")
        ops.integrator("LoadControl", 1.0)
        ops.analysis("Static")
        rc = ops.analyze(1)
        if rc != 0:
            raise RuntimeError(
                f"Gravity analysis '{case.gravity_case}' failed "
                f"(OpenSees return code {rc}).")
        ops.loadConst("-time", 0.0)
        log.append(f"Gravity case '{case.gravity_case}' applied and held constant.")
        ops.wipeAnalysis()

    motion = load_ground_motion(case, project.ground_motions)
    values = [v * G_ACC * float(case.scale) for v in motion.values]
    if not values:
        raise ValueError("The ground motion has no values.")
    n_requested = len(values)
    log.append(
        f"Time history: {motion.note}; direction {case.direction}; "
        f"{n_requested} steps at dt={motion.dt:g} s; scale={case.scale:g}.")

    # Path time series and uniform base excitation.  Use high tags so the
    # gravity preload's Linear time series/pattern tags remain untouched.
    ops.timeSeries("Path", 1001, "-dt", motion.dt, "-values", *values)
    ops.pattern("UniformExcitation", 1001, int(case.direction), "-accel", 1001)

    # Rayleigh damping from the first mode.  A model without mass cannot
    # produce a meaningful time history, so a failed eigen solve is an error.
    beta_k = None
    if case.damping_ratio > 0.0:
        try:
            ops.constraints("Transformation")
            ops.numberer("RCM")
            ops.system("BandGen")
            ops.test("NormDispIncr", 1.0e-6, 50, 0)
            ops.algorithm("Linear")
            ops.integrator("Newmark", 0.5, 0.25)
            ops.analysis("Transient")
            eig = ops.eigen("-fullGenLapack", 1)
            lam = float(eig[0]) if hasattr(eig, "__getitem__") else float(eig)
            omega = math.sqrt(max(lam, 0.0))
            if omega <= 0.0:
                raise RuntimeError("the first eigenvalue is not positive")
            beta_k = 2.0 * float(case.damping_ratio) / omega
            log.append(
                f"Rayleigh damping: zeta={case.damping_ratio:g} on mode "
                f"{case.damping_mode}, betaK={beta_k:.6g}.")
        except Exception as exc:
            raise RuntimeError(
                "Time-history analysis needs mass for damping/eigen analysis. "
                "Enable 'Build lumped masses from material densities' in "
                f"Analysis > Settings and give the material a density ({exc}).")
        finally:
            ops.wipeAnalysis()
    else:
        log.append("Rayleigh damping: none.")

    temp_dir = Path(tempfile.mkdtemp(prefix="osstudio_th_"))
    node_ids = sorted(project.nodes)
    dofs = [1, 2, 3, 4, 5, 6]
    recorder_paths = {
        kind: temp_dir / f"nodes_{kind}.out"
        for kind in ("disp", "vel", "accel")
    }
    force_ids: List[int] = []
    force_widths: Dict[int, int] = {}
    for eid in sorted(project.elements):
        try:
            raw = ops.eleResponse(eid, "localForce")
        except Exception:
            raw = []
        if raw:
            force_ids.append(eid)
            force_widths[eid] = len(raw)
    element_path = temp_dir / "elements_localForce.out" if force_ids else None
    completed = 0
    try:
        for kind, path in recorder_paths.items():
            ops.recorder("Node", "-file", str(path), "-time",
                         "-node", *node_ids, "-dof", *dofs, kind)
        if element_path is not None:
            ops.recorder("Element", "-file", str(element_path), "-time",
                         "-ele", *force_ids, "localForce")

        ops.constraints("Transformation")
        ops.numberer("RCM")
        ops.system("BandGen")
        ops.test("NormDispIncr", 1.0e-6, 50, 0)
        ops.algorithm("Newton")
        ops.integrator("Newmark", 0.5, 0.25)
        ops.analysis("Transient")
        if beta_k is not None:
            ops.rayleigh(0.0, beta_k, 0.0, 0.0)

        for step in range(n_requested):
            status = int(ops.analyze(1, motion.dt))
            if status != 0:
                ops.test("NormDispIncr", 1.0e-5, 1000, 0)
                ops.algorithm("ModifiedNewton", "-initial")
                status = int(ops.analyze(1, motion.dt))
                if status != 0:
                    ops.algorithm("Broyden", 8)
                    status = int(ops.analyze(1, motion.dt))
                if status != 0:
                    ops.algorithm("NewtonLineSearch", 0.8)
                    status = int(ops.analyze(1, motion.dt))
                ops.test("NormDispIncr", 1.0e-6, 50, 0)
                ops.algorithm("Newton")
            if status != 0:
                log.append(
                    f"Transient stopped at step {step + 1}/{n_requested} "
                    f"(OpenSees return code {status}).")
                break
            completed += 1
            if progress is not None:
                progress(completed, n_requested)
    finally:
        ops.wipeAnalysis()
        ops.remove("recorders")

    if completed == 0:
        raise RuntimeError(
            "Time-history analysis failed at the first step; no history was recorded.")

    width = 1 + len(node_ids) * len(dofs)
    tables = {
        kind: _recorder_table(path, completed, width)
        for kind, path in recorder_paths.items()
    }
    disp = tables["disp"]
    vel = tables["vel"]
    accel = tables["accel"]
    time_values = disp[:, 0].tolist()
    node_disp = {
        nid: disp[:, 1 + i * 6:1 + (i + 1) * 6].tolist()
        for i, nid in enumerate(node_ids)
    }
    node_vel = {
        nid: vel[:, 1 + i * 6:1 + (i + 1) * 6].tolist()
        for i, nid in enumerate(node_ids)
    }
    node_accel = {
        nid: accel[:, 1 + i * 6:1 + (i + 1) * 6].tolist()
        for i, nid in enumerate(node_ids)
    }
    element_forces: Dict[int, List[List[float]]] = {}
    if element_path is not None:
        elem_width = 1 + sum(force_widths.values())
        elem_data = _recorder_table(element_path, completed, elem_width)
        start = 1
        for eid in force_ids:
            width_i = force_widths[eid]
            element_forces[eid] = elem_data[
                :, start:start + width_i].tolist()
            start += width_i
    peak_disp = float(np.max(np.abs(disp[:, 1:]))) if disp.shape[1] > 1 else 0.0
    peak_vel = float(np.max(np.abs(vel[:, 1:]))) if vel.shape[1] > 1 else 0.0
    peak_accel = float(np.max(np.abs(accel[:, 1:]))) if accel.shape[1] > 1 else 0.0
    shutil.rmtree(temp_dir, ignore_errors=True)

    return TimeHistoryResults(
        case_name=case.name,
        ground_motion=motion.note,
        direction=int(case.direction),
        dt=motion.dt,
        n_steps=completed,
        n_steps_requested=n_requested,
        time=time_values,
        node_disp=node_disp,
        node_vel=node_vel,
        node_accel=node_accel,
        element_forces=element_forces,
        peak_disp=peak_disp,
        peak_vel=peak_vel,
        peak_accel=peak_accel,
        log="\n".join(log))


def _response_spectrum_cqc(ti: float, tj: float, damping: float) -> float:
    if ti <= 0.0 or tj <= 0.0:
        return 0.0
    if abs(ti - tj) <= 1.0e-9:
        return 1.0
    r = tj / ti
    return (8.0 * damping * damping * (1.0 + r) * r ** 1.5
            / ((1.0 - r * r) ** 2
               + 4.0 * damping * damping * r * (1.0 + r) ** 2))


def run_response_spectrum(project: Project,
                          config: Optional[dict] = None,
                          progress: Optional[Callable[[int, int], None]] = None
                          ) -> ResponseSpectrumResults:
    """Run a response-spectrum analysis and combine the modal responses.

    OpenSees computes the modal displacements mode by mode.  This function
    records the modal node displacements and element local forces, then
    applies SRSS or CQC combination with a sign taken from the dominant
    modal contributor.
    """
    errors, _warnings = check_model(project)
    if errors:
        raise ValueError("Model check failed:\n• " + "\n• ".join(errors))

    cfg = project.response_spectrum.to_dict()
    if config:
        cfg.update(config)
    case = ResponseSpectrumCase.from_dict(cfg)
    if len(case.periods) != len(case.accelerations):
        raise ValueError("The spectrum needs one Sa value per period.")
    if len(case.periods) < 2:
        raise ValueError("The spectrum needs at least two (period, Sa) points.")
    pairs = sorted(zip(case.periods, case.accelerations))
    periods = [float(p) for p, _ in pairs]
    accelerations = [float(a) for _, a in pairs]
    if periods[0] < 0.0 or any(p <= periods[0] for p in periods[1:]):
        raise ValueError("Spectrum periods must be non-negative and strictly increasing.")
    if any(a < 0.0 for a in accelerations):
        raise ValueError("Spectral accelerations must be non-negative.")
    if case.combination not in ("SRSS", "CQC"):
        raise ValueError("Combination must be SRSS or CQC.")

    log: List[str] = []
    log += build(project, None)
    ops.wipeAnalysis()
    ops.constraints("Transformation")
    ops.numberer("RCM")
    ops.system("BandGen")
    ops.test("NormDispIncr", 1.0e-8, 50, 0)
    ops.algorithm("Linear")
    ops.integrator("Newmark", 0.5, 0.25)
    ops.analysis("Transient")

    node_ndf, _solid_shadow = _node_dof_layout(project)
    free = sum(
        node_ndf[tag] - sum(1 for b in node.support[:node_ndf[tag]] if b)
        for tag, node in project.nodes.items()
    )
    n_modes = max(1, min(int(case.n_modes), max(1, free - 1)))
    log.append(f"Response spectrum: {len(periods)} spectrum points, "
               f"{n_modes} modes, direction {case.direction}, "
               f"{case.combination} combination.")
    try:
        eig = ops.eigen("-fullGenLapack", n_modes)
    except Exception:
        eig = ops.eigen(n_modes)
    if not eig:
        raise RuntimeError("No eigenvalues were computed for the response spectrum.")
    props = ops.modalProperties("-return") or {}
    modal_periods = [float(p) for p in props.get("eigenPeriod", [])[:n_modes]]
    if len(modal_periods) < n_modes:
        modal_periods = [2.0 * math.pi / math.sqrt(max(float(lam), 1e-12))
                         for lam in eig[:n_modes]]

    sa_model = [a * G_ACC * float(case.scale) for a in accelerations]
    node_ids = sorted(project.nodes)
    element_ids = sorted(project.elements)
    modal_disp: List[Dict[int, List[float]]] = []
    modal_forces: List[Dict[int, List[float]]] = []
    for mode in range(1, n_modes + 1):
        ops.responseSpectrumAnalysis(
            int(case.direction), "-Tn", *periods, "-Sa", *sa_model,
            "-mode", mode)
        modal_disp.append({
            nid: _node_disp6(nid)
            for nid in node_ids
        })
        forces: Dict[int, List[float]] = {}
        for eid in element_ids:
            try:
                raw = ops.eleResponse(eid, "localForce")
            except Exception:
                raw = []
            if raw:
                forces[eid] = [float(v) for v in raw]
        modal_forces.append(forces)
        if progress is not None:
            progress(mode, n_modes)

    if case.combination == "CQC":
        rho = [[_response_spectrum_cqc(modal_periods[i], modal_periods[j],
                                       float(case.damping_ratio))
                for j in range(n_modes)] for i in range(n_modes)]
    else:
        rho = [[1.0 if i == j else 0.0 for j in range(n_modes)]
               for i in range(n_modes)]

    def combine(series: List[float]) -> float:
        if not series:
            return 0.0
        total = 0.0
        for i in range(len(series)):
            for j in range(len(series)):
                total += rho[i][j] * series[i] * series[j]
        magnitude = math.sqrt(max(total, 0.0))
        dominant = max(range(len(series)), key=lambda i: abs(series[i]))
        return magnitude if series[dominant] >= 0.0 else -magnitude

    combined_disp: Dict[int, List[float]] = {}
    for nid in node_ids:
        combined_disp[nid] = [
            combine([modal_disp[mode][nid][dof] for mode in range(n_modes)])
            for dof in range(6)
        ]
    force_ids = sorted({eid for forces in modal_forces for eid in forces})
    combined_forces: Dict[int, List[float]] = {}
    for eid in force_ids:
        width = max((len(forces[eid]) for forces in modal_forces
                     if eid in forces), default=0)
        combined_forces[eid] = [
            combine([modal_forces[mode].get(eid, [0.0] * width)[comp]
                     for mode in range(n_modes)])
            for comp in range(width)
        ]

    dir_key = {1: "MX", 2: "MY", 3: "MZ"}.get(int(case.direction), "MX")
    ratios = [float(v) for v in props.get(f"partiMassRatios{dir_key}", [])[:n_modes]]
    cumulative = [float(v) for v in props.get(
        f"partiMassRatiosCumu{dir_key}", [])[:n_modes]]
    peak_disp = max(
        (max(abs(v) for v in values) for values in combined_disp.values()),
        default=0.0)
    log.append("Modal periods: " + ", ".join(f"{p:.4g}" for p in modal_periods))
    log.append(f"Peak combined displacement: {peak_disp:.4g} mm.")
    if peak_disp <= 0.0:
        log.append("No displacement response in the selected direction; "
                   "check the excitation direction and the spectrum.")
    ops.wipeAnalysis()

    return ResponseSpectrumResults(
        case_name=case.name,
        direction=int(case.direction),
        damping_ratio=float(case.damping_ratio),
        combination=case.combination,
        n_modes=n_modes,
        periods=periods,
        accelerations=accelerations,
        modal_periods=modal_periods,
        modal_mass_ratios=ratios,
        modal_cumulative_ratios=cumulative,
        node_disp=combined_disp,
        element_forces=combined_forces,
        element_kind={eid: project.elements[eid].kind
                      for eid in combined_forces if eid in project.elements},
        peak_disp=peak_disp,
        log="\n".join(log))


def export_tcl(project: Project) -> str:
    node_ndf, solid_shadow = _node_dof_layout(project)
    has_6 = any(ndf == 6 for ndf in node_ndf.values()) or not node_ndf
    has_3 = any(ndf == 3 for ndf in node_ndf.values()) or bool(solid_shadow)

    L: List[str] = []
    A = L.append
    A("# OpenSees Tcl model generated by OpenSees Studio")
    A("# Units: kN, mm, tonne, s")
    A("wipe")
    A("model BasicBuilder -ndm 3 -ndf 6")
    A("")
    A("# ---------------- materials ----------------")
    for m in project.materials.values():
        cmd = _material_command(m)
        A("uniaxialMaterial " + " ".join(_tcl(v) for v in cmd[1:]))
    A("")
    A("# ---------------- nodes --------------------")
    for n in project.nodes.values():
        if node_ndf.get(n.tag, 6) == 6:
            A(f"node {n.tag} {_num(n.x)} {_num(n.y)} {_num(n.z)}")
    if has_3:
        A("model BasicBuilder -ndm 3 -ndf 3")
        for n in project.nodes.values():
            if node_ndf.get(n.tag, 6) == 3:
                A(f"node {n.tag} {_num(n.x)} {_num(n.y)} {_num(n.z)}")
        for tag, stag in solid_shadow.items():
            n = project.nodes[tag]
            A(f"node {stag} {_num(n.x)} {_num(n.y)} {_num(n.z)}")
        if has_6:
            A("model BasicBuilder -ndm 3 -ndf 6")
    A("")
    A("# ---------------- supports -----------------")
    for n in project.nodes.values():
        ndf = node_ndf.get(n.tag, 6)
        if any(n.support[:ndf]):
            A(f"fix {n.tag} " + " ".join("1" if b else "0" for b in n.support[:ndf]))
    A("")

    if project.springs:
        A("# ---------------- point springs ----------------")
        for index, spring in enumerate(sorted(project.springs.values(),
                                              key=lambda s: s.tag)):
            ground = 10_000_000 + index
            mat = 6_000_000 + index * 2
            use_mat = mat
            behavior = str(getattr(spring, "behavior", "") or "")
            xyz = project.node_xyz(spring.node)
            A(f"node {ground} {_num(xyz[0])} {_num(xyz[1])} {_num(xyz[2])}")
            A(f"fix {ground} 1 1 1 1 1 1")
            if spring.kind == "linear":
                if behavior == "compression":
                    A(f"uniaxialMaterial ENT {mat} {_num(max(spring.k, 1e-12))}")
                else:
                    A(f"uniaxialMaterial Elastic {mat} {_num(max(spring.k, 1e-12))}")
                    if behavior == "tension":
                        A(f"uniaxialMaterial TensionOnly {mat + 1} {mat}")
                        use_mat = mat + 1
            elif spring.kind == "multilinear":
                pts = sorted((u, f) for u, f in spring.curve if u > 1e-9)
                if not pts:
                    pts = [(1.0, max(spring.k, 1e-12)),
                           (2.0, 2.0 * max(spring.k, 1e-12))]
                elif len(pts) == 1:
                    u0, f0 = pts[0]
                    pts.append((2.0 * u0, 2.0 * f0))
                args = " ".join(f"{_num(u)} {_num(f)}" for u, f in pts)
                A(f"uniaxialMaterial MultiLinear {mat} {args}")
                if behavior == "tension":
                    A(f"uniaxialMaterial TensionOnly {mat + 1} {mat}")
                    use_mat = mat + 1
            else:
                A(f"uniaxialMaterial PySimple1 {mat} {spring.soil_type} "
                  f"{_num(spring.pult)} {_num(spring.y50)} {_num(spring.cd)}")
            A(f"element zeroLength {7_000_000 + index} {spring.node} {ground} "
              f"-mat {use_mat} -dir {spring.dof}")
        A("")
    A("# ---------------- elements -----------------")
    tag = 1
    fiber_sections = {}
    integrations = {}
    solid_ndmats = {}
    for e in project.elements.values():
        mat = project.material_of(e)
        sec = _ensure_section(project.section_of(e))
        if e.kind in SOLID_KINDS:
            need = 8 if e.kind in BRICK_KINDS else 4
            if len(e.nodes) < need:
                continue
            nmat_tag = solid_ndmats.get(mat.tag)
            if nmat_tag is None:
                nmat_tag = 14_000_000 + mat.tag
                A(f"nDMaterial ElasticIsotropic {nmat_tag} {_num(mat.E)} {_num(mat.nu)} {_num(mat.rho)}")
                solid_ndmats[mat.tag] = nmat_tag
            mapped = " ".join(str(solid_shadow.get(t, t)) for t in e.nodes[:need])
            A(f"element {SOLID_OPENSEES[e.kind]} {e.tag} {mapped} {nmat_tag}")
            continue
        if e.kind in DEVICE_KINDS:
            d = e.device or {}
            x, y = _device_orientation(project, e)
            orient = " ".join(_num(v) for v in (*x, *y))
            if e.kind == "bearing":
                base = 12_000_000 + e.tag * 4
                A(f"uniaxialMaterial Elastic {base} {_num(max(float(d.get('kv', 1000.0)), 1e-9))}")
                A(f"uniaxialMaterial Elastic {base + 1} {_num(max(float(d.get('kt', 1.0e6)), 1e-9))}")
                A(f"uniaxialMaterial Elastic {base + 2} {_num(max(float(d.get('kry', 1.0e8)), 1e-9))}")
                A(f"uniaxialMaterial Elastic {base + 3} {_num(max(float(d.get('krz', 1.0e8)), 1e-9))}")
                A(f"element elastomericBearingBoucWen {e.tag} {e.nodes[0]} {e.nodes[1]} "
                  f"{_num(float(d.get('k_init', 2.0)))} "
                  f"{_num(float(d.get('qd', 100.0)))} "
                  f"{_num(float(d.get('alpha1', 0.02)))} "
                  f"{_num(float(d.get('alpha2', 0.05)))} "
                  f"{_num(float(d.get('mu', 2.0)))} "
                  f"{_num(float(d.get('eta', 1.0)))} "
                  f"{_num(float(d.get('beta', 0.5)))} "
                  f"{_num(float(d.get('gamma', 0.5)))} "
                  f"-P {base} -T {base + 1} -My {base + 2} -Mz {base + 3} "
                  f"-orient {orient}")
            elif e.kind == "isolator":
                A(f"element LeadRubberX {e.tag} {e.nodes[0]} {e.nodes[1]} "
                  f"{_num(float(d.get('fy', 500.0)))} "
                  f"{_num(float(d.get('alpha', 0.1)))} "
                  f"{_num(float(d.get('gr', 4.0e-4)))} "
                  f"{_num(float(d.get('kbulk', 2.0)))} "
                  f"{_num(float(d.get('d1', 200.0)))} "
                  f"{_num(float(d.get('d2', 400.0)))} "
                  f"{_num(float(d.get('ts', 3.0)))} "
                  f"{_num(float(d.get('tr', 8.0)))} "
                  f"{int(d.get('n', 10))} {orient}")
            else:
                mat_tag = 12_000_000 + e.tag * 4
                dtype = str(d.get("type", "damper_viscous"))
                if dtype == "damper_oil":
                    A(f"uniaxialMaterial BilinearOilDamper {mat_tag} "
                      f"{_num(max(float(d.get('k_el', 500.0)), 1e-9))} "
                      f"{_num(max(float(d.get('cd', 10.0)), 0.0))} "
                      f"{_num(float(d.get('fr', 100.0)))} "
                      f"{_num(float(d.get('p', 0.1)))} "
                      f"{_num(float(d.get('gap', 0.0)))} {int(d.get('nm', 1))} "
                      "1e-6 1e-10 15")
                else:
                    A(f"uniaxialMaterial ViscousDamper {mat_tag} "
                      f"{_num(max(float(d.get('k_el', 500.0)), 1e-9))} "
                      f"{_num(max(float(d.get('cd', 10.0)), 0.0))} "
                      f"{_num(float(d.get('alpha', 0.5)))} "
                      f"{_num(float(d.get('gap', 0.0)))} {int(d.get('nm', 1))} "
                      "1e-6 1e-10 15")
                A(f"element twoNodeLink {e.tag} {e.nodes[0]} {e.nodes[1]} "
                  f"-mat {mat_tag} -dir {int(d.get('direction', 1))} "
                  f"-orient {orient}")
            continue
        if e.kind == "cable":
            wrapper = 4_000_000 + e.tag
            A(f"uniaxialMaterial TensionOnly {wrapper} {mat.tag}")
            A(f"element corotTruss {e.tag} {e.nodes[0]} {e.nodes[1]} "
              f"{_num(sec.A)} {wrapper}")
            continue
        if e.kind == "truss":
            truss_mat = mat.tag
            if e.behavior == "tension":
                A(f"uniaxialMaterial TensionOnly {4_000_000 + e.tag} {mat.tag}")
                truss_mat = 4_000_000 + e.tag
            elif e.behavior == "compression":
                A(f"uniaxialMaterial ENT {4_000_000 + e.tag} {_num(mat.E)}")
                truss_mat = 4_000_000 + e.tag
            A(f"element truss {e.tag} {e.nodes[0]} {e.nodes[1]} "
              f"{_num(sec.A)} {truss_mat}")
        elif e.kind == "shell":
            st_name = str(getattr(e, "shell_type", "") or "ShellMITC4")
            if st_name not in ("ShellMITC4", "ShellDKGQ", "ShellNLDKGQ",
                               "ShellDKGT", "ShellNLDKGT"):
                st_name = "ShellDKGT" if len(e.nodes) == 3 else "ShellMITC4"
            need = 3 if st_name in ("ShellDKGT", "ShellNLDKGT") else 4
            st = 900000 + e.tag
            A(f"nDMaterial ElasticIsotropic {st} {_num(mat.E)} {_num(mat.nu)} {_num(mat.rho)}")
            A(f"section PlateFiber {st} {st} {_num(e.thickness)}")
            A(f"element {st_name} {e.tag} " + " ".join(str(t) for t in e.nodes[:need]) + f" {st}")
        else:
            p = project.node_xyz(e.nodes[0])
            q = project.node_xyz(e.nodes[1])
            vx = e.vecxz or auto_vecxz(p, q)
            A(f"geomTransf Linear {tag} {_num(vx[0])} {_num(vx[1])} {_num(vx[2])}")
            if e.kind in ("force_beam", "disp_beam"):
                sec_key = (sec.tag, mat.tag)
                sec_tag = fiber_sections.get(sec_key)
                if sec_tag is None:
                    fibers = _section_fiber_mesh(sec)
                    if fibers:
                        sec_tag = 8_000_000 + len(fiber_sections)
                        A(f"section Fiber {sec_tag} -GJ {_num(max(mat.G * sec.J, 1e-6))}")
                        for y, z, area in fibers:
                            A(f"fiber {_num(y)} {_num(z)} {_num(area)} {mat.tag}")
                        fiber_sections[sec_key] = sec_tag
                if sec_tag is None:
                    A(f"element elasticBeamColumn {e.tag} {e.nodes[0]} {e.nodes[1]} "
                      f"{_num(sec.A)} {_num(mat.E)} {_num(mat.G)} {_num(sec.J)} "
                      f"{_num(sec.Iy)} {_num(sec.Iz)} {tag}")
                else:
                    method = str(e.integration or "Lobatto")
                    if method not in ("Lobatto", "Legendre", "NewtonCotes", "Radau"):
                        method = "Lobatto"
                    points = max(2, min(40, int(e.integration_points or 5)))
                    int_key = (sec_tag, method, points)
                    int_tag = integrations.get(int_key)
                    if int_tag is None:
                        int_tag = 9_000_000 + len(integrations)
                        A(f"beamIntegration {method} {int_tag} {sec_tag} {points}")
                        integrations[int_key] = int_tag
                    A(f"element {'forceBeamColumn' if e.kind == 'force_beam' else 'dispBeamColumn'} "
                      f"{e.tag} {e.nodes[0]} {e.nodes[1]} {tag} {int_tag}")
            else:
                A(f"element elasticBeamColumn {e.tag} {e.nodes[0]} {e.nodes[1]} "
                  f"{_num(sec.A)} {_num(mat.E)} {_num(mat.G)} {_num(sec.J)} "
                  f"{_num(sec.Iy)} {_num(sec.Iz)} {tag}")
            tag += 1
    if project.constraints or solid_shadow:
        A("")
        A("# ---------------- constraints --------------")
        for tag_m, stag in solid_shadow.items():
            A(f"equalDOF {tag_m} {stag} 1 2 3")
        for c in sorted(project.constraints.values(), key=lambda item: item.tag):
            if c.kind in ("rigid_beam", "rigid_bar"):
                link = "beam" if c.kind == "rigid_beam" else "bar"
                for slave in c.slaves:
                    A(f"rigidLink {link} {c.master} {slave}")
            elif c.kind == "equal_dof":
                dofs = " ".join(str(d) for d in c.dofs)
                for slave in c.slaves:
                    A(f"equalDOF {c.master} {slave} {dofs}")
            elif c.kind == "rigid_diaphragm":
                slaves = " ".join(str(s) for s in c.slaves)
                A(f"rigidDiaphragm {c.perp} {c.master} {slaves}")
    A("")
    A("# ---------------- loads --------------------")
    ts = 1
    for case in project.cases:
        A(f"timeSeries Linear {ts}")
        A(f"pattern Plain {ts} {ts} {{")
        for nl in project.nodal_loads:
            if nl.case == case:
                ndf = node_ndf.get(nl.node, 6)
                if any(abs(v) > 0 for v in nl.values[:ndf]):
                    A("  load %d %s" % (nl.node, " ".join(_num(v) for v in nl.values[:ndf])))
        for el in project.elem_loads:
            if el.case != case:
                continue
            if el.kind == "uniform" and not el.trapezoid:
                wy, wz, _wx = _local_components(project, project.elements[el.elem],
                                                el.direction, el.value, el.value2, False)
                A(f"  eleLoad -ele {el.elem} -type -beamUniform {_num(wy)} {_num(wz)}")
            elif el.kind == "point":
                py, pz, _px = _local_components(project, project.elements[el.elem],
                                                el.direction, el.value, el.value2, False)
                A(f"  eleLoad -ele {el.elem} -type -beamPoint {_num(py)} "
                  f"{_num(pz)} {_num(el.position)}")
        sw = project.self_weight.get(case, 0.0)
        if abs(sw) > 1e-12:
            A(f"  # self weight, factor {_num(sw)}")
            for e in project.elements.values():
                if len(e.nodes) < 2:
                    continue
                if e.kind in DEVICE_KINDS:
                    continue
                mat = project.material_of(e)
                sec = _ensure_section(project.section_of(e))
                w_unit = mat.rho * G_ACC * 1e-3 * sw
                if e.kind in SOLID_KINDS:
                    f = -w_unit * project.element_volume(e) / max(len(e.nodes), 1)
                    for t in e.nodes:
                        if node_ndf.get(t, 6) == 3:
                            A(f"  load {t} 0 0 {_num(f)}")
                        else:
                            A(f"  load {t} 0 0 {_num(f)} 0 0 0")
                elif e.kind == "truss":
                    f = -w_unit * sec.A * project.element_length(e) / 2.0
                    for t in e.nodes[:2]:
                        A(f"  load {t} 0 0 {_num(f)} 0 0 0")
                elif e.kind == "shell":
                    continue
                else:
                    wy, wz, _wx = _project_vec(project, e, (0.0, 0.0, -w_unit * sec.A))
                    A(f"  eleLoad -ele {e.tag} -type -beamUniform {_num(wy)} {_num(wz)}")
        A("}")
        ts += 1

    if project.combos:
        A("")
        A("# ---------------- load combinations -------")
        for combo in project.combos.values():
            terms = " + ".join(f"{_num(f)}*{c}" for c, f in combo.factors)
            A(f"# {combo.name} ({combo.kind}): {terms}")
        A("# Apply a combination by scaling the matching pattern factors,")
        A("# e.g. pattern Plain 100 1 -fact 1.2 { ... }")
    A("")
    A("# ---------------- analysis ------------------")
    A("constraints Transformation" if (project.constraints or solid_shadow) else "constraints Plain")
    A("numberer RCM")
    A("system BandGen")
    A("algorithm Linear")
    A("integrator LoadControl 1.0")
    A("analysis Static")
    A('puts "Analysis terminated with code [analyze 1]"')
    A("")
    A('puts "Node displacements:"')
    for n in project.nodes.values():
        A(f'puts "  node {n.tag}: [nodeDisp {n.tag}]"')
    return "\n".join(L)


def _num(v) -> str:
    if isinstance(v, float):
        if abs(v) >= 1e-6 or v == 0:
            s = f"{v:.10g}"
        else:
            s = f"{v:.6e}"
        return s
    return str(v)


def _tcl(v) -> str:
    if isinstance(v, str) and not v.replace(".", "").replace("-", "").isdigit():
        return v
    return _num(v)
