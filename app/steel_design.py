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

from . import beamdiagram, opsgen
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
    member_type: str = "auto"       # "auto" | "beam" | "column" | "brace"
    frame_type: str = "braced"      # "braced" | "unbraced_first_order" | "unbraced_second_order"
    ltb_bracing: str = "auto_bay"   # "auto_bay" | "continuous" | "override"
    Lu_override_mm: Optional[float] = None
    omega2_mode: str = "auto"       # "auto" | "fixed"
    omega2_value: float = 1.0
    auto_n_buckling: bool = False
    fu_mpa: float = 450.0
    net_area_ratio: float = 1.0
    cantilever_load_height: str = "tension_flange"  # "tension_flange" | "shear_centre"
    dodec_bend_radius_mm: float = 0.0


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
    Zy: float = 0.0
    Zz: float = 0.0
    Cw: float = 0.0
    beta_x: float = 0.0
    x0: float = 0.0
    y0: float = 0.0
    r0: float = 0.0
    is_closed: bool = False
    is_i_shape: bool = False
    is_rolled: bool = False
    is_hss: bool = False
    flange_bt: float = 0.0
    flange_class: int = 3
    web_hw: float = 0.0
    web_class_flex: int = 3
    web_class_axial: int = 3
    class_num: int = 3
    class_z_num: int = 3
    class_axial_num: int = 3
    class1_limit: float = 0.0
    class2_limit: float = 0.0
    Ae: float = 0.0
    Sey: float = 0.0
    Sez: float = 0.0
    web_rg: float = 1.0
    class4_supported: bool = True
    b: float = 0.0
    h: float = 0.0
    tw: float = 0.0
    tf: float = 0.0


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
    governing_clause: str = ""
    dc_cross_sec: float = 0.0
    dc_overall: float = 0.0
    dc_ltb: float = 0.0
    dc_biaxial: float = 0.0
    combo_class_y: int = 0
    combo_class_z: int = 0
    Mry_eff_kNm: float = 0.0
    Mrz_eff_kNm: float = 0.0
    omega1_y: float = 1.0
    omega1_z: float = 1.0
    omega2: float = 1.0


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
    member_role: str = "Column"
    frame_type: str = "braced"
    Lu_mm: float = 0.0
    omega2: float = 1.0
    Mu_kNm: float = float("inf")
    Cr0_kN: float = 0.0
    Cry_kN: float = 0.0
    Crz_kN: float = 0.0
    Cr_ft_kN: float = float("inf")
    Mry_braced_kNm: float = 0.0
    Mry_ltb_kNm: float = 0.0
    Mrz_braced_kNm: float = 0.0
    Mrz_ltb_kNm: float = 0.0
    effective_class: str = ""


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


def _cls_from_limits(ratio: float, lim1: float, lim2: float, lim3: float) -> int:
    if ratio <= lim1 + 1e-12:
        return 1
    if ratio <= lim2 + 1e-12:
        return 2
    if ratio <= lim3 + 1e-12:
        return 3
    return 4


def _effective_s_deduct(A: float, I: float, c_ext: float,
                        A_cut: float, z_cut: float,
                        I_cut_self: float = 0.0) -> float:
    """Compute effective elastic section modulus after deducting *A_cut* at *z_cut*."""
    if A_cut <= 1e-9 or A - A_cut <= 1e-6:
        return I / max(c_ext, 1e-9)
    A_eff = A - A_cut
    dz = -A_cut * z_cut / A_eff
    I_eff = I + A * dz * dz - (I_cut_self + A_cut * (z_cut - dz) ** 2)
    I_eff = max(I_eff, 0.05 * I)
    c_max = max(c_ext - dz, c_ext + dz, 1e-9)
    return I_eff / c_max


def _web_bend_reduction_rg(hw: float, tw: float, b_fl: float, tf: float,
                           stress_mpa: float) -> float:
    """CSA S6-19 Cl. 10.10.4.4 reduction factor for unstiffened Class 4 webs."""
    if tw <= 0.0 or hw <= 0.0 or stress_mpa <= 0.0:
        return 1.0
    hw_tw = hw / tw
    lim = 1900.0 / math.sqrt(max(stress_mpa, 1.0))
    if hw_tw <= lim:
        return 1.0
    aw = hw * tw
    acf = max(b_fl * tf, 0.0)
    denom = 300.0 + 1200.0 * acf / max(aw, 1e-9)
    rg = 1.0 - (hw_tw - lim) / denom
    return max(0.2, min(1.0, rg))


def _clip_poly_halfplane(pts: Sequence[Tuple[float, float]], axis: int,
                         bound: float, keep_ge: bool = True) -> List[Tuple[float, float]]:
    if len(pts) < 3:
        return []
    out: List[Tuple[float, float]] = []
    n = len(pts)
    for i in range(n):
        p1 = pts[i]
        p2 = pts[(i + 1) % n]
        v1 = p1[axis] - bound
        v2 = p2[axis] - bound
        in1 = (v1 >= -1e-12) if keep_ge else (v1 <= 1e-12)
        in2 = (v2 >= -1e-12) if keep_ge else (v2 <= 1e-12)
        if in1:
            out.append(p1)
        if in1 != in2:
            dv = p2[axis] - p1[axis]
            if abs(dv) > 1e-15:
                u = (bound - p1[axis]) / dv
                out.append((p1[0] + u * (p2[0] - p1[0]), p1[1] + u * (p2[1] - p1[1])))
    return out


def _poly_area_and_q(pts: Sequence[Tuple[float, float]], axis: int,
                     ref: float) -> Tuple[float, float]:
    """Return (|area|, |first moment about coord[axis]=ref|)."""
    n = len(pts)
    if n < 3:
        return 0.0, 0.0
    a2 = 0.0
    q6 = 0.0
    for i in range(n):
        y0, z0 = pts[i]
        y1, z1 = pts[(i + 1) % n]
        cross = y0 * z1 - y1 * z0
        a2 += cross
        v0 = (y0 if axis == 0 else z0) - ref
        v1 = (y1 if axis == 0 else z1) - ref
        q6 += (v0 + v1) * cross
    return abs(0.5 * a2), abs(q6 / 6.0)


def _polygon_plastic_moduli(outer: Sequence[Tuple[float, float]],
                            inner: Optional[Sequence[Tuple[float, float]]] = None
                            ) -> Tuple[float, float]:
    """Compute (Zy, Zz) plastic section moduli for arbitrary polygon(s) in (y, z)."""
    if len(outer) < 3:
        return 0.0, 0.0
    a_out, _ = _poly_area_and_q(outer, 1, 0.0)
    a_in, _ = _poly_area_and_q(inner, 1, 0.0) if (inner and len(inner) >= 3) else (0.0, 0.0)
    a_total = a_out - a_in
    if a_total <= 1e-9:
        return 0.0, 0.0

    def _z_for_axis(axis: int) -> float:
        vals = [p[axis] for p in outer]
        lo, hi = min(vals), max(vals)
        for _ in range(44):
            mid = 0.5 * (lo + hi)
            ao, _ = _poly_area_and_q(_clip_poly_halfplane(outer, axis, mid, True), axis, mid)
            ai, _ = (_poly_area_and_q(_clip_poly_halfplane(inner, axis, mid, True), axis, mid)
                     if (inner and len(inner) >= 3) else (0.0, 0.0))
            if (ao - ai) > 0.5 * a_total:
                lo = mid
            else:
                hi = mid
        pna = 0.5 * (lo + hi)
        _, qo_hi = _poly_area_and_q(_clip_poly_halfplane(outer, axis, pna, True), axis, pna)
        _, qo_lo = _poly_area_and_q(_clip_poly_halfplane(outer, axis, pna, False), axis, pna)
        if inner and len(inner) >= 3:
            _, qi_hi = _poly_area_and_q(_clip_poly_halfplane(inner, axis, pna, True), axis, pna)
            _, qi_lo = _poly_area_and_q(_clip_poly_halfplane(inner, axis, pna, False), axis, pna)
        else:
            qi_hi = qi_lo = 0.0
        return (qo_hi - qi_hi) + (qo_lo - qi_lo)

    # Zy integrates |z - z_pna| dA (axis=1); Zz integrates |y - y_pna| dA (axis=0)
    return _z_for_axis(1), _z_for_axis(0)


