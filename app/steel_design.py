"""CSA S6-19 steel section design check engine and sign-pole load combinations.

Implements CSA S6-19 (Canadian Highway Bridge Design Code) Section 10 steel
member resistance and combined axial-bending-shear interaction checks for
hollow dodecagon (12-sided) sign pole sections as well as standard steel
section shapes in OpenSees Studio.

All internal model units are kN, mm, kN*mm (with MPa = 1e-3 kN/mm^2), while
bending moments and torsions in design reports are displayed in kN*m.
"""

from __future__ import annotations

import html
import math
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from . import opsgen
from .model import Element, LoadCombination, Project, Section, fmt

FRAME_KINDS = ("beam", "truss", "force_beam", "disp_beam")


# --------------------------------------------------------------------------- #
# Data structures
# --------------------------------------------------------------------------- #
@dataclass
class SignPoleComboSpec:
    """Case mapping and load factors for CSA S6-19 sign-pole combinations."""
    steel_dead: List[str] = field(default_factory=list)
    other_dead: List[str] = field(default_factory=list)
    dry_wind: Tuple[str, str, str] = ("", "", "")           # (wN, wT, wX)
    ice_profiles: List[Tuple[str, str, str, str, str]] = field(
        default_factory=list)  # (tag, ice_case, wN, wT, wX)
    include_sls: bool = True
    alpha_steel_max: float = 1.10
    alpha_steel_min: float = 0.95
    alpha_dead_max: float = 1.20
    alpha_dead_min: float = 0.90
    alpha_w_dry: float = 1.30
    alpha_w_ice: float = 0.70
    alpha_ice: float = 1.30
    alpha_w_sls: float = 0.70


@dataclass
class DesignConfig:
    """User-configurable parameters for CSA S6-19 steel design checks."""
    combos: List[str] = field(default_factory=list)
    elements: Optional[List[int]] = None
    steel_only: bool = True
    fy_mpa: float = 300.0
    use_material_fy: bool = False
    e_mpa: float = 200000.0
    use_material_e: bool = True
    phi_s: float = 0.95
    phi_c: float = 0.90
    n_buckling: float = 1.34
    omega1_mode: str = "fixed"      # "fixed" | "auto"
    omega1_value: float = 1.0
    length_mode: str = "auto_bay"   # "auto_bay" | "element" | "override"
    L_override_mm: Optional[float] = None
    ky_override: Optional[float] = None
    kz_override: Optional[float] = None
    slenderness_limit: float = 120.0
    infer_user_as_dodecagon: bool = True


@dataclass
class SectionDesignProps:
    shape: str
    label: str
    A: float
    Iy: float
    Iz: float
    J: float
    Sy: float
    Sz: float
    ry: float
    rz: float
    cy_max: float
    cz_max: float
    Avy: float
    Avz: float
    d_af: float = 0.0
    t: float = 0.0
    b_over_t: float = 0.0
    class3_limit: float = 0.0
    section_class: str = "Class 3"
    class_ok: bool = True
    is_tubular_shear: bool = False
    inferred_dodecagon: bool = False


@dataclass
class EndCheckDetail:
    end: str
    combo: str
    N_kN: float
    Vy_kN: float
    Vz_kN: float
    V_res_kN: float
    T_kNm: float
    My_kNm: float
    Mz_kNm: float
    U1y: float
    U1z: float
    axial_dc: float
    bending_dc: float
    interaction_dc: float
    shear_dc: float
    max_dc: float
    mode: str


@dataclass
class ElementDesignResult:
    elem_tag: int
    section_tag: int
    section_name: str
    material_name: str
    elem_kind: str
    sec_props: SectionDesignProps
    L_elem_mm: float
    L_bay_mm: float
    bay_elements: List[int]
    Ky: float
    Kz: float
    KL_r_y: float
    KL_r_z: float
    KL_r_max: float
    slender_limit: float
    slender_ok: bool
    fy_mpa: float
    e_mpa: float
    phi_s: float
    phi_c: float
    n_buckling: float
    lam: float
    Tr_kN: float
    Cr_kN: float
    Cey_kN: float
    Cez_kN: float
    Mry_kNm: float
    Mrz_kNm: float
    Vry_kN: float
    Vrz_kN: float
    end_i: EndCheckDetail
    end_j: EndCheckDetail
    governing: EndCheckDetail
    top_combos: List[EndCheckDetail] = field(default_factory=list)
    status: str = "PASS"


@dataclass
class SteelDesignResults:
    config: DesignConfig
    elements: Dict[int, ElementDesignResult] = field(default_factory=dict)
    combos_checked: List[str] = field(default_factory=list)
    skipped_elements: Dict[int, str] = field(default_factory=dict)
    max_dc: float = 0.0
    max_dc_elem: Optional[int] = None
    pass_count: int = 0
    fail_count: int = 0
    solver_mode: str = "linear_superposition"


# --------------------------------------------------------------------------- #
# CSA S6-19 Sign Pole Load Combination Generator
# --------------------------------------------------------------------------- #
def detect_s6_19_cases(project: Project) -> SignPoleComboSpec:
    """Auto-detect dead, dry-wind, and ice+wind load cases in *project*."""
    cases = list(project.cases.values())
    names = [c.name for c in cases]
    name_upper = {c.name.upper(): c.name for c in cases}

    steel_dead: List[str] = []
    other_dead: List[str] = []
    ice_cases: Dict[str, str] = {}

    for c in cases:
        up = c.name.upper()
        if "ICE" in up:
            m = re.search(r"ICE[_\-]?(\d+)", up)
            tag = m.group(1) if m else re.sub(r"[^A-Z0-9]", "", up.replace("ICE", "")) or "ICE"
            ice_cases[tag] = c.name
            continue
        if c.kind == "Dead" or up in ("DL", "DEAD", "DL_STEEL", "D_STEEL", "DL_CONC", "D_SIGN", "D_RAIL"):
            if up in ("DL", "DEAD", "SW", "SELFWEIGHT") or "STEEL" in up:
                steel_dead.append(c.name)
            else:
                other_dead.append(c.name)

    if not steel_dead and other_dead:
        steel_dead.append(other_dead.pop(0))

    def _find_wind(tag: str, suffix: str) -> str:
        for cand in (f"W{tag}{suffix}", f"W_{tag}_{suffix}", f"W{tag}_{suffix}"):
            if cand.upper() in name_upper:
                return name_upper[cand.upper()]
        return ""

    # Dry wind
    w00n = _find_wind("00", "N") or _find_wind("0", "N")
    w00t = _find_wind("00", "T") or _find_wind("0", "T")
    w00x = _find_wind("00", "X") or _find_wind("0", "X")
    if not (w00n or w00t or w00x):
        wind_cases = [c.name for c in cases if c.kind == "Wind" and "ICE" not in c.name.upper()]
        for cname in wind_cases:
            up = cname.upper()
            if not w00n and (up.endswith("N") or up in ("WIND", "WN", "WL")):
                w00n = cname
            elif not w00t and up.endswith("T"):
                w00t = cname
            elif not w00x and (up.endswith("X") or up == "WX"):
                w00x = cname
        if not (w00n or w00t or w00x) and wind_cases:
            w00n = wind_cases[0]
            if len(wind_cases) > 1:
                w00t = wind_cases[1]
            if len(wind_cases) > 2:
                w00x = wind_cases[2]

    ice_profiles: List[Tuple[str, str, str, str, str]] = []
    for tag in sorted(ice_cases):
        ice_profiles.append((
            tag,
            ice_cases[tag],
            _find_wind(tag, "N"),
            _find_wind(tag, "T"),
            _find_wind(tag, "X"),
        ))

    return SignPoleComboSpec(
        steel_dead=steel_dead,
        other_dead=other_dead,
        dry_wind=(w00n, w00t, w00x),
        ice_profiles=ice_profiles,
        include_sls=True,
    )


