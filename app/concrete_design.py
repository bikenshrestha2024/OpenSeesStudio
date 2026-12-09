"""CSA S6-19 Section 8 Reinforced Concrete beam and column design check engine.

Implements CSA S6-19 (Canadian Highway Bridge Design Code) Section 8 checks:
  - Material resistance factors (Table 8.1: phi_c = 0.75, phi_s = 0.90)
  - RC Beam Flexure (Cl. 8.8.3 & 8.8.4: exact strain-compatibility rectangular
    stress block for positive & negative bending, c/d <= 0.5 ductility check,
    min reinforcement Mr >= 1.20 Mcr)
  - RC Column Axial & Biaxial Bending (Cl. 8.8.3 & 8.8.5: 3D P-M-M interaction
    using the ported Moment-Curvature-Pro P-M-M solver, Cl. 8.8.5.6 axial cap
    0.75 Po tied / 0.80 Po spiral, Cl. 8.8.5.5 slenderness lambda_lim,
    Cl. 8.8.5.4 geometric imperfection, Cl. 8.8.5.8 reinforcement limits)
  - RC Axial Tension (Cl. 8.8.6)
  - RC Beam & Column Shear (Cl. 8.9.1 & 8.9.3: General Method Cl. 8.9.3.7/8.9.3.8
    and Simplified Method Cl. 8.9.3.6 for rectangular & circular sections,
    minimum transverse steel Cl. 8.9.1.3, crushing limit 0.25 phi_c f'c bv dv)

All internal model units are kN, mm, kN*mm (with MPa = 1e-3 kN/mm^2); bending
moments in design reports are displayed in kN*m.
"""

from __future__ import annotations

import html
import math
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from . import beamdiagram, opsgen
from .model import Element, Project, Section
from .moment_curvature import (
    MomentCurvatureInput,
    build_pmm_bars,
    evaluate_pmm_capacity,
)
from .steel_design import (
    FRAME_KINDS,
    _element_interior_stations,
    _extract_end_forces,
    _is_linear_project,
    detect_unbraced_bays,
)


# --------------------------------------------------------------------------- #
# Standard CSA G30.18 Canadian Metric Rebar Table
# --------------------------------------------------------------------------- #
CANADIAN_REBAR_AREAS: Dict[str, Tuple[float, float]] = {
    # designation: (nominal_dia_mm, area_mm2)
    "10M": (11.3, 100.0),
    "15M": (16.0, 200.0),
    "20M": (19.5, 300.0),
    "25M": (25.2, 500.0),
    "30M": (29.9, 700.0),
    "35M": (35.7, 1000.0),
    "45M": (43.7, 1500.0),
    "55M": (56.4, 2500.0),
}


def rebar_area_mm2(diameter_mm: float, use_canadian_std: bool = True) -> float:
    """Return single bar area (mm^2) matching CSA G30.18 metric sizes or geometric area."""
    if use_canadian_std:
        for _tag, (d_nom, area) in CANADIAN_REBAR_AREAS.items():
            if abs(diameter_mm - d_nom) <= 0.6 or abs(diameter_mm - round(d_nom, -1 if d_nom < 12 else 0)) <= 0.5:
                pass
        for nom, area in ((10.0, 100.0), (11.3, 100.0), (15.0, 200.0), (16.0, 200.0),
                          (19.5, 300.0), (20.0, 300.0), (25.0, 500.0), (25.2, 500.0),
                          (29.9, 700.0), (30.0, 700.0), (35.0, 1000.0), (35.7, 1000.0),
                          (43.7, 1500.0), (45.0, 1500.0), (55.0, 2500.0), (56.4, 2500.0)):
            if abs(diameter_mm - nom) < 0.45:
                return area
    return math.pi * (max(diameter_mm, 0.1) / 2.0) ** 2


# --------------------------------------------------------------------------- #
# Data structures
# --------------------------------------------------------------------------- #
@dataclass
class ConcreteDesignConfig:
    """User-configurable parameters for CSA S6-19 Section 8 RC design checks."""
    combos: List[str] = field(default_factory=list)
    elements: Optional[List[int]] = None
    concrete_only: bool = True
    # Materials (Cl. 8.4)
    fc_mpa: float = 35.0
    use_material_fc: bool = True
    fy_mpa: float = 400.0
    fyt_mpa: float = 400.0
    phi_c: float = 0.75                   # Table 8.1
    phi_s: float = 0.90                   # Table 8.1
    density_class: str = "normal"         # "normal" | "semi_low" | "low"
    ag_mm: float = 20.0                   # nominal max coarse aggregate size
    use_canadian_bar_areas: bool = True
    # Member role & geometry
    member_type: str = "auto"             # "auto" | "beam" | "column"
    cover_mm: float = 40.0
    # Beam reinforcement
    beam_n_bot: int = 4
    beam_db_bot: float = 25.0             # mm (25M -> 500 mm^2)
    beam_n_top: int = 2
    beam_db_top: float = 20.0             # mm (20M -> 300 mm^2)
    # Column reinforcement (rectangular nx x ny perimeter, or circular n_bars)
    col_nx: int = 4
    col_ny: int = 4
    col_n_bars: int = 12
    col_db: float = 25.0
    confinement_type: str = "tied"        # "tied" (0.75 Po) | "spiral" (0.80 Po)
    # Transverse / shear reinforcement
    dbt_mm: float = 10.0                  # stirrup / tie diameter (10M -> 100 mm^2)
    s_mm: float = 150.0                   # stirrup / tie spacing
    n_legs_z: int = 2                     # legs resisting Vz (strong axis)
    n_legs_y: int = 2                     # legs resisting Vy (weak axis)
    shear_method: str = "general"         # "general" (Cl. 8.9.3.7) | "simplified" (Cl. 8.9.3.6)
    # Slenderness & imperfections (Cl. 8.8.5)
    frame_type: str = "braced"            # "braced" | "unbraced"
    length_mode: str = "auto_bay"         # "auto_bay" | "element" | "override"
    L_override_mm: Optional[float] = None
    ky_override: Optional[float] = None
    kz_override: Optional[float] = None
    creep_coeff: float = 2.0              # phi(t, t0) for Cl. 8.8.5.5.2 factor A
    include_imperfection: bool = True     # Cl. 8.8.5.4 ei,max
    amplify_slender: bool = True          # amplify moments when lambda > lambda_lim


@dataclass
class ConcreteShearDetail:
    method_used: str
    bv_mm: float
    d_mm: float
    dv_mm: float
    fcr_mpa: float
    eps_x: float
    beta: float
    theta_deg: float
    Av_mm2: float
    Av_min_mm2: float
    has_min_Av: bool
    Vc_kN: float
    Vs_kN: float
    Vr_max_kN: float
    Vr_kN: float
    Vf_kN: float
    shear_dc: float