def extract_steel_section_props(
    sec: Section,
    fy_mpa: float,
    infer_user_as_dodecagon: bool = True,
    dodec_bend_radius_mm: float = 0.0,
) -> SectionDesignProps:
    """Compute section moduli, plastic moduli, warping, shear areas, and CSA S6-19 Table 10.3 class."""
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
        ro = d_af / (2.0 * cos_p)
        ri = max(d_af - 2.0 * t_wall, 0.0) / (2.0 * cos_p)
        c = ro
        Sy = Iy / c
        Sz = Iz / c
        # Exact minimum plastic modulus for a hollow 12-gon (NA through opposite vertices)
        kz = (1.0 / 3.0) * math.sin(2.0 * math.pi / 12.0) * sum(
            math.sin(2.0 * math.pi * k / 12.0) + math.sin(2.0 * math.pi * (k + 1) / 12.0)
            for k in range(6)
        )
        Zy = kz * (ro ** 3 - ri ** 3)
        Zz = Zy if abs(Iz - Iy) <= 1e-6 * Iy else Zy * (Iz / Iy) ** 0.75
        # Table 10.3 Footnote §: b' = tan(180/12) * [D' - 2t - min(2*rb, 8*t)]
        rb = max(float(dodec_bend_radius_mm), 0.0)
        b_prime = tan_p * max(d_af - 2.0 * t_wall - min(2.0 * rb, 8.0 * t_wall), 0.0)
        b_over_t = b_prime / t_wall
        lim2 = 500.0 / root_fy
        lim3 = 560.0 / root_fy
        if b_over_t <= lim2 + 1e-12:
            c_num = 2
            sec_class = "Class 2"
        elif b_over_t <= lim3 + 1e-12:
            c_num = 3
            sec_class = "Class 3"
        else:
            c_num = 4
            sec_class = "Class 4"
        c_ax = 3 if b_over_t <= lim3 + 1e-12 else 4
        return SectionDesignProps(
            shape="HollowDodecagon" if not inferred else "User (Hollow Dodecagon)",
            label=sec.name or "HollowDodecagon",
            A=A, Iy=Iy, Iz=Iz, J=J, Sy=Sy, Sz=Sz, ry=ry, rz=rz,
            cy_max=c, cz_max=c, Avy=0.5 * A, Avz=0.5 * A,
            d_af=d_af, t=t_wall, b_over_t=b_over_t, class3_limit=lim3,
            section_class=sec_class, class_ok=(c_num <= 3),
            is_tubular_shear=True, inferred_dodecagon=inferred,
            Zy=Zy, Zz=Zz, Cw=0.0, r0=math.hypot(ry, rz),
            is_closed=True, flange_bt=b_over_t, flange_class=c_num,
            class_num=c_num, class_z_num=c_num, class_axial_num=c_ax,
            class2_limit=lim2, Ae=A, Sey=Sy, Sez=Sz,
            class4_supported=(c_num <= 3),
        )

    if shape == "Pipe":
        d_out = max(float(sec.d), 1.0)
        t_w = max(float(sec.t), 1e-3)
        d_in = max(d_out - 2.0 * t_w, 0.0)
        c = 0.5 * d_out
        Sy = Iy / c
        Sz = Iz / c
        s_geom = math.pi * (d_out ** 4 - d_in ** 4) / (32.0 * d_out)
        z_geom = (d_out ** 3 - d_in ** 3) / 6.0
        Zy = Sy * (z_geom / s_geom) if s_geom > 1e-12 else Sy * 1.27
        Zz = Sz * (z_geom / s_geom) if s_geom > 1e-12 else Sz * 1.27
        d_t = d_out / t_w
        lim1 = 13000.0 / fy
        lim2 = 18000.0 / fy
        lim3 = 66000.0 / fy
        ax_lim = 23000.0 / fy
        c_num = _cls_from_limits(d_t, lim1, lim2, lim3)
        c_ax = 3 if d_t <= ax_lim + 1e-12 else 4
        sec_class = f"Class {c_num}"
        return SectionDesignProps(
            shape=shape, label=sec.name or shape,
            A=A, Iy=Iy, Iz=Iz, J=J, Sy=Sy, Sz=Sz, ry=ry, rz=rz,
            cy_max=c, cz_max=c, Avy=0.5 * A, Avz=0.5 * A,
            d_af=d_out, t=t_w, b_over_t=d_t, class3_limit=lim3,
            section_class=sec_class, class_ok=(c_num <= 3),
            is_tubular_shear=True,
            Zy=Zy, Zz=Zz, Cw=0.0, r0=math.hypot(ry, rz),
            is_closed=True, is_hss=True, flange_bt=d_t, flange_class=c_num,
            class_num=c_num, class_z_num=c_num, class_axial_num=c_ax,
            class1_limit=lim1, class2_limit=lim2,
            Ae=A, Sey=Sy, Sez=Sz,
            class4_supported=(c_num <= 3),
        )

    if shape == "Box":
        b = max(float(sec.b), 1.0)
        h = max(float(sec.h), 1.0)
        t_w = max(float(sec.t), 1e-3)
        cy, cz = 0.5 * b, 0.5 * h
        Sy = Iy / cz
        Sz = Iz / cy
        bi = max(b - 2.0 * t_w, 0.0)
        hi = max(h - 2.0 * t_w, 0.0)
        iy_s = (b * h ** 3 - bi * hi ** 3) / 12.0
        iz_s = (h * b ** 3 - hi * bi ** 3) / 12.0
        sy_s = iy_s / cz
        sz_s = iz_s / cy
        zy_s = (b * h ** 2 - bi * hi ** 2) / 4.0
        zz_s = (h * b ** 2 - hi * bi ** 2) / 4.0
        Zy = Sy * (zy_s / sy_s) if sy_s > 1e-12 else Sy * 1.12
        Zz = Sz * (zz_s / sz_s) if sz_s > 1e-12 else Sz * 1.12

        up_name = (sec.name or "").upper()
        is_hss = (sec.family in ("HSS Rect", "HSS Sq")) or up_name.startswith(("HSS", "HA", "HS"))
        edge_ded = (4.0 if is_hss else 2.0) * t_w
        b_flat = max(b - edge_ded, 0.0)
        h_flat = max(h - edge_ded, 0.0)
        b_bt = b_flat / t_w
        h_bt = h_flat / t_w

        f1, f2, f3 = 420.0 / root_fy, 525.0 / root_fy, 670.0 / root_fy
        w1, w2, w3 = 1100.0 / root_fy, 1700.0 / root_fy, 1900.0 / root_fy
        fy_cls = _cls_from_limits(b_bt, f1, f2, f3)
        wy_cls = _cls_from_limits(h_bt, w1, w2, w3)
        fz_cls = _cls_from_limits(h_bt, f1, f2, f3)
        wz_cls = _cls_from_limits(b_bt, w1, w2, w3)
        c_num = max(fy_cls, wy_cls)
        cz_num = max(fz_cls, wz_cls)
        c_ax = 3 if max(b_bt, h_bt) <= f3 + 1e-12 else 4
        if Iy < Iz:
            # Flat-oriented box: major axis is local z
            maj_bt = h_bt
            maj_c = cz_num
        else:
            maj_bt = b_bt
            maj_c = c_num
        sec_class = f"Class {maj_c}"

        be = 670.0 * t_w / root_fy
        Sey = _effective_s_deduct(A, Iy, cz, max(0.0, b_flat - be) * t_w,
                                  0.5 * max(h - t_w, t_w))
        Sez = _effective_s_deduct(A, Iz, cy, max(0.0, h_flat - be) * t_w,
                                  0.5 * max(b - t_w, t_w))
        Ae = max(0.1 * A,
                 A - 2.0 * max(0.0, b_flat - be) * t_w - 2.0 * max(0.0, h_flat - be) * t_w)

        Avz = 2.0 * max(h - 2.0 * t_w, t_w) * t_w
        Avy = 2.0 * max(b - 2.0 * t_w, t_w) * t_w
        return SectionDesignProps(
            shape=shape, label=sec.name or shape,
            A=A, Iy=Iy, Iz=Iz, J=J, Sy=Sy, Sz=Sz, ry=ry, rz=rz,
            cy_max=cy, cz_max=cz, Avy=Avy, Avz=Avz,
            d_af=h, t=t_w, b_over_t=maj_bt, class3_limit=f3,
            section_class=sec_class, class_ok=(maj_c <= 3),
            Zy=Zy, Zz=Zz, Cw=0.0, r0=math.hypot(ry, rz),
            is_closed=True, is_hss=is_hss,
            flange_bt=b_bt, flange_class=fy_cls,
            web_hw=h_bt, web_class_flex=wy_cls, web_class_axial=(3 if h_bt <= f3 + 1e-12 else 4),
            class_num=c_num, class_z_num=cz_num, class_axial_num=c_ax,
            class1_limit=f1, class2_limit=f2,
            Ae=Ae, Sey=Sey, Sez=Sez, class4_supported=True,
            b=b, h=h, tw=t_w, tf=t_w,
        )

    if shape == "I-Shape":
        b = max(float(sec.b), 1.0)
        h = max(float(sec.h), 1.0)
        tw = max(float(sec.tw), 1e-3)
        tf = max(float(sec.tf), 1e-3)
        cy, cz = 0.5 * b, 0.5 * h
        hw = max(h - 2.0 * tf, 0.0)
        h0 = max(h - tf, 1.0)
        Sy = Iy / cz
        Sz = Iz / cy
        Zy = b * tf * h0 + 0.25 * tw * (hw ** 2)
        Zz = 0.5 * tf * (b ** 2) + 0.25 * hw * (tw ** 2)
        Cw = Iz * (h0 ** 2) / 4.0
        is_rolled = bool(sec.is_standard or sec.family in ("W", "HP", "M", "S"))

        flange_bt = (0.5 * b) / tf
        web_hw = hw / tw
        f1, f2, f3 = 145.0 / root_fy, 170.0 / root_fy, 200.0 / root_fy
        w1, w2, w3 = 1100.0 / root_fy, 1700.0 / root_fy, 1900.0 / root_fy
        f_cls = _cls_from_limits(flange_bt, f1, f2, f3)
        w_cls = _cls_from_limits(web_hw, w1, w2, w3)
        w_ax = 3 if web_hw <= 670.0 / root_fy + 1e-12 else 4
        c_num = max(f_cls, w_cls)
        cz_num = f_cls
        c_ax = max(f_cls, w_ax)
        sec_class = f"Class {c_num}"

        be_half = 200.0 * tf / root_fy
        db = max(0.0, 0.5 * b - be_half)
        Sey = _effective_s_deduct(A, Iy, cz, 2.0 * db * tf, 0.5 * h0)
        if db > 1e-9:
            yc_tip = 0.5 * (be_half + 0.5 * b)
            i_tip_self = 2.0 * tf * (db ** 3) / 12.0
            Sez = _effective_s_deduct(A, Iz, cy, 2.0 * db * tf, yc_tip, i_tip_self)
        else:
            Sez = Sz
        Ae = max(0.1 * A,
                 A - 4.0 * db * tf - max(0.0, hw - 670.0 * tw / root_fy) * tw)
        web_rg = _web_bend_reduction_rg(hw, tw, b, tf, fy) if (w_cls == 4 and web_hw <= 150.0) else 1.0
        c4_ok = not (w_cls == 4 and web_hw > 150.0)

        Avz = (h * tw) if is_rolled else max(hw * tw, tw)
        Avy = 2.0 * b * tf
        return SectionDesignProps(
            shape=shape, label=sec.name or shape,
            A=A, Iy=Iy, Iz=Iz, J=J, Sy=Sy, Sz=Sz, ry=ry, rz=rz,
            cy_max=cy, cz_max=cz, Avy=Avy, Avz=Avz,
            d_af=h, t=tw, b_over_t=flange_bt, class3_limit=f3,
            section_class=sec_class, class_ok=(c_num <= 3),
            Zy=Zy, Zz=Zz, Cw=Cw, r0=math.hypot(ry, rz),
            is_closed=False, is_i_shape=True, is_rolled=is_rolled,
            flange_bt=flange_bt, flange_class=f_cls,
            web_hw=web_hw, web_class_flex=w_cls, web_class_axial=w_ax,
            class_num=c_num, class_z_num=cz_num, class_axial_num=c_ax,
            class1_limit=f1, class2_limit=f2,
            Ae=Ae, Sey=Sey, Sez=Sez, web_rg=web_rg, class4_supported=c4_ok,
            b=b, h=h, tw=tw, tf=tf,
        )

    if shape == "Rectangle":
        b = max(float(sec.b), 1.0)
        h = max(float(sec.h), 1.0)
        cy, cz = 0.5 * b, 0.5 * h
        Sy, Sz = Iy / cz, Iz / cy
        Zy, Zz = 0.25 * b * h * h, 0.25 * h * b * b
        return SectionDesignProps(
            shape=shape, label=sec.name or shape,
            A=A, Iy=Iy, Iz=Iz, J=J, Sy=Sy, Sz=Sz, ry=ry, rz=rz,
            cy_max=cy, cz_max=cz, Avy=A, Avz=A,
            d_af=h, t=b, section_class="Class 1", class_ok=True,
            Zy=Zy, Zz=Zz, Cw=0.0, r0=math.hypot(ry, rz),
            is_closed=False, class_num=1, class_z_num=1, class_axial_num=1,
            Ae=A, Sey=Sy, Sez=Sz, b=b, h=h,
        )

    if shape == "Circle":
        d_out = max(float(sec.d), 1.0)
        c = 0.5 * d_out
        Sy, Sz = Iy / c, Iz / c
        Zy = (d_out ** 3) / 6.0
        return SectionDesignProps(
            shape=shape, label=sec.name or shape,
            A=A, Iy=Iy, Iz=Iz, J=J, Sy=Sy, Sz=Sz, ry=ry, rz=rz,
            cy_max=c, cz_max=c, Avy=0.5 * A, Avz=0.5 * A,
            d_af=d_out, section_class="Class 1", class_ok=True,
            is_tubular_shear=True, Zy=Zy, Zz=Zy, Cw=0.0, r0=math.hypot(ry, rz),
            is_closed=True, class_num=1, class_z_num=1, class_axial_num=1,
            Ae=A, Sey=Sy, Sez=Sz,
        )

    if shape in ("Hexagon", "Octagon"):
        outer, inner = sec.outline()
        cy = max(abs(pt[0]) for pt in outer) if outer else ry
        cz = max(abs(pt[1]) for pt in outer) if outer else rz
        Sy, Sz = Iy / max(cz, 1e-9), Iz / max(cy, 1e-9)
        Zy, Zz = _polygon_plastic_moduli(outer, inner)
        if Zy <= 0.0:
            Zy, Zz = Sy * 1.2, Sz * 1.2
        return SectionDesignProps(
            shape=shape, label=sec.name or shape,
            A=A, Iy=Iy, Iz=Iz, J=J, Sy=Sy, Sz=Sz, ry=ry, rz=rz,
            cy_max=cy, cz_max=cz, Avy=0.5 * A, Avz=0.5 * A,
            d_af=float(sec.d), section_class="Class 1", class_ok=True,
            is_tubular_shear=True, Zy=Zy, Zz=Zz, Cw=0.0, r0=math.hypot(ry, rz),
            is_closed=True, class_num=1, class_z_num=1, class_axial_num=1,
            Ae=A, Sey=Sy, Sez=Sz,
        )

    if shape == "T-Shape":
        b = max(float(sec.b), 1.0)
        h = max(float(sec.h), 1.0)
        tw = max(float(sec.tw), 1e-3)
        tf = max(float(sec.tf), 1e-3)
        outer, inner = sec.outline()
        cy = max(abs(pt[0]) for pt in outer) if outer else 0.5 * b
        cz = max(abs(pt[1]) for pt in outer) if outer else 0.5 * h
        Sy, Sz = Iy / max(cz, 1e-9), Iz / max(cy, 1e-9)
        Zy, Zz = _polygon_plastic_moduli(outer, inner)
        flange_bt = (0.5 * b) / tf
        stem_ht = h / tw
        f_cls = _cls_from_limits(flange_bt, 145.0 / root_fy, 170.0 / root_fy, 200.0 / root_fy)
        s_cls = _cls_from_limits(stem_ht, 145.0 / root_fy, 170.0 / root_fy, 340.0 / root_fy)
        c_num = max(f_cls, s_cls)
        y0_sc = (h - 0.5 * tf) - sec.cz
        r0 = math.sqrt(y0_sc ** 2 + ry ** 2 + rz ** 2)
        iyc = tf * (b ** 3) / 12.0
        beta_x = 0.9 * (h - 0.5 * tf) * (2.0 * iyc / Iz - 1.0) * (1.0 - (Iz / Iy) ** 2)
        return SectionDesignProps(
            shape=shape, label=sec.name or shape,
            A=A, Iy=Iy, Iz=Iz, J=J, Sy=Sy, Sz=Sz, ry=ry, rz=rz,
            cy_max=cy, cz_max=cz, Avy=b * tf, Avz=h * tw,
            d_af=h, t=tw, b_over_t=stem_ht, class3_limit=340.0 / root_fy,
            section_class=f"Class {c_num}", class_ok=(c_num <= 3),
            Zy=Zy or Sy, Zz=Zz or Sz, Cw=0.0, beta_x=beta_x, y0=y0_sc, r0=r0,
            is_closed=False, flange_bt=flange_bt, flange_class=f_cls,
            web_hw=stem_ht, web_class_flex=s_cls, web_class_axial=s_cls,
            class_num=c_num, class_z_num=f_cls, class_axial_num=c_num,
            class1_limit=145.0 / root_fy, class2_limit=170.0 / root_fy,
            Ae=A, Sey=Sy, Sez=Sz, b=b, h=h, tw=tw, tf=tf,
        )

    if shape == "L-Shape":
        b = max(float(sec.b), 1.0)
        h = max(float(sec.h), 1.0)
        t_w = max(float(sec.t), 1e-3)
        outer, inner = sec.outline()
        cy = max(abs(pt[0]) for pt in outer) if outer else 0.5 * b
        cz = max(abs(pt[1]) for pt in outer) if outer else 0.5 * h
        Sy, Sz = Iy / max(cz, 1e-9), Iz / max(cy, 1e-9)
        Zy, Zz = _polygon_plastic_moduli(outer, inner)
        leg_bt = max(b, h) / t_w
        lim3 = 250.0 / root_fy
        c_num = 3 if leg_bt <= lim3 + 1e-12 else 4
        x0_sc = 0.5 * t_w - sec.cy
        y0_sc = 0.5 * t_w - sec.cz
        r0 = math.sqrt(x0_sc ** 2 + y0_sc ** 2 + ry ** 2 + rz ** 2)
        return SectionDesignProps(
            shape=shape, label=sec.name or shape,
            A=A, Iy=Iy, Iz=Iz, J=J, Sy=Sy, Sz=Sz, ry=ry, rz=rz,
            cy_max=cy, cz_max=cz, Avy=b * t_w, Avz=h * t_w,
            d_af=h, t=t_w, b_over_t=leg_bt, class3_limit=lim3,
            section_class=f"Class {c_num}", class_ok=(c_num <= 3),
            Zy=Zy or Sy, Zz=Zz or Sz, Cw=0.0, x0=x0_sc, y0=y0_sc, r0=r0,
            is_closed=False, flange_bt=leg_bt, flange_class=c_num,
            class_num=c_num, class_z_num=c_num, class_axial_num=c_num,
            Ae=A, Sey=Sy, Sez=Sz, b=b, h=h, tw=t_w, tf=t_w,
        )

    # Generic fallback (User or unknown)
    outer, _inner = sec.outline()
    if outer:
        cy = max(abs(pt[0]) for pt in outer) or ry
        cz = max(abs(pt[1]) for pt in outer) or rz
    else:
        cy = max(2.0 * rz, 1.0)
        cz = max(2.0 * ry, 1.0)
    Sy, Sz = Iy / cz, Iz / cy
    return SectionDesignProps(
        shape=shape, label=sec.name or shape,
        A=A, Iy=Iy, Iz=Iz, J=J, Sy=Sy, Sz=Sz, ry=ry, rz=rz,
        cy_max=cy, cz_max=cz, Avy=0.5 * A, Avz=0.5 * A,
        section_class="Class 3", class_ok=True,
        is_tubular_shear=(shape in ("Circle", "Hexagon", "Octagon")),
        Zy=Sy, Zz=Sz, Cw=0.0, r0=math.hypot(ry, rz),
        class_num=3, class_z_num=3, class_axial_num=3,
        Ae=A, Sey=Sy, Sez=Sz,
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
                         mode: str, *,
                         has_transverse_load: bool = False,
                         single_point_load: bool = False) -> float:
    """CSA S6-19 Cl. 10.9.4.3 equivalent moment factor omega1."""
    if mode != "auto":
        return default_val
    if has_transverse_load:
        return 0.85 if single_point_load else 1.0
    m_max = max(abs(m_near), abs(m_far))
    if m_max <= 1e-9:
        return 1.0
    # _extract_end_forces uses internal sagging convention (same sign = single curvature).
    # CSA S6-19 Cl. 10.3.2: kappa < 0 for single curvature, kappa > 0 for double curvature.
    m_big = m_near if abs(m_near) >= abs(m_far) else m_far
    m_small = m_far if abs(m_near) >= abs(m_far) else m_near
    kappa = -m_small / m_big
    return max(0.4, min(1.0, 0.6 - 0.4 * kappa))


