"""CSA S6-19 Section 17 Aluminum section design check engine.

Implements CSA S6-19 (Canadian Highway Bridge Design Code) Section 17 aluminum
member resistance and interaction checks:
  - Materials & alloy-temper catalog (Cl. 17.4, Table 17.2)
  - Resistance factors (Cl. 17.5.7: phi_y = 0.90, phi_u = 0.75)
  - Effective section & HAZ weld reductions (Cl. 17.8.3, 17.8.4, 17.11.2.4)
  - Local buckling & section classification (Cl. 17.9, 17.12.1: Class 1/2/3)
  - Axial tension (Cl. 17.10.3)
  - Axial compression: flexural, torsional & flexural-torsional buckling (Cl. 17.11)
  - Flexure: braced (Cl. 17.12.2) & LTB (Cl. 17.12.3.1, 17.12.3.2)
  - Shear: flat webs, outstands, tubes/pipes, rods/bars (Cl. 17.12.4) + beam-column
    shear amplification (Cl. 17.14.3.1)
  - Combined axial + bending interaction (Cl. 17.14.1, 17.14.2.1, 17.14.2.2)

All internal model units are kN, mm, kN*mm (with MPa = 1e-3 kN/mm^2); bending
moments in design reports are displayed in kN*m.
"""

from __future__ import annotations

import html
import math
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from . import beamdiagram, opsgen
from .model import Project, Section
from .steel_design import (
    FRAME_KINDS,
    SectionDesignProps,
    _bay_moment_profile,
    _element_interior_stations,
    _extract_end_forces,
    _is_linear_project,
    detect_unbraced_bays,
    extract_steel_section_props,
)


# --------------------------------------------------------------------------- #
# CSA S6-19 Table 17.2 Wrought Aluminum Alloy-Temper Catalog
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class AluminumAlloySpec:
    name: str
    product: str
    Fu: float             # MPa
    Fy: float             # MPa
    Fwu: float            # MPa (welded HAZ ultimate)
    Fwy: float            # MPa (welded HAZ yield)
    heat_treated: bool    # True -> alpha = 0.2 (unwelded), False -> alpha = 0.4


ALUMINUM_ALLOYS: Dict[str, AluminumAlloySpec] = {
    "6061-T6 (Extrusion)": AluminumAlloySpec("6061-T6 (Extrusion)", "B221", 260.0, 240.0, 165.0, 105.0, True),
    "6061-T651 (Sheet/Plate)": AluminumAlloySpec("6061-T651 (Sheet/Plate)", "B209", 290.0, 240.0, 165.0, 105.0, True),
    "6082-T6 (Extrusion)": AluminumAlloySpec("6082-T6 (Extrusion)", "B221", 310.0, 260.0, 190.0, 110.0, True),
    "6005A-T61 (Extrusion)": AluminumAlloySpec("6005A-T61 (Extrusion)", "B221", 260.0, 240.0, 165.0, 90.0, True),
    "6063-T6 (Extrusion)": AluminumAlloySpec("6063-T6 (Extrusion)", "B221", 205.0, 170.0, 115.0, 55.0, True),
    "6063-T5 (Extrusion)": AluminumAlloySpec("6063-T5 (Extrusion)", "B221", 150.0, 110.0, 115.0, 55.0, False),
    "5083-H116 / H321 (Plate)": AluminumAlloySpec("5083-H116 / H321 (Plate)", "B928", 305.0, 215.0, 270.0, 115.0, False),
    "5086-H116 / H321 (Plate)": AluminumAlloySpec("5086-H116 / H321 (Plate)", "B928", 275.0, 195.0, 240.0, 95.0, False),
    "5052-H32 (Sheet/Plate)": AluminumAlloySpec("5052-H32 (Sheet/Plate)", "B209", 215.0, 160.0, 170.0, 65.0, False),
    "5456-H321 (Plate 4–12.5 mm)": AluminumAlloySpec("5456-H321 (Plate 4–12.5 mm)", "B928", 315.0, 230.0, 285.0, 125.0, False),
    "5456-H321 (Plate 12.5–40 mm)": AluminumAlloySpec("5456-H321 (Plate 12.5–40 mm)", "B928", 305.0, 215.0, 285.0, 125.0, False),
}


# --------------------------------------------------------------------------- #
# CSA S6-19 Section 17 Buckling Curve (Cl. 17.11.2.1 & 17.11.2.3)
# --------------------------------------------------------------------------- #
def normalized_slenderness(lam: float, Fo_mpa: float, E_mpa: float) -> float:
    """CSA S6-19 Cl. 17.11.2.1: lam_bar = (lam / pi) * sqrt(Fo / E)."""
    if lam <= 0.0 or Fo_mpa <= 0.0 or E_mpa <= 0.0:
        return 0.0
    return (lam / math.pi) * math.sqrt(Fo_mpa / E_mpa)


def normalized_buckling_stress(lam_bar: float, alpha: float, lam0: float) -> float:
    """CSA S6-19 Cl. 17.11.2.3 normalized buckling stress F_bar = Fc / Fo."""
    if lam_bar <= lam0 or lam_bar <= 1e-12:
        return 1.0
    beta = (1.0 + alpha * (lam_bar - lam0) + lam_bar * lam_bar) / (2.0 * lam_bar * lam_bar)
    disc = max(0.0, beta * beta - 1.0 / (lam_bar * lam_bar))
    f_bar = beta - math.sqrt(disc)
    return max(0.0, min(1.0, f_bar))


def longitudinal_weld_factor(lam_bar: float) -> float:
    """CSA S6-19 Cl. 17.11.2.4: k = 0.9 + 0.1 * |1 - lam_bar| <= 1.0."""
    return min(1.0, 0.9 + 0.1 * abs(1.0 - lam_bar))