def _wind_patterns(tag: str, wn: str, wt: str, wx: str,
                   alpha_w: float, ice_case: str = "",
                   alpha_ice: float = 1.30) -> List[Tuple[str, List[Tuple[str, float]]]]:
    """Return [(suffix, [(case, factor), ...]), ...] for one weather group."""
    prefix: List[Tuple[str, float]] = [(ice_case, alpha_ice)] if ice_case else []
    out: List[Tuple[str, List[Tuple[str, float]]]] = []
    if wn and wt:
        # Pattern 1: +/- 1.00 N +/- 0.20 T
        for s1, tag1 in ((1.0, "P"), (-1.0, "M")):
            for s2, tag2 in ((1.0, "P"), (-1.0, "M")):
                out.append((
                    f"W{tag}1{tag1}{tag2}",
                    prefix + [(wn, round(s1 * alpha_w, 6)),
                              (wt, round(s2 * 0.20 * alpha_w, 6))],
                ))
        # Pattern 2: +/- 0.60 N +/- 0.30 T
        for s1, tag1 in ((1.0, "P"), (-1.0, "M")):
            for s2, tag2 in ((1.0, "P"), (-1.0, "M")):
                out.append((
                    f"W{tag}2{tag1}{tag2}",
                    prefix + [(wn, round(s1 * 0.60 * alpha_w, 6)),
                              (wt, round(s2 * 0.30 * alpha_w, 6))],
                ))
    elif wn or wt:
        primary = wn or wt
        for s1, tag1 in ((1.0, "P"), (-1.0, "M")):
            out.append((f"W{tag}1{tag1}", prefix + [(primary, round(s1 * alpha_w, 6))]))
    if wx:
        for s1, tag1 in ((1.0, "P"), (-1.0, "M")):
            out.append((f"W{tag}X{tag1}", prefix + [(wx, round(s1 * alpha_w, 6))]))
    return out


def generate_s6_19_sign_pole_combos(spec: SignPoleComboSpec) -> List[LoadCombination]:
    """Generate CSA S6-19 ULS (and optional SLS) combinations for slender sign poles."""
    has_steel = bool(spec.steel_dead)
    has_other = bool(spec.other_dead)

    if has_steel and has_other:
        dead_branches = [
            ("DMAX", spec.alpha_steel_max, spec.alpha_dead_max),
            ("DSMAX", spec.alpha_steel_max, spec.alpha_dead_min),
            ("DSMIN", spec.alpha_steel_min, spec.alpha_dead_max),
            ("DMIN", spec.alpha_steel_min, spec.alpha_dead_min),
        ]
    elif has_steel:
        dead_branches = [
            ("DMAX", spec.alpha_steel_max, 0.0),
            ("DMIN", spec.alpha_steel_min, 0.0),
        ]
    elif has_other:
        dead_branches = [
            ("DMAX", 0.0, spec.alpha_dead_max),
            ("DMIN", 0.0, spec.alpha_dead_min),
        ]
    else:
        dead_branches = [("ULS", 0.0, 0.0)]

    weather_uls: List[Tuple[str, List[Tuple[str, float]]]] = []
    wn, wt, wx = spec.dry_wind
    weather_uls.extend(_wind_patterns("00", wn, wt, wx, spec.alpha_w_dry))
    for tag, ice_case, iwn, iwt, iwx in spec.ice_profiles:
        if not ice_case and not (iwn or iwt or iwx):
            continue
        weather_uls.extend(_wind_patterns(
            tag, iwn, iwt, iwx, spec.alpha_w_ice,
            ice_case=ice_case, alpha_ice=spec.alpha_ice))

    combos: List[LoadCombination] = []
    if not weather_uls:
        for d_tag, fs, fo in dead_branches:
            facs = ([(c, fs) for c in spec.steel_dead]
                    + [(c, fo) for c in spec.other_dead])
            if facs:
                combos.append(LoadCombination(name=d_tag, kind="Add", factors=facs))
        return combos

    for d_tag, fs, fo in dead_branches:
        dead_facs = ([(c, fs) for c in spec.steel_dead]
                     + [(c, fo) for c in spec.other_dead])
        for w_tag, w_facs in weather_uls:
            combos.append(LoadCombination(
                name=f"{d_tag}_{w_tag}",
                kind="Add",
                factors=dead_facs + w_facs,
            ))

    if spec.include_sls:
        sls_dead = [(c, 1.0) for c in spec.steel_dead + spec.other_dead]
        dry_sls = _wind_patterns("00", wn, wt, wx, spec.alpha_w_sls)
        for w_tag, w_facs in dry_sls:
            combos.append(LoadCombination(
                name=f"SLS_{w_tag}",
                kind="Add",
                factors=sls_dead + w_facs,
            ))
    return combos