def classify_section_under_axial(sp: SectionDesignProps, Cf_kN: float,
                                 fy_mpa: float) -> Tuple[int, int]:
    """Return effective (class_y, class_z) under axial compression Cf_kN (Table 10.3)."""
    if Cf_kN <= 1e-9 or sp.shape not in ("I-Shape", "Box"):
        return sp.class_num, sp.class_z_num

    fy = max(float(fy_mpa), 1.0)
    root_fy = math.sqrt(fy)
    Cy_kN = max(sp.A * fy * 1e-3, 1e-9)
    rho = min(Cf_kN / Cy_kN, 1.0)

    w1 = (1100.0 / root_fy) * (1.0 - 0.39 * rho)
    w2 = (1700.0 / root_fy) * (1.0 - 0.61 * rho)
    w3 = (1900.0 / root_fy) * (1.0 - 0.65 * rho)

    if sp.shape == "I-Shape":
        w_cls = _cls_from_limits(sp.web_hw, w1, w2, w3)
        return max(sp.flange_class, w_cls), sp.class_z_num

    # Box (RHS): flange_bt is b_flat/t (for y-axis), web_hw is h_flat/t (for y-axis)
    f1, f2, f3 = 420.0 / root_fy, 525.0 / root_fy, 670.0 / root_fy
    fy_cls = _cls_from_limits(sp.flange_bt, f1, f2, f3)
    wy_cls = _cls_from_limits(sp.web_hw, w1, w2, w3)
    fz_cls = _cls_from_limits(sp.web_hw, f1, f2, f3)
    wz_cls = _cls_from_limits(sp.flange_bt, w1, w2, w3)
    return max(fy_cls, wy_cls), max(fz_cls, wz_cls)


def _resolve_n_buckling(sec: Section, sp: SectionDesignProps,
                        config: DesignConfig) -> float:
    if config.auto_n_buckling or config.n_buckling <= 0.0:
        up = (sec.name or "").upper()
        if sp.shape in ("Box", "Pipe") and sec.catalog == "CISC" and up.startswith("HS"):
            return 2.24
        return 1.34
    return float(config.n_buckling)


def _cubic_ft_buckling_min_root(fex: float, fey: float, fez: float,
                                x0_r0: float, y0_r0: float) -> float:
    """Smallest positive root of CSA S6-19 Cl. 10.9.3.2(c) flexural-torsional cubic."""
    f_lo = 1e-6
    f_hi = max(min(fex, fey, fez), 2e-6)

    def _f(fe: float) -> float:
        return ((fe - fex) * (fe - fey) * (fe - fez)
                - (fe * fe) * (fe - fey) * (x0_r0 * x0_r0)
                - (fe * fe) * (fe - fex) * (y0_r0 * y0_r0))

    v_lo = _f(f_lo)
    # Step down if needed to bracket sign change
    hi = f_hi * (1.0 - 1e-7)
    for _ in range(56):
        mid = 0.5 * (f_lo + hi)
        v_mid = _f(mid)
        if (v_lo > 0.0) != (v_mid > 0.0):
            hi = mid
        else:
            f_lo = mid
            v_lo = v_mid
    return 0.5 * (f_lo + hi)