# --------------------------------------------------------------------------- #
# Data structures
# --------------------------------------------------------------------------- #
@dataclass
class AluminumDesignConfig:
    """User-configurable parameters for CSA S6-19 Section 17 aluminum checks."""
    combos: List[str] = field(default_factory=list)
    elements: Optional[List[int]] = None
    aluminum_only: bool = True
    alloy: str = "6061-T6 (Extrusion)"
    fy_mpa: float = 240.0
    fu_mpa: float = 260.0
    fwy_mpa: float = 105.0
    fwu_mpa: float = 165.0
    heat_treated: bool = True
    e_mpa: float = 70000.0
    use_material_e: bool = True
    phi_y: float = 0.90
    phi_u: float = 0.75
    weld_condition: str = "unwelded"       # "unwelded" | "transverse_ends" | "transverse_interior" | "longitudinal"
    weld_area_ratio: float = 0.20          # Aw / Ag for longitudinal welds
    net_area_ratio: float = 1.0            # Ane / Ag for tension / tension flange
    # Bracing & lengths
    ltb_bracing: str = "auto_bay"          # "auto_bay" | "continuous" | "tension_flange" | "override"
    Lu_override_mm: Optional[float] = None
    omega_mode: str = "auto"               # "auto" | "fixed"
    omega_value: float = 1.0
    load_height: str = "centroid"          # "centroid" (1.0) | "top_flange" (1.4) | "bottom_flange" (0.71)
    length_mode: str = "auto_bay"          # "auto_bay" | "element" | "override"
    L_override_mm: Optional[float] = None
    ky_override: Optional[float] = None
    kz_override: Optional[float] = None
    slenderness_limit: float = 120.0       # Cl. 17.11.1: 120 chords, 150 diagonals, 100 wind tubes
    infer_user_as_dodecagon: bool = True


@dataclass
class AluminumEndCheckDetail:
    end: str
    combo: str
    N_kN: float
    Vy_kN: float
    Vz_kN: float
    V_eff_kN: float
    My_kNm: float
    Mz_kNm: float
    omega_ltb: float
    axial_dc: float
    bending_dc: float
    interaction_dc: float
    shear_dc: float
    max_dc: float
    mode: str
    governing_clause: str


@dataclass
class AluminumElementResult:
    elem_tag: int
    section_tag: int
    section_name: str
    material_name: str
    elem_kind: str
    sec_props: SectionDesignProps
    alloy: str
    fy_mpa: float
    fu_mpa: float
    fo_mpa: float
    e_mpa: float
    alpha: float
    weld_condition: str
    alum_class: str              # "Class 1" | "Class 2" | "Class 3"
    lam_local_bar: float
    f_bar_local: float
    L_elem_mm: float
    L_bay_mm: float
    bay_elements: List[int]
    Lu_mm: float
    Ky: float
    Kz: float
    KL_r_y: float
    KL_r_z: float
    KL_r_max: float
    slender_limit: float
    slender_ok: bool
    lam_bar_comp: float
    f_bar_comp: float
    Tr_kN: float
    Cr_kN: float
    Cry_kN: float
    Crz_kN: float
    Cr_t_kN: float
    Cey_kN: float
    Cez_kN: float
    Mry_braced_kNm: float
    Mry_ltb_kNm: float
    Mrz_kNm: float
    Vry_kN: float
    Vrz_kN: float
    end_i: AluminumEndCheckDetail
    end_j: AluminumEndCheckDetail
    governing: AluminumEndCheckDetail
    top_combos: List[AluminumEndCheckDetail] = field(default_factory=list)
    status: str = "PASS"


@dataclass
class AluminumDesignResults:
    config: AluminumDesignConfig
    elements: Dict[int, AluminumElementResult] = field(default_factory=dict)
    combos_checked: List[str] = field(default_factory=list)
    skipped_elements: Dict[int, str] = field(default_factory=dict)
    max_dc: float = 0.0
    max_dc_elem: Optional[int] = None
    pass_count: int = 0
    fail_count: int = 0
    solver_mode: str = "linear_superposition"


# --------------------------------------------------------------------------- #
# Section 17 Local Buckling, Compression, Flexure & Shear Engine
# --------------------------------------------------------------------------- #
def _local_buckling_aluminum(
    sp: SectionDesignProps,
    fy_mpa: float,
    e_mpa: float,
    alpha: float,
    is_braced: bool,
) -> Dict[str, object]:
    """Evaluate CSA S6-19 Cl. 17.9 & Cl. 17.12.1 local slenderness and classification."""
    shape = sp.shape
    lam_comp_fl = 0.0
    lam_comp_web = 0.0
    lam_bend_web = 0.0
    one_edge_governs = False
    is_symmetric = shape not in ("L-Shape", "T-Shape")

    if shape == "I-Shape":
        bf = max(0.5 * (sp.b - sp.tw), 0.1)
        tf = max(sp.tf, 0.1)
        hw = max(sp.h - 2.0 * sp.tf, 0.1)
        tw = max(sp.tw, 0.1)
        # Flange supported on 1 long edge (Cl. 17.9.1.3.2)
        m_fl = min(5.0, 3.0 + 0.6 * (hw * tf) / max(bf * tw, 1e-6))
        lam_comp_fl = m_fl * (bf / tf)
        # Web in bending (Cl. 17.9.1.2.2, f2/f1 = -1 -> m = 0.65)
        lam_bend_web = 0.65 * (hw / tw)
        # Web in uniform compression (Cl. 17.9.1.2.3)
        bt_w = hw / tw
        aw_f = bf / tf
        m_wc = min(1.65, 1.25 + 0.4 * (aw_f / max(bt_w, 1e-6))) if bt_w >= aw_f else 1.65
        lam_comp_web = m_wc * bt_w
        one_edge_governs = (lam_comp_fl >= lam_bend_web)
    elif shape == "Box":
        bf = max(sp.b - sp.t, 0.1)
        hf = max(sp.h - sp.t, 0.1)
        t = max(sp.t, 0.1)
        bt_max = max(bf, hf) / t
        bt_min = min(bf, hf) / t
        m_c = min(1.65, 1.25 + 0.4 * (bt_min / max(bt_max, 1e-6)))
        lam_comp_fl = m_c * (bf / t)
        lam_comp_web = m_c * (hf / t)
        lam_bend_web = 0.65 * (hf / t)
        one_edge_governs = False
    elif shape == "Pipe":
        R = max(0.5 * (sp.d_af - sp.t), 0.1)
        t = max(sp.t, 0.1)
        rt = R / t
        # Cl. 17.9.2.1 a)
        lam_comp_fl = 4.0 * math.sqrt(rt) * (1.0 + 0.03 * math.sqrt(rt))
        lam_comp_web = lam_comp_fl
        one_edge_governs = False
    elif shape in ("HollowDodecagon", "User (Hollow Dodecagon)"):
        b_side = max(sp.d_af * math.tan(math.pi / 12.0), 0.1)
        t = max(sp.t, 0.1)
        lam_comp_fl = 1.65 * (b_side / t)
        lam_comp_web = lam_comp_fl
        one_edge_governs = False
    elif shape in ("L-Shape", "T-Shape"):
        t = max(sp.tw or sp.t or sp.tf, 0.1)
        leg = max(sp.b, sp.h)
        # Cl. 17.9.1.3.2 outstand (m <= 5.0)
        lam_comp_fl = 5.0 * (leg / t)
        lam_comp_web = lam_comp_fl
        one_edge_governs = True
    else:
        # Solid Rectangle, Circle, Hexagon, Octagon, User -> compact
        lam_comp_fl = 0.0
        lam_comp_web = 0.0

    lam_bend = max(lam_comp_fl, lam_bend_web)
    lam_ax = max(lam_comp_fl, lam_comp_web)
    lam_bar_bend = normalized_slenderness(lam_bend, fy_mpa, e_mpa)
    lam_bar_ax = normalized_slenderness(lam_ax, fy_mpa, e_mpa)
    f_bar_bend = normalized_buckling_stress(lam_bar_bend, alpha, lam0=0.5)
    f_bar_ax = normalized_buckling_stress(lam_bar_ax, alpha, lam0=0.5)

    # Cl. 17.12.1 Classification
    if lam_bar_bend < 0.3 and is_symmetric and is_braced:
        cls_num = 1
    elif lam_bar_bend < 0.5:
        cls_num = 2
    else:
        cls_num = 3

    return {
        "class_num": cls_num,
        "class_str": f"Class {cls_num}",
        "lam_bar_bend": lam_bar_bend,
        "lam_bar_ax": lam_bar_ax,
        "f_bar_bend": f_bar_bend,
        "f_bar_ax": f_bar_ax,
        "one_edge_governs": one_edge_governs,
    }