# --------------------------------------------------------------------------- #
# Section Geometry & Classification
# --------------------------------------------------------------------------- #
def infer_hollow_dodecagon(area: float, inertia: float) -> Optional[Tuple[float, float]]:
    """Recover (across_flats_D, wall_t) from exact A and I of a hollow 12-gon."""
    if area <= 0.0 or inertia <= 0.0:
        return None
    n = 12
    sin_2p = math.sin(2.0 * math.pi / n)
    cos_2p = math.cos(2.0 * math.pi / n)
    cos_p = math.cos(math.pi / n)
    k_a = 0.5 * n * sin_2p
    k_i = (n / 24.0) * sin_2p * (2.0 + cos_2p)
    diff_r2 = area / k_a
    if diff_r2 <= 0.0:
        return None
    sum_r2 = (inertia / k_i) / diff_r2
    if sum_r2 <= diff_r2:
        return None
    ro = math.sqrt(0.5 * (sum_r2 + diff_r2))
    ri = math.sqrt(max(0.0, 0.5 * (sum_r2 - diff_r2)))
    d_af = 2.0 * ro * cos_p
    t_wall = (ro - ri) * cos_p
    if d_af <= 0.0 or not (0.005 < t_wall / d_af < 0.45):
        return None
    return d_af, t_wall


def extract_steel_section_props(sec: Section, fy_mpa: float,
                                infer_user_as_dodecagon: bool = True
                                ) -> SectionDesignProps:
    """Compute section moduli, shear areas, and CSA S6-19 Table 10.2 class."""
    A = max(float(sec.A), 1e-9)
    Iy = max(float(sec.Iy), 1e-9)
    Iz = max(float(sec.Iz), 1e-9)
    J = max(float(sec.J), 0.0)
    ry = math.sqrt(Iy / A)
    rz = math.sqrt(Iz / A)
    fy = max(float(fy_mpa), 1.0)
    root_fy = math.sqrt(fy)

    shape = sec.shape
    inferred = False
    d_af = float(sec.d)
    t_wall = float(sec.t)

    if shape == "User" and infer_user_as_dodecagon and abs(Iy - Iz) / max(Iy, Iz) < 0.015:
        rec = infer_hollow_dodecagon(A, Iy)
        if rec is not None:
            d_af, t_wall = rec
            inferred = True

    if shape == "HollowDodecagon" or inferred:
        cos_p = math.cos(math.pi / 12.0)
        tan_p = math.tan(math.pi / 12.0)
        d_af = max(d_af, 1.0)
        t_wall = max(min(t_wall, 0.49 * d_af), 1e-3)
        c = d_af / (2.0 * cos_p)
        Sy = Iy / c
        Sz = Iz / c
        b_over_t = tan_p * max(d_af - 2.0 * t_wall, 0.0) / t_wall
        limit = 560.0 / root_fy
        sec_class = "Class 3" if b_over_t <= limit else "Class 4"
        return SectionDesignProps(
            shape="HollowDodecagon" if not inferred else "User (Hollow Dodecagon)",
            label=sec.name or "HollowDodecagon",
            A=A, Iy=Iy, Iz=Iz, J=J, Sy=Sy, Sz=Sz, ry=ry, rz=rz,
            cy_max=c, cz_max=c, Avy=0.5 * A, Avz=0.5 * A,
            d_af=d_af, t=t_wall, b_over_t=b_over_t, class3_limit=limit,
            section_class=sec_class, class_ok=(b_over_t <= limit),
            is_tubular_shear=True, inferred_dodecagon=inferred,
        )

    if shape == "Pipe":
        d_out = max(float(sec.d), 1.0)
        t_w = max(float(sec.t), 1e-3)
        c = 0.5 * d_out
        Sy = Iy / c
        Sz = Iz / c
        d_t = d_out / t_w
        limit = 23000.0 / fy
        if d_t <= 10000.0 / fy:
            sec_class = "Class 1"
        elif d_t <= 13000.0 / fy:
            sec_class = "Class 2"
        elif d_t <= limit:
            sec_class = "Class 3"
        else:
            sec_class = "Class 4"
        return SectionDesignProps(
            shape=shape, label=sec.name or shape,
            A=A, Iy=Iy, Iz=Iz, J=J, Sy=Sy, Sz=Sz, ry=ry, rz=rz,
            cy_max=c, cz_max=c, Avy=0.5 * A, Avz=0.5 * A,
            d_af=d_out, t=t_w, b_over_t=d_t, class3_limit=limit,
            section_class=sec_class, class_ok=(d_t <= limit),
            is_tubular_shear=True,
        )

    if shape == "Box":
        b = max(float(sec.b), 1.0)
        h = max(float(sec.h), 1.0)
        t_w = max(float(sec.t), 1e-3)
        cy, cz = 0.5 * b, 0.5 * h
        Sy = Iy / cz
        Sz = Iz / cy
        flat_bt = max(b - 2.0 * t_w, h - 2.0 * t_w, 0.0) / t_w
        limit = 670.0 / root_fy
        if flat_bt <= 420.0 / root_fy:
            sec_class = "Class 1"
        elif flat_bt <= 525.0 / root_fy:
            sec_class = "Class 2"
        elif flat_bt <= limit:
            sec_class = "Class 3"
        else:
            sec_class = "Class 4"
        Avz = 2.0 * max(h - 2.0 * t_w, t_w) * t_w
        Avy = 2.0 * max(b - 2.0 * t_w, t_w) * t_w
        return SectionDesignProps(
            shape=shape, label=sec.name or shape,
            A=A, Iy=Iy, Iz=Iz, J=J, Sy=Sy, Sz=Sz, ry=ry, rz=rz,
            cy_max=cy, cz_max=cz, Avy=Avy, Avz=Avz,
            d_af=h, t=t_w, b_over_t=flat_bt, class3_limit=limit,
            section_class=sec_class, class_ok=(flat_bt <= limit),
        )

    if shape == "I-Shape":
        b = max(float(sec.b), 1.0)
        h = max(float(sec.h), 1.0)
        tw = max(float(sec.tw), 1e-3)
        tf = max(float(sec.tf), 1e-3)
        cy, cz = 0.5 * b, 0.5 * h
        Sy = Iy / cz
        Sz = Iz / cy
        flange_bt = (0.5 * b) / tf
        web_bt = max(h - 2.0 * tf, 0.0) / tw
        flange_lim = 200.0 / root_fy
        web_lim = 1900.0 / root_fy
        ok = (flange_bt <= flange_lim) and (web_bt <= web_lim)
        if flange_bt <= 145.0 / root_fy and web_bt <= 1100.0 / root_fy:
            sec_class = "Class 1"
        elif flange_bt <= 170.0 / root_fy and web_bt <= 1700.0 / root_fy:
            sec_class = "Class 2"
        elif ok:
            sec_class = "Class 3"
        else:
            sec_class = "Class 4"
        return SectionDesignProps(
            shape=shape, label=sec.name or shape,
            A=A, Iy=Iy, Iz=Iz, J=J, Sy=Sy, Sz=Sz, ry=ry, rz=rz,
            cy_max=cy, cz_max=cz, Avy=2.0 * b * tf, Avz=h * tw,
            d_af=h, t=tw, b_over_t=flange_bt, class3_limit=flange_lim,
            section_class=sec_class, class_ok=ok,
        )

    # Generic fallback using section outline extents
    outer, _inner = sec.outline()
    if outer:
        cy = max(abs(pt[0]) for pt in outer) or ry
        cz = max(abs(pt[1]) for pt in outer) or rz
    else:
        cy = max(2.0 * rz, 1.0)
        cz = max(2.0 * ry, 1.0)
    return SectionDesignProps(
        shape=shape, label=sec.name or shape,
        A=A, Iy=Iy, Iz=Iz, J=J, Sy=Iy / cz, Sz=Iz / cy, ry=ry, rz=rz,
        cy_max=cy, cz_max=cz, Avy=0.5 * A, Avz=0.5 * A,
        section_class="Class 3", class_ok=True,
        is_tubular_shear=(shape in ("Circle", "Hexagon", "Octagon")),
    )