def compute_compression_resistances(
    sp: SectionDesignProps,
    fy_mpa: float,
    e_mpa: float,
    phi_c: float,
    n_buckling: float,
    Ky: float,
    Kz: float,
    L_bay_mm: float,
    nu: float = 0.3,
) -> Dict[str, float]:
    """Compute CSA S6-19 Cl. 10.9.3 axial compression resistances (kN)."""
    fy_kn = fy_mpa * 1e-3
    e_kn = e_mpa * 1e-3
    g_kn = e_kn / (2.0 * (1.0 + nu))
    A_eff = sp.Ae if sp.Ae > 0.0 else sp.A

    def _cr_from_lam(lam: float, n_val: float) -> float:
        return phi_c * A_eff * fy_kn * ((1.0 + lam ** (2.0 * n_val)) ** (-1.0 / n_val))

    Cr0 = phi_c * A_eff * fy_kn
    lam_y = (Ky * L_bay_mm / max(sp.ry, 1e-9)) * math.sqrt(fy_mpa / (math.pi ** 2 * e_mpa))
    lam_z = (Kz * L_bay_mm / max(sp.rz, 1e-9)) * math.sqrt(fy_mpa / (math.pi ** 2 * e_mpa))
    lam_y_k1 = (L_bay_mm / max(sp.ry, 1e-9)) * math.sqrt(fy_mpa / (math.pi ** 2 * e_mpa))
    lam_z_k1 = (L_bay_mm / max(sp.rz, 1e-9)) * math.sqrt(fy_mpa / (math.pi ** 2 * e_mpa))

    Cry = _cr_from_lam(lam_y, n_buckling)
    Crz = _cr_from_lam(lam_z, n_buckling)
    Cry_k1 = _cr_from_lam(lam_y_k1, n_buckling)
    Crz_k1 = _cr_from_lam(lam_z_k1, n_buckling)

    Cey = (math.pi ** 2) * e_kn * sp.Iy / max((Ky * L_bay_mm) ** 2, 1e-6)
    Cez = (math.pi ** 2) * e_kn * sp.Iz / max((Kz * L_bay_mm) ** 2, 1e-6)

    # Cl. 10.9.3.2 Torsional / Flexural-torsional buckling (n = 1.34)
    Cr_ft = float("inf")
    if not sp.is_closed and sp.shape in ("I-Shape", "T-Shape", "L-Shape"):
        Lt = max(L_bay_mm, 1e-3)
        r0_sq = max(sp.r0 ** 2, sp.ry ** 2 + sp.rz ** 2, 1e-6)
        Fez = ((math.pi ** 2) * e_kn * sp.Cw / (Lt ** 2) + g_kn * sp.J) / (sp.A * r0_sq)
        Fez_mpa = Fez * 1e3
        if sp.shape == "I-Shape":
            Fe_mpa = Fez_mpa
        elif sp.shape == "T-Shape":
            Fey_mpa = (math.pi ** 2) * e_mpa / max((Ky * L_bay_mm / max(sp.ry, 1e-9)) ** 2, 1e-6)
            H = max(1.0 - (sp.y0 ** 2) / r0_sq, 0.05)
            s_fe = Fey_mpa + Fez_mpa
            disc = max(0.0, 1.0 - 4.0 * Fey_mpa * Fez_mpa * H / max(s_fe ** 2, 1e-9))
            Fe_mpa = (s_fe / (2.0 * H)) * (1.0 - math.sqrt(disc))
        else:
            Fex_mpa = (math.pi ** 2) * e_mpa / max((Ky * L_bay_mm / max(sp.ry, 1e-9)) ** 2, 1e-6)
            Fey_mpa = (math.pi ** 2) * e_mpa / max((Kz * L_bay_mm / max(sp.rz, 1e-9)) ** 2, 1e-6)
            r0 = math.sqrt(r0_sq)
            Fe_mpa = _cubic_ft_buckling_min_root(Fex_mpa, Fey_mpa, Fez_mpa, sp.x0 / r0, sp.y0 / r0)
        if Fe_mpa > 1e-9:
            lam_e = math.sqrt(fy_mpa / Fe_mpa)
            Cr_ft = _cr_from_lam(lam_e, 1.34)

    Cr = min(Cry, Crz, Cr_ft)
    return {
        "Cr0": Cr0, "Cry": Cry, "Crz": Crz, "Cr_ft": Cr_ft, "Cr": Cr,
        "Cry_k1": Cry_k1, "Crz_k1": Crz_k1,
        "Cey": Cey, "Cez": Cez,
        "lam_y": lam_y, "lam_z": lam_z, "lam_max": max(lam_y, lam_z),
    }


def _web_shear_stress_mpa(hw_tw: float, fy_mpa: float, kv: float = 5.34) -> float:
    """CSA S6-19 Cl. 10.10.5.1 ultimate shear stress Fs (MPa) for unstiffened web."""
    if hw_tw <= 0.0:
        return 0.577 * fy_mpa
    lim1 = 502.0 * math.sqrt(kv / max(fy_mpa, 1.0))
    lim2 = 621.0 * math.sqrt(kv / max(fy_mpa, 1.0))
    if hw_tw <= lim1:
        return 0.577 * fy_mpa
    if hw_tw <= lim2:
        return 290.0 * math.sqrt(fy_mpa * kv) / hw_tw
    return 180000.0 * kv / (hw_tw ** 2)


def compute_shear_resistances(sp: SectionDesignProps, fy_mpa: float, phi_s: float,
                              L_bay_mm: float) -> Tuple[float, float]:
    """Return (Vry_kN, Vrz_kN) per CSA S6-19 Cl. 10.10.5.1."""
    fy_kn = fy_mpa * 1e-3
    if sp.shape == "Pipe":
        dt = max(sp.b_over_t, 1.0)
        lv_d = max(L_bay_mm / max(sp.d_af, 1.0), 1.0)
        fs1 = 320000.0 / (math.sqrt(lv_d) * (dt ** 1.25))
        fs2 = 156000.0 / (dt ** 1.5)
        fs_mpa = min(0.577 * fy_mpa, max(fs1, fs2))
        vr = phi_s * (0.5 * sp.A) * fs_mpa * 1e-3
        return vr, vr
    if sp.shape in ("HollowDodecagon", "User (Hollow Dodecagon)", "Circle", "Hexagon", "Octagon"):
        vr = phi_s * (0.5 * sp.A) * 0.577 * fy_kn
        return vr, vr
    if sp.shape == "I-Shape":
        fs_z = _web_shear_stress_mpa(sp.web_hw, fy_mpa, 5.34)
        Vrz = phi_s * sp.Avz * fs_z * 1e-3
        Vry = phi_s * sp.Avy * 0.577 * fy_kn
        return Vry, Vrz
    if sp.shape == "Box":
        fs_z = _web_shear_stress_mpa(sp.web_hw, fy_mpa, 5.34)
        fs_y = _web_shear_stress_mpa(sp.flange_bt, fy_mpa, 5.34)
        Vrz = phi_s * sp.Avz * fs_z * 1e-3
        Vry = phi_s * sp.Avy * fs_y * 1e-3
        return Vry, Vrz
    return phi_s * sp.Avy * 0.577 * fy_kn, phi_s * sp.Avz * 0.577 * fy_kn


def compute_moment_resistances(
    sp: SectionDesignProps,
    fy_mpa: float,
    e_mpa: float,
    phi_s: float,
    Lu_mm: float,
    omega2: float,
    *,
    ltb_bracing: str = "auto_bay",
    is_cantilever: bool = False,
    cantilever_udl: bool = False,
    cantilever_load_height: str = "tension_flange",
    class_y: Optional[int] = None,
    class_z: Optional[int] = None,
    Mf_maj_kNm: Optional[float] = None,
    nu: float = 0.3,
) -> Dict[str, float]:
    """Compute CSA S6-19 Cl. 10.10.2 & 10.10.3 braced & LTB moment resistances (kN*m)."""
    c_y = class_y if class_y is not None else sp.class_num
    c_z = class_z if class_z is not None else sp.class_z_num

    major_is_y = (sp.Iy >= sp.Iz)
    if major_is_y:
        I_min = sp.Iz
        S_maj, Z_maj, Se_maj, c_maj = sp.Sy, sp.Zy, sp.Sey, c_y
        S_min, Z_min, Se_min, c_min = sp.Sz, sp.Zz, sp.Sez, c_z
    else:
        I_min = sp.Iy
        S_maj, Z_maj, Se_maj, c_maj = sp.Sz, sp.Zz, sp.Sez, c_z
        S_min, Z_min, Se_min, c_min = sp.Sy, sp.Zy, sp.Sey, c_y

    def _braced_mr(cls_n: int, S_val: float, Z_val: float, Se_val: float,
                   is_major: bool) -> float:
        if cls_n in (1, 2):
            return phi_s * fy_mpa * Z_val * 1e-6
        if cls_n == 3:
            return phi_s * fy_mpa * S_val * 1e-6
        # Class 4
        if is_major and sp.is_i_shape and sp.flange_class <= 3 and sp.web_hw <= 150.0:
            stress = fy_mpa
            if Mf_maj_kNm is not None and S_val > 1e-9:
                stress = max(min(abs(Mf_maj_kNm) * 1e6 / max(phi_s * S_val, 1e-9), fy_mpa), 1.0)
            rg = _web_bend_reduction_rg(sp.web_hw * sp.tw, sp.tw, sp.b, sp.tf, stress)
            return phi_s * fy_mpa * S_val * rg * 1e-6
        return phi_s * fy_mpa * (Se_val if Se_val > 0.0 else S_val) * 1e-6

    Mr_maj_braced = _braced_mr(c_maj, S_maj, Z_maj, Se_maj, True)
    Mr_min = _braced_mr(c_min, S_min, Z_min, Se_min, False)

    # Check whether LTB applies
    no_ltb = (
        ltb_bracing == "continuous"
        or Lu_mm <= 1e-3
        or sp.shape in ("Pipe", "HollowDodecagon", "User (Hollow Dodecagon)",
                        "Circle", "Hexagon", "Octagon", "User")
    )
    if sp.shape == "Box":
        aspect = max(sp.h / max(sp.b, 1e-9), sp.b / max(sp.h, 1e-9))
        if aspect <= 2.0:
            no_ltb = True

    if no_ltb:
        return {
            "Mry_braced": Mr_maj_braced if major_is_y else Mr_min,
            "Mrz_braced": Mr_min if major_is_y else Mr_maj_braced,
            "Mry_ltb": Mr_maj_braced if major_is_y else Mr_min,
            "Mrz_ltb": Mr_min if major_is_y else Mr_maj_braced,
            "Mu": float("inf"),
        }

    g_mpa = e_mpa / (2.0 * (1.0 + nu))
    Lu = max(Lu_mm, 1.0)

    # Critical elastic LTB moment Mu (kN*m)
    if is_cantilever and sp.is_i_shape and sp.J > 0.0 and sp.Cw > 0.0:
        X = (math.pi / Lu) * math.sqrt((e_mpa * sp.Cw) / (g_mpa * sp.J))
        if 0.5 <= X <= 2.5:
            w2_c = (5.83 + 8.71 * X) if cantilever_udl else (3.95 + 3.52 * X)
            if cantilever_load_height == "shear_centre":
                ch = 1.0
            elif cantilever_udl:
                ch = 0.49 - 0.27 * X + 0.06 * X * X
            else:
                ch = 0.76 - 0.51 * X + 0.13 * X * X
            Mu = w2_c * ch * math.sqrt(e_mpa * I_min * g_mpa * sp.J) / Lu * 1e-6
        else:
            Mu = (omega2 * math.pi / Lu) * math.sqrt(
                e_mpa * I_min * g_mpa * sp.J + ((math.pi * e_mpa / Lu) ** 2) * I_min * sp.Cw
            ) * 1e-6
    elif sp.shape == "T-Shape" and sp.J > 0.0:
        bx = -abs(sp.beta_x)
        B1 = math.pi * (bx / (2.0 * Lu)) * math.sqrt((e_mpa * I_min) / (g_mpa * sp.J))
        B2 = ((math.pi ** 2) * e_mpa * sp.Cw) / ((Lu ** 2) * g_mpa * sp.J)
        Mu = (omega2 * math.pi / Lu) * math.sqrt(e_mpa * I_min * g_mpa * sp.J) * (
            B1 + math.sqrt(max(1.0 + B2 + B1 * B1, 0.0))
        ) * 1e-6
    else:
        Mu = (omega2 * math.pi / Lu) * math.sqrt(
            e_mpa * I_min * g_mpa * sp.J + ((math.pi * e_mpa / Lu) ** 2) * I_min * sp.Cw
        ) * 1e-6

    M_nom = (Z_maj if c_maj in (1, 2) else S_maj) * fy_mpa * 1e-6
    if Mu > 0.67 * M_nom:
        Mr_ltb = min(1.15 * phi_s * M_nom * (1.0 - 0.28 * M_nom / max(Mu, 1e-9)),
                     phi_s * M_nom)
    else:
        Mr_ltb = phi_s * Mu
    Mr_ltb = min(max(Mr_ltb, 0.0), Mr_maj_braced)

    return {
        "Mry_braced": Mr_maj_braced if major_is_y else Mr_min,
        "Mrz_braced": Mr_min if major_is_y else Mr_maj_braced,
        "Mry_ltb": Mr_ltb if major_is_y else Mr_min,
        "Mrz_ltb": Mr_min if major_is_y else Mr_ltb,
        "Mu": Mu,
    }