@dataclass
class ConcreteEndCheckDetail:
    end: str
    combo: str
    N_kN: float                           # + tension, - compression (OpenSees sign)
    Pf_kN: float                          # + compression, - tension (RC column convention)
    Vy_kN: float
    Vz_kN: float
    My_kNm: float
    Mz_kNm: float
    My_design_kNm: float                  # after imperfection / slenderness amplification
    Mz_design_kNm: float
    delta_y: float
    delta_z: float
    Mrx_at_P_kNm: float
    Mry_at_P_kNm: float
    Mr_biax_kNm: float
    axial_dc: float
    flexure_pmm_dc: float
    shear_z: ConcreteShearDetail
    shear_y: Optional[ConcreteShearDetail]
    shear_dc: float
    max_dc: float
    mode: str
    governing_clause: str


@dataclass
class ConcreteElementResult:
    elem_tag: int
    section_tag: int
    section_name: str
    material_name: str
    elem_kind: str
    shape: str
    member_role: str                      # "Beam" | "Column"
    fc_mpa: float
    fy_mpa: float
    fyt_mpa: float
    phi_c: float
    phi_s: float
    alpha1: float
    beta1: float
    fcr_mpa: float
    b_mm: float
    h_mm: float
    D_mm: float
    Ag_mm2: float
    Ast_mm2: float
    rho_long: float
    # Beam flexural capacities (or column pure-bending capacities)
    Mr_pos_kNm: float
    Mr_neg_kNm: float
    Mcr_kNm: float
    c_over_d_pos: float
    c_over_d_neg: float
    # Column P-M-M axial capacities
    Po_kN: float
    Pr_max_kN: float
    Pr_tension_kN: float
    # Slenderness (Cl. 8.8.5)
    L_elem_mm: float
    L_bay_mm: float
    bay_elements: List[int]
    Ky: float
    Kz: float
    lam_y: float
    lam_z: float
    lam_lim: float
    is_slender: bool
    ei_max_mm: float
    # Detailing checks
    reinf_ok: bool
    detailing_notes: List[str] = field(default_factory=list)
    end_i: Optional[ConcreteEndCheckDetail] = None
    end_j: Optional[ConcreteEndCheckDetail] = None
    governing: Optional[ConcreteEndCheckDetail] = None
    top_combos: List[ConcreteEndCheckDetail] = field(default_factory=list)
    status: str = "PASS"


@dataclass
class ConcreteDesignResults:
    config: ConcreteDesignConfig
    elements: Dict[int, ConcreteElementResult] = field(default_factory=dict)
    combos_checked: List[str] = field(default_factory=list)
    skipped_elements: Dict[int, str] = field(default_factory=dict)
    max_dc: float = 0.0
    max_dc_elem: Optional[int] = None
    pass_count: int = 0
    fail_count: int = 0
    solver_mode: str = "linear_superposition"


# --------------------------------------------------------------------------- #
# Core Section 8 Calculation Functions
# --------------------------------------------------------------------------- #
def _concrete_fcr(fc_mpa: float, density_class: str = "normal") -> float:
    """CSA S6-19 Cl. 8.4.1.8 cracking strength fcr (MPa)."""
    coeff = {"normal": 0.40, "semi_low": 0.34, "low": 0.30}.get(density_class, 0.40)
    return coeff * math.sqrt(max(fc_mpa, 1.0))


def _concrete_ec(fc_mpa: float) -> float:
    """CSA S6-19 Cl. 8.4.1.5.3 reference modulus Ec,28 (MPa) for normal density (2400 kg/m^3)."""
    return (3000.0 * math.sqrt(max(fc_mpa, 1.0)) + 6900.0) * ((2400.0 / 2300.0) ** 1.5)


def compute_rc_beam_flexure(
    b_mm: float,
    h_mm: float,
    As_tens: float,
    d_tens: float,
    As_comp: float,
    d_comp: float,
    fc_mpa: float,
    fy_mpa: float,
    phi_c: float = 0.75,
    phi_s: float = 0.90,
) -> Tuple[float, float, float]:
    """Exact CSA S6-19 Cl. 8.8.3 doubly reinforced rectangular beam flexure.

    Returns (Mr_kNm, c_mm, c_over_d).
    """
    if As_tens <= 1e-6 or b_mm <= 1.0 or d_tens <= 1.0:
        return 0.0, 0.0, 0.0
    a1 = max(0.67, 0.85 - 0.0015 * fc_mpa)
    b1 = max(0.67, 0.97 - 0.0025 * fc_mpa)
    ecu = 0.0035
    Es = 200000.0

    def _net_force(c: float) -> float:
        a = min(b1 * c, h_mm)
        Cc = a1 * phi_c * fc_mpa * b_mm * a
        # Compression steel (subtract displaced concrete if inside stress block)
        eps_sc = ecu * (c - d_comp) / max(c, 1e-9)
        fs_c = max(-fy_mpa, min(fy_mpa, eps_sc * Es))
        Fsc = phi_s * fs_c * As_comp
        if d_comp < a:
            Fsc -= a1 * phi_c * fc_mpa * As_comp
        # Tension steel (positive tension -> subtracts from C)
        eps_st = ecu * (d_tens - c) / max(c, 1e-9)
        fs_t = max(-fy_mpa, min(fy_mpa, eps_st * Es))
        Fst = phi_s * fs_t * As_tens
        return Cc + Fsc - Fst

    lo, hi = 1e-4, h_mm * 2.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if _net_force(mid) > 0.0:
            hi = mid
        else:
            lo = mid
    c = 0.5 * (lo + hi)
    a = min(b1 * c, h_mm)
    Cc = a1 * phi_c * fc_mpa * b_mm * a
    eps_sc = ecu * (c - d_comp) / max(c, 1e-9)
    fs_c = max(-fy_mpa, min(fy_mpa, eps_sc * Es))
    Fsc = phi_s * fs_c * As_comp - (a1 * phi_c * fc_mpa * As_comp if d_comp < a else 0.0)
    # Moment about tension steel centroid
    Mr_Nmm = Cc * (d_tens - 0.5 * a) + Fsc * (d_tens - d_comp)
    Mr_kNm = max(0.0, Mr_Nmm * 1e-6)
    return Mr_kNm, c, c / max(d_tens, 1e-9)