# --------------------------------------------------------------------------- #
# Automatic Collinear Unbraced Bay Detection
# --------------------------------------------------------------------------- #
def _unit_dir(project: Project, e: Element) -> Optional[Tuple[float, float, float]]:
    if len(e.nodes) < 2:
        return None
    p0 = project.node_xyz(e.nodes[0])
    p1 = project.node_xyz(e.nodes[1])
    dx, dy, dz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    ln = math.sqrt(dx * dx + dy * dy + dz * dz)
    if ln <= 1e-9:
        return None
    return dx / ln, dy / ln, dz / ln


def detect_unbraced_bays(project: Project) -> Dict[int, Tuple[float, List[int], float]]:
    """Return {elem_tag: (L_bay_mm, bay_elem_tags, suggested_K)} for frame/truss members.

    Collinear subdivided elements with the same section and no intermediate
    branching/support/spring are grouped into a single physical bay so mesh
    subdivision does not artificially reduce KL/r.
    """
    frame_elems = {
        tag: e for tag, e in project.elements.items()
        if e.kind in FRAME_KINDS and len(e.nodes) >= 2
    }
    node_elems: Dict[int, List[int]] = {}
    all_node_degree: Dict[int, int] = {}
    for tag, e in project.elements.items():
        for n in e.nodes:
            all_node_degree[n] = all_node_degree.get(n, 0) + 1
        if tag in frame_elems:
            for n in e.nodes[:2]:
                node_elems.setdefault(n, []).append(tag)

    spring_nodes = {s.node for s in project.springs.values()}
    dirs = {tag: _unit_dir(project, e) for tag, e in frame_elems.items()}

    def _can_merge(node_tag: int, e1_tag: int, e2_tag: int) -> bool:
        if all_node_degree.get(node_tag, 0) != 2:
            return False
        inc = node_elems.get(node_tag, [])
        if len(inc) != 2:
            return False
        node = project.nodes.get(node_tag)
        if node is None or any(node.support[:3]) or node_tag in spring_nodes:
            return False
        e1, e2 = frame_elems[e1_tag], frame_elems[e2_tag]
        if e1.sec != e2.sec:
            return False
        u1, u2 = dirs.get(e1_tag), dirs.get(e2_tag)
        if u1 is None or u2 is None:
            return False
        return abs(u1[0] * u2[0] + u1[1] * u2[1] + u1[2] * u2[2]) > 0.995

    visited: set[int] = set()
    bays: Dict[int, Tuple[float, List[int], float]] = {}

    for start_tag in sorted(frame_elems):
        if start_tag in visited:
            continue
        chain = [start_tag]
        visited.add(start_tag)

        # Walk backward from i-node and forward from j-node
        for side in (0, 1):
            cur = start_tag
            cur_node = frame_elems[cur].nodes[side]
            while True:
                inc = [t for t in node_elems.get(cur_node, []) if t != cur]
                if len(inc) != 1:
                    break
                nxt = inc[0]
                if nxt in visited or not _can_merge(cur_node, cur, nxt):
                    break
                visited.add(nxt)
                if side == 0:
                    chain.insert(0, nxt)
                else:
                    chain.append(nxt)
                en = frame_elems[nxt].nodes[:2]
                cur_node = en[0] if en[1] == cur_node else en[1]
                cur = nxt

        total_l = sum(project.element_length(frame_elems[t]) for t in chain)
        # Check free cantilever end (endpoint node has degree 1 and no support/spring)
        endpoint_nodes = set()
        for t in (chain[0], chain[-1]):
            for n in frame_elems[t].nodes[:2]:
                if len(chain) == 1 or sum(1 for c in chain if n in frame_elems[c].nodes[:2]) == 1:
                    endpoint_nodes.add(n)
        is_cantilever = False
        for n in endpoint_nodes:
            node = project.nodes.get(n)
            if (all_node_degree.get(n, 0) == 1 and node is not None
                    and not any(node.support) and n not in spring_nodes):
                is_cantilever = True
                break
        k_val = 2.0 if is_cantilever else 1.0
        for t in chain:
            bays[t] = (total_l, list(chain), k_val)
    return bays


# --------------------------------------------------------------------------- #
# CSA S6-19 Resistance & Interaction Evaluation
# --------------------------------------------------------------------------- #
def _extract_end_forces(elem_kind: str, raw: Sequence[float]) -> Tuple[
        Tuple[float, float, float, float, float, float],
        Tuple[float, float, float, float, float, float]]:
    """Return ((N, Vy, Vz, T_kNm, My_kNm, Mz_kNm) at I, same at J).

    Tension is positive (+N), compression is negative (-N).
    """
    if elem_kind == "truss" or len(raw) < 12:
        n_val = float(raw[0]) if raw else 0.0
        end = (n_val, 0.0, 0.0, 0.0, 0.0, 0.0)
        return end, end
    fi = (
        -float(raw[0]),
        -float(raw[1]),
        -float(raw[2]),
        -float(raw[3]) / 1000.0,
        float(raw[4]) / 1000.0,
        -float(raw[5]) / 1000.0,
    )
    fj = (
        float(raw[6]),
        float(raw[7]),
        float(raw[8]),
        float(raw[9]) / 1000.0,
        -float(raw[10]) / 1000.0,
        float(raw[11]) / 1000.0,
    )
    return fi, fj