def _bay_moment_profile(
    project: Project,
    bay_elems: List[int],
    combo_forces: Dict[int, List[float]],
    loads_map: Dict[int, List[beamdiagram.LoadRecord]],
    major_is_y: bool,
) -> Dict[str, object]:
    """Compute bay-level omega2, transverse-load flags, and end moments for omega1."""
    if not bay_elems:
        return {"omega2": 1.0, "has_transverse": False, "single_point": False,
                "cantilever_udl": False, "m_start": 0.0, "m_end": 0.0}

    comp_maj = "My" if major_is_y else "Mz"
    # Order bay elements sequentially along the physical bay
    if len(bay_elems) == 1:
        ordered = [(bay_elems[0], True)]
    else:
        e0 = project.elements[bay_elems[0]]
        e1 = project.elements[bay_elems[1]]
        shared01 = set(e0.nodes[:2]) & set(e1.nodes[:2])
        cur_node = e0.nodes[1] if e0.nodes[0] in shared01 else e0.nodes[0]
        ordered = []
        for t in bay_elems:
            el = project.elements[t]
            fwd = (el.nodes[0] == cur_node)
            ordered.append((t, fwd))
            cur_node = el.nodes[1] if fwd else el.nodes[0]

    total_l = 0.0
    segs: List[Tuple[float, float, int, bool, float]] = []
    n_uniform = 0
    n_points = 0
    for t, fwd in ordered:
        el = project.elements[t]
        le = max(project.element_length(el), 1e-6)
        segs.append((total_l, total_l + le, t, fwd, le))
        total_l += le
        for rec in loads_map.get(t, []):
            if rec[0] == "uniform":
                n_uniform += 1
            elif rec[0] == "point":
                n_points += 1

    def _moment_at_s(s_pos: float) -> float:
        s_clamped = min(max(s_pos, 0.0), total_l)
        for s0, s1, t, fwd, le in segs:
            if s_clamped <= s1 + 1e-7 or t == segs[-1][2]:
                u = (s_clamped - s0) / le
                x = u if fwd else (1.0 - u)
                x = min(max(x, 0.0), 1.0)
                raw = combo_forces.get(t, [])
                if len(raw) < 12:
                    return 0.0
                lds = loads_map.get(t, [])
                uni = (sum(r[1] for r in lds if r[0] == "uniform"),
                       sum(r[2] for r in lds if r[0] == "uniform"))
                pts = [(r[1], r[2], r[3]) for r in lds if r[0] == "point"]
                return beamdiagram._station_value(comp_maj, x, raw, uni, pts, le) / 1000.0
        return 0.0

    Ma = abs(_moment_at_s(0.25 * total_l))
    Mb = abs(_moment_at_s(0.50 * total_l))
    Mc = abs(_moment_at_s(0.75 * total_l))
    m_max = max(Ma, Mb, Mc, abs(_moment_at_s(0.0)), abs(_moment_at_s(total_l)))
    for s0, _s1, t, _fwd, le in segs:
        for i in range(1, 10):
            m_max = max(m_max, abs(_moment_at_s(s0 + (i / 10.0) * le)))
        for rec in loads_map.get(t, []):
            if rec[0] == "point":
                m_max = max(m_max, abs(_moment_at_s(s0 + rec[3] * le)))

    if m_max <= 1e-9:
        w2 = 1.0
    else:
        denom = math.sqrt(m_max ** 2 + 4.0 * Ma ** 2 + 7.0 * Mb ** 2 + 4.0 * Mc ** 2)
        w2 = min(2.5, max(1.0, 4.0 * m_max / max(denom, 1e-12)))

    return {
        "omega2": w2,
        "has_transverse": (n_uniform > 0 or n_points > 0),
        "single_point": (n_uniform == 0 and n_points == 1),
        "cantilever_udl": (n_uniform > 0 and n_points == 0),
        "m_start": _moment_at_s(0.0),
        "m_end": _moment_at_s(total_l),
    }