def _compute_aluminum_compression(
    sp: SectionDesignProps,
    fo_mpa: float,
    e_mpa: float,
    phi_y: float,
    alpha: float,
    Ky: float,
    Kz: float,
    L_bay: float,
    weld_cond: str,
    fwu_mpa: float,
) -> Dict[str, float]:
    """CSA S6-19 Cl. 17.11.3 flexural, torsional & flexural-torsional compression."""
    lam_y = (Ky * L_bay) / max(sp.ry, 1e-9)
    lam_z = (Kz * L_bay) / max(sp.rz, 1e-9)

    def _cr_for_lam(lam: float) -> Tuple[float, float, float]:
        lb = normalized_slenderness(lam, fo_mpa, e_mpa)
        fb = normalized_buckling_stress(lb, alpha, lam0=0.3)
        if weld_cond == "longitudinal":
            fb *= longitudinal_weld_factor(lb)
        fc_eff = fb * fo_mpa
        if weld_cond == "transverse_ends":
            fc_eff = min(fc_eff, fwu_mpa)
        cr = phi_y * sp.A * fc_eff * 1e-3
        return cr, lb, fb

    Cry, lby, fby = _cr_for_lam(lam_y)
    Crz, lbz, fbz = _cr_for_lam(lam_z)

    # Torsional & Flexural-Torsional buckling (Cl. 17.11.3.3 & 17.11.3.4)
    Cr_t = float("inf")
    lbt = 0.0
    fbt = 1.0
    if not sp.is_closed and sp.J > 1e-9:
        Ip = sp.Iy + sp.Iz + sp.A * (sp.x0 ** 2 + sp.y0 ** 2)
        if sp.shape in ("L-Shape", "T-Shape"):
            t_leg = max(sp.tw or sp.t or sp.tf, 0.1)
            b_leg = max(sp.b, sp.h)
            lam_t = 5.0 * (b_leg / t_leg)
        else:
            denom_w = math.sqrt(1.0 + (25.0 * sp.Cw) / max(sp.J * (L_bay ** 2), 1e-9))
            lam_t = 5.0 * math.sqrt(Ip / max(sp.J, 1e-9)) / max(denom_w, 1e-9)

        if sp.shape in ("T-Shape", "L-Shape") and sp.r0 > 1e-9:
            # Cl. 17.11.3.4 singly symmetric flexural-torsional buckling
            lam_f_sym = lam_z if sp.Iy >= sp.Iz else lam_y
            l1 = max(lam_f_sym, lam_t)
            l2 = min(lam_f_sym, lam_t)
            ecc_ratio = abs(sp.y0 if sp.y0 != 0.0 else sp.x0) / sp.r0
            lam_ft = l1 * math.sqrt(1.0 + (ecc_ratio * (l2 / max(l1, 1e-9))) ** 2)
            Cr_t, lbt, fbt = _cr_for_lam(lam_ft)
        else:
            Cr_t, lbt, fbt = _cr_for_lam(lam_t)

    Cr = min(Cry, Crz, Cr_t)
    if Cr == Cry:
        lb_gov, fb_gov = lby, fby
    elif Cr == Crz:
        lb_gov, fb_gov = lbz, fbz
    else:
        lb_gov, fb_gov = lbt, fbt

    Cey = (math.pi ** 2) * e_mpa * sp.Iy / max((Ky * L_bay) ** 2, 1e-9) * 1e-3
    Cez = (math.pi ** 2) * e_mpa * sp.Iz / max((Kz * L_bay) ** 2, 1e-9) * 1e-3
    return {
        "Cr": Cr, "Cry": Cry, "Crz": Crz, "Cr_t": Cr_t,
        "Cey": Cey, "Cez": Cez, "lam_bar": lb_gov, "f_bar": fb_gov,
    }