def _omega1_from_moments(m_near: float, m_far: float, default_val: float,
                         mode: str) -> float:
    if mode != "auto":
        return default_val
    m_max = max(abs(m_near), abs(m_far))
    if m_max <= 1e-9:
        return 1.0
    m_min = m_far if abs(m_near) >= abs(m_far) else m_near
    kappa = m_min / (m_near if abs(m_near) >= abs(m_far) else m_far)
    return max(0.4, min(1.0, 0.6 - 0.4 * kappa))


def evaluate_end_forces(
    end: str,
    combo: str,
    forces: Tuple[float, float, float, float, float, float],
    opp_forces: Tuple[float, float, float, float, float, float],
    *,
    Tr_kN: float,
    Cr_kN: float,
    Cey_kN: float,
    Cez_kN: float,
    Mry_kNm: float,
    Mrz_kNm: float,
    Vry_kN: float,
    Vrz_kN: float,
    is_tubular_shear: bool,
    omega1_mode: str = "fixed",
    omega1_value: float = 1.0,
) -> EndCheckDetail:
    """Evaluate CSA S6-19 Cl. 10.8 / 10.9 / 10.10 D/C at one member end."""
    N, Vy, Vz, T_kNm, My_kNm, Mz_kNm = forces
    V_res = math.hypot(Vy, Vz)

    if N < 0.0:
        Cf = -N
        axial_dc = Cf / max(Cr_kN, 1e-9)
        if Cf >= Cey_kN or Cf >= Cez_kN:
            return EndCheckDetail(
                end=end, combo=combo, N_kN=N, Vy_kN=Vy, Vz_kN=Vz,
                V_res_kN=V_res, T_kNm=T_kNm, My_kNm=My_kNm, Mz_kNm=Mz_kNm,
                U1y=float("inf"), U1z=float("inf"),
                axial_dc=axial_dc, bending_dc=999.99,
                interaction_dc=999.99, shear_dc=0.0, max_dc=999.99,
                mode="Buckling",
            )
        w1y = _omega1_from_moments(My_kNm, opp_forces[4], omega1_value, omega1_mode)
        w1z = _omega1_from_moments(Mz_kNm, opp_forces[5], omega1_value, omega1_mode)
        U1y = max(1.0, w1y / max(1.0 - Cf / max(Cey_kN, 1e-9), 1e-9))
        U1z = max(1.0, w1z / max(1.0 - Cf / max(Cez_kN, 1e-9), 1e-9))
        base_mode = "Compression + Bending"
    else:
        axial_dc = N / max(Tr_kN, 1e-9)
        U1y = 1.0
        U1z = 1.0
        base_mode = "Tension + Bending"

    bending_dc = (U1y * abs(My_kNm) / max(Mry_kNm, 1e-9)
                  + U1z * abs(Mz_kNm) / max(Mrz_kNm, 1e-9))
    interaction_dc = axial_dc + bending_dc

    if is_tubular_shear:
        shear_dc = V_res / max(Vry_kN, 1e-9)
    else:
        shear_dc = max(abs(Vy) / max(Vry_kN, 1e-9), abs(Vz) / max(Vrz_kN, 1e-9))

    if shear_dc > interaction_dc:
        max_dc = shear_dc
        mode = "Shear"
    else:
        max_dc = interaction_dc
        mode = base_mode

    return EndCheckDetail(
        end=end, combo=combo, N_kN=N, Vy_kN=Vy, Vz_kN=Vz,
        V_res_kN=V_res, T_kNm=T_kNm, My_kNm=My_kNm, Mz_kNm=Mz_kNm,
        U1y=U1y, U1z=U1z, axial_dc=axial_dc, bending_dc=bending_dc,
        interaction_dc=interaction_dc, shear_dc=shear_dc, max_dc=max_dc,
        mode=mode,
    )


def _is_linear_project(project: Project) -> bool:
    if project.springs:
        return False
    return not any(
        e.behavior or e.kind in ("cable", "force_beam", "disp_beam")
        for e in project.elements.values()
    )


def _eligible_elements(project: Project, config: DesignConfig
                       ) -> Tuple[List[int], Dict[int, str]]:
    """Return (checked_tags, {skipped_tag: reason})."""
    target_set = set(config.elements) if config.elements else None
    checked: List[int] = []
    skipped: Dict[int, str] = {}
    for tag in sorted(project.elements):
        if target_set is not None and tag not in target_set:
            continue
        e = project.elements[tag]
        if e.kind not in FRAME_KINDS:
            skipped[tag] = f"Element kind '{e.kind}' is not a frame/truss member."
            continue
        sec = project.section_of(e)
        mat = project.material_of(e)
        if config.steel_only:
            if mat.E < 150.0:
                skipped[tag] = f"Non-steel modulus E = {mat.E:.2f} GPa (< 150 GPa)."
                continue
            if sec.A <= 10.0:
                skipped[tag] = f"Dummy/rigid section A = {sec.A:.3g} mm² (<= 10 mm²)."
                continue
        checked.append(tag)
    return checked, skipped