def _element_interior_stations(
    e: Element,
    raw: Sequence[float],
    loads: List[beamdiagram.LoadRecord],
    length_mm: float,
) -> List[Tuple[str, Tuple[float, float, float, float, float, float]]]:
    """Return interior stations [(label, (N, Vy, Vz, T_kNm, My_kNm, Mz_kNm)), ...] for beam."""
    if e.kind == "truss" or len(raw) < 12 or length_mm <= 1e-9:
        return []
    uni = (sum(r[1] for r in loads if r[0] == "uniform"),
           sum(r[2] for r in loads if r[0] == "uniform"))
    pts = [(r[1], r[2], r[3]) for r in loads if r[0] == "point"]
    if abs(uni[0]) < 1e-12 and abs(uni[1]) < 1e-12 and not pts:
        return []

    xs: List[Tuple[float, str]] = [(0.25, "x=0.25L"), (0.50, "Mid (0.50L)"), (0.75, "x=0.75L")]
    for _py, _pz, a in pts:
        a_c = min(max(a, 1e-4), 1.0 - 1e-4)
        xs.append((a_c, f"x={a_c:.2f}L"))
    if abs(uni[0]) > 1e-12:
        x_peak_y = -(-float(raw[1])) / (uni[0] * length_mm)
        if 0.01 < x_peak_y < 0.99:
            xs.append((x_peak_y, f"x={x_peak_y:.2f}L"))
    if abs(uni[1]) > 1e-12:
        x_peak_z = -(-float(raw[2])) / (uni[1] * length_mm)
        if 0.01 < x_peak_z < 0.99:
            xs.append((x_peak_z, f"x={x_peak_z:.2f}L"))

    out: List[Tuple[str, Tuple[float, float, float, float, float, float]]] = []
    seen_x: List[float] = []
    for x, lbl in xs:
        if any(abs(x - sx) < 1e-4 for sx in seen_x):
            continue
        seen_x.append(x)
        fx = beamdiagram._station_value("Fx", x, raw, uni, pts, length_mm)
        vy = beamdiagram._station_value("Vy", x, raw, uni, pts, length_mm)
        vz = beamdiagram._station_value("Vz", x, raw, uni, pts, length_mm)
        tx = beamdiagram._station_value("Mx", x, raw, uni, pts, length_mm) / 1000.0
        my = beamdiagram._station_value("My", x, raw, uni, pts, length_mm) / 1000.0
        mz = beamdiagram._station_value("Mz", x, raw, uni, pts, length_mm) / 1000.0
        out.append((lbl, (fx, vy, vz, tx, my, mz)))
    return out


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
    sec_props: Optional[SectionDesignProps] = None,
    Cr0_kN: Optional[float] = None,
    Cry_kN: Optional[float] = None,
    Crz_kN: Optional[float] = None,
    Cr_ft_kN: float = float("inf"),
    Cr_overall_y_kN: Optional[float] = None,
    Cr_overall_z_kN: Optional[float] = None,
    Mry_braced_kNm: Optional[float] = None,
    Mrz_braced_kNm: Optional[float] = None,
    Mry_ltb_kNm: Optional[float] = None,
    Mrz_ltb_kNm: Optional[float] = None,
    omega2: float = 1.0,
    frame_type: str = "braced",
    is_cantilever: bool = False,
    has_transverse_load: bool = False,
    single_point_load: bool = False,
    lam_y: float = 0.0,
    lam_z: float = 0.0,
    combo_class_y: int = 3,
    combo_class_z: int = 3,
) -> EndCheckDetail:
    """Evaluate CSA S6-19 Cl. 10.8 / 10.9 / 10.10 D/C at one member end or station."""
    N, Vy, Vz, T_kNm, My_kNm, Mz_kNm = forces
    V_res = math.hypot(Vy, Vz)

    if is_tubular_shear:
        shear_dc = V_res / max(Vry_kN, 1e-9)
    else:
        shear_dc = max(abs(Vy) / max(Vry_kN, 1e-9), abs(Vz) / max(Vrz_kN, 1e-9))

    # Legacy compatibility path when called directly without full SectionDesignProps
    if sec_props is None:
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
                    mode="Buckling", governing_clause="Cl. 10.9.4.2 (Elastic Buckling)",
                )
            w1y = _omega1_from_moments(My_kNm, opp_forces[4], omega1_value, omega1_mode,
                                       has_transverse_load=has_transverse_load,
                                       single_point_load=single_point_load)
            w1z = _omega1_from_moments(Mz_kNm, opp_forces[5], omega1_value, omega1_mode,
                                       has_transverse_load=has_transverse_load,
                                       single_point_load=single_point_load)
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
        max_dc = shear_dc if shear_dc > interaction_dc else interaction_dc
        mode = "Shear" if shear_dc > interaction_dc else base_mode
        return EndCheckDetail(
            end=end, combo=combo, N_kN=N, Vy_kN=Vy, Vz_kN=Vz,
            V_res_kN=V_res, T_kNm=T_kNm, My_kNm=My_kNm, Mz_kNm=Mz_kNm,
            U1y=U1y, U1z=U1z, axial_dc=axial_dc, bending_dc=bending_dc,
            interaction_dc=interaction_dc, shear_dc=shear_dc, max_dc=max_dc,
            mode=mode, governing_clause="Cl. 10.9.4.1" if N < 0.0 else "Cl. 10.8.3",
        )

    # Full CSA S6-19 Section 10 evaluation
    major_is_y = (sec_props.Iy >= sec_props.Iz)
    Mry_b = Mry_braced_kNm if Mry_braced_kNm is not None else Mry_kNm
    Mrz_b = Mrz_braced_kNm if Mrz_braced_kNm is not None else Mrz_kNm
    Mry_l = Mry_ltb_kNm if Mry_ltb_kNm is not None else Mry_kNm
    Mrz_l = Mrz_ltb_kNm if Mrz_ltb_kNm is not None else Mrz_kNm

    if N < 0.0:
        Cf = -N
        axial_dc = Cf / max(Cr_kN, 1e-9)
        if Cf >= Cey_kN or Cf >= Cez_kN:
            return EndCheckDetail(
                end=end, combo=combo, N_kN=N, Vy_kN=Vy, Vz_kN=Vz,
                V_res_kN=V_res, T_kNm=T_kNm, My_kNm=My_kNm, Mz_kNm=Mz_kNm,
                U1y=float("inf"), U1z=float("inf"),
                axial_dc=axial_dc, bending_dc=999.99,
                interaction_dc=999.99, shear_dc=shear_dc, max_dc=999.99,
                mode="Buckling", governing_clause="Cl. 10.9.4.2 (Cf >= Ce)",
                combo_class_y=combo_class_y, combo_class_z=combo_class_z,
                Mry_eff_kNm=Mry_l, Mrz_eff_kNm=Mrz_l, omega2=omega2,
            )

        w1y = _omega1_from_moments(My_kNm, opp_forces[4], omega1_value, omega1_mode,
                                   has_transverse_load=has_transverse_load,
                                   single_point_load=single_point_load)
        w1z = _omega1_from_moments(Mz_kNm, opp_forces[5], omega1_value, omega1_mode,
                                   has_transverse_load=has_transverse_load,
                                   single_point_load=single_point_load)
        u1y_raw = w1y / max(1.0 - Cf / max(Cey_kN, 1e-9), 1e-9)
        u1z_raw = w1z / max(1.0 - Cf / max(Cez_kN, 1e-9), 1e-9)

        if frame_type == "unbraced_second_order":
            u1y_ov = u1z_ov = 1.0
            u1_maj_ltb = u1_min_ltb = 1.0
        elif frame_type == "unbraced_first_order" or is_cantilever:
            u1y_ov = max(1.0, u1y_raw)
            u1z_ov = max(1.0, u1z_raw)
            u1_maj_ltb = max(1.0, u1y_raw if major_is_y else u1z_raw)
            u1_min_ltb = max(1.0, u1z_raw if major_is_y else u1y_raw)
        else:
            u1y_ov = u1y_raw
            u1z_ov = u1z_raw
            u1_maj_ltb = max(1.0, u1y_raw if major_is_y else u1z_raw)
            u1_min_ltb = u1z_raw if major_is_y else u1y_raw

        u1y_cs = max(1.0, u1y_raw)
        u1z_cs = max(1.0, u1z_raw)
        U1y = u1y_cs if major_is_y else u1z_cs
        U1z = u1z_cs if major_is_y else u1y_cs

        cr0 = Cr0_kN if Cr0_kN is not None else Cr_kN
        cry_val = Cry_kN if Cry_kN is not None else Cr_kN
        crz_val = Crz_kN if Crz_kN is not None else Cr_kN
        cr_ov_y = Cr_overall_y_kN if Cr_overall_y_kN is not None else cry_val
        cr_ov_z = Cr_overall_z_kN if Cr_overall_z_kN is not None else crz_val

        # Overall member strength Cr: uniaxial uses axis of bending; biaxial uses min
        if abs(My_kNm) > 1e-9 and abs(Mz_kNm) <= 1e-9:
            cr_overall = cr_ov_y
        elif abs(Mz_kNm) > 1e-9 and abs(My_kNm) <= 1e-9:
            cr_overall = cr_ov_z
        else:
            cr_overall = min(cr_ov_y, cr_ov_z)

        cr_weak_ft = min(crz_val if major_is_y else cry_val, Cr_ft_kN)
        lam_weak = lam_z if major_is_y else lam_y
        use_10_9_4_4 = sec_props.is_i_shape and ((combo_class_y if major_is_y else combo_class_z) in (1, 2))

        if use_10_9_4_4:
            beta = min(0.6 + 0.4 * lam_weak, 0.85)
            # (a) Cross-sectional strength (braced frames)
            if frame_type == "braced" and not is_cantilever:
                dc_cs = (Cf / max(cr0, 1e-9)
                         + 0.85 * u1y_cs * abs(My_kNm) / max(Mry_b, 1e-9)
                         + 0.60 * u1z_cs * abs(Mz_kNm) / max(Mrz_b, 1e-9))
            else:
                dc_cs = 0.0
            # (b) Overall member strength
            dc_ov = (Cf / max(cr_overall, 1e-9)
                     + 0.85 * u1y_ov * abs(My_kNm) / max(Mry_b, 1e-9)
                     + beta * u1z_ov * abs(Mz_kNm) / max(Mrz_b, 1e-9))
            # (c) Lateral-torsional buckling strength
            dc_ltb = (Cf / max(cr_weak_ft, 1e-9)
                      + 0.85 * u1_maj_ltb * abs(My_kNm if major_is_y else Mz_kNm) / max(Mry_l if major_is_y else Mrz_l, 1e-9)
                      + beta * u1_min_ltb * abs(Mz_kNm if major_is_y else My_kNm) / max(Mrz_b if major_is_y else Mry_b, 1e-9))
            # (d) Supplementary bending check
            dc_bi = abs(My_kNm) / max(Mry_l, 1e-9) + abs(Mz_kNm) / max(Mrz_l, 1e-9)
            candidates = [
                ("Cl. 10.9.4.4(a) Cross-Section", dc_cs),
                ("Cl. 10.9.4.4(b) Overall Member", dc_ov),
                ("Cl. 10.9.4.4(c) LTB", dc_ltb),
                ("Cl. 10.9.4.4 Biaxial", dc_bi),
            ]
        else:
            # Cl. 10.9.4.1 (all other classes & section shapes)
            if frame_type == "braced" and not is_cantilever:
                dc_cs = (Cf / max(cr0, 1e-9)
                         + u1y_cs * abs(My_kNm) / max(Mry_b, 1e-9)
                         + u1z_cs * abs(Mz_kNm) / max(Mrz_b, 1e-9))
            else:
                dc_cs = 0.0
            dc_ov = (Cf / max(cr_overall, 1e-9)
                     + u1y_ov * abs(My_kNm) / max(Mry_b, 1e-9)
                     + u1z_ov * abs(Mz_kNm) / max(Mrz_b, 1e-9))
            # Note: Item c) does not apply to closed sections (except narrow deep Box)
            apply_ltb_c = (not sec_props.is_closed) or (
                sec_props.shape == "Box"
                and max(sec_props.h / max(sec_props.b, 1e-9), sec_props.b / max(sec_props.h, 1e-9)) > 2.0
            )
            if apply_ltb_c:
                dc_ltb = (Cf / max(cr_weak_ft, 1e-9)
                          + u1_maj_ltb * abs(My_kNm if major_is_y else Mz_kNm) / max(Mry_l if major_is_y else Mrz_l, 1e-9)
                          + u1_min_ltb * abs(Mz_kNm if major_is_y else My_kNm) / max(Mrz_b if major_is_y else Mry_b, 1e-9))
            else:
                dc_ltb = 0.0
            dc_bi = 0.0
            candidates = [
                ("Cl. 10.9.4.1(a) Cross-Section", dc_cs),
                ("Cl. 10.9.4.1(b) Overall Member", dc_ov),
            ]
            if apply_ltb_c:
                candidates.append(("Cl. 10.9.4.1(c) LTB", dc_ltb))

        gov_clause, interaction_dc = max(candidates, key=lambda item: item[1])
        bending_dc = max(0.0, interaction_dc - axial_dc)
        base_mode = "Compression + Bending"
    else:
        Tf = N
        axial_dc = Tf / max(Tr_kN, 1e-9)
        U1y = U1z = 1.0
        w1y = w1z = 1.0
        dc_cs = (axial_dc
                 + abs(My_kNm) / max(Mry_b, 1e-9)
                 + abs(Mz_kNm) / max(Mrz_b, 1e-9))
        dc_ov = 0.0
        dc_bi = 0.0
        # Cl. 10.8.3 net compression LTB check
        c_maj = combo_class_y if major_is_y else combo_class_z
        S_maj = sec_props.Sy if major_is_y else sec_props.Sz
        Z_maj = sec_props.Zy if major_is_y else sec_props.Zz
        M_maj = abs(My_kNm) if major_is_y else abs(Mz_kNm)
        M_min = abs(Mz_kNm) if major_is_y else abs(My_kNm)
        Mr_maj_l = Mry_l if major_is_y else Mrz_l
        Mr_min_b = Mrz_b if major_is_y else Mry_b
        mod_for_t = Z_maj if c_maj in (1, 2) else S_maj
        m_net_maj = max(0.0, M_maj - Tf * (mod_for_t / max(sec_props.A, 1e-9)) * 1e-3)
        dc_ltb = m_net_maj / max(Mr_maj_l, 1e-9) + M_min / max(Mr_min_b, 1e-9)

        if dc_ltb > dc_cs:
            interaction_dc = dc_ltb
            gov_clause = "Cl. 10.8.3 (Tension + Bending LTB)"
        else:
            interaction_dc = dc_cs
            gov_clause = "Cl. 10.8.3 (Tension + Bending)"
        bending_dc = max(0.0, interaction_dc - axial_dc)
        base_mode = "Tension + Bending"

    if shear_dc > interaction_dc:
        max_dc = shear_dc
        mode = "Shear"
        gov_clause = "Cl. 10.10.5.1 (Shear)"
    else:
        max_dc = interaction_dc
        mode = base_mode

    return EndCheckDetail(
        end=end, combo=combo, N_kN=N, Vy_kN=Vy, Vz_kN=Vz,
        V_res_kN=V_res, T_kNm=T_kNm, My_kNm=My_kNm, Mz_kNm=Mz_kNm,
        U1y=U1y, U1z=U1z, axial_dc=axial_dc, bending_dc=bending_dc,
        interaction_dc=interaction_dc, shear_dc=shear_dc, max_dc=max_dc,
        mode=mode, governing_clause=gov_clause,
        dc_cross_sec=dc_cs, dc_overall=dc_ov, dc_ltb=dc_ltb, dc_biaxial=dc_bi,
        combo_class_y=combo_class_y, combo_class_z=combo_class_z,
        Mry_eff_kNm=Mry_l, Mrz_eff_kNm=Mrz_l,
        omega1_y=w1y, omega1_z=w1z, omega2=omega2,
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
            if mat.category in ("Concrete", "Aluminum", "Timber", "Rebar"):
                skipped[tag] = f"Non-steel material category '{mat.category}'."
                continue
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
    combo_loads = {cname: beamdiagram.beam_load_records(project, cname) for cname in combos}
    bay_profile_cache: Dict[Tuple[Tuple[int, ...], bool, str], Dict[str, object]] = {}
    results_map: Dict[int, ElementDesignResult] = {}

    for tag in checked_tags:
        e = project.elements[tag]
        sec = project.section_of(e)
        mat = project.material_of(e)

        fy_mpa = (mat.fy * 1000.0) if (config.use_material_fy and mat.fy > 0) else config.fy_mpa
        e_mpa = (mat.E * 1000.0) if (config.use_material_e and mat.E > 0) else config.e_mpa
        fy_mpa = max(float(fy_mpa), 1.0)
        e_mpa = max(float(e_mpa), 1.0)
        nu = mat.nu if mat.nu > 0.0 else 0.3

        sec_props = extract_steel_section_props(
            sec, fy_mpa,
            infer_user_as_dodecagon=config.infer_user_as_dodecagon,
            dodec_bend_radius_mm=config.dodec_bend_radius_mm,
        )
        n_buckling = _resolve_n_buckling(sec, sec_props, config)

        L_elem = max(project.element_length(e), 1e-3)
        L_bay_auto, bay_elems, k_auto = bays.get(tag, (L_elem, [tag], 1.0))
        if config.length_mode == "element":
            L_bay = L_elem
            bay_elems = [tag]
        elif config.length_mode == "override" and config.L_override_mm and config.L_override_mm > 0:
            L_bay = float(config.L_override_mm)
        else:
            L_bay = L_bay_auto
        is_cantilever = (k_auto > 1.5)

        Ky = float(config.ky_override) if (config.ky_override and config.ky_override > 0) else k_auto
        Kz = float(config.kz_override) if (config.kz_override and config.kz_override > 0) else k_auto

        if config.ltb_bracing == "continuous":
            Lu_mm = 0.0
        elif config.ltb_bracing == "override" and config.Lu_override_mm is not None and config.Lu_override_mm > 0:
            Lu_mm = float(config.Lu_override_mm)
        else:
            Lu_mm = L_bay

        kl_r_y = Ky * L_bay / max(sec_props.ry, 1e-9)
        kl_r_z = Kz * L_bay / max(sec_props.rz, 1e-9)
        kl_r_max = max(kl_r_y, kl_r_z)

        fy_kn_mm2 = fy_mpa * 1e-3
        Tr = config.phi_s * sec_props.A * fy_kn_mm2
        if config.net_area_ratio < 1.0 and config.fu_mpa > 0.0:
            Tr = min(Tr, 0.80 * (max(config.net_area_ratio, 0.0) * sec_props.A) * (config.fu_mpa * 1e-3))

        comp_res = compute_compression_resistances(
            sec_props, fy_mpa, e_mpa, config.phi_c, n_buckling, Ky, Kz, L_bay, nu=nu)
        Cr0 = comp_res["Cr0"]
        Cry = comp_res["Cry"]
        Crz = comp_res["Crz"]
        Cr_ft = comp_res["Cr_ft"]
        Cr = comp_res["Cr"]
        Cey = comp_res["Cey"]
        Cez = comp_res["Cez"]
        lam = comp_res["lam_max"]
        if config.frame_type in ("braced", "unbraced_second_order") and not is_cantilever:
            cr_ov_y = comp_res["Cry_k1"]
            cr_ov_z = comp_res["Crz_k1"]
        else:
            cr_ov_y = Cry
            cr_ov_z = Crz

        Vry, Vrz = compute_shear_resistances(sec_props, fy_mpa, config.phi_s, L_bay)
        base_mr = compute_moment_resistances(
            sec_props, fy_mpa, e_mpa, config.phi_s, Lu_mm, 1.0,
            ltb_bracing=config.ltb_bracing, is_cantilever=is_cantilever,
            cantilever_load_height=config.cantilever_load_height, nu=nu,
        )

        major_is_y = (sec_props.Iy >= sec_props.Iz)
        all_end_checks: List[EndCheckDetail] = []
        all_station_checks: List[EndCheckDetail] = []
        best_i: Optional[EndCheckDetail] = None
        best_j: Optional[EndCheckDetail] = None
        gov_mr = base_mr
        gov_w2 = 1.0

        for cname in combos:
            bkey = (tuple(bay_elems), major_is_y, cname)
            bprof = bay_profile_cache.get(bkey)
            if bprof is None:
                bprof = _bay_moment_profile(
                    project, bay_elems, combo_forces[cname], combo_loads[cname], major_is_y)
                bay_profile_cache[bkey] = bprof

            w2 = float(bprof["omega2"]) if config.omega2_mode == "auto" else float(config.omega2_value)
            has_tr = bool(bprof["has_transverse"])
            single_pt = bool(bprof["single_point"])
            cant_udl = bool(bprof["cantilever_udl"])

            raw = combo_forces[cname].get(tag, [])
            fi, fj = _extract_end_forces(e.kind, raw)
            stations: List[Tuple[str, Tuple[float, float, float, float, float, float],
                                  Tuple[float, float, float, float, float, float], bool, bool]] = [
                ("I", fi, fj, has_tr, single_pt),
                ("J", fj, fi, has_tr, single_pt),
            ]
            for st_lbl, f_st in _element_interior_stations(
                    e, raw, combo_loads[cname].get(tag, []), L_elem):
                stations.append((st_lbl, f_st, (0.0,) * 6, True, single_pt))

            combo_best: Optional[EndCheckDetail] = None
            for st_lbl, f_st, f_opp, st_tr, st_sp in stations:
                cf_st = max(-f_st[0], 0.0)
                cy_eff, cz_eff = classify_section_under_axial(sec_props, cf_st, fy_mpa)
                mf_maj = f_st[4] if major_is_y else f_st[5]
                mr_st = compute_moment_resistances(
                    sec_props, fy_mpa, e_mpa, config.phi_s, Lu_mm, w2,
                    ltb_bracing=config.ltb_bracing,
                    is_cantilever=is_cantilever,
                    cantilever_udl=cant_udl,
                    cantilever_load_height=config.cantilever_load_height,
                    class_y=cy_eff, class_z=cz_eff, Mf_maj_kNm=mf_maj, nu=nu,
                )
                det = evaluate_end_forces(
                    st_lbl, cname, f_st, f_opp,
                    Tr_kN=Tr, Cr_kN=Cr, Cey_kN=Cey, Cez_kN=Cez,
                    Mry_kNm=mr_st["Mry_ltb"], Mrz_kNm=mr_st["Mrz_ltb"],
                    Vry_kN=Vry, Vrz_kN=Vrz,
                    is_tubular_shear=sec_props.is_tubular_shear,
                    omega1_mode=config.omega1_mode, omega1_value=config.omega1_value,
                    sec_props=sec_props, Cr0_kN=Cr0, Cry_kN=Cry, Crz_kN=Crz, Cr_ft_kN=Cr_ft,
                    Cr_overall_y_kN=cr_ov_y, Cr_overall_z_kN=cr_ov_z,
                    Mry_braced_kNm=mr_st["Mry_braced"], Mrz_braced_kNm=mr_st["Mrz_braced"],
                    Mry_ltb_kNm=mr_st["Mry_ltb"], Mrz_ltb_kNm=mr_st["Mrz_ltb"],
                    omega2=w2, frame_type=config.frame_type,
                    is_cantilever=is_cantilever,
                    has_transverse_load=st_tr, single_point_load=st_sp,
                    lam_y=comp_res["lam_y"], lam_z=comp_res["lam_z"],
                    combo_class_y=cy_eff, combo_class_z=cz_eff,
                )
                all_station_checks.append(det)
                if st_lbl == "I" and (best_i is None or det.max_dc > best_i.max_dc):
                    best_i = det
                elif st_lbl == "J" and (best_j is None or det.max_dc > best_j.max_dc):
                    best_j = det
                if combo_best is None or det.max_dc > combo_best.max_dc:
                    combo_best = det
                    if combo_best.max_dc >= (all_end_checks[0].max_dc if all_end_checks else -1.0):
                        gov_mr = mr_st
                        gov_w2 = w2

            if combo_best is not None:
                all_end_checks.append(combo_best)

        assert best_i is not None and best_j is not None
        all_station_checks.sort(key=lambda d: -d.max_dc)
        all_end_checks.sort(key=lambda d: -d.max_dc)
        governing = all_station_checks[0]

        has_compression = any(d.N_kN < -1e-6 for d in all_station_checks)
        max_cf = max((-d.N_kN for d in all_station_checks if d.N_kN < 0.0), default=0.0)
        max_tf = max((d.N_kN for d in all_station_checks if d.N_kN > 0.0), default=0.0)
        max_m = max((max(abs(d.My_kNm), abs(d.Mz_kNm)) for d in all_station_checks), default=0.0)

        if config.member_type == "beam" or (
            config.member_type == "auto" and e.kind != "truss"
            and max_cf <= 0.01 * max(Cr, 1e-9) and max_m > 1e-6
        ):
            member_role = "Beam"
            eff_slender_lim = config.slenderness_limit
            slender_ok = True
        elif config.member_type == "brace" or (config.member_type == "auto" and e.kind == "truss"):
            member_role = "Brace"
            eff_slender_lim = 160.0 if has_compression else 200.0
            slender_ok = (kl_r_max <= eff_slender_lim)
        elif config.member_type == "auto" and not has_compression and max_tf > 0.0:
            member_role = "Tension"
            eff_slender_lim = 200.0
            slender_ok = (kl_r_max <= 200.0)
        else:
            member_role = "Column"
            eff_slender_lim = config.slenderness_limit
            slender_ok = (kl_r_max <= eff_slender_lim)

        c4_fail = (not sec_props.class4_supported) or (
            sec_props.shape == "Pipe" and sec_props.class_axial_num == 4 and has_compression
        )

        if governing.mode == "Buckling":
            status = "FAIL (Buckling)"
        elif c4_fail:
            status = "FAIL (Class 4)"
        elif governing.max_dc > 1.0:
            status = "FAIL"
        elif not slender_ok:
            status = "FAIL (Slenderness)"
        else:
            status = "PASS"

        gov_cls_num = governing.combo_class_y if major_is_y else governing.combo_class_z
        eff_class_str = f"Class {gov_cls_num}" if gov_cls_num > 0 else sec_props.section_class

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
            slender_limit=eff_slender_lim,
            slender_ok=slender_ok,
            fy_mpa=fy_mpa, e_mpa=e_mpa,
            phi_s=config.phi_s, phi_c=config.phi_c, n_buckling=n_buckling,
            lam=lam, Tr_kN=Tr, Cr_kN=Cr, Cey_kN=Cey, Cez_kN=Cez,
            Mry_kNm=gov_mr["Mry_ltb"], Mrz_kNm=gov_mr["Mrz_ltb"],
            Vry_kN=Vry, Vrz_kN=Vrz,
            end_i=best_i, end_j=best_j, governing=governing,
            top_combos=all_end_checks[:8], status=status,
            member_role=member_role, frame_type=config.frame_type,
            Lu_mm=Lu_mm, omega2=gov_w2, Mu_kNm=gov_mr["Mu"],
            Cr0_kN=Cr0, Cry_kN=Cry, Crz_kN=Crz, Cr_ft_kN=Cr_ft,
            Mry_braced_kNm=gov_mr["Mry_braced"], Mry_ltb_kNm=gov_mr["Mry_ltb"],
            Mrz_braced_kNm=gov_mr["Mrz_braced"], Mrz_ltb_kNm=gov_mr["Mrz_ltb"],
            effective_class=eff_class_str,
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
    if sp.shape in ("HollowDodecagon", "User (Hollow Dodecagon)") and sp.d_af > 0 and sp.t > 0:
        dodec_rows = (
            _row("Nominal D / t", f"D = {sp.d_af:.2f} mm, t = {sp.t:.3f} mm"
                 + (" (inferred from A, I)" if sp.inferred_dodecagon else ""))
            + _row("Width-to-thickness b'/t",
                   f"{sp.b_over_t:.3f}  (Class 2 = {sp.class2_limit:.2f}, Class 3 = {sp.class3_limit:.2f})")
        )
    elif sp.shape == "Pipe" and sp.d_af > 0 and sp.t > 0:
        dodec_rows = (
            _row("Nominal D / t", f"D = {sp.d_af:.2f} mm, t = {sp.t:.3f} mm")
            + _row("Diameter-to-thickness D/t",
                   f"{sp.b_over_t:.2f}  (Flexure C1/C2/C3 = {sp.class1_limit:.1f}/{sp.class2_limit:.1f}/{sp.class3_limit:.1f}; Axial C3 = {23000.0/r.fy_mpa:.1f})")
        )
    elif sp.shape == "I-Shape":
        dodec_rows = (
            _row("Flange b_el / tf",
                 f"{sp.flange_bt:.2f}  (Class {sp.flange_class}; C1/C2/C3 = {sp.class1_limit:.1f}/{sp.class2_limit:.1f}/{sp.class3_limit:.1f})")
            + _row("Web hw / tw",
                   f"{sp.web_hw:.2f}  (Flexure Class {sp.web_class_flex}, Axial Class {sp.web_class_axial})")
        )
    elif sp.shape == "Box":
        dodec_rows = (
            _row("Flat Width-to-Thickness",
                 f"b_flat/t = {sp.flange_bt:.2f}, h_flat/t = {sp.web_hw:.2f}  (C1/C2/C3 = {sp.class1_limit:.1f}/{sp.class2_limit:.1f}/{sp.class3_limit:.1f})")
        )

    eff_rows = ""
    if sp.Ae > 0 and abs(sp.Ae - sp.A) > 1e-3:
        eff_rows += _row("Effective Area Ae (Class 4)", f"{sp.Ae:,.2f} mm²")
    if sp.Sey > 0 and (abs(sp.Sey - sp.Sy) > 1e-2 or abs(sp.Sez - sp.Sz) > 1e-2):
        eff_rows += _row("Effective Section Modulus Sey / Sez", f"{sp.Sey:,.1f} / {sp.Sez:,.1f} mm³")
    if sp.Cw > 0:
        eff_rows += _row("Warping Constant Cw", f"{sp.Cw:,.3e} mm⁶")

    cls_str = esc(sp.section_class)
    if r.effective_class and r.effective_class != sp.section_class:
        cls_str += f" &rarr; Governing Combo: {esc(r.effective_class)}"

    mu_str = "N/A (braced / closed)" if not math.isfinite(r.Mu_kNm) else f"{r.Mu_kNm:,.2f} kN·m (ω2 = {r.omega2:.3f})"
    cr_ft_str = "∞" if not math.isfinite(r.Cr_ft_kN) else f"{r.Cr_ft_kN:,.2f} kN"
    slend_status = "N/A (Flexural Beam)" if r.member_role == "Beam" else f"limit {r.slender_limit:.0f}: {'OK' if r.slender_ok else 'FAIL'}"

    axial_lbl = "C_f / C_r" if g.N_kN < 0 else "T_f / T_r"
    axial_eq = (f"{abs(g.N_kN):.2f} / {r.Cr_kN:.2f} = {g.axial_dc:.4f}"
                if g.N_kN < 0
                else f"{abs(g.N_kN):.2f} / {r.Tr_kN:.2f} = {g.axial_dc:.4f}")
    sub_checks_html = ""
    if g.dc_cross_sec > 0 or g.dc_overall > 0 or g.dc_ltb > 0 or g.dc_biaxial > 0:
        parts = []
        if g.dc_cross_sec > 0:
            parts.append(f"Cross-Section = {g.dc_cross_sec:.4f}")
        if g.dc_overall > 0:
            parts.append(f"Overall = {g.dc_overall:.4f}")
        if g.dc_ltb > 0:
            parts.append(f"LTB = {g.dc_ltb:.4f}")
        if g.dc_biaxial > 0:
            parts.append(f"Biaxial = {g.dc_biaxial:.4f}")
        sub_checks_html = f"Section 10 sub-checks: {' | '.join(parts)}<br>"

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
  <div class="sub">Section: <b>{esc(r.section_name)}</b> ({esc(sp.shape)}, {esc(r.member_role)}) &nbsp;|&nbsp; Material: <b>{esc(r.material_name)}</b> &nbsp;|&nbsp; Governing: <b>{esc(g.combo)}</b> ({esc(g.end)}, {esc(g.mode)} — {esc(g.governing_clause)})</div>

  <h2>1. Section Properties &amp; Classification (CSA S6-19 Table 10.3)</h2>
  <table>
    {_row("Section Area A", f"{sp.A:,.2f} mm²")}
    {_row("Moment of Inertia Iy / Iz", f"{sp.Iy:,.0f} / {sp.Iz:,.0f} mm⁴")}
    {_row("Elastic Section Modulus Sy / Sz", f"{sp.Sy:,.1f} / {sp.Sz:,.1f} mm³")}
    {_row("Plastic Section Modulus Zy / Zz", f"{sp.Zy:,.1f} / {sp.Zz:,.1f} mm³")}
    {_row("Radius of Gyration ry / rz", f"{sp.ry:.2f} / {sp.rz:.2f} mm")}
    {_row("Torsional Constant J", f"{sp.J:,.0f} mm⁴")}
    {eff_rows}
    {dodec_rows}
    {_row("Section Classification", cls_str)}
  </table>

  <h2>2. Member Geometry, Slenderness &amp; Factored Resistances (CSA S6-19 Cl. 10.8–10.10)</h2>
  <table>
    {_row("Member Role / Frame Type", f"{esc(r.member_role)} / {esc(r.frame_type)}")}
    {_row("Element Length / Unbraced Bay L", f"{r.L_elem_mm:.1f} mm / {r.L_bay_mm:.1f} mm  (bay elements: {esc(bay_str)})")}
    {_row("Lateral Unbraced Length Lu (LTB)", f"{r.Lu_mm:.1f} mm")}
    {_row("Effective Length Factors Ky / Kz", f"{r.Ky:.2f} / {r.Kz:.2f}")}
    {_row("Slenderness Ratio KL/r (y / z / max)", f"{r.KL_r_y:.2f} / {r.KL_r_z:.2f} / {r.KL_r_max:.2f}  ({slend_status})")}
    {_row("Material &amp; Resistance Factors", f"Fy = {r.fy_mpa:.1f} MPa, E = {r.e_mpa:,.0f} MPa, φs = {r.phi_s:.2f}, φc = {r.phi_c:.2f}, n = {r.n_buckling:.2f}")}
    {_row("Buckling Parameter λ (Cl. 10.9.3.1)", f"{r.lam:.5f}")}
    {_row("Factored Tension Resistance Tr (Cl. 10.8.2)", f"{r.Tr_kN:,.2f} kN")}
    {_row("Factored Compression Resistance Cr (Cl. 10.9.3)", f"{r.Cr_kN:,.2f} kN  (Cr0={r.Cr0_kN:,.1f}, Cry={r.Cry_kN:,.1f}, Crz={r.Crz_kN:,.1f}, Cr_FT={cr_ft_str})")}
    {_row("Euler Buckling Load Cey / Cez", f"{r.Cey_kN:,.2f} / {r.Cez_kN:,.2f} kN")}
    {_row("Critical Elastic LTB Moment Mu (Cl. 10.10.2.3)", mu_str)}
    {_row("Factored Moment Resistance Mry (Braced / LTB)", f"{r.Mry_braced_kNm:,.2f} / {r.Mry_ltb_kNm:,.2f} kN·m")}
    {_row("Factored Moment Resistance Mrz (Minor Axis)", f"{r.Mrz_ltb_kNm:,.2f} kN·m")}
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

  <h2>4. Governing Interaction &amp; Shear Calculation ({esc(g.end)} — {esc(g.combo)})</h2>
  <div class="eq">
    Governing Clause: <b>{esc(g.governing_clause or g.mode)}</b><br>
    {sub_checks_html}
    Axial term ({axial_lbl}) = {axial_eq}<br>
    Amplification factors: U1y = {_u1(g.U1y)}, U1z = {_u1(g.U1z)} (ω1y = {g.omega1_y:.3f}, ω1z = {g.omega1_z:.3f})<br>
    Effective Bending D/C = {g.bending_dc:.4f} (Mry_eff = {g.Mry_eff_kNm or r.Mry_kNm:.2f} kN·m, Mrz_eff = {g.Mrz_eff_kNm or r.Mrz_kNm:.2f} kN·m)<br>
    Combined interaction D/C = <b>{g.interaction_dc:.4f}</b><br>
    Shear D/C = <b>{g.shear_dc:.4f}</b><br>
    Governing D/C = max({g.interaction_dc:.4f}, {g.shear_dc:.4f}) = <b>{g.max_dc:.4f}</b> &rarr; <b>{esc(r.status)}</b>
  </div>

  <h2>5. Top Governing Load Combinations</h2>
  <table>
    <tr><th>#</th><th>Combination</th><th>End</th><th>N (kN)</th><th>My (kN·m)</th><th>Mz (kN·m)</th><th>V_res (kN)</th><th>Axial D/C</th><th>Bend D/C</th><th>Shear D/C</th><th>Max D/C</th></tr>
    {"".join(top_rows)}
  </table>
</body>
</html>"""