def compute_rc_shear(
    *,
    bv_mm: float,
    h_mm: float,
    d_mm: float,
    fc_mpa: float,
    fy_mpa: float,
    fyt_mpa: float,
    phi_c: float,
    phi_s: float,
    density_class: str,
    ag_mm: float,
    Av_mm2: float,
    s_mm: float,
    As_tens_mm2: float,
    Vf_kN: float,
    Mf_kNm: float,
    Nf_kN: float,               # + tension, - compression (Cl. 8.9.3.8 b)
    method: str = "general",
    is_circular: bool = False,
) -> ConcreteShearDetail:
    """CSA S6-19 Cl. 8.9.3 sectional shear model (General & Simplified Methods)."""
    dv = max(0.72 * h_mm, 0.9 * d_mm)
    fcr_raw = _concrete_fcr(fc_mpa, density_class)
    fcr = min(3.2, fcr_raw)  # Cl. 8.9.3.4 cap

    Av_min = 0.15 * fcr * bv_mm * s_mm / max(fyt_mpa, 1.0)
    has_min_Av = (Av_mm2 >= Av_min - 1e-9) and (Av_mm2 > 0.0)

    # Effective aggregate size for high-strength concrete (Cl. 8.9.3.7)
    if fc_mpa >= 70.0:
        ag_eff = 0.0
    elif fc_mpa > 60.0:
        ag_eff = ag_mm * (70.0 - fc_mpa) / 10.0
    else:
        ag_eff = ag_mm

    sze = 300.0 if has_min_Av else max(0.85 * dv, 35.0 * dv / (15.0 + ag_eff))

    # Simplified method eligibility (Cl. 8.9.3.6): fy <= 400, f'c <= 60, no axial tension
    use_simp = (
        method == "simplified"
        and fy_mpa <= 400.0 + 1e-6
        and fc_mpa <= 60.0 + 1e-6
        and Nf_kN <= 1e-6
    )

    if use_simp:
        method_used = "Simplified (Cl. 8.9.3.6)"
        theta_deg = 35.0
        beta = 0.18 if has_min_Av else (230.0 / (1000.0 + sze))
        eps_x = 0.0008
    else:
        method_used = "General (Cl. 8.9.3.7/8)"
        Vf_N = abs(Vf_kN) * 1000.0
        Mf_eff_Nmm = max(abs(Mf_kNm) * 1e6, Vf_N * dv)
        Nf_N = Nf_kN * 1000.0
        Es = 200000.0
        As_eff = max(As_tens_mm2, 10.0)
        eps_x = (Mf_eff_Nmm / max(dv, 1.0) + Vf_N + 0.5 * Nf_N) / (2.0 * Es * As_eff)
        # Cl. 8.9.3.8 h): if large axial tension cracks compression face, double eps_x
        if Nf_kN > 0.0 and (Nf_N / max(bv_mm * h_mm, 1.0)) > fcr_raw:
            eps_x *= 2.0
        eps_x = max(0.0, min(3.0e-3, eps_x))
        beta = (0.4 / (1.0 + 1500.0 * eps_x)) * (1300.0 / (1000.0 + sze))
        theta_deg = 29.0 + 7000.0 * eps_x

    Vc_kN = (2.5 * beta * phi_c * fcr * bv_mm * dv) * 1e-3
    cot_th = 1.0 / max(math.tan(math.radians(theta_deg)), 1e-6)
    Vs_kN = (phi_s * fyt_mpa * Av_mm2 * dv * cot_th / max(s_mm, 1.0)) * 1e-3 if Av_mm2 > 0 else 0.0
    Vr_max_kN = (0.25 * phi_c * fc_mpa * bv_mm * dv) * 1e-3
    Vr_kN = min(Vc_kN + Vs_kN, Vr_max_kN)
    shear_dc = abs(Vf_kN) / max(Vr_kN, 1e-9)

    return ConcreteShearDetail(
        method_used=method_used, bv_mm=bv_mm, d_mm=d_mm, dv_mm=dv,
        fcr_mpa=fcr, eps_x=eps_x, beta=beta, theta_deg=theta_deg,
        Av_mm2=Av_mm2, Av_min_mm2=Av_min, has_min_Av=has_min_Av,
        Vc_kN=Vc_kN, Vs_kN=Vs_kN, Vr_max_kN=Vr_max_kN, Vr_kN=Vr_kN,
        Vf_kN=abs(Vf_kN), shear_dc=shear_dc,
    )


def _build_beam_bars(b_mm: float, h_mm: float, config: ConcreteDesignConfig) -> List[dict]:
    """Build bar coordinates (x, y, As) for a rectangular beam section."""
    bars: List[dict] = []
    a_bot = rebar_area_mm2(config.beam_db_bot, config.use_canadian_bar_areas)
    a_top = rebar_area_mm2(config.beam_db_top, config.use_canadian_bar_areas)
    y_bot = -(h_mm / 2.0 - config.cover_mm - config.dbt_mm - config.beam_db_bot / 2.0)
    y_top = +(h_mm / 2.0 - config.cover_mm - config.dbt_mm - config.beam_db_top / 2.0)
    x_lim_b = max(b_mm / 2.0 - config.cover_mm - config.dbt_mm - config.beam_db_bot / 2.0, 0.0)
    x_lim_t = max(b_mm / 2.0 - config.cover_mm - config.dbt_mm - config.beam_db_top / 2.0, 0.0)
    if config.beam_n_bot == 1:
        bars.append({"x": 0.0, "y": y_bot, "As": a_bot})
    elif config.beam_n_bot > 1:
        dx = 2.0 * x_lim_b / (config.beam_n_bot - 1)
        for i in range(config.beam_n_bot):
            bars.append({"x": -x_lim_b + i * dx, "y": y_bot, "As": a_bot})
    if config.beam_n_top == 1:
        bars.append({"x": 0.0, "y": y_top, "As": a_top})
    elif config.beam_n_top > 1:
        dx = 2.0 * x_lim_t / (config.beam_n_top - 1)
        for i in range(config.beam_n_top):
            bars.append({"x": -x_lim_t + i * dx, "y": y_top, "As": a_top})
    return bars


def _build_column_bars(sec_kind: str, b_mm: float, h_mm: float, D_mm: float,
                       config: ConcreteDesignConfig) -> List[dict]:
    """Build column bars using CSA G30.18 standard areas when enabled."""
    mc_inp = MomentCurvatureInput(
        section=sec_kind, B=b_mm, H=h_mm, D=D_mm,
        cover=config.cover_mm, nx=config.col_nx, ny=config.col_ny,
        n_bars=config.col_n_bars, db=config.col_db, dbt=config.dbt_mm,
        s=config.s_mm, fc=config.fc_mpa, fy=config.fy_mpa,
    )
    bars = build_pmm_bars(mc_inp)
    a_bar = rebar_area_mm2(config.col_db, config.use_canadian_bar_areas)
    for b in bars:
        b["As"] = a_bar
    return bars