def run_csa_s6_19_check(
    project: Project,
    config: DesignConfig,
    static_cache: Optional[Dict[str, opsgen.StaticResults]] = None,
    progress: Optional[Callable[[int, int, str], None]] = None,
) -> SteelDesignResults:
    """Solve selected combinations and evaluate CSA S6-19 D/C ratios."""
    errors, _warnings = opsgen.check_model(project)
    if errors:
        raise ValueError("Model check failed:\n• " + "\n• ".join(errors))

    combos = [c for c in config.combos if c in project.combos or c in project.cases]
    if not combos:
        raise ValueError("Select at least one load combination or case to check.")

    checked_tags, skipped = _eligible_elements(project, config)
    if not checked_tags:
        raise ValueError("No eligible steel frame/truss elements found to check.")

    cache = static_cache if static_cache is not None else {}
    linear = _is_linear_project(project)
    solver_mode = "linear_superposition" if linear else "direct"

    # Build element_forces[combo][elem_tag] -> List[float]
    combo_forces: Dict[str, Dict[int, List[float]]] = {}
    if linear:
        # Collect unique basic load cases referenced by all selected combos
        combo_factors: Dict[str, List[Tuple[str, float]]] = {}
        needed_cases: List[str] = []
        seen_cases: set[str] = set()
        for cname in combos:
            facs = opsgen._scenario_factors(project, cname)
            combo_factors[cname] = facs
            for case_name, fac in facs:
                if abs(fac) > 1e-12 and case_name not in seen_cases:
                    seen_cases.add(case_name)
                    needed_cases.append(case_name)

        total_steps = max(len(needed_cases), 1)
        for idx, case_name in enumerate(needed_cases, start=1):
            if progress:
                progress(idx, total_steps, f"Solving basic load case '{case_name}' ({idx}/{total_steps})…")
            if case_name not in cache:
                cache[case_name] = opsgen.run_static(project, case_name)

        for cname in combos:
            facs = combo_factors[cname]
            ef_map: Dict[int, List[float]] = {}
            for tag in checked_tags:
                acc: Optional[List[float]] = None
                for case_name, fac in facs:
                    if abs(fac) <= 1e-12:
                        continue
                    vec = cache[case_name].element_forces.get(tag)
                    if not vec:
                        continue
                    if acc is None:
                        acc = [fac * float(v) for v in vec]
                    else:
                        for i in range(min(len(acc), len(vec))):
                            acc[i] += fac * float(vec[i])
                ef_map[tag] = acc or []
            combo_forces[cname] = ef_map
    else:
        total_steps = len(combos)
        for idx, cname in enumerate(combos, start=1):
            if progress:
                progress(idx, total_steps, f"Solving '{cname}' ({idx}/{total_steps})…")
            res = cache.get(cname) or opsgen.run_static(project, cname)
            cache[cname] = res
            combo_forces[cname] = {tag: res.element_forces.get(tag, []) for tag in checked_tags}

    bays = detect_unbraced_bays(project)
    results_map: Dict[int, ElementDesignResult] = {}

    for tag in checked_tags:
        e = project.elements[tag]
        sec = project.section_of(e)
        mat = project.material_of(e)

        fy_mpa = (mat.fy * 1000.0) if (config.use_material_fy and mat.fy > 0) else config.fy_mpa
        e_mpa = (mat.E * 1000.0) if (config.use_material_e and mat.E > 0) else config.e_mpa
        fy_mpa = max(float(fy_mpa), 1.0)
        e_mpa = max(float(e_mpa), 1.0)

        sec_props = extract_steel_section_props(
            sec, fy_mpa, infer_user_as_dodecagon=config.infer_user_as_dodecagon)

        L_elem = max(project.element_length(e), 1e-3)
        L_bay_auto, bay_elems, k_auto = bays.get(tag, (L_elem, [tag], 1.0))
        if config.length_mode == "element":
            L_bay = L_elem
            bay_elems = [tag]
        elif config.length_mode == "override" and config.L_override_mm and config.L_override_mm > 0:
            L_bay = float(config.L_override_mm)
        else:
            L_bay = L_bay_auto

        Ky = float(config.ky_override) if (config.ky_override and config.ky_override > 0) else k_auto
        Kz = float(config.kz_override) if (config.kz_override and config.kz_override > 0) else k_auto

        kl_r_y = Ky * L_bay / max(sec_props.ry, 1e-9)
        kl_r_z = Kz * L_bay / max(sec_props.rz, 1e-9)
        kl_r_max = max(kl_r_y, kl_r_z)
        slender_ok = kl_r_max <= config.slenderness_limit

        lam = (kl_r_max / math.pi) * math.sqrt(fy_mpa / e_mpa)
        fy_kn_mm2 = fy_mpa * 1e-3
        e_kn_mm2 = e_mpa * 1e-3

        Tr = config.phi_s * sec_props.A * fy_kn_mm2
        Cr = config.phi_c * sec_props.A * fy_kn_mm2 * (
            1.0 + lam ** (2.0 * config.n_buckling)) ** (-1.0 / config.n_buckling)
        Cey = (math.pi ** 2) * e_kn_mm2 * sec_props.Iy / max((Ky * L_bay) ** 2, 1e-6)
        Cez = (math.pi ** 2) * e_kn_mm2 * sec_props.Iz / max((Kz * L_bay) ** 2, 1e-6)
        Mry = config.phi_s * fy_mpa * sec_props.Sy * 1e-6
        Mrz = config.phi_s * fy_mpa * sec_props.Sz * 1e-6
        Vry = config.phi_s * sec_props.Avy * 0.577 * fy_kn_mm2
        Vrz = config.phi_s * sec_props.Avz * 0.577 * fy_kn_mm2

        all_end_checks: List[EndCheckDetail] = []
        best_i: Optional[EndCheckDetail] = None
        best_j: Optional[EndCheckDetail] = None

        for cname in combos:
            raw = combo_forces[cname].get(tag, [])
            fi, fj = _extract_end_forces(e.kind, raw)
            di = evaluate_end_forces(
                "I", cname, fi, fj,
                Tr_kN=Tr, Cr_kN=Cr, Cey_kN=Cey, Cez_kN=Cez,
                Mry_kNm=Mry, Mrz_kNm=Mrz, Vry_kN=Vry, Vrz_kN=Vrz,
                is_tubular_shear=sec_props.is_tubular_shear,
                omega1_mode=config.omega1_mode, omega1_value=config.omega1_value,
            )
            dj = evaluate_end_forces(
                "J", cname, fj, fi,
                Tr_kN=Tr, Cr_kN=Cr, Cey_kN=Cey, Cez_kN=Cez,
                Mry_kNm=Mry, Mrz_kNm=Mrz, Vry_kN=Vry, Vrz_kN=Vrz,
                is_tubular_shear=sec_props.is_tubular_shear,
                omega1_mode=config.omega1_mode, omega1_value=config.omega1_value,
            )
            if best_i is None or di.max_dc > best_i.max_dc:
                best_i = di
            if best_j is None or dj.max_dc > best_j.max_dc:
                best_j = dj
            all_end_checks.append(di if di.max_dc >= dj.max_dc else dj)

        assert best_i is not None and best_j is not None
        governing = best_i if best_i.max_dc >= best_j.max_dc else best_j
        all_end_checks.sort(key=lambda d: -d.max_dc)

        if governing.mode == "Buckling":
            status = "FAIL (Buckling)"
        elif governing.max_dc > 1.0:
            status = "FAIL"
        elif not sec_props.class_ok:
            status = "FAIL (Class 4)"
        elif not slender_ok:
            status = "FAIL (Slenderness)"
        else:
            status = "PASS"

        results_map[tag] = ElementDesignResult(
            elem_tag=tag,
            section_tag=sec.tag,
            section_name=sec.name or f"Section {sec.tag}",
            material_name=mat.name or f"Material {mat.tag}",
            elem_kind=e.kind,
            sec_props=sec_props,
            L_elem_mm=L_elem,
            L_bay_mm=L_bay,
            bay_elements=bay_elems,
            Ky=Ky, Kz=Kz,
            KL_r_y=kl_r_y, KL_r_z=kl_r_z, KL_r_max=kl_r_max,
            slender_limit=config.slenderness_limit,
            slender_ok=slender_ok,
            fy_mpa=fy_mpa, e_mpa=e_mpa,
            phi_s=config.phi_s, phi_c=config.phi_c, n_buckling=config.n_buckling,
            lam=lam, Tr_kN=Tr, Cr_kN=Cr, Cey_kN=Cey, Cez_kN=Cez,
            Mry_kNm=Mry, Mrz_kNm=Mrz, Vry_kN=Vry, Vrz_kN=Vrz,
            end_i=best_i, end_j=best_j, governing=governing,
            top_combos=all_end_checks[:8], status=status,
        )

    max_elem = max(results_map, key=lambda t: results_map[t].governing.max_dc, default=None)
    max_dc = results_map[max_elem].governing.max_dc if max_elem is not None else 0.0
    pass_count = sum(1 for r in results_map.values() if r.status == "PASS")
    fail_count = len(results_map) - pass_count

    return SteelDesignResults(
        config=config,
        elements=results_map,
        combos_checked=combos,
        skipped_elements=skipped,
        max_dc=max_dc,
        max_dc_elem=max_elem,
        pass_count=pass_count,
        fail_count=fail_count,
        solver_mode=solver_mode,
    )