def _compute_aluminum_flexure(
    sp: SectionDesignProps,
    loc: Dict[str, object],
    fy_mpa: float,
    fu_mpa: float,
    fo_mpa: float,
    e_mpa: float,
    phi_y: float,
    phi_u: float,
    alpha: float,
    Lu_mm: float,
    omega: float,
    Omega_load: float,
    ltb_bracing: str,
    net_ratio: float,
    weld_cond: str,
    weld_ratio: float,
    fwy_mpa: float,
) -> Dict[str, float]:
    """CSA S6-19 Cl. 17.12.2 (braced) & Cl. 17.12.3 (LTB) moment resistances (kN*m)."""
    cls_num = int(loc["class_num"])
    f_bar_loc = float(loc["f_bar_bend"])
    one_edge = bool(loc["one_edge_governs"])
    major_is_y = (sp.Iy >= sp.Iz)
    S_maj = sp.Sy if major_is_y else sp.Sz
    Z_maj = sp.Zy if major_is_y else sp.Zz
    S_min = sp.Sz if major_is_y else sp.Sy
    Z_min = sp.Zz if major_is_y else sp.Zy
    I_min = sp.Iz if major_is_y else sp.Iy
    r_maj = sp.ry if major_is_y else sp.rz
    r_min = sp.rz if major_is_y else sp.ry
    d_maj = sp.h if major_is_y else sp.b

    # HAZ effective section factor for longitudinal welds (Cl. 17.8.3.2)
    haz_fac = (1.0 - weld_ratio * (1.0 - fwy_mpa / max(fy_mpa, 1e-9))) if weld_cond == "longitudinal" else 1.0
    if weld_cond == "transverse_interior":
        fy_eff = fwy_mpa
        fu_eff = fu_mpa
    else:
        fy_eff = fy_mpa * haz_fac
        fu_eff = fu_mpa

    def _braced_mr(S_val: float, Z_val: float) -> float:
        if cls_num == 1:
            mr_c = phi_y * Z_val * fy_eff * 1e-6
            mr_t = phi_u * (Z_val * net_ratio) * fu_eff * 1e-6
            return min(mr_c, mr_t)
        if cls_num == 2:
            mr_c = phi_y * S_val * fy_eff * 1e-6
            mr_t = phi_u * (S_val * net_ratio) * fu_eff * 1e-6
            return min(mr_c, mr_t)
        # Class 3 (Cl. 17.12.2 c)
        if one_edge:
            return phi_y * S_val * f_bar_loc * fy_eff * 1e-6
        # Flat compression elements supported on both long edges: tm = t * sqrt(F_bar)
        return phi_y * (S_val * math.sqrt(max(f_bar_loc, 0.0))) * fy_eff * 1e-6

    Mr_maj_braced = _braced_mr(S_maj, Z_maj)
    Mr_min = _braced_mr(S_min, Z_min)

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
            "Mry_ltb": Mr_maj_braced if major_is_y else Mr_min,
            "Mrz": Mr_min if major_is_y else Mr_maj_braced,
        }

    L = max(Lu_mm, 1.0)
    if ltb_bracing == "tension_flange":
        # Cl. 17.12.3.1
        if sp.shape == "I-Shape" and sp.b > 0 and sp.h > 0:
            lam_ltb = (L / max(r_min, 1e-9)) / math.sqrt(
                1.0 + 0.5 * ((L * sp.tf) / max(sp.b * sp.h, 1e-9)) ** 2)
        elif sp.shape in ("Rectangle", "Box"):
            lam_ltb = (r_maj / max(r_min, 1e-9)) * (2.8 / math.sqrt(0.64 + (d_maj / L) ** 2))
        else:
            lam_ltb = math.sqrt((S_maj * max(d_maj, 1.0)) / max(0.04 * sp.J + sp.Cw / (L * L), 1e-9))
    else:
        # Cl. 17.12.3.2 Unrestrained members
        fac_om = math.sqrt(max(Omega_load, 0.1) / max(omega, 0.1))
        if sp.shape == "I-Shape" and sp.b > 0 and sp.h > 0:
            denom = (1.0 + ((L * sp.tf) / max(sp.b * sp.h, 1e-9)) ** 2) ** 0.25
            lam_ltb = fac_om * (L / max(r_min, 1e-9)) / max(denom, 1e-9)
        elif sp.shape in ("Rectangle", "Box"):
            lam_ltb = fac_om * 2.2 * (r_maj / max(r_min, 1e-9)) * math.sqrt(L / max(d_maj, 1.0))
        else:
            denom = (I_min * max(0.04 * sp.J + sp.Cw / (L * L), 1e-9)) ** 0.25
            lam_ltb = fac_om * math.sqrt(S_maj * L) / max(denom, 1e-9)

    lb_ltb = normalized_slenderness(lam_ltb, fo_mpa, e_mpa)
    fb_ltb = normalized_buckling_stress(lb_ltb, alpha, lam0=0.3)
    if weld_cond == "longitudinal":
        fb_ltb *= longitudinal_weld_factor(lb_ltb)
    Mr_ltb = min(Mr_maj_braced, phi_y * S_maj * fb_ltb * fo_mpa * 1e-6)

    return {
        "Mry_braced": Mr_maj_braced if major_is_y else Mr_min,
        "Mry_ltb": Mr_ltb if major_is_y else Mr_min,
        "Mrz": Mr_min if major_is_y else Mr_ltb,
    }


def _compute_aluminum_shear(
    sp: SectionDesignProps,
    fy_mpa: float,
    fwu_mpa: float,
    e_mpa: float,
    phi_y: float,
    phi_u: float,
    alpha: float,
    L_bay: float,
    weld_cond: str,
) -> Tuple[float, float]:
    """CSA S6-19 Cl. 17.12.4 factored shear resistances (Vry_kN, Vrz_kN)."""
    fo_s = 0.6 * fy_mpa

    def _fsc(lam_s: float) -> float:
        lb = normalized_slenderness(lam_s, fo_s, e_mpa)
        fb = normalized_buckling_stress(lb, alpha, lam0=0.5)
        return fo_s * fb

    def _cap_boundary(vr_kn: float, area_w: float) -> float:
        lim = phi_y * 0.6 * fy_mpa * area_w * 1e-3
        if weld_cond != "unwelded":
            lim = min(lim, phi_u * 0.6 * fwu_mpa * area_w * 1e-3)
        return min(vr_kn, lim)

    if sp.shape == "I-Shape":
        hw = max(sp.h - 2.0 * sp.tf, 0.1)
        tw = max(sp.tw, 0.1)
        # Cl. 17.12.4.1.2 flat web with 2 flanges
        fsc_z = _fsc(1.14 * hw / tw)
        Vrz = _cap_boundary(phi_y * (hw * tw) * fsc_z * 1e-3, hw * tw)
        # Flanges in minor-axis shear (Cl. 17.12.4.4 1-flange outstand)
        bf_half = max(0.5 * (sp.b - tw), 0.1)
        fsc_y = _fsc(3.0 * bf_half / max(sp.tf, 0.1))
        Vry = _cap_boundary(phi_y * (2.0 * sp.b * sp.tf) * fsc_y * 1e-3, 2.0 * sp.b * sp.tf)
        return Vry, Vrz

    if sp.shape == "Box":
        t = max(sp.t, 0.1)
        hw = max(sp.h - 2.0 * t, 0.1)
        bw = max(sp.b - 2.0 * t, 0.1)
        fsc_z = _fsc(1.14 * hw / t)
        fsc_y = _fsc(1.14 * bw / t)
        Vrz = _cap_boundary(phi_y * (2.0 * hw * t) * fsc_z * 1e-3, 2.0 * hw * t)
        Vry = _cap_boundary(phi_y * (2.0 * bw * t) * fsc_y * 1e-3, 2.0 * bw * t)
        return Vry, Vrz

    if sp.shape in ("Pipe", "HollowDodecagon", "User (Hollow Dodecagon)"):
        # Cl. 17.12.4.5 round/oval tubes & pipes
        R = max(0.5 * (sp.d_af - sp.t), 0.1)
        t = max(sp.t, 0.1)
        Lv = max(0.5 * L_bay, R)
        lam_s = 2.9 * ((R / t) ** (5.0 / 8.0)) * ((Lv / R) ** 0.25)
        fsc = _fsc(lam_s)
        Vr = _cap_boundary(0.5 * phi_y * sp.A * fsc * 1e-3, 0.5 * sp.A)
        return Vr, Vr

    if sp.shape in ("T-Shape", "L-Shape"):
        # Cl. 17.12.4.4 flat web supported on 1 flange
        t = max(sp.tw or sp.t or sp.tf, 0.1)
        fsc_z = _fsc(3.0 * sp.h / t)
        fsc_y = _fsc(3.0 * sp.b / max(sp.tf or t, 0.1))
        Vrz = _cap_boundary(phi_y * sp.Avz * fsc_z * 1e-3, sp.Avz)
        Vry = _cap_boundary(phi_y * sp.Avy * fsc_y * 1e-3, sp.Avy)
        return Vry, Vrz

    if sp.shape == "Circle":
        # Cl. 17.12.4.6 rods: Vr = phi_y * 0.6 * Fy * A
        Vr = _cap_boundary(phi_y * 0.6 * fy_mpa * sp.A * 1e-3, sp.A)
        return Vr, Vr

    # Solid Rectangle & other shapes (Cl. 17.12.4.7)
    Vry = _cap_boundary(phi_y * 0.6 * fy_mpa * sp.Avy * 1e-3, sp.Avy)
    Vrz = _cap_boundary(phi_y * 0.6 * fy_mpa * sp.Avz * 1e-3, sp.Avz)
    return Vry, Vrz