def _is_vertical_element(project: Project, e: Element) -> bool:
    if len(e.nodes) < 2:
        return False
    ni = project.nodes.get(e.nodes[0])
    nj = project.nodes.get(e.nodes[1])
    if ni is None or nj is None:
        return False
    dz = abs(nj.z - ni.z)
    dxy = math.hypot(nj.x - ni.x, nj.y - ni.y)
    return dz > dxy


def _eligible_concrete_elements(project: Project, config: ConcreteDesignConfig
                                ) -> Tuple[List[int], Dict[int, str]]:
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
        if config.concrete_only:
            is_conc = (
                mat.effective_category() == "Concrete"
                or mat.kind == "Concrete02"
                or any(k in (mat.name or "").lower() for k in ("conc", "rc", "c25", "c30", "c35", "c40", "c45", "c50"))
                or (18.0 <= mat.E <= 50.0)
            )
            if not is_conc:
                skipped[tag] = f"Non-concrete material '{mat.name}' (kind={mat.kind}, E={mat.E:.2f} GPa)."
                continue
            if sec.A <= 10.0:
                skipped[tag] = f"Dummy/rigid section A = {sec.A:.3g} mm²."
                continue
        checked.append(tag)
    return checked, skipped


def run_csa_s6_19_concrete_check(
    project: Project,
    config: ConcreteDesignConfig,
    static_cache: Optional[Dict[str, opsgen.StaticResults]] = None,
    progress: Optional[Callable[[int, int, str], None]] = None,
) -> ConcreteDesignResults:
    """Solve selected combinations and run CSA S6-19 Section 8 RC beam & column checks."""
    errors, _warnings = opsgen.check_model(project)
    if errors:
        raise ValueError("Model check failed:\n• " + "\n• ".join(errors))

    combos = [c for c in config.combos if c in project.combos or c in project.cases]
    if not combos:
        raise ValueError("Select at least one load combination or case to check.")

    checked_tags, skipped = _eligible_concrete_elements(project, config)
    if not checked_tags:
        raise ValueError("No eligible reinforced-concrete frame elements found to check.")

    cache = static_cache if static_cache is not None else {}
    linear = _is_linear_project(project)
    solver_mode = "linear_superposition" if linear else "direct"

    combo_forces: Dict[str, Dict[int, List[float]]] = {}
    if linear:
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
    results_map: Dict[int, ConcreteElementResult] = {}

    a_stirrup = rebar_area_mm2(config.dbt_mm, config.use_canadian_bar_areas)

    for tag in checked_tags:
        e = project.elements[tag]
        sec = project.section_of(e)
        mat = project.material_of(e)

        fc_mpa = (abs(mat.fc) * 1000.0) if (config.use_material_fc and abs(mat.fc) > 1e-4) else config.fc_mpa
        fc_mpa = max(float(fc_mpa), 15.0)
        fy_mpa = max(float(config.fy_mpa), 100.0)
        fyt_mpa = max(float(config.fyt_mpa), 100.0)
        a1 = max(0.67, 0.85 - 0.0015 * fc_mpa)
        b1 = max(0.67, 0.97 - 0.0025 * fc_mpa)
        fcr_mpa = _concrete_fcr(fc_mpa, config.density_class)

        is_circ = (sec.shape == "Circle")
        if is_circ:
            D_mm = max(float(sec.d), 100.0)
            b_mm = h_mm = D_mm
            Ag = math.pi * (D_mm ** 2) / 4.0
            Iy = Iz = math.pi * (D_mm ** 4) / 64.0
            Sy = Sz = Iy / (0.5 * D_mm)
        else:
            b_mm = max(float(sec.b) if sec.b > 1.0 else math.sqrt(max(sec.A, 100.0)), 50.0)
            h_mm = max(float(sec.h) if sec.h > 1.0 else math.sqrt(max(sec.A, 100.0)), 50.0)
            D_mm = 0.0
            Ag = b_mm * h_mm
            Iy = b_mm * (h_mm ** 3) / 12.0
            Iz = h_mm * (b_mm ** 3) / 12.0
            Sy = Iy / (0.5 * h_mm)
            Sz = Iz / (0.5 * b_mm)
        ry = math.sqrt(Iy / Ag)
        rz = math.sqrt(Iz / Ag)

        L_elem = max(project.element_length(e), 1.0)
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

        # Gather all stations across all combos first so we can auto-detect Beam vs Column
        raw_stations_by_combo: List[Tuple[str, str, Tuple[float, ...], Tuple[float, ...]]] = []
        max_pf = 0.0
        for cname in combos:
            raw = combo_forces[cname].get(tag, [])
            fi, fj = _extract_end_forces(e.kind, raw)
            raw_stations_by_combo.append((cname, "I", fi, fj))
            raw_stations_by_combo.append((cname, "J", fj, fi))
            max_pf = max(max_pf, -fi[0], -fj[0])
            for st_lbl, f_st in _element_interior_stations(
                    e, raw, combo_loads[cname].get(tag, []), L_elem):
                raw_stations_by_combo.append((cname, st_lbl, f_st, (0.0,) * 6))
                max_pf = max(max_pf, -f_st[0])

        if config.member_type == "beam":
            role = "Beam"
        elif config.member_type == "column":
            role = "Column"
        else:
            axial_thresh = 0.10 * config.phi_c * fc_mpa * Ag * 1e-3
            role = "Column" if (is_circ or _is_vertical_element(project, e) or max_pf >= axial_thresh) else "Beam"

        sec_kind = "circular" if is_circ else "rectangular"
        mc_inp = MomentCurvatureInput(
            section=sec_kind, B=b_mm, H=h_mm, D=D_mm or h_mm,
            cover=config.cover_mm, nx=config.col_nx, ny=config.col_ny,
            n_bars=config.col_n_bars, db=config.col_db, dbt=config.dbt_mm,
            s=config.s_mm, fc=fc_mpa, fy=fy_mpa, L=L_bay,
        )

        if role == "Column":
            bars = _build_column_bars(sec_kind, b_mm, h_mm, D_mm or h_mm, config)
        else:
            bars = _build_beam_bars(b_mm, h_mm, config)

        Ast = sum(b["As"] for b in bars)
        rho_long = Ast / max(Ag, 1e-9)

        # Pure bending & axial benchmark capacities
        Mcr_kNm = fcr_mpa * Sy * 1e-6
        if role == "Beam" and not is_circ:
            As_bot = config.beam_n_bot * rebar_area_mm2(config.beam_db_bot, config.use_canadian_bar_areas)
            As_top = config.beam_n_top * rebar_area_mm2(config.beam_db_top, config.use_canadian_bar_areas)
            d_bot = max(h_mm - config.cover_mm - config.dbt_mm - config.beam_db_bot / 2.0, 0.5 * h_mm)
            d_top_c = config.cover_mm + config.dbt_mm + config.beam_db_top / 2.0
            d_top = max(h_mm - d_top_c, 0.5 * h_mm)
            d_bot_c = config.cover_mm + config.dbt_mm + config.beam_db_bot / 2.0
            Mr_pos, _cp, cd_pos = compute_rc_beam_flexure(
                b_mm, h_mm, As_bot, d_bot, As_top, d_top_c, fc_mpa, fy_mpa, config.phi_c, config.phi_s)
            Mr_neg, _cn, cd_neg = compute_rc_beam_flexure(
                b_mm, h_mm, As_top, d_top, As_bot, d_bot_c, fc_mpa, fy_mpa, config.phi_c, config.phi_s)
        else:
            p0_eval = evaluate_pmm_capacity(
                0.0, 1.0, 0.0, mc_inp, phic=config.phi_c, phis=config.phi_s,
                confinement_type=config.confinement_type, bars=bars)
            Mr_pos = Mr_neg = p0_eval["Mrx_at_P"]
            cd_pos = cd_neg = 0.0

        pmm_ref = evaluate_pmm_capacity(
            0.0, 0.0, 0.0, mc_inp, phic=config.phi_c, phis=config.phi_s,
            confinement_type=config.confinement_type, bars=bars)
        Po_kN = pmm_ref["P_ro"]
        Pr_max_kN = pmm_ref["P_r_max"]
        Pr_tension_kN = pmm_ref["P_r_tension"]

        # Slenderness & geometric imperfection (Cl. 8.8.5.3–8.8.5.5)
        lam_y = (Ky * L_bay) / max(ry, 1e-6)
        lam_z = (Kz * L_bay) / max(rz, 1e-6)
        A_sl = 1.0 / (1.0 + 0.2 * max(config.creep_coeff, 0.0))
        omega_reinf = (Ast * config.phi_s * fy_mpa) / max(Ag * config.phi_c * fc_mpa, 1e-9)
        B_sl = math.sqrt(1.0 + 2.0 * omega_reinf)
        ei_y = min(100.0, max(Ky * L_bay / 300.0, h_mm / 15.0))
        ei_z = min(100.0, max(Kz * L_bay / 300.0, b_mm / 15.0))
        ei_max = max(ei_y, ei_z)

        Ec_mpa = _concrete_ec(fc_mpa)
        EI_eff_y = 0.4 * Ec_mpa * Iy / (1.0 + 0.6)  # beta_d ~ 0.6 sustained fraction
        EI_eff_z = 0.4 * Ec_mpa * Iz / (1.0 + 0.6)
        Pc_y_kN = (math.pi ** 2) * EI_eff_y / max((Ky * L_bay) ** 2, 1e-9) * 1e-3
        Pc_z_kN = (math.pi ** 2) * EI_eff_z / max((Kz * L_bay) ** 2, 1e-9) * 1e-3

        # Detailing checks
        notes: List[str] = []
        reinf_ok = True
        if role == "Column":
            if rho_long > 0.08 + 1e-9:
                notes.append(f"Cl. 8.8.5.8: ρ = {rho_long*100:.2f}% exceeds 8.0% max.")
                reinf_ok = False
            min_idx = (Ast * fy_mpa) / max(Ag * fc_mpa, 1e-9)
            if min_idx < 0.135 - 1e-9:
                notes.append(f"Cl. 8.8.5.8: As·fy/(Ag·f'c) = {min_idx:.3f} < 0.135 min.")
                reinf_ok = False
            min_bars = 6 if is_circ else 4
            if len(bars) < min_bars:
                notes.append(f"Cl. 8.8.5.8: {len(bars)} bars < {min_bars} minimum.")
                reinf_ok = False
        else:
            if cd_pos > 0.5 + 1e-9 or cd_neg > 0.5 + 1e-9:
                notes.append(f"Cl. 8.8.4.5: c/d = {max(cd_pos, cd_neg):.3f} > 0.50 max.")
                reinf_ok = False

        # Shear geometry
        if is_circ:
            Dr = max(D_mm - 2.0 * config.cover_mm - 2.0 * config.dbt_mm - config.col_db, 10.0)
            d_sh_z = D_mm / 2.0 + Dr / math.pi
            bv_z = D_mm
            Av_z = config.n_legs_z * a_stirrup
        else:
            db_use = config.col_db if role == "Column" else max(config.beam_db_bot, config.beam_db_top)
            d_sh_z = max(h_mm - config.cover_mm - config.dbt_mm - db_use / 2.0, 0.5 * h_mm)
            d_sh_y = max(b_mm - config.cover_mm - config.dbt_mm - db_use / 2.0, 0.5 * b_mm)
            bv_z = b_mm
            bv_y = h_mm
            Av_z = config.n_legs_z * a_stirrup
            Av_y = config.n_legs_y * a_stirrup

        all_station_checks: List[ConcreteEndCheckDetail] = []
        combo_best_map: Dict[str, ConcreteEndCheckDetail] = {}
        best_i: Optional[ConcreteEndCheckDetail] = None
        best_j: Optional[ConcreteEndCheckDetail] = None
        min_lam_lim = 999.0
        any_slender = False

        for cname, st_lbl, f_st, f_opp in raw_stations_by_combo:
            N, Vy, Vz, _Tx, My, Mz = f_st
            Pf = -N  # compression positive

            # Slenderness & moment amplification for columns (Cl. 8.8.5.4 & 8.8.5.5)
            delta_y = 1.0
            delta_z = 1.0
            My_des = My
            Mz_des = Mz
            if role == "Column" and Pf > 1e-6:
                n_ax = Pf * 1e3 / max(Ag * config.phi_c * fc_mpa, 1e-9)
                for ax in ("y", "z"):
                    m_h = My if ax == "y" else Mz
                    m_o = f_opp[4] if ax == "y" else f_opp[5]
                    m2 = max(abs(m_h), abs(m_o))
                    m1 = min(abs(m_h), abs(m_o))
                    rm = (m1 / m2) if m2 > 1e-9 else 1.0
                    if m_h * m_o < 0.0:
                        rm = -rm
                    C_sl = 0.7 if (config.frame_type == "unbraced" or st_lbl not in ("I", "J")) else (1.7 - rm)
                    lam_lim_ax = (20.0 * A_sl * B_sl * C_sl) / math.sqrt(max(n_ax, 1e-6))
                    min_lam_lim = min(min_lam_lim, lam_lim_ax)
                    lam_ax = lam_y if ax == "y" else lam_z
                    sl_ax = lam_ax > lam_lim_ax
                    if sl_ax:
                        any_slender = True
                    # Geometric imperfection (Cl. 8.8.5.4)
                    ei_ax = ei_y if ax == "y" else ei_z
                    m_base = abs(m_h) + (Pf * ei_ax * 1e-3 if config.include_imperfection else 0.0)
                    if sl_ax and config.amplify_slender:
                        cm = max(0.4, 0.6 + 0.4 * rm) if config.frame_type == "braced" else 1.0
                        pc_ax = Pc_y_kN if ax == "y" else Pc_z_kN
                        denom = 1.0 - Pf / max(0.75 * pc_ax, 1e-9)
                        if denom <= 1e-6:
                            d_amp = float("inf")
                            m_fin = float("inf")
                        else:
                            d_amp = max(1.0, cm / denom)
                            m_fin = d_amp * m_base
                    else:
                        d_amp = 1.0
                        m_fin = m_base
                    if ax == "y":
                        delta_y = d_amp
                        My_des = math.copysign(m_fin, m_h) if abs(m_h) > 1e-9 else m_fin
                    else:
                        delta_z = d_amp
                        Mz_des = math.copysign(m_fin, m_h) if abs(m_h) > 1e-9 else m_fin

            # Flexure / Axial / P-M-M check
            if not (math.isfinite(My_des) and math.isfinite(Mz_des)):
                axial_dc = Pf / max(Pr_max_kN, 1e-9)
                flex_pmm_dc = 999.99
                Mrx_P = Mry_P = Mr_bx = 0.0
                base_mode = "Buckling"
                gov_cl = "Cl. 8.8.5 (Slender Stability Pf >= 0.75 Pc)"
            elif role == "Column" or abs(Pf) > 0.05 * config.phi_c * fc_mpa * Ag * 1e-3 or abs(Mz_des) > 1e-3:
                # Full 3D CSA S6-19 P-M-M interaction check!
                pmm = evaluate_pmm_capacity(
                    Pf, My_des, Mz_des, mc_inp,
                    phic=config.phi_c, phis=config.phi_s,
                    confinement_type=config.confinement_type, bars=bars,
                )
                axial_dc = pmm["axial_dc"]
                flex_pmm_dc = pmm["pmm_dc"]
                Mrx_P = pmm["Mrx_at_P"]
                Mry_P = pmm["Mry_at_P"]
                Mr_bx = pmm["Mr_biax"]
                if Pf < 0.0 and abs(My_des) <= 1e-6 and abs(Mz_des) <= 1e-6:
                    base_mode = "Axial Tension"
                    gov_cl = "Cl. 8.8.6 (Axial Tension)"
                elif abs(My_des) > 1e-6 and abs(Mz_des) > 1e-6:
                    base_mode = "P-M-M Interaction"
                    gov_cl = "Cl. 8.8.3 / 8.8.5 (3D P-M-M Biaxial)"
                else:
                    base_mode = "P-M Interaction"
                    gov_cl = "Cl. 8.8.3 / 8.8.5 (Axial + Flexure)"
            else:
                # Pure RC Beam flexure (Cl. 8.8.4)
                axial_dc = 0.0
                Mr_use = Mr_pos if My >= 0.0 else Mr_neg
                flex_pmm_dc = abs(My) / max(Mr_use, 1e-9)
                Mrx_P = Mr_use
                Mry_P = 0.0
                Mr_bx = Mr_use
                base_mode = "Flexure"
                gov_cl = "Cl. 8.8.4 (Beam Flexure +)" if My >= 0.0 else "Cl. 8.8.4 (Beam Flexure -)"

            # Shear check (Cl. 8.9.3)
            if is_circ:
                Vf_res = math.hypot(Vy, Vz)
                Mf_res = math.hypot(My_des if math.isfinite(My_des) else My,
                                    Mz_des if math.isfinite(Mz_des) else Mz)
                sh_z = compute_rc_shear(
                    bv_mm=bv_z, h_mm=D_mm, d_mm=d_sh_z,
                    fc_mpa=fc_mpa, fy_mpa=fy_mpa, fyt_mpa=fyt_mpa,
                    phi_c=config.phi_c, phi_s=config.phi_s,
                    density_class=config.density_class, ag_mm=config.ag_mm,
                    Av_mm2=Av_z, s_mm=config.s_mm, As_tens_mm2=0.5 * Ast,
                    Vf_kN=Vf_res, Mf_kNm=Mf_res, Nf_kN=N,
                    method=config.shear_method, is_circular=True,
                )
                sh_y = None
                shear_dc = sh_z.shear_dc
            else:
                if role == "Beam":
                    As_tens_z = (config.beam_n_bot * rebar_area_mm2(config.beam_db_bot, config.use_canadian_bar_areas)
                                 if My >= 0.0
                                 else config.beam_n_top * rebar_area_mm2(config.beam_db_top, config.use_canadian_bar_areas))
                else:
                    As_tens_z = 0.5 * Ast
                sh_z = compute_rc_shear(
                    bv_mm=bv_z, h_mm=h_mm, d_mm=d_sh_z,
                    fc_mpa=fc_mpa, fy_mpa=fy_mpa, fyt_mpa=fyt_mpa,
                    phi_c=config.phi_c, phi_s=config.phi_s,
                    density_class=config.density_class, ag_mm=config.ag_mm,
                    Av_mm2=Av_z, s_mm=config.s_mm, As_tens_mm2=As_tens_z,
                    Vf_kN=abs(Vz), Mf_kNm=abs(My_des) if math.isfinite(My_des) else abs(My),
                    Nf_kN=N, method=config.shear_method, is_circular=False,
                )
                if abs(Vy) > 1e-6:
                    sh_y = compute_rc_shear(
                        bv_mm=bv_y, h_mm=b_mm, d_mm=d_sh_y,
                        fc_mpa=fc_mpa, fy_mpa=fy_mpa, fyt_mpa=fyt_mpa,
                        phi_c=config.phi_c, phi_s=config.phi_s,
                        density_class=config.density_class, ag_mm=config.ag_mm,
                        Av_mm2=Av_y, s_mm=config.s_mm, As_tens_mm2=0.5 * Ast,
                        Vf_kN=abs(Vy), Mf_kNm=abs(Mz_des) if math.isfinite(Mz_des) else abs(Mz),
                        Nf_kN=N, method=config.shear_method, is_circular=False,
                    )
                    shear_dc = max(sh_z.shear_dc, sh_y.shear_dc)
                else:
                    sh_y = None
                    shear_dc = sh_z.shear_dc

            if shear_dc > flex_pmm_dc:
                max_dc = shear_dc
                mode = "Shear"
                clause = f"Cl. 8.9.3 ({sh_z.method_used})"
            else:
                max_dc = flex_pmm_dc
                mode = base_mode
                clause = gov_cl

            det = ConcreteEndCheckDetail(
                end=st_lbl, combo=cname, N_kN=N, Pf_kN=Pf,
                Vy_kN=Vy, Vz_kN=Vz, My_kNm=My, Mz_kNm=Mz,
                My_design_kNm=My_des if math.isfinite(My_des) else 999999.0,
                Mz_design_kNm=Mz_des if math.isfinite(Mz_des) else 999999.0,
                delta_y=delta_y, delta_z=delta_z,
                Mrx_at_P_kNm=Mrx_P, Mry_at_P_kNm=Mry_P, Mr_biax_kNm=Mr_bx,
                axial_dc=axial_dc, flexure_pmm_dc=flex_pmm_dc,
                shear_z=sh_z, shear_y=sh_y, shear_dc=shear_dc,
                max_dc=max_dc, mode=mode, governing_clause=clause,
            )
            all_station_checks.append(det)
            if st_lbl == "I" and (best_i is None or det.max_dc > best_i.max_dc):
                best_i = det
            elif st_lbl == "J" and (best_j is None or det.max_dc > best_j.max_dc):
                best_j = det
            prev = combo_best_map.get(cname)
            if prev is None or det.max_dc > prev.max_dc:
                combo_best_map[cname] = det

        all_station_checks.sort(key=lambda d: -d.max_dc)
        top_combos = sorted(combo_best_map.values(), key=lambda d: -d.max_dc)[:8]
        governing = all_station_checks[0]

        # Beam min flexural reinforcement check (Cl. 8.8.4.3)
        if role == "Beam":
            max_m_pos = max((d.My_kNm for d in all_station_checks if d.My_kNm > 0), default=0.0)
            max_m_neg = max((-d.My_kNm for d in all_station_checks if d.My_kNm < 0), default=0.0)
            if max_m_pos > 1e-6 and Mr_pos < 1.20 * Mcr_kNm and Mr_pos < (4.0 / 3.0) * max_m_pos:
                notes.append(f"Cl. 8.8.4.3: Mr+ ({Mr_pos:.1f}) < 1.20·Mcr ({1.2*Mcr_kNm:.1f} kN·m).")
            if max_m_neg > 1e-6 and Mr_neg < 1.20 * Mcr_kNm and Mr_neg < (4.0 / 3.0) * max_m_neg:
                notes.append(f"Cl. 8.8.4.3: Mr- ({Mr_neg:.1f}) < 1.20·Mcr ({1.2*Mcr_kNm:.1f} kN·m).")

        if governing.mode == "Buckling":
            status = "FAIL (Stability)"
        elif governing.max_dc > 1.0:
            status = "FAIL"
        elif not reinf_ok:
            status = "FAIL (Detailing)"
        else:
            status = "PASS"

        results_map[tag] = ConcreteElementResult(
            elem_tag=tag,
            section_tag=sec.tag,
            section_name=sec.name or f"Section {sec.tag}",
            material_name=mat.name or f"Material {mat.tag}",
            elem_kind=e.kind,
            shape=sec.shape,
            member_role=role,
            fc_mpa=fc_mpa, fy_mpa=fy_mpa, fyt_mpa=fyt_mpa,
            phi_c=config.phi_c, phi_s=config.phi_s,
            alpha1=a1, beta1=b1, fcr_mpa=fcr_mpa,
            b_mm=b_mm, h_mm=h_mm, D_mm=D_mm,
            Ag_mm2=Ag, Ast_mm2=Ast, rho_long=rho_long,
            Mr_pos_kNm=Mr_pos, Mr_neg_kNm=Mr_neg, Mcr_kNm=Mcr_kNm,
            c_over_d_pos=cd_pos, c_over_d_neg=cd_neg,
            Po_kN=Po_kN, Pr_max_kN=Pr_max_kN, Pr_tension_kN=Pr_tension_kN,
            L_elem_mm=L_elem, L_bay_mm=L_bay, bay_elements=bay_elems,
            Ky=Ky, Kz=Kz, lam_y=lam_y, lam_z=lam_z,
            lam_lim=(min_lam_lim if min_lam_lim < 900.0 else 0.0),
            is_slender=any_slender, ei_max_mm=ei_max,
            reinf_ok=reinf_ok, detailing_notes=notes,
            end_i=best_i, end_j=best_j, governing=governing,
            top_combos=top_combos, status=status,
        )

    max_elem = max(results_map, key=lambda t: results_map[t].governing.max_dc, default=None)
    max_dc = results_map[max_elem].governing.max_dc if max_elem is not None else 0.0
    pass_count = sum(1 for r in results_map.values() if r.status == "PASS")
    fail_count = len(results_map) - pass_count

    return ConcreteDesignResults(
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
def format_concrete_report_html(r: ConcreteElementResult,
                                config: Optional[ConcreteDesignConfig] = None) -> str:
    """Return a formatted HTML CSA S6-19 Section 8 calculation report for one element."""
    g = r.governing
    assert g is not None
    sh = g.shear_z
    badge_bg = "#16a34a" if r.status == "PASS" else "#dc2626"
    esc = html.escape

    def _row(k: str, v: str) -> str:
        return f"<tr><td class='k'>{esc(k)}</td><td class='v'>{v}</td></tr>"

    dim_str = (f"Circular D = {r.D_mm:.0f} mm"
               if r.shape == "Circle"
               else f"Rectangular {r.b_mm:.0f} × {r.h_mm:.0f} mm")
    notes_html = ""
    if r.detailing_notes:
        items = "".join(f"<li>{esc(n)}</li>" for n in r.detailing_notes)
        notes_html = f"<h2>Detailing / Code Notes</h2><ul>{items}</ul>"

    top_rows = []
    for idx, d in enumerate(r.top_combos, start=1):
        cls = " style='color:#dc2626;font-weight:600;'" if d.max_dc > 1.0 else ""
        top_rows.append(
            f"<tr><td>{idx}</td><td>{esc(d.combo)}</td><td>{d.end}</td>"
            f"<td class='num'>{d.Pf_kN:.2f}</td>"
            f"<td class='num'>{d.My_design_kNm:.2f}</td>"
            f"<td class='num'>{d.Mz_design_kNm:.2f}</td>"
            f"<td class='num'>{d.shear_z.Vf_kN:.2f}</td>"
            f"<td class='num'>{d.axial_dc:.3f}</td>"
            f"<td class='num'>{d.flexure_pmm_dc:.3f}</td>"
            f"<td class='num'>{d.shear_dc:.3f}</td>"
            f"<td class='num'{cls}>{d.max_dc:.3f}</td></tr>"
        )

    sl_row = ""
    if r.member_role == "Column":
        sl_txt = (f"λy / λz = {r.lam_y:.1f} / {r.lam_z:.1f}  (λ_lim = {r.lam_lim:.1f} — "
                  f"{'SLENDER' if r.is_slender else 'Non-slender'}; ei,max = {r.ei_max_mm:.1f} mm)")
        sl_row = _row("Column Slenderness (Cl. 8.8.5.3–8.8.5.5)", sl_txt)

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
  td.k {{ background: #f8fafc; width: 40%; font-weight: 500; }}
  td.v {{ font-family: Consolas, monospace; }}
  td.num {{ text-align: right; font-family: Consolas, monospace; }}
  .eq {{ background: #f4f8fc; border: 1px solid #d6e2ef; border-radius: 4px; padding: 8px 10px; font-family: Consolas, monospace; line-height: 1.5; }}
</style>
</head>
<body>
  <h1>CSA S6-19 Section 8 Reinforced Concrete Design Report — Element {r.elem_tag} &nbsp; <span class="badge">{esc(r.status)} (D/C = {g.max_dc:.3f})</span></h1>
  <div class="sub">Role: <b>RC {esc(r.member_role)}</b> &nbsp;|&nbsp; Section: <b>{esc(r.section_name)}</b> ({esc(dim_str)}) &nbsp;|&nbsp; Governing: <b>{esc(g.combo)}</b> ({esc(g.end)}, {esc(g.governing_clause)})</div>

  <h2>1. Concrete &amp; Reinforcement Properties (CSA S6-19 Cl. 8.4 &amp; 8.8.3)</h2>
  <table>
    {_row("Materials &amp; Resistance Factors (Table 8.1)", f"f'c = {r.fc_mpa:.1f} MPa, fy = {r.fy_mpa:.1f} MPa, fyt = {r.fyt_mpa:.1f} MPa, φc = {r.phi_c:.2f}, φs = {r.phi_s:.2f}")}
    {_row("Stress Block &amp; Cracking (Cl. 8.8.3, 8.4.1.8)", f"α1 = {r.alpha1:.4f}, β1 = {r.beta1:.4f}, εcu = 0.0035, fcr = {r.fcr_mpa:.2f} MPa")}
    {_row("Section Area &amp; Longitudinal Steel", f"Ag = {r.Ag_mm2:,.0f} mm², Ast = {r.Ast_mm2:,.0f} mm², ρ = {r.rho_long*100:.2f}%")}
    {_row("Unbraced Bay Length L", f"L_bay = {r.L_bay_mm:.1f} mm  (Ky = {r.Ky:.2f}, Kz = {r.Kz:.2f})")}
    {sl_row}
  </table>

  <h2>2. Flexural &amp; Axial (P-M-M) Resistances (CSA S6-19 Cl. 8.8)</h2>
  <table>
    {_row("Pure Flexural Resistance Mr+ / Mr-", f"{r.Mr_pos_kNm:,.2f} / {r.Mr_neg_kNm:,.2f} kN·m  (Mcr = {r.Mcr_kNm:,.2f} kN·m; c/d = {r.c_over_d_pos:.3f} / {r.c_over_d_neg:.3f})")}
    {_row("Concentric &amp; Capped Axial Resistance (Cl. 8.8.5.6)", f"Po = {r.Po_kN:,.1f} kN, Pr,max = {r.Pr_max_kN:,.1f} kN, Pr,tension = {r.Pr_tension_kN:,.1f} kN")}
    {_row("P-M-M Capacity at Governing Pf = " + f"{g.Pf_kN:.1f} kN", f"Mrx(Pf) = {g.Mrx_at_P_kNm:,.2f} kN·m, Mry(Pf) = {g.Mry_at_P_kNm:,.2f} kN·m, Mr,biax(Pf) = {g.Mr_biax_kNm:,.2f} kN·m")}
  </table>

  <h2>3. Sectional Shear Resistance (CSA S6-19 Cl. 8.9.3 — {esc(sh.method_used)})</h2>
  <table>
    {_row("Effective Shear Section (Cl. 8.9.1.5–8.9.1.6)", f"bv = {sh.bv_mm:.1f} mm, d = {sh.d_mm:.1f} mm, dv = {sh.dv_mm:.1f} mm")}
    {_row("MCFT Parameters (Cl. 8.9.3.6–8.9.3.8)", f"εx = {sh.eps_x:.5f}, β = {sh.beta:.4f}, θ = {sh.theta_deg:.2f}°, fcr = {sh.fcr_mpa:.2f} MPa")}
    {_row("Transverse Steel Av vs Av,min (Cl. 8.9.1.3)", f"Av = {sh.Av_mm2:.0f} mm² (Av,min = {sh.Av_min_mm2:.0f} mm² — {'OK' if sh.has_min_Av else 'Below min'})")}
    {_row("Factored Shear Resistance Vr (Cl. 8.9.3.3–8.9.3.5)", f"Vc = {sh.Vc_kN:,.2f} kN, Vs = {sh.Vs_kN:,.2f} kN, Vr,max = {sh.Vr_max_kN:,.2f} kN &rArr; Vr = {sh.Vr_kN:,.2f} kN")}
  </table>

  <h2>4. Governing Check ({esc(g.end)} — {esc(g.combo)})</h2>
  <div class="eq">
    Governing Clause: <b>{esc(g.governing_clause)}</b><br>
    Design Forces: Pf = {g.Pf_kN:.2f} kN (+ comp), My,des = {g.My_design_kNm:.2f} kN·m (δy = {g.delta_y:.3f}), Mz,des = {g.Mz_design_kNm:.2f} kN·m (δz = {g.delta_z:.3f}), Vf = {sh.Vf_kN:.2f} kN<br>
    Axial D/C = {g.axial_dc:.4f} &nbsp;|&nbsp; Flexure / P-M-M Interaction D/C = <b>{g.flexure_pmm_dc:.4f}</b><br>
    Shear D/C = {sh.Vf_kN:.2f} / {sh.Vr_kN:.2f} = <b>{g.shear_dc:.4f}</b><br>
    Governing D/C = max({g.flexure_pmm_dc:.4f}, {g.shear_dc:.4f}) = <b>{g.max_dc:.4f}</b> &rarr; <b>{esc(r.status)}</b>
  </div>
  {notes_html}

  <h2>5. Top Governing Load Combinations</h2>
  <table>
    <tr><th>#</th><th>Combination</th><th>End</th><th>Pf (kN)</th><th>My,des (kN·m)</th><th>Mz,des (kN·m)</th><th>Vf (kN)</th><th>Axial</th><th>P-M-M/Flex</th><th>Shear</th><th>Max D/C</th></tr>
    {"".join(top_rows)}
  </table>
</body>
</html>"""