# --------------------------------------------------------------------------- #
# Per-Element HTML Design Calculation Report
# --------------------------------------------------------------------------- #
def format_element_report_html(r: ElementDesignResult,
                               config: Optional[DesignConfig] = None) -> str:
    """Return a formatted HTML CSA S6-19 calculation report for one element."""
    sp = r.sec_props
    g = r.governing
    badge_bg = "#16a34a" if r.status == "PASS" else "#dc2626"
    esc = html.escape

    def _u1(val: float) -> str:
        return "∞" if not math.isfinite(val) else f"{val:.5f}"

    def _row(k: str, v: str) -> str:
        return f"<tr><td class='k'>{esc(k)}</td><td class='v'>{v}</td></tr>"

    bay_str = ", ".join(str(t) for t in r.bay_elements[:12])
    if len(r.bay_elements) > 12:
        bay_str += f" … ({len(r.bay_elements)} elems)"

    dodec_rows = ""
    if sp.d_af > 0 and sp.t > 0:
        dodec_rows = (
            _row("Nominal D / t", f"D = {sp.d_af:.2f} mm, t = {sp.t:.3f} mm"
                 + (" (inferred from A, I)" if sp.inferred_dodecagon else ""))
            + _row("Width-to-thickness b'/t",
                   f"{sp.b_over_t:.3f}  (Class 3 limit = {sp.class3_limit:.2f})")
        )

    axial_lbl = "C_f / C_r" if g.N_kN < 0 else "T_f / T_r"
    axial_eq = (f"{abs(g.N_kN):.2f} / {r.Cr_kN:.2f} = {g.axial_dc:.4f}"
                if g.N_kN < 0
                else f"{abs(g.N_kN):.2f} / {r.Tr_kN:.2f} = {g.axial_dc:.4f}")

    top_rows = []
    for idx, d in enumerate(r.top_combos, start=1):
        cls = " style='color:#dc2626;font-weight:600;'" if d.max_dc > 1.0 else ""
        top_rows.append(
            f"<tr><td>{idx}</td><td>{esc(d.combo)}</td><td>{d.end}</td>"
            f"<td class='num'>{d.N_kN:.2f}</td>"
            f"<td class='num'>{d.My_kNm:.2f}</td>"
            f"<td class='num'>{d.Mz_kNm:.2f}</td>"
            f"<td class='num'>{d.V_res_kN:.2f}</td>"
            f"<td class='num'>{d.axial_dc:.3f}</td>"
            f"<td class='num'>{d.bending_dc:.3f}</td>"
            f"<td class='num'>{d.shear_dc:.3f}</td>"
            f"<td class='num'{cls}>{d.max_dc:.3f}</td></tr>"
        )

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  body {{ font-family: 'Segoe UI', Arial, sans-serif; font-size: 12px; color: #1e293b; margin: 14px; }}
  h1 {{ font-size: 16px; color: #0f3d6e; margin: 0 0 6px 0; }}
  h2 {{ font-size: 13px; color: #0f3d6e; border-bottom: 1px solid #cbd5e1; padding-bottom: 3px; margin: 14px 0 6px 0; }}
  .badge {{ display: inline-block; padding: 2px 10px; border-radius: 4px; color: #fff; font-weight: 700; background: {badge_bg}; }}
  .sub {{ color: #64748b; margin-bottom: 10px; }}
  table {{ border-collapse: collapse; width: 100%; margin-bottom: 8px; }}
  th, td {{ border: 1px solid #dbe4ee; padding: 4px 7px; text-align: left; }}
  th {{ background: #f1f5f9; color: #1e3a5f; font-weight: 600; }}
  td.k {{ background: #f8fafc; width: 38%; font-weight: 500; }}
  td.v {{ font-family: Consolas, monospace; }}
  td.num {{ text-align: right; font-family: Consolas, monospace; }}
  .eq {{ background: #f4f8fc; border: 1px solid #d6e2ef; border-radius: 4px; padding: 8px 10px; font-family: Consolas, monospace; line-height: 1.5; }}
</style>
</head>
<body>
  <h1>CSA S6-19 Steel Member Design Report — Element {r.elem_tag} &nbsp; <span class="badge">{esc(r.status)} (D/C = {g.max_dc:.3f})</span></h1>
  <div class="sub">Section: <b>{esc(r.section_name)}</b> ({esc(sp.shape)}) &nbsp;|&nbsp; Material: <b>{esc(r.material_name)}</b> &nbsp;|&nbsp; Governing: <b>{esc(g.combo)}</b> (End {g.end}, {esc(g.mode)})</div>

  <h2>1. Section Properties &amp; Classification (CSA S6-19 Table 10.2)</h2>
  <table>
    {_row("Section Area A", f"{sp.A:,.2f} mm²")}
    {_row("Moment of Inertia Iy / Iz", f"{sp.Iy:,.0f} / {sp.Iz:,.0f} mm⁴")}
    {_row("Elastic Section Modulus Sy / Sz", f"{sp.Sy:,.1f} / {sp.Sz:,.1f} mm³")}
    {_row("Radius of Gyration ry / rz", f"{sp.ry:.2f} / {sp.rz:.2f} mm")}
    {_row("Torsional Constant J", f"{sp.J:,.0f} mm⁴")}
    {dodec_rows}
    {_row("Section Classification", f"{esc(sp.section_class)} ({'OK' if sp.class_ok else 'Exceeds Class 3 limit'})")}
  </table>

  <h2>2. Member Geometry, Slenderness &amp; Factored Resistances (CSA S6-19 Cl. 10.8–10.10)</h2>
  <table>
    {_row("Element Length / Unbraced Bay L", f"{r.L_elem_mm:.1f} mm / {r.L_bay_mm:.1f} mm  (bay elements: {esc(bay_str)})")}
    {_row("Effective Length Factors Ky / Kz", f"{r.Ky:.2f} / {r.Kz:.2f}")}
    {_row("Slenderness Ratio KL/r (y / z / max)", f"{r.KL_r_y:.2f} / {r.KL_r_z:.2f} / {r.KL_r_max:.2f}  (limit {r.slender_limit:.0f}: {'OK' if r.slender_ok else 'FAIL'})")}
    {_row("Material &amp; Resistance Factors", f"Fy = {r.fy_mpa:.1f} MPa, E = {r.e_mpa:,.0f} MPa, φs = {r.phi_s:.2f}, φc = {r.phi_c:.2f}, n = {r.n_buckling:.2f}")}
    {_row("Buckling Parameter λ (Cl. 10.9.3.1)", f"{r.lam:.5f}")}
    {_row("Factored Tension Resistance Tr (Cl. 10.8.2)", f"{r.Tr_kN:,.2f} kN")}
    {_row("Factored Compression Resistance Cr (Cl. 10.9.3.1)", f"{r.Cr_kN:,.2f} kN")}
    {_row("Euler Buckling Load Cey / Cez", f"{r.Cey_kN:,.2f} / {r.Cez_kN:,.2f} kN")}
    {_row("Factored Moment Resistance Mry / Mrz (Cl. 10.10.3.2)", f"{r.Mry_kNm:,.2f} / {r.Mrz_kNm:,.2f} kN·m")}
    {_row("Factored Shear Resistance Vry / Vrz (Cl. 10.10.5.1)", f"{r.Vry_kN:,.2f} / {r.Vrz_kN:,.2f} kN")}
  </table>

  <h2>3. Governing End Check Summary (End I vs End J)</h2>
  <table>
    <tr><th>End</th><th>Governing Combo</th><th>N (kN)</th><th>My (kN·m)</th><th>Mz (kN·m)</th><th>V_res (kN)</th><th>U1y</th><th>U1z</th><th>Axial D/C</th><th>Bend D/C</th><th>Shear D/C</th><th>Max D/C</th></tr>
    <tr>
      <td><b>I</b></td><td>{esc(r.end_i.combo)}</td>
      <td class='num'>{r.end_i.N_kN:.2f}</td><td class='num'>{r.end_i.My_kNm:.2f}</td><td class='num'>{r.end_i.Mz_kNm:.2f}</td><td class='num'>{r.end_i.V_res_kN:.2f}</td>
      <td class='num'>{_u1(r.end_i.U1y)}</td><td class='num'>{_u1(r.end_i.U1z)}</td>
      <td class='num'>{r.end_i.axial_dc:.4f}</td><td class='num'>{r.end_i.bending_dc:.4f}</td><td class='num'>{r.end_i.shear_dc:.4f}</td>
      <td class='num'><b>{r.end_i.max_dc:.4f}</b></td>
    </tr>
    <tr>
      <td><b>J</b></td><td>{esc(r.end_j.combo)}</td>
      <td class='num'>{r.end_j.N_kN:.2f}</td><td class='num'>{r.end_j.My_kNm:.2f}</td><td class='num'>{r.end_j.Mz_kNm:.2f}</td><td class='num'>{r.end_j.V_res_kN:.2f}</td>
      <td class='num'>{_u1(r.end_j.U1y)}</td><td class='num'>{_u1(r.end_j.U1z)}</td>
      <td class='num'>{r.end_j.axial_dc:.4f}</td><td class='num'>{r.end_j.bending_dc:.4f}</td><td class='num'>{r.end_j.shear_dc:.4f}</td>
      <td class='num'><b>{r.end_j.max_dc:.4f}</b></td>
    </tr>
  </table>

  <h2>4. Governing Interaction &amp; Shear Calculation (End {g.end} — {esc(g.combo)})</h2>
  <div class="eq">
    Axial term ({axial_lbl}) = {axial_eq}<br>
    Amplification factors: U1y = {_u1(g.U1y)}, U1z = {_u1(g.U1z)}<br>
    Bending term = U1y·|My|/Mry + U1z·|Mz|/Mrz = {_u1(g.U1y)}·{abs(g.My_kNm):.2f}/{r.Mry_kNm:.2f} + {_u1(g.U1z)}·{abs(g.Mz_kNm):.2f}/{r.Mrz_kNm:.2f} = {g.bending_dc:.4f}<br>
    Combined interaction D/C = {g.axial_dc:.4f} + {g.bending_dc:.4f} = <b>{g.interaction_dc:.4f}</b><br>
    Shear D/C = {g.V_res_kN:.2f} / {r.Vry_kN:.2f} = <b>{g.shear_dc:.4f}</b><br>
    Governing D/C = max({g.interaction_dc:.4f}, {g.shear_dc:.4f}) = <b>{g.max_dc:.4f}</b> &rarr; <b>{esc(r.status)}</b>
  </div>

  <h2>5. Top Governing Load Combinations</h2>
  <table>
    <tr><th>#</th><th>Combination</th><th>End</th><th>N (kN)</th><th>My (kN·m)</th><th>Mz (kN·m)</th><th>V_res (kN)</th><th>Axial D/C</th><th>Bend D/C</th><th>Shear D/C</th><th>Max D/C</th></tr>
    {"".join(top_rows)}
  </table>
</body>
</html>"""