def _eligible_aluminum_elements(project: Project, config: AluminumDesignConfig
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
        if config.aluminum_only:
            is_al = (
                mat.effective_category() == "Aluminum"
                or "alumin" in (mat.name or "").lower()
                or "6061" in (mat.name or "")
                or "6063" in (mat.name or "")
                or "6082" in (mat.name or "")
                or "5083" in (mat.name or "")
                or (55.0 <= mat.E <= 85.0)
            )
            if not is_al:
                skipped[tag] = f"Non-aluminum material '{mat.name}' (E={mat.E:.2f} GPa; expected ~70 GPa)."
                continue
            if sec.A <= 10.0:
                skipped[tag] = f"Dummy/rigid section A = {sec.A:.3g} mm²."
                continue
        checked.append(tag)
    return checked, skipped


def run_csa_s6_19_aluminum_check(
    project: Project,
    config: AluminumDesignConfig,
    static_cache: Optional[Dict[str, opsgen.StaticResults]] = None,
    progress: Optional[Callable[[int, int, str], None]] = None,
) -> AluminumDesignResults:
    """Solve selected combinations and evaluate CSA S6-19 Section 17 D/C ratios."""
    errors, _warnings = opsgen.check_model(project)
    if errors:
        raise ValueError("Model check failed:\n• " + "\n• ".join(errors))

    combos = [c for c in config.combos if c in project.combos or c in project.cases]
    if not combos:
        raise ValueError("Select at least one load combination or case to check.")

    checked_tags, skipped = _eligible_aluminum_elements(project, config)
    if not checked_tags:
        raise ValueError("No eligible aluminum frame/truss elements found to check.")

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
    bay_profile_cache: Dict[Tuple[Tuple[int, ...], bool, str], Dict[str, object]] = {}
    results_map: Dict[int, AluminumElementResult] = {}

    Omega_load = {"centroid": 1.0, "top_flange": 1.4, "bottom_flange": 0.71}.get(
        config.load_height, 1.0)

    for tag in checked_tags:
        e = project.elements[tag]
        sec = project.section_of(e)
        mat = project.material_of(e)

        fy_mpa = max(float(config.fy_mpa), 1.0)
        fu_mpa = max(float(config.fu_mpa), fy_mpa)
        fwy_mpa = max(float(config.fwy_mpa), 1.0)
        fwu_mpa = max(float(config.fwu_mpa), fwy_mpa)
        e_mpa = (mat.E * 1000.0) if (config.use_material_e and mat.E > 0) else config.e_mpa
        e_mpa = max(float(e_mpa), 1.0)

        # Cl. 17.11.2.3 alpha = 0.2 for unwelded fully heat-treated, 0.4 otherwise
        alpha = 0.2 if (config.heat_treated and config.weld_condition == "unwelded") else 0.4

        sp = extract_steel_section_props(
            sec, fy_mpa, infer_user_as_dodecagon=config.infer_user_as_dodecagon)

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

        if config.ltb_bracing == "continuous":
            Lu_mm = 0.0
        elif config.ltb_bracing == "override" and config.Lu_override_mm and config.Lu_override_mm > 0:
            Lu_mm = float(config.Lu_override_mm)
        else:
            Lu_mm = L_bay

        kl_r_y = Ky * L_bay / max(sp.ry, 1e-9)
        kl_r_z = Kz * L_bay / max(sp.rz, 1e-9)
        kl_r_max = max(kl_r_y, kl_r_z)

        loc = _local_buckling_aluminum(
            sp, fy_mpa, e_mpa, alpha, is_braced=(config.ltb_bracing == "continuous"))

        # Limiting stress Fo (Cl. 17.11.2.2)
        fo_candidates = [fy_mpa]
        if float(loc["f_bar_ax"]) < 1.0:
            if bool(loc["one_edge_governs"]):
                fo_candidates.append(float(loc["f_bar_ax"]) * fy_mpa)          # 17.11.2.2 b)
            else:
                fo_candidates.append(math.sqrt(float(loc["f_bar_ax"])) * fy_mpa)  # 17.11.2.2 c)
        if config.weld_condition == "transverse_interior":
            fo_candidates.append(fwy_mpa)                                      # 17.11.2.2 e)
        elif config.weld_condition == "longitudinal":
            fm_weld = fy_mpa - (fy_mpa - fwy_mpa) * max(0.0, min(1.0, config.weld_area_ratio))
            fo_candidates.append(fm_weld)                                      # 17.11.2.2 f)
        fo_mpa = max(1.0, min(fo_candidates))

        # Tension resistance Tr (Cl. 17.10.3)
        tr_list = [
            config.phi_y * sp.A * fy_mpa * 1e-3,
            config.phi_u * (sp.A * max(0.1, min(1.0, config.net_area_ratio))) * fu_mpa * 1e-3,
        ]
        if config.weld_condition in ("transverse_ends", "transverse_interior"):
            tr_list.append(config.phi_u * sp.A * fwu_mpa * 1e-3)
        elif config.weld_condition == "longitudinal":
            fm_w = fy_mpa - (fy_mpa - fwy_mpa) * max(0.0, min(1.0, config.weld_area_ratio))
            tr_list.append(config.phi_y * sp.A * fm_w * 1e-3)
        Tr_kN = min(tr_list)

        comp = _compute_aluminum_compression(
            sp, fo_mpa, e_mpa, config.phi_y, alpha, Ky, Kz, L_bay,
            config.weld_condition, fwu_mpa)
        Vry_kN, Vrz_kN = _compute_aluminum_shear(
            sp, fy_mpa, fwu_mpa, e_mpa, config.phi_y, config.phi_u, alpha, L_bay,
            config.weld_condition)

        major_is_y = (sp.Iy >= sp.Iz)
        base_mr = _compute_aluminum_flexure(
            sp, loc, fy_mpa, fu_mpa, fo_mpa, e_mpa, config.phi_y, config.phi_u,
            alpha, Lu_mm, 1.0, Omega_load, config.ltb_bracing,
            config.net_area_ratio, config.weld_condition, config.weld_area_ratio, fwy_mpa)

        all_station_checks: List[AluminumEndCheckDetail] = []
        all_combo_bests: List[AluminumEndCheckDetail] = []
        best_i: Optional[AluminumEndCheckDetail] = None
        best_j: Optional[AluminumEndCheckDetail] = None
        gov_mr = base_mr

        for cname in combos:
            bkey = (tuple(bay_elems), major_is_y, cname)
            bprof = bay_profile_cache.get(bkey)
            if bprof is None:
                bprof = _bay_moment_profile(
                    project, bay_elems, combo_forces[cname], combo_loads[cname], major_is_y)
                bay_profile_cache[bkey] = bprof

            w_ltb = float(bprof["omega2"]) if config.omega_mode == "auto" else float(config.omega_value)
            mr_c = _compute_aluminum_flexure(
                sp, loc, fy_mpa, fu_mpa, fo_mpa, e_mpa, config.phi_y, config.phi_u,
                alpha, Lu_mm, w_ltb, Omega_load, config.ltb_bracing,
                config.net_area_ratio, config.weld_condition, config.weld_area_ratio, fwy_mpa)

            raw = combo_forces[cname].get(tag, [])
            fi, fj = _extract_end_forces(e.kind, raw)
            stations: List[Tuple[str, Tuple[float, ...], Tuple[float, ...]]] = [
                ("I", fi, fj),
                ("J", fj, fi),
            ]
            for st_lbl, f_st in _element_interior_stations(
                    e, raw, combo_loads[cname].get(tag, []), L_elem):
                stations.append((st_lbl, f_st, (0.0,) * 6))

            combo_best: Optional[AluminumEndCheckDetail] = None
            for st_lbl, f_st, f_opp in stations:
                N, Vy, Vz, _Tx, My, Mz = f_st
                Mry_l = mr_c["Mry_ltb"]
                Mry_b = mr_c["Mry_braced"]
                Mrz_l = mr_c["Mrz"]

                # Shear with Cl. 17.14.3.1 beam-column amplification
                if N < -1e-6:
                    Cf = -N
                    amp_y = 1.0 / max(1.0 - Cf / max(comp["Cey"], 1e-9), 1e-6) if Cf < comp["Cey"] else 999.0
                    amp_z = 1.0 / max(1.0 - Cf / max(comp["Cez"], 1e-9), 1e-6) if Cf < comp["Cez"] else 999.0
                    Vz_eff = max(abs(Vz) * amp_y, Cf / 40.0)
                    Vy_eff = max(abs(Vy) * amp_z, Cf / 40.0)
                else:
                    Vz_eff = abs(Vz)
                    Vy_eff = abs(Vy)
                if sp.is_tubular_shear:
                    V_eff = math.hypot(Vy_eff, Vz_eff)
                    shear_dc = V_eff / max(Vrz_kN, 1e-9)
                else:
                    V_eff = max(Vz_eff, Vy_eff)
                    shear_dc = max(Vz_eff / max(Vrz_kN, 1e-9), Vy_eff / max(Vry_kN, 1e-9))

                if N < -1e-6:
                    Cf = -N
                    axial_dc = Cf / max(comp["Cr"], 1e-9)
                    if Cf >= comp["Cey"] or Cf >= comp["Cez"]:
                        interaction_dc = 999.99
                        bending_dc = 999.99
                        base_mode = "Buckling"
                        gov_cl = "Cl. 17.14.2 (Cf >= Ce)"
                    else:
                        # Moment gradient Mf = 0.6 M1 + 0.4 M2 >= 0.4 M1 (Cl. 17.14.2.1 c)
                        def _eq_m(m_here: float, m_other: float) -> float:
                            m1 = max(abs(m_here), abs(m_other))
                            m2 = min(abs(m_here), abs(m_other))
                            if m_here * m_other < 0.0:
                                m2 = -m2
                            return max(0.4 * m1, 0.6 * m1 + 0.4 * m2) if st_lbl in ("I", "J") else abs(m_here)

                        My_eq = _eq_m(My, f_opp[4])
                        Mz_eq = _eq_m(Mz, f_opp[5])
                        amp_y = 1.0 / max(1.0 - Cf / max(comp["Cey"], 1e-9), 1e-9)
                        amp_z = 1.0 / max(1.0 - Cf / max(comp["Cez"], 1e-9), 1e-9)

                        # Cl. 17.14.2.1 c) support / cross-section check
                        sig_supp = (Cf * 1e3 / sp.A
                                    + abs(My) * 1e6 / max(sp.Sy, 1e-9)
                                    + abs(Mz) * 1e6 / max(sp.Sz, 1e-9))
                        dc_supp = sig_supp / max(config.phi_y * fy_mpa, 1e-9)

                        # Cl. 17.14.2.1 a)/d) in-plane / biaxial buckling check
                        sig_inpl = (Cf * 1e3 / sp.A
                                    + (My_eq * 1e6 / max(sp.Sy, 1e-9)) * amp_y
                                    + (Mz_eq * 1e6 / max(sp.Sz, 1e-9)) * amp_z)
                        dc_inpl = sig_inpl / max(config.phi_y * fo_mpa, 1e-9)

                        # Cl. 17.14.2.2 LTB interaction check
                        dc_ltb = (Cf / max(comp["Cr"], 1e-9)
                                  + (abs(My) / max(Mry_l, 1e-9)) * amp_y
                                  + (abs(Mz) / max(Mrz_l, 1e-9)) * amp_z)

                        cands = [
                            (axial_dc, "Cl. 17.11.3 (Axial Compression)"),
                            (dc_supp, "Cl. 17.14.2.1(c) Cross-Section"),
                            (dc_inpl, "Cl. 17.14.2.1(d) In-Plane / Biaxial"),
                            (dc_ltb, "Cl. 17.14.2.2 (LTB + Compression)"),
                        ]
                        interaction_dc, gov_cl = max(cands, key=lambda x: x[0])
                        bending_dc = max(0.0, interaction_dc - axial_dc)
                        base_mode = "Compression + Bending"
                elif N > 1e-6:
                    Tf = N
                    axial_dc = Tf / max(Tr_kN, 1e-9)
                    # Cl. 17.14.1.1 elastic interaction
                    dc_el = axial_dc + abs(My) / max(Mry_b, 1e-9) + abs(Mz) / max(Mrz_l, 1e-9)
                    # Cl. 17.14.1.3 stability
                    ce_min = min(comp["Cey"], comp["Cez"])
                    m_rat_ltb = abs(My) / max(Mry_l, 1e-9) + abs(Mz) / max(Mrz_l, 1e-9)
                    dc_stab = max(0.0, (m_rat_ltb ** 2) - Tf / max(ce_min, 1e-9))
                    if dc_stab > dc_el:
                        interaction_dc = dc_stab
                        gov_cl = "Cl. 17.14.1.3 (Tension + Bending Stability)"
                    else:
                        interaction_dc = dc_el
                        gov_cl = "Cl. 17.14.1.1 (Tension + Bending)"
                    bending_dc = max(0.0, interaction_dc - axial_dc)
                    base_mode = "Tension + Bending"
                else:
                    axial_dc = 0.0
                    bending_dc = abs(My) / max(Mry_l, 1e-9) + abs(Mz) / max(Mrz_l, 1e-9)
                    interaction_dc = bending_dc
                    base_mode = "Flexure"
                    gov_cl = ("Cl. 17.12.3 (Flexure / LTB)"
                              if Mry_l < Mry_b - 1e-6 else "Cl. 17.12.2 (Flexure)")

                if shear_dc > interaction_dc:
                    max_dc = shear_dc
                    mode = "Shear"
                    clause = "Cl. 17.12.4 (Shear)"
                else:
                    max_dc = interaction_dc
                    mode = base_mode
                    clause = gov_cl

                det = AluminumEndCheckDetail(
                    end=st_lbl, combo=cname, N_kN=N, Vy_kN=Vy, Vz_kN=Vz,
                    V_eff_kN=V_eff, My_kNm=My, Mz_kNm=Mz, omega_ltb=w_ltb,
                    axial_dc=axial_dc, bending_dc=bending_dc,
                    interaction_dc=interaction_dc, shear_dc=shear_dc,
                    max_dc=max_dc, mode=mode, governing_clause=clause,
                )
                all_station_checks.append(det)
                if st_lbl == "I" and (best_i is None or det.max_dc > best_i.max_dc):
                    best_i = det
                elif st_lbl == "J" and (best_j is None or det.max_dc > best_j.max_dc):
                    best_j = det
                if combo_best is None or det.max_dc > combo_best.max_dc:
                    combo_best = det
                    if combo_best.max_dc >= (all_combo_bests[0].max_dc if all_combo_bests else -1.0):
                        gov_mr = mr_c

            if combo_best is not None:
                all_combo_bests.append(combo_best)

        assert best_i is not None and best_j is not None
        all_station_checks.sort(key=lambda d: -d.max_dc)
        all_combo_bests.sort(key=lambda d: -d.max_dc)
        governing = all_station_checks[0]

        has_comp = any(d.N_kN < -1e-6 for d in all_station_checks)
        slender_ok = (kl_r_max <= config.slenderness_limit) if has_comp else True

        if governing.mode == "Buckling":
            status = "FAIL (Buckling)"
        elif governing.max_dc > 1.0:
            status = "FAIL"
        elif not slender_ok:
            status = "FAIL (Slenderness)"
        else:
            status = "PASS"

        results_map[tag] = AluminumElementResult(
            elem_tag=tag,
            section_tag=sec.tag,
            section_name=sec.name or f"Section {sec.tag}",
            material_name=mat.name or f"Material {mat.tag}",
            elem_kind=e.kind,
            sec_props=sp,
            alloy=config.alloy,
            fy_mpa=fy_mpa, fu_mpa=fu_mpa, fo_mpa=fo_mpa, e_mpa=e_mpa,
            alpha=alpha, weld_condition=config.weld_condition,
            alum_class=str(loc["class_str"]),
            lam_local_bar=float(loc["lam_bar_bend"]),
            f_bar_local=float(loc["f_bar_bend"]),
            L_elem_mm=L_elem, L_bay_mm=L_bay, bay_elements=bay_elems,
            Lu_mm=Lu_mm, Ky=Ky, Kz=Kz,
            KL_r_y=kl_r_y, KL_r_z=kl_r_z, KL_r_max=kl_r_max,
            slender_limit=config.slenderness_limit, slender_ok=slender_ok,
            lam_bar_comp=comp["lam_bar"], f_bar_comp=comp["f_bar"],
            Tr_kN=Tr_kN, Cr_kN=comp["Cr"], Cry_kN=comp["Cry"],
            Crz_kN=comp["Crz"], Cr_t_kN=comp["Cr_t"],
            Cey_kN=comp["Cey"], Cez_kN=comp["Cez"],
            Mry_braced_kNm=gov_mr["Mry_braced"],
            Mry_ltb_kNm=gov_mr["Mry_ltb"],
            Mrz_kNm=gov_mr["Mrz"],
            Vry_kN=Vry_kN, Vrz_kN=Vrz_kN,
            end_i=best_i, end_j=best_j, governing=governing,
            top_combos=all_combo_bests[:8], status=status,
        )

    max_elem = max(results_map, key=lambda t: results_map[t].governing.max_dc, default=None)
    max_dc = results_map[max_elem].governing.max_dc if max_elem is not None else 0.0
    pass_count = sum(1 for r in results_map.values() if r.status == "PASS")
    fail_count = len(results_map) - pass_count

    return AluminumDesignResults(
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
def format_aluminum_report_html(r: AluminumElementResult,
                                config: Optional[AluminumDesignConfig] = None) -> str:
    """Return a formatted HTML CSA S6-19 Section 17 calculation report for one element."""
    sp = r.sec_props
    g = r.governing
    badge_bg = "#16a34a" if r.status == "PASS" else "#dc2626"
    esc = html.escape

    def _row(k: str, v: str) -> str:
        return f"<tr><td class='k'>{esc(k)}</td><td class='v'>{v}</td></tr>"

    crt_str = "∞" if not math.isfinite(r.Cr_t_kN) else f"{r.Cr_t_kN:,.2f} kN"
    top_rows = []
    for idx, d in enumerate(r.top_combos, start=1):
        cls = " style='color:#dc2626;font-weight:600;'" if d.max_dc > 1.0 else ""
        top_rows.append(
            f"<tr><td>{idx}</td><td>{esc(d.combo)}</td><td>{d.end}</td>"
            f"<td class='num'>{d.N_kN:.2f}</td>"
            f"<td class='num'>{d.My_kNm:.2f}</td>"
            f"<td class='num'>{d.Mz_kNm:.2f}</td>"
            f"<td class='num'>{d.V_eff_kN:.2f}</td>"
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
  td.k {{ background: #f8fafc; width: 40%; font-weight: 500; }}
  td.v {{ font-family: Consolas, monospace; }}
  td.num {{ text-align: right; font-family: Consolas, monospace; }}
  .eq {{ background: #f4f8fc; border: 1px solid #d6e2ef; border-radius: 4px; padding: 8px 10px; font-family: Consolas, monospace; line-height: 1.5; }}
</style>
</head>
<body>
  <h1>CSA S6-19 Section 17 Aluminum Design Report — Element {r.elem_tag} &nbsp; <span class="badge">{esc(r.status)} (D/C = {g.max_dc:.3f})</span></h1>
  <div class="sub">Section: <b>{esc(r.section_name)}</b> ({esc(sp.shape)}, {esc(r.alum_class)}) &nbsp;|&nbsp; Alloy: <b>{esc(r.alloy)}</b> ({esc(r.weld_condition)}) &nbsp;|&nbsp; Governing: <b>{esc(g.combo)}</b> ({esc(g.end)}, {esc(g.governing_clause)})</div>

  <h2>1. Material, Section &amp; Local Buckling (CSA S6-19 Cl. 17.4, 17.9, 17.12.1)</h2>
  <table>
    {_row("Alloy &amp; Strengths", f"{esc(r.alloy)} — Fy = {r.fy_mpa:.1f} MPa, Fu = {r.fu_mpa:.1f} MPa, Fo = {r.fo_mpa:.1f} MPa, E = {r.e_mpa:,.0f} MPa, α = {r.alpha:.1f}")}
    {_row("Section Area &amp; Inertias", f"A = {sp.A:,.1f} mm², Iy = {sp.Iy:,.0f} mm⁴, Iz = {sp.Iz:,.0f} mm⁴, J = {sp.J:,.0f} mm⁴")}
    {_row("Section Moduli Sy/Sz &amp; Zy/Zz", f"Sy/Sz = {sp.Sy:,.0f} / {sp.Sz:,.0f} mm³  |  Zy/Zz = {sp.Zy:,.0f} / {sp.Zz:,.0f} mm³")}
    {_row("Local Buckling &amp; Class (Cl. 17.9 / 17.12.1)", f"{esc(r.alum_class)}  (λ̄_local = {r.lam_local_bar:.3f}, F̄_local = {r.f_bar_local:.3f})")}
  </table>

  <h2>2. Slenderness &amp; Factored Resistances (CSA S6-19 Cl. 17.10–17.12)</h2>
  <table>
    {_row("Unbraced Bay Length L / Lu", f"L_bay = {r.L_bay_mm:.1f} mm, Lu = {r.Lu_mm:.1f} mm  (Ky = {r.Ky:.2f}, Kz = {r.Kz:.2f})")}
    {_row("Slenderness KL/r (y / z / max)", f"{r.KL_r_y:.2f} / {r.KL_r_z:.2f} / {r.KL_r_max:.2f}  (limit {r.slender_limit:.0f}: {'OK' if r.slender_ok else 'FAIL'})")}
    {_row("Buckling Curve Parameters (Cl. 17.11.2.3)", f"λ̄_comp = {r.lam_bar_comp:.4f}, F̄_comp = {r.f_bar_comp:.4f}")}
    {_row("Factored Tension Resistance Tr (Cl. 17.10.3)", f"{r.Tr_kN:,.2f} kN")}
    {_row("Factored Compression Resistance Cr (Cl. 17.11.3)", f"{r.Cr_kN:,.2f} kN  (Cry={r.Cry_kN:,.1f}, Crz={r.Crz_kN:,.1f}, Cr_T/FT={crt_str})")}
    {_row("Euler Buckling Load Cey / Cez", f"{r.Cey_kN:,.2f} / {r.Cez_kN:,.2f} kN")}
    {_row("Factored Moment Resistance Mry (Braced / LTB)", f"{r.Mry_braced_kNm:,.2f} / {r.Mry_ltb_kNm:,.2f} kN·m")}
    {_row("Factored Moment Resistance Mrz (Minor Axis)", f"{r.Mrz_kNm:,.2f} kN·m")}
    {_row("Factored Shear Resistance Vry / Vrz (Cl. 17.12.4)", f"{r.Vry_kN:,.2f} / {r.Vrz_kN:,.2f} kN")}
  </table>

  <h2>3. Governing Check ({esc(g.end)} — {esc(g.combo)})</h2>
  <div class="eq">
    Governing Clause: <b>{esc(g.governing_clause)}</b><br>
    Factored Forces: N = {g.N_kN:.2f} kN, My = {g.My_kNm:.2f} kN·m, Mz = {g.Mz_kNm:.2f} kN·m, V_eff = {g.V_eff_kN:.2f} kN (ω = {g.omega_ltb:.3f})<br>
    Axial D/C = {g.axial_dc:.4f} &nbsp;|&nbsp; Bending D/C = {g.bending_dc:.4f} &nbsp;|&nbsp; Interaction D/C = <b>{g.interaction_dc:.4f}</b><br>
    Shear D/C = <b>{g.shear_dc:.4f}</b><br>
    Governing D/C = max({g.interaction_dc:.4f}, {g.shear_dc:.4f}) = <b>{g.max_dc:.4f}</b> &rarr; <b>{esc(r.status)}</b>
  </div>

  <h2>4. Top Governing Load Combinations</h2>
  <table>
    <tr><th>#</th><th>Combination</th><th>End</th><th>N (kN)</th><th>My (kN·m)</th><th>Mz (kN·m)</th><th>V_eff (kN)</th><th>Axial</th><th>Bend</th><th>Shear</th><th>Max D/C</th></tr>
    {"".join(top_rows)}
  </table>
</body>
</html>"""
