"""CSA S6-19 Section 9 Wood / Timber section design check engine.

Implements CSA S6-19 (Canadian Highway Bridge Design Code) Section 9 wood
member design checks for:
  - Flexure (Cl. 9.6, Tables 9.7–9.9: size effect KZb/KZbg, lateral stability KL)
  - Shear (Cl. 9.7: rectangular & circular sections, glulam Z^-0.18 & integral Vf)
  - Axial compression parallel to grain & combined bending (Cl. 9.8: KZc, KC,
    moment amplification Mc, uniaxial & biaxial interaction)
  - Axial tension parallel to grain & combined bending (Cl. 9.9, Table 9.13)
  - Bearing / compression at an angle to grain (Cl. 9.10, Table 9.14 KZcp)

Also provides the official CSA S6-19 Tables 9.16–9.20 timber species and grade
property catalog used by the Material Library dialog and the design engine.

All internal model units are kN, mm, kN*mm (with MPa = 1e-3 kN/mm^2); bending
moments in design reports are displayed in kN*m.
"""

from __future__ import annotations

import html
import math
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from . import beamdiagram, opsgen
from .model import Element, Material, Project, Section
from .steel_design import (
    FRAME_KINDS,
    _element_interior_stations,
    _extract_end_forces,
    _is_linear_project,
    detect_unbraced_bays,
)


# --------------------------------------------------------------------------- #
# CSA S6-19 Section 9 Specified Strengths & Moduli Catalog (Tables 9.16–9.20)
# All strengths and moduli in MPa; density rho in tonne/mm^3.
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class TimberGradeSpec:
    timber_type: str        # "Sawn Lumber" | "Glulam" | "Round Pile"
    category: str           # e.g. "Joist and Plank", "Beam and Stringer", "Post and Timber", "Glulam", "Round Pile"
    species: str
    grade: str
    fb: float               # MPa (positive bending)
    fb_neg: float           # MPa (negative bending; equals fb for sawn/piles)
    fv: float               # MPa (longitudinal shear)
    fc: float               # MPa (compression parallel to grain)
    fcp: float              # MPa (compression perpendicular to grain)
    ft: float               # MPa (tension parallel to grain, gross for glulam)
    ftn: float              # MPa (tension net section; equals ft for sawn/piles)
    E50: float              # MPa (mean modulus of elasticity)
    E05: float              # MPa (5th percentile modulus of elasticity)
    rho: float = 5.5e-10    # tonne/mm^3 (~550 kg/m^3)


def _sawn(cat: str, sp: str, gr: str, fb: float, fv: float, fc: float,
          fcp: float, ft: float, e50: float, e05: float, rho: float) -> TimberGradeSpec:
    return TimberGradeSpec(
        "Sawn Lumber", cat, sp, gr, fb, fb, fv, fc, fcp, ft, ft, e50, e05, rho)


def _glulam(sp: str, gr: str, fb_p: float, fb_n: float, fv: float, fc: float,
            fcp: float, ftg: float, ftn: float, e50: float, e05: float,
            rho: float) -> TimberGradeSpec:
    return TimberGradeSpec(
        "Glulam", "Glulam", sp, gr, fb_p, fb_n, fv, fc, fcp, ftg, ftn, e50, e05, rho)


def _pile(sp: str, fb: float, fv: float, fc: float, fcp: float, ft: float,
          e50: float, e05: float, rho: float) -> TimberGradeSpec:
    return TimberGradeSpec(
        "Round Pile", "Round Pile", sp, "Pile", fb, fb, fv, fc, fcp, ft, ft, e50, e05, rho)


_RHO_SPECIES = {
    "Douglas Fir-Larch": 5.5e-10,
    "Hem-Fir": 5.0e-10,
    "Spruce-Pine-Fir": 4.6e-10,
    "Northern Species": 4.3e-10,
    "Spruce-Lodgepole Pine-Jack Pine": 4.7e-10,
    "Douglas Fir and Western Larch": 5.5e-10,
    "Jack Pine": 4.9e-10,
    "Lodgepole and Ponderosa Pine": 4.6e-10,
    "Red Pine": 4.5e-10,
}

TIMBER_CATALOG: Tuple[TimberGradeSpec, ...] = (
    # Table 9.16 — Structural joists and planks
    _sawn("Joist and Plank", "Douglas Fir-Larch", "SS", 16.5, 1.9, 19.0, 7.0, 10.6, 12500.0, 8500.0, 5.5e-10),
    _sawn("Joist and Plank", "Douglas Fir-Larch", "No. 1/No. 2", 10.0, 1.9, 14.0, 7.0, 5.8, 11000.0, 7000.0, 5.5e-10),
    _sawn("Joist and Plank", "Hem-Fir", "SS", 16.0, 1.6, 17.6, 4.6, 9.7, 12000.0, 8500.0, 5.0e-10),
    _sawn("Joist and Plank", "Hem-Fir", "No. 1/No. 2", 11.0, 1.6, 14.8, 4.6, 6.2, 11000.0, 7500.0, 5.0e-10),
    _sawn("Joist and Plank", "Spruce-Pine-Fir", "SS", 16.5, 1.5, 14.5, 5.3, 8.6, 10500.0, 7500.0, 4.6e-10),
    _sawn("Joist and Plank", "Spruce-Pine-Fir", "No. 1/No. 2", 11.8, 1.5, 11.5, 5.3, 5.5, 9500.0, 6500.0, 4.6e-10),
    _sawn("Joist and Plank", "Northern Species", "SS", 10.6, 1.3, 13.0, 3.5, 6.2, 7500.0, 5500.0, 4.3e-10),
    _sawn("Joist and Plank", "Northern Species", "No. 1/No. 2", 7.6, 1.3, 10.4, 3.5, 4.0, 7000.0, 5000.0, 4.3e-10),
    # Table 9.17 — Beam and stringer grades
    _sawn("Beam and Stringer", "Douglas Fir-Larch", "SS", 19.5, 1.5, 13.2, 7.0, 10.0, 12000.0, 8000.0, 5.5e-10),
    _sawn("Beam and Stringer", "Douglas Fir-Larch", "No. 1", 15.8, 1.5, 11.0, 7.0, 7.0, 12000.0, 8000.0, 5.5e-10),
    _sawn("Beam and Stringer", "Douglas Fir-Larch", "No. 2", 9.0, 1.5, 7.2, 7.0, 3.3, 9500.0, 6000.0, 5.5e-10),
    _sawn("Beam and Stringer", "Hem-Fir", "SS", 16.8, 1.2, 13.0, 4.6, 7.4, 10000.0, 7000.0, 5.0e-10),
    _sawn("Beam and Stringer", "Hem-Fir", "No. 1", 14.4, 1.2, 12.4, 4.6, 6.3, 10000.0, 7000.0, 5.0e-10),
    _sawn("Beam and Stringer", "Hem-Fir", "No. 2", 14.4, 1.2, 12.4, 4.6, 6.3, 8000.0, 5500.0, 5.0e-10),
    _sawn("Beam and Stringer", "Spruce-Pine-Fir", "SS", 13.6, 1.2, 9.5, 5.3, 7.0, 8500.0, 6000.0, 4.6e-10),
    _sawn("Beam and Stringer", "Spruce-Pine-Fir", "No. 1", 11.0, 1.2, 7.9, 5.3, 4.9, 8500.0, 6000.0, 4.6e-10),
    _sawn("Beam and Stringer", "Spruce-Pine-Fir", "No. 2", 6.3, 1.2, 5.2, 5.3, 2.3, 6500.0, 4500.0, 4.6e-10),
    _sawn("Beam and Stringer", "Northern Species", "SS", 12.8, 1.0, 7.2, 3.5, 6.5, 8000.0, 5500.0, 4.3e-10),
    _sawn("Beam and Stringer", "Northern Species", "No. 1", 10.8, 1.0, 6.0, 3.5, 4.6, 8000.0, 5500.0, 4.3e-10),
    _sawn("Beam and Stringer", "Northern Species", "No. 2", 5.9, 1.0, 3.9, 3.5, 2.2, 6000.0, 4000.0, 4.3e-10),
    # Table 9.18 — Post and timber grades
    _sawn("Post and Timber", "Douglas Fir-Larch", "SS", 18.3, 1.5, 13.8, 7.0, 10.7, 12000.0, 8000.0, 5.5e-10),
    _sawn("Post and Timber", "Douglas Fir-Larch", "No. 1", 13.8, 1.5, 12.2, 7.0, 8.1, 10500.0, 6500.0, 5.5e-10),
    _sawn("Post and Timber", "Douglas Fir-Larch", "No. 2", 6.0, 1.5, 7.5, 7.0, 3.8, 9500.0, 6000.0, 5.5e-10),
    _sawn("Post and Timber", "Hem-Fir", "SS", 13.6, 1.2, 11.3, 4.6, 7.9, 10000.0, 7000.0, 5.0e-10),
    _sawn("Post and Timber", "Hem-Fir", "No. 1", 10.2, 1.2, 10.0, 4.6, 6.0, 9000.0, 6000.0, 5.0e-10),
    _sawn("Post and Timber", "Hem-Fir", "No. 2", 4.5, 1.2, 6.1, 4.6, 2.8, 8000.0, 5500.0, 5.0e-10),
    _sawn("Post and Timber", "Spruce-Pine-Fir", "SS", 12.7, 1.2, 9.9, 5.3, 7.4, 8500.0, 6000.0, 4.6e-10),
    _sawn("Post and Timber", "Spruce-Pine-Fir", "No. 1", 9.6, 1.2, 8.7, 5.3, 5.6, 7500.0, 5000.0, 4.6e-10),
    _sawn("Post and Timber", "Spruce-Pine-Fir", "No. 2", 4.2, 1.2, 5.4, 5.3, 2.6, 6500.0, 4500.0, 4.6e-10),
    _sawn("Post and Timber", "Northern Species", "SS", 12.0, 1.0, 7.5, 3.5, 7.0, 8000.0, 5500.0, 4.3e-10),
    _sawn("Post and Timber", "Northern Species", "No. 1", 9.0, 1.0, 6.7, 3.5, 5.3, 7000.0, 5000.0, 4.3e-10),
    _sawn("Post and Timber", "Northern Species", "No. 2", 3.9, 1.0, 4.1, 3.5, 2.5, 6000.0, 4000.0, 4.3e-10),
    # Table 9.19 — Glued-laminated timber
    _glulam("Douglas Fir-Larch", "24f-E", 30.6, 23.0, 1.5, 30.2, 7.0, 15.3, 20.4, 12800.0, 11200.0, 5.5e-10),
    _glulam("Douglas Fir-Larch", "24f-EX", 30.6, 30.6, 1.5, 30.2, 7.0, 15.3, 20.4, 12800.0, 11200.0, 5.5e-10),
    _glulam("Douglas Fir-Larch", "20f-E", 25.6, 19.2, 1.5, 30.2, 7.0, 15.3, 20.4, 12400.0, 10700.0, 5.5e-10),
    _glulam("Douglas Fir-Larch", "20f-EX", 25.6, 25.6, 1.5, 30.2, 7.0, 15.3, 20.4, 12400.0, 10700.0, 5.5e-10),
    _glulam("Douglas Fir-Larch", "18t-E", 24.3, 24.3, 1.5, 30.2, 7.0, 17.9, 23.0, 13800.0, 12000.0, 5.5e-10),
    _glulam("Douglas Fir-Larch", "16c-E", 14.0, 14.0, 1.5, 30.2, 7.0, 15.3, 20.4, 12400.0, 10700.0, 5.5e-10),
    _glulam("Spruce-Lodgepole Pine-Jack Pine", "20f-E", 25.6, 19.2, 1.3, 25.2, 5.8, 12.7, 17.0, 10300.0, 8960.0, 4.7e-10),
    _glulam("Spruce-Lodgepole Pine-Jack Pine", "20f-EX", 25.6, 25.6, 1.3, 25.2, 5.8, 12.7, 17.0, 10300.0, 8960.0, 4.7e-10),
    _glulam("Spruce-Lodgepole Pine-Jack Pine", "14t-E", 24.3, 24.3, 1.3, 25.4, 5.8, 13.4, 17.9, 10700.0, 9310.0, 4.7e-10),
    _glulam("Spruce-Lodgepole Pine-Jack Pine", "12c-E", 9.8, 9.8, 1.3, 25.2, 5.8, 12.7, 17.0, 9700.0, 8440.0, 4.7e-10),
    # Table 9.20 — Round wood piles (Red pine E05 typo '500' in print corrected to 5000)
    _pile("Douglas Fir and Western Larch", 20.1, 1.4, 18.7, 7.7, 13.6, 11000.0, 7000.0, 5.5e-10),
    _pile("Jack Pine", 18.1, 1.5, 15.6, 5.2, 11.6, 7000.0, 5000.0, 4.9e-10),
    _pile("Lodgepole and Ponderosa Pine", 14.2, 1.0, 13.2, 5.2, 9.7, 7000.0, 5000.0, 4.6e-10),
    _pile("Red Pine", 13.6, 1.2, 11.7, 5.2, 9.0, 7000.0, 5000.0, 4.5e-10),
)


def list_timber_presets() -> List[Tuple[str, TimberGradeSpec]]:
    """Return display labels and specs for all CSA S6-19 timber grades."""
    out: List[Tuple[str, TimberGradeSpec]] = []
    for sp in TIMBER_CATALOG:
        if sp.timber_type == "Sawn Lumber":
            lbl = f"Sawn ({sp.category}) — {sp.species} {sp.grade}"
        elif sp.timber_type == "Glulam":
            lbl = f"Glulam — {sp.species} {sp.grade}"
        else:
            lbl = f"Round Pile — {sp.species}"
        out.append((lbl, sp))
    return out


def lookup_timber_spec(timber_type: str, category: str, species: str,
                       grade: str) -> Optional[TimberGradeSpec]:
    """Find matching CSA S6-19 TimberGradeSpec or None."""
    for sp in TIMBER_CATALOG:
        if (sp.timber_type == timber_type and sp.category == category
                and sp.species == species and sp.grade == grade):
            return sp
    for sp in TIMBER_CATALOG:
        if sp.species == species and sp.grade == grade:
            return sp
    return None


def apply_timber_spec_to_material(m: Material, spec: TimberGradeSpec) -> None:
    """Populate *m* in base units (kN, mm, tonne) from a CSA S6-19 TimberGradeSpec."""
    m.category = "Timber"
    m.kind = "Timber"
    m.timber_type = spec.timber_type
    m.timber_category = spec.category
    m.timber_species = spec.species
    m.timber_grade = spec.grade
    m.E = spec.E50 * 1e-3
    m.E05 = spec.E05 * 1e-3
    m.nu = 0.30
    m.rho = spec.rho
    m.fb = spec.fb * 1e-3
    m.fb_neg = spec.fb_neg * 1e-3
    m.fv = spec.fv * 1e-3
    m.fc_par = spec.fc * 1e-3
    m.fcp = spec.fcp * 1e-3
    m.ft_par = spec.ft * 1e-3
    m.ftn = spec.ftn * 1e-3


# --------------------------------------------------------------------------- #
# CSA S6-19 Section 9 Factor Tables & Helpers
# --------------------------------------------------------------------------- #
def _interp_table(x: float, pts: Sequence[Tuple[float, float]]) -> float:
    if x <= pts[0][0]:
        return pts[0][1]
    if x >= pts[-1][0]:
        return pts[-1][1]
    for (x0, y0), (x1, y1) in zip(pts[:-1], pts[1:]):
        if x0 <= x <= x1:
            t = (x - x0) / max(x1 - x0, 1e-12)
            return y0 + t * (y1 - y0)
    return pts[-1][1]


def service_condition_factors(timber_type: str, service_cond: str,
                              least_dim_mm: float) -> Dict[str, float]:
    """CSA S6-19 Tables 9.2 & 9.3 service condition factors KS."""
    cond = (service_cond or "wet").lower()
    if cond == "dry":
        return {"KSb": 1.0, "KSv": 1.0, "KSc": 1.0, "KScp": 1.0, "KSt": 1.0, "KSE": 1.0}
    if timber_type == "Glulam":
        if cond in ("semi-wet", "semi_wet", "semiwet"):
            return {"KSb": 0.90, "KSv": 0.94, "KSc": 0.88, "KScp": 0.84, "KSt": 0.88, "KSE": 0.95}
        return {"KSb": 0.80, "KSv": 0.87, "KSc": 0.75, "KScp": 0.67, "KSt": 0.75, "KSE": 0.90}
    # Sawn lumber, piling, poles, SCL (Table 9.2)
    if least_dim_mm <= 89.0 + 1e-9:
        return {"KSb": 0.84, "KSv": 0.96, "KSc": 0.69, "KScp": 0.67, "KSt": 0.84, "KSE": 0.94}
    return {"KSb": 1.00, "KSv": 1.00, "KSc": 0.91, "KScp": 0.67, "KSt": 1.00, "KSE": 1.00}


def treatment_factors(timber_type: str, treatment: str, service_cond: str,
                      least_dim_mm: float) -> Tuple[float, float]:
    """Return (KT_strength, KT_E) per CSA S6-19 Cl. 9.5.9 Table 9.6."""
    tr = (treatment or "untreated").lower()
    if tr != "incised" or timber_type == "Glulam" or least_dim_mm > 89.0 + 1e-9:
        return 1.0, 1.0
    if (service_cond or "wet").lower() == "dry":
        return 0.75, 0.90
    return 0.85, 0.95


def load_sharing_factor(n_components: int, for_compression: bool = False,
                        comp_spacing_mm: float = 1000.0) -> float:
    """CSA S6-19 Cl. 9.5.6 & Table 9.4 load-sharing factor Km."""
    if for_compression:
        return 1.1 if (n_components >= 2 and comp_spacing_mm <= 600.0) else 1.0
    if n_components <= 1:
        return 1.0
    pts = [(1.0, 1.0), (2.0, 1.10), (3.0, 1.20), (4.0, 1.25), (5.0, 1.25),
           (6.0, 1.30), (10.0, 1.35), (15.0, 1.40), (20.0, 1.40)]
    return _interp_table(float(n_components), pts)


def sawn_size_factor_bv(b_mm: float, d_mm: float) -> float:
    """CSA S6-19 Table 9.7 size-effect factor KZb / KZv for sawn wood."""
    small = min(b_mm, d_mm)
    large = max(b_mm, d_mm)
    if small <= 64.0:
        pts = [(89.0, 1.7), (140.0, 1.4), (184.0, 1.2), (235.0, 1.1),
               (286.0, 1.0), (337.0, 0.9), (387.0, 0.8)]
    elif small < 114.0:
        pts = [(89.0, 1.7), (140.0, 1.5), (184.0, 1.3), (235.0, 1.2),
               (286.0, 1.1), (337.0, 1.0), (387.0, 0.9)]
    else:
        pts = [(140.0, 1.3), (184.0, 1.3), (235.0, 1.2),
               (286.0, 1.1), (337.0, 1.0), (387.0, 0.9)]
    # Table 9.7 uses nearest/stepwise or linear interpolation between standard widths
    return _interp_table(large, pts)


def glulam_size_factor_b(b_mm: float, d_mm: float, L_mm: float) -> float:
    """CSA S6-19 Cl. 9.6.2 KZbg = (130/b)^0.1 * (610/d)^0.1 * (9100/L)^0.1 <= 1.3."""
    val = ((130.0 / max(b_mm, 1.0)) ** 0.1
           * (610.0 / max(d_mm, 1.0)) ** 0.1
           * (9100.0 / max(L_mm, 1.0)) ** 0.1)
    return min(1.3, val)


def tension_size_factor(timber_type: str, category: str, d_mm: float,
                        net_section: bool = True) -> float:
    """CSA S6-19 Cl. 9.9 Table 9.13 KZt (dimension lumber at net section)."""
    if timber_type != "Sawn Lumber" or not net_section:
        return 1.0
    if category != "Joist and Plank":
        return 1.0
    pts = [(89.0, 1.50), (114.0, 1.40), (140.0, 1.30), (184.0, 1.20),
           (235.0, 1.10), (286.0, 1.00), (337.0, 0.90), (387.0, 0.80)]
    return _interp_table(d_mm, pts)


def bearing_length_factor(bearing_len_mm: float, near_end: bool,
                          M_ratio: float = 0.0) -> float:
    """CSA S6-19 Cl. 9.10 & Table 9.14 length of bearing factor KZcp."""
    if bearing_len_mm >= 150.0 or near_end or M_ratio > 0.4:
        return 1.0
    pts = [(15.0, 1.75), (25.0, 1.38), (40.0, 1.25), (50.0, 1.19),
           (75.0, 1.13), (100.0, 1.10), (150.0, 1.00)]
    return _interp_table(bearing_len_mm, pts)


def detect_kd_for_combo(project: Project, combo_name: str,
                        kd_mode: str = "auto", kd_fixed: float = 1.0) -> float:
    """CSA S6-19 Cl. 9.5.3 load-duration factor KD."""
    if kd_mode == "fixed":
        return float(kd_fixed)
    facs = opsgen._scenario_factors(project, combo_name)
    active_cases = [project.cases[cn] for cn, f in facs
                    if abs(f) > 1e-12 and cn in project.cases]
    if not active_cases:
        return 1.0
    has_short = any(
        c.kind in ("Wind", "Seismic")
        or any(k in c.name.upper() for k in ("WIND", "EQ", "SEIS", "W0", "W1", "W2", "W3"))
        for c in active_cases
    )
    if has_short:
        return 1.15
    only_perm = all(
        c.kind == "Dead" or any(k in c.name.upper() for k in ("DL", "DEAD", "EARTH", "SW", "SELF"))
        for c in active_cases
    )
    if only_perm:
        return 0.65
    return 1.0


# --------------------------------------------------------------------------- #
# Data structures
# --------------------------------------------------------------------------- #
@dataclass
class TimberDesignConfig:
    """User-configurable parameters for CSA S6-19 Section 9 timber checks."""
    combos: List[str] = field(default_factory=list)
    elements: Optional[List[int]] = None
    timber_only: bool = True
    use_material_props: bool = True
    # Fallback / override timber properties (MPa)
    timber_type: str = "Sawn Lumber"     # "Sawn Lumber" | "Glulam" | "SCL" | "Round Pile"
    timber_category: str = "Beam and Stringer"
    timber_species: str = "Douglas Fir-Larch"
    timber_grade: str = "No. 1"
    fb_mpa: float = 15.8
    fb_neg_mpa: float = 15.8
    fv_mpa: float = 1.5
    fc_mpa: float = 11.0
    fcp_mpa: float = 7.0
    ft_mpa: float = 7.0
    ftn_mpa: float = 7.0
    E50_mpa: float = 12000.0
    E05_mpa: float = 8000.0
    # Modification factors (Cl. 9.5)
    service_condition: str = "wet"       # "dry" | "semi-wet" | "wet"
    treatment: str = "untreated"         # "untreated" | "unincised" | "incised"
    kd_mode: str = "auto"                # "auto" | "fixed"
    kd_value: float = 1.0
    n_load_sharing: int = 1
    comp_spacing_mm: float = 1000.0
    # Resistance factors (Table 9.1)
    phi_b: float = 0.90
    phi_v: float = 0.90
    phi_c: float = 0.80
    phi_cp: float = 0.80
    phi_t: float = 0.90
    # Stability & effective length
    frame_type: str = "braced"           # "braced" | "unbraced"
    lateral_support: str = "auto_bay"    # "auto_bay" | "continuous" | "override"
    Lu_override_mm: Optional[float] = None
    length_mode: str = "auto_bay"        # "auto_bay" | "element" | "override"
    L_override_mm: Optional[float] = None
    ky_override: Optional[float] = None
    kz_override: Optional[float] = None
    net_area_ratio: float = 1.0
    # Bearing check parameters (Cl. 9.10)
    check_bearing: bool = True
    bearing_length_mm: float = 150.0     # length of bearing along grain, mm
    bearing_width_mm: float = 0.0        # 0 = use member width b
    bearing_angle_deg: float = 90.0      # 90 = perpendicular to grain (beam support)
    bearing_near_end: bool = True        # True if within 75 mm of member end


@dataclass
class TimberEndCheckDetail:
    end: str
    combo: str
    KD: float
    N_kN: float
    Vy_kN: float
    Vz_kN: float
    My_kNm: float
    Mz_kNm: float
    Vf_eff_kN: float
    Mc_y_kNm: float
    Mc_z_kNm: float
    delta_y: float
    delta_z: float
    axial_dc: float
    bending_dc: float
    interaction_dc: float
    shear_dc: float
    bearing_dc: float
    bearing_demand_kN: float
    bearing_Rr_kN: float
    max_dc: float
    mode: str
    governing_clause: str


@dataclass
class TimberElementResult:
    elem_tag: int
    section_tag: int
    section_name: str
    material_name: str
    elem_kind: str
    shape: str
    timber_type: str
    species_grade: str
    b_mm: float
    d_mm: float
    A_mm2: float
    Sy_mm3: float
    Sz_mm3: float
    L_elem_mm: float
    L_bay_mm: float
    bay_elements: List[int]
    Lu_mm: float
    Ky: float
    Kz: float
    Cc_y: float
    Cc_z: float
    Cc_max: float
    CB: float
    Ck: float
    KL_y: float
    KL_z: float
    KZb: float
    KZv: float
    KZc_y: float
    KZc_z: float
    KC_y: float
    KC_z: float
    KZt: float
    KZcp: float
    KS: Dict[str, float]
    KT: float
    KT_E: float
    Km_bend: float
    Km_comp: float
    # Resistances at governing KD
    KD_gov: float
    Tr_kN: float
    Pr_kN: float
    Pry_kN: float
    Prz_kN: float
    Mry_kNm: float
    Mrz_kNm: float
    Vry_kN: float
    Vrz_kN: float
    Rr_bearing_kN: float
    bearing_area_mm2: float
    bearing_angle_deg: float
    end_i: TimberEndCheckDetail
    end_j: TimberEndCheckDetail
    governing: TimberEndCheckDetail
    top_combos: List[TimberEndCheckDetail] = field(default_factory=list)
    slender_ok: bool = True
    status: str = "PASS"


@dataclass
class TimberDesignResults:
    config: TimberDesignConfig
    elements: Dict[int, TimberElementResult] = field(default_factory=dict)
    combos_checked: List[str] = field(default_factory=list)
    skipped_elements: Dict[int, str] = field(default_factory=dict)
    max_dc: float = 0.0
    max_dc_elem: Optional[int] = None
    pass_count: int = 0
    fail_count: int = 0
    solver_mode: str = "linear_superposition"


# --------------------------------------------------------------------------- #
# Core Section 9 Calculation Functions
# --------------------------------------------------------------------------- #
def _extract_timber_section_dims(sec: Section) -> Tuple[float, float, float, float, float, float, float, bool]:
    """Return (b, d, A, Iy, Iz, Sy, Sz, is_round)."""
    A = max(float(sec.A), 1e-6)
    Iy = max(float(sec.Iy), 1e-6)
    Iz = max(float(sec.Iz), 1e-6)
    if sec.shape == "Circle":
        D = max(float(sec.d), 1.0)
        Sy = Iy / (0.5 * D)
        Sz = Iz / (0.5 * D)
        return D, D, A, Iy, Iz, Sy, Sz, True
    if sec.shape == "Rectangle":
        b = max(float(sec.b), 1.0)
        h = max(float(sec.h), 1.0)
        Sy = Iy / (0.5 * h)
        Sz = Iz / (0.5 * b)
        return b, h, A, Iy, Iz, Sy, Sz, False
    # Generic fallback from A, Iy, Iz -> equivalent rectangle
    d = math.sqrt(12.0 * Iy / A)
    b = math.sqrt(12.0 * Iz / A)
    Sy = Iy / max(0.5 * d, 1e-6)
    Sz = Iz / max(0.5 * b, 1e-6)
    return b, d, A, Iy, Iz, Sy, Sz, False


def _lateral_stability_kl(
    b_mm: float,
    d_mm: float,
    Lu_mm: float,
    E50_mpa: float,
    KSE: float,
    KT_E: float,
    Fb_mpa: float,
    *,
    continuous: bool = False,
    is_cantilever: bool = False,
    is_round: bool = False,
) -> Tuple[float, float, float]:
    """Return (CB, Ck, KL) per CSA S6-19 Cl. 9.6.3 Tables 9.8 & 9.9."""
    if is_round or continuous or d_mm <= b_mm + 1e-9 or Lu_mm <= 1e-3:
        return 0.0, 50.0, 1.0
    # Table 9.8 conservative Le (1.92*lu general)
    Le = 1.92 * Lu_mm
    CB = math.sqrt(Le * d_mm / max(b_mm * b_mm, 1e-9))
    Ck = math.sqrt(0.97 * E50_mpa * KSE * KT_E / max(Fb_mpa, 1e-9))
    if CB <= 10.0:
        KL = 1.0
    elif CB < Ck:
        KL = max(0.0, 1.0 - (1.0 / 3.0) * (CB / max(Ck, 1e-9)) ** 4)
    elif CB <= 50.0:
        KL = (0.65 * E50_mpa * KSE * KT_E) / max(CB * CB * Fb_mpa, 1e-9)
    else:
        KL = 0.0
    return CB, Ck, max(0.0, min(1.0, KL))


def _glulam_integral_shear(
    elem: Element,
    raw_forces: Sequence[float],
    loads: Sequence[beamdiagram.LoadRecord],
    L_elem: float,
    comp: str = "Vz",
) -> float:
    """CSA S6-19 Cl. 9.7.3 glulam shear load Vf = 0.82 * [(1/L) * int |V(x)|^5 dx]^0.2."""
    if not raw_forces or len(raw_forces) < 12 or L_elem <= 1e-6:
        return 0.0
    qy = sum(r[1] for r in loads if r[0] == "uniform")
    qz = sum(r[2] for r in loads if r[0] == "uniform")
    points = [(r[1], r[2], r[3]) for r in loads if r[0] == "point"]
    n_pts = 40
    xs = [i / n_pts for i in range(n_pts + 1)]
    vs = [beamdiagram._station_value(comp, x, raw_forces, (qy, qz), points, L_elem) for x in xs]
    integ = 0.0
    for i in range(n_pts):
        dx = xs[i + 1] - xs[i]
        v0 = abs(vs[i]) ** 5
        v1 = abs(vs[i + 1]) ** 5
        integ += 0.5 * (v0 + v1) * dx
    return 0.82 * (integ ** 0.2)


def _eligible_timber_elements(project: Project, config: TimberDesignConfig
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
        if config.timber_only:
            is_timber = (
                mat.kind == "Timber"
                or mat.effective_category() == "Timber"
                or any(k in (mat.name or "").lower()
                       for k in ("timber", "wood", "glulam", "fir", "spruce", "pine", "hem", "cedar", "lumber"))
                or (3.0 <= mat.E <= 20.0)
            )
            if not is_timber:
                skipped[tag] = f"Non-timber material '{mat.name}' (kind={mat.kind}, E={mat.E:.2f} GPa)."
                continue
            if sec.A <= 10.0:
                skipped[tag] = f"Dummy/rigid section A = {sec.A:.3g} mm²."
                continue
        checked.append(tag)
    return checked, skipped


def run_csa_s6_19_timber_check(
    project: Project,
    config: TimberDesignConfig,
    static_cache: Optional[Dict[str, opsgen.StaticResults]] = None,
    progress: Optional[Callable[[int, int, str], None]] = None,
) -> TimberDesignResults:
    """Solve selected combinations and run CSA S6-19 Section 9 timber design checks."""
    errors, _warnings = opsgen.check_model(project)
    if errors:
        raise ValueError("Model check failed:\n• " + "\n• ".join(errors))

    combos = [c for c in config.combos if c in project.combos or c in project.cases]
    if not combos:
        raise ValueError("Select at least one load combination or case to check.")

    checked_tags, skipped = _eligible_timber_elements(project, config)
    if not checked_tags:
        raise ValueError("No eligible timber frame/truss elements found to check.")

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
    results_map: Dict[int, TimberElementResult] = {}

    for tag in checked_tags:
        e = project.elements[tag]
        sec = project.section_of(e)
        mat = project.material_of(e)

        use_mat = config.use_material_props and (mat.kind == "Timber")
        t_type = mat.timber_type if use_mat else config.timber_type
        t_cat = mat.timber_category if use_mat else config.timber_category
        t_sp = mat.timber_species if use_mat else config.timber_species
        t_gr = mat.timber_grade if use_mat else config.timber_grade
        fb_pos = (mat.fb * 1000.0) if (use_mat and mat.fb > 0) else config.fb_mpa
        fb_neg = (mat.fb_neg * 1000.0) if (use_mat and mat.fb_neg > 0) else config.fb_neg_mpa
        fv = (mat.fv * 1000.0) if (use_mat and mat.fv > 0) else config.fv_mpa
        fc = (mat.fc_par * 1000.0) if (use_mat and mat.fc_par > 0) else config.fc_mpa
        fcp = (mat.fcp * 1000.0) if (use_mat and mat.fcp > 0) else config.fcp_mpa
        ft_g = (mat.ft_par * 1000.0) if (use_mat and mat.ft_par > 0) else config.ft_mpa
        ft_n = (mat.ftn * 1000.0) if (use_mat and mat.ftn > 0) else config.ftn_mpa
        E50 = (mat.E * 1000.0) if (use_mat and mat.E > 0) else config.E50_mpa
        E05 = (mat.E05 * 1000.0) if (use_mat and mat.E05 > 0) else config.E05_mpa

        b_mm, d_mm, A_mm2, Iy, Iz, Sy, Sz, is_round = _extract_timber_section_dims(sec)
        least_dim = min(b_mm, d_mm)

        L_elem = max(project.element_length(e), 1.0)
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

        if config.lateral_support == "continuous":
            Lu_mm = 0.0
        elif config.lateral_support == "override" and config.Lu_override_mm and config.Lu_override_mm > 0:
            Lu_mm = float(config.Lu_override_mm)
        else:
            Lu_mm = L_bay

        KS = service_condition_factors(t_type, config.service_condition, least_dim)
        KT, KT_E = treatment_factors(t_type, config.treatment, config.service_condition, least_dim)
        Km_bend = load_sharing_factor(config.n_load_sharing, for_compression=False)
        Km_comp = load_sharing_factor(config.n_load_sharing, for_compression=True,
                                      comp_spacing_mm=config.comp_spacing_mm)

        # Volume Z in m^3 for glulam
        Z_m3 = max(A_mm2 * L_bay * 1e-9, 1e-6)

        # Size factors
        if t_type == "Glulam":
            KZb = glulam_size_factor_b(b_mm, d_mm, L_bay)
            KZv = Z_m3 ** (-0.18)
            KZc_y = min(1.0, 0.68 * (Z_m3 ** (-0.13)))
            KZc_z = KZc_y
        elif t_type == "Sawn Lumber":
            KZb = sawn_size_factor_bv(b_mm, d_mm)
            KZv = KZb
            # Cl. 9.8.2.2: KZc = 6.3*(d*L)^-0.13 <= 1.3 separately for width & depth
            KZc_y = min(1.3, 6.3 * ((d_mm * L_bay) ** (-0.13)))
            KZc_z = min(1.3, 6.3 * ((b_mm * L_bay) ** (-0.13)))
        else:
            KZb = 1.0
            KZv = 1.0
            KZc_y = 1.0
            KZc_z = 1.0

        KZt = tension_size_factor(t_type, t_cat, max(b_mm, d_mm),
                                  net_section=(config.net_area_ratio < 1.0))

        # Slenderness ratios (Cl. 9.8.3.3)
        if is_round:
            Cc_y = (Ky * L_bay) / max(0.866 * d_mm, 1e-6)
            Cc_z = (Kz * L_bay) / max(0.866 * b_mm, 1e-6)
        else:
            # Bending about local y (depth d): slenderness associated with depth d
            Cc_y = (Ky * L_bay) / max(d_mm, 1e-6)
            # Bending about local z (width b): slenderness associated with width b
            Cc_z = (Kz * L_bay) / max(b_mm, 1e-6)
        Cc_max = max(Cc_y, Cc_z)

        # Beam & stringer wide-face adjustment (Table 9.17 Note 6) for weak-axis bending
        wf_fb = 1.0
        wf_E = 1.0
        if t_type == "Sawn Lumber" and t_cat == "Beam and Stringer":
            if t_gr == "SS":
                wf_fb, wf_E = 0.88, 1.0
            else:
                wf_fb, wf_E = 0.77, 0.9

        # Bearing area (Cl. 9.10)
        brg_w = config.bearing_width_mm if config.bearing_width_mm > 0.0 else b_mm
        brg_l = max(config.bearing_length_mm, 1.0)
        A_bearing = brg_w * brg_l
        theta_rad = math.radians(max(0.0, min(90.0, config.bearing_angle_deg)))

        def _resistances_for_kd(KD: float) -> Dict[str, float]:
            Fb_pos = fb_pos * KD * KS["KSb"] * KT * Km_bend
            Fb_neg = fb_neg * KD * KS["KSb"] * KT * Km_bend
            Fb_z = (fb_pos * wf_fb) * KD * KS["KSb"] * KT * Km_bend
            Fv_eff = fv * KD * KS["KSv"] * KT * Km_bend
            Fc_eff = fc * KD * KS["KSc"] * KT * Km_comp
            Fc_brg = fc * KD * KS["KSc"] * KT
            Fcp_brg = fcp * KD * KS["KScp"] * KT
            Ft_g_eff = ft_g * KD * KS["KSt"] * KT * (Km_bend if config.net_area_ratio < 1.0 else 1.0)
            Ft_n_eff = ft_n * KD * KS["KSt"] * KT * Km_bend

            CB_y, Ck_y, KL_y = _lateral_stability_kl(
                b_mm, d_mm, Lu_mm, E50, KS["KSE"], KT_E, Fb_pos,
                continuous=(config.lateral_support == "continuous"),
                is_cantilever=is_cantilever, is_round=is_round,
            )
            CB_z, Ck_z, KL_z = _lateral_stability_kl(
                d_mm, b_mm, Lu_mm, E50 * wf_E, KS["KSE"], KT_E, Fb_z,
                continuous=(config.lateral_support == "continuous"),
                is_cantilever=is_cantilever, is_round=is_round,
            )

            if t_type == "Glulam":
                Mry_pos = min(config.phi_b * Fb_pos * Sy * KL_y,
                              config.phi_b * Fb_pos * Sy * KZb) * 1e-6
                Mry_neg = min(config.phi_b * Fb_neg * Sy * KL_y,
                              config.phi_b * Fb_neg * Sy * KZb) * 1e-6
                Mrz = min(config.phi_b * Fb_z * Sz * KL_z,
                          config.phi_b * Fb_z * Sz * KZb) * 1e-6
            else:
                Mry_pos = config.phi_b * Fb_pos * Sy * KL_y * KZb * 1e-6
                Mry_neg = config.phi_b * Fb_neg * Sy * KL_y * KZb * 1e-6
                Mrz = config.phi_b * Fb_z * Sz * KL_z * KZb * 1e-6

            # Shear (Cl. 9.7.1)
            shear_coeff = 0.75 if is_round else (2.0 / 3.0)
            Vr = config.phi_v * Fv_eff * shear_coeff * A_mm2 * KZv * 1e-3

            # Compression (Cl. 9.8.2)
            if t_type == "Glulam":
                cc_use = Cc_max
                KC_y = 1.0 / (1.0 + (Fc_eff * KZc_y * (cc_use ** 3))
                              / max(35.0 * E05 * KS["KSE"] * KT_E, 1e-9))
                KC_z = KC_y
            else:
                KC_y = 1.0 / (1.0 + (Fc_eff * KZc_y * (Cc_y ** 3))
                              / max(35.0 * E05 * KS["KSE"] * KT_E, 1e-9))
                KC_z = 1.0 / (1.0 + (Fc_eff * KZc_z * (Cc_z ** 3))
                              / max(35.0 * E05 * KS["KSE"] * KT_E, 1e-9))
            Pry = config.phi_c * Fc_eff * A_mm2 * KZc_y * KC_y * 1e-3
            Prz = config.phi_c * Fc_eff * A_mm2 * KZc_z * KC_z * 1e-3
            Pr = min(Pry, Prz)

            # Euler buckling Pcr (Cl. 9.8.6)
            Pcr_y = (KD * Km_comp * (math.pi ** 2) * E05 * KS["KSE"] * KT_E * Iy
                     / max((Ky * L_bay) ** 2, 1e-9)) * 1e-3
            Pcr_z = (KD * Km_comp * (math.pi ** 2) * E05 * KS["KSE"] * KT_E * Iz
                     / max((Kz * L_bay) ** 2, 1e-9)) * 1e-3

            # Tension (Cl. 9.9)
            An_mm2 = A_mm2 * max(min(config.net_area_ratio, 1.0), 0.1)
            if t_type == "Glulam":
                Tr = min(config.phi_t * Ft_g_eff * A_mm2,
                         config.phi_t * Ft_n_eff * An_mm2) * 1e-3
            else:
                Tr = config.phi_t * Ft_g_eff * An_mm2 * KZt * 1e-3

            return {
                "Mry_pos": Mry_pos, "Mry_neg": Mry_neg, "Mrz": Mrz,
                "Vr": Vr, "Pr": Pr, "Pry": Pry, "Prz": Prz,
                "Pcr_y": Pcr_y, "Pcr_z": Pcr_z, "Tr": Tr,
                "CB": max(CB_y, CB_z), "Ck": Ck_y, "KL_y": KL_y, "KL_z": KL_z,
                "KC_y": KC_y, "KC_z": KC_z,
                "Fc_brg": Fc_brg, "Fcp_brg": Fcp_brg,
            }

        all_station_checks: List[TimberEndCheckDetail] = []
        all_combo_bests: List[TimberEndCheckDetail] = []
        best_i: Optional[TimberEndCheckDetail] = None
        best_j: Optional[TimberEndCheckDetail] = None
        gov_res_dict = _resistances_for_kd(1.0)
        gov_kzcp = 1.0

        for cname in combos:
            KD = detect_kd_for_combo(project, cname, config.kd_mode, config.kd_value)
            rdict = _resistances_for_kd(KD)
            raw = combo_forces[cname].get(tag, [])
            fi, fj = _extract_end_forces(e.kind, raw)

            # Glulam integral shear (Cl. 9.7.3)
            if t_type == "Glulam":
                vf_z_glulam = _glulam_integral_shear(e, raw, combo_loads[cname].get(tag, []), L_elem, "Vz")
                vf_y_glulam = _glulam_integral_shear(e, raw, combo_loads[cname].get(tag, []), L_elem, "Vy")
            else:
                vf_z_glulam = vf_y_glulam = 0.0

            stations: List[Tuple[str, Tuple[float, ...], Tuple[float, ...]]] = [
                ("I", fi, fj),
                ("J", fj, fi),
            ]
            for st_lbl, f_st in _element_interior_stations(
                    e, raw, combo_loads[cname].get(tag, []), L_elem):
                stations.append((st_lbl, f_st, (0.0,) * 6))

            combo_best: Optional[TimberEndCheckDetail] = None
            for st_lbl, f_st, f_opp in stations:
                N, Vy, Vz, _Tx, My, Mz = f_st
                Mry_use = rdict["Mry_pos"] if My >= 0.0 else rdict["Mry_neg"]
                Mrz_use = rdict["Mrz"]

                # Shear check (Cl. 9.7)
                if t_type == "Glulam":
                    Vf_eff = max(vf_z_glulam, vf_y_glulam)
                else:
                    Vf_eff = math.hypot(Vy, Vz) if is_round else max(abs(Vz), abs(Vy))
                shear_dc = Vf_eff / max(rdict["Vr"], 1e-9)

                # Bearing check at member ends (Cl. 9.10)
                bearing_dc = 0.0
                brg_dem = 0.0
                brg_Rr = 0.0
                kzcp_st = 1.0
                if config.check_bearing and st_lbl in ("I", "J"):
                    m_rat = abs(My) / max(Mry_use, 1e-9)
                    kzcp_st = bearing_length_factor(
                        max(brg_l, brg_w), config.bearing_near_end, m_rat)
                    fc_kzc = rdict["Fc_brg"] * min(KZc_y, KZc_z)
                    fcp_kzcp = rdict["Fcp_brg"] * kzcp_st
                    denom = (fc_kzc * (math.sin(theta_rad) ** 2)
                             + fcp_kzcp * (math.cos(theta_rad) ** 2))
                    brg_Rr = (config.phi_cp * A_bearing * fc_kzc * fcp_kzcp
                              / max(denom, 1e-9)) * 1e-3
                    # Demand: perpendicular-to-grain bearing at support = shear reaction;
                    # if parallel (theta=0), axial compression; blend smoothly with angle
                    brg_dem = (math.hypot(Vy, Vz) * math.sin(theta_rad)
                               + max(-N, 0.0) * math.cos(theta_rad))
                    bearing_dc = brg_dem / max(brg_Rr, 1e-9)

                # Axial + Bending check (Cl. 9.6, 9.8, 9.9)
                delta_y = 1.0
                delta_z = 1.0
                Mc_y = abs(My)
                Mc_z = abs(Mz)
                if N < -1e-6:
                    Pf = -N
                    axial_dc = Pf / max(rdict["Pr"], 1e-9)
                    # Check if moment amplification applies (Cl. 9.8.4 & 9.8.6)
                    for axis_name in ("y", "z"):
                        m_here = abs(My) if axis_name == "y" else abs(Mz)
                        m_other = abs(f_opp[4]) if axis_name == "y" else abs(f_opp[5])
                        m_sign_same = ((My * f_opp[4] >= 0.0) if axis_name == "y"
                                       else (Mz * f_opp[5] >= 0.0))
                        m2 = max(m_here, m_other)
                        m1 = min(m_here, m_other)
                        ratio_m12 = (m1 / m2) if m2 > 1e-9 else 1.0
                        if not m_sign_same:
                            ratio_m12 = -ratio_m12
                        cc_ax = Cc_y if axis_name == "y" else Cc_z
                        dim_ax = d_mm if axis_name == "y" else b_mm
                        pcr_ax = rdict["Pcr_y"] if axis_name == "y" else rdict["Pcr_z"]
                        # Cl. 9.8.5.2 minimum eccentricity 0.05 * d
                        m_min_ecc = Pf * (0.05 * dim_ax) * 1e-3
                        m0 = max(m_here, m_min_ecc)
                        needs_amp = (
                            (config.frame_type == "unbraced" and cc_ax > 11.6)
                            or (config.frame_type == "braced" and cc_ax > 17.3 - 5.8 * ratio_m12)
                        )
                        if needs_amp:
                            cm = (max(0.4, 0.6 + 0.4 * ratio_m12)
                                  if config.frame_type == "braced" and st_lbl in ("I", "J")
                                  else 1.0)
                            denom = 1.0 - Pf / max(config.phi_c * pcr_ax, 1e-9)
                            if denom <= 1e-6:
                                delta = float("inf")
                                mc_val = float("inf")
                            else:
                                delta = max(1.0, cm / denom)
                                mc_val = max(delta * m0, m_here)
                        else:
                            delta = 1.0
                            mc_val = m_here
                        if axis_name == "y":
                            delta_y, Mc_y = delta, mc_val
                        else:
                            delta_z, Mc_z = delta, mc_val

                    if not (math.isfinite(Mc_y) and math.isfinite(Mc_z)):
                        interaction_dc = 999.99
                        bending_dc = 999.99
                        base_mode = "Buckling"
                        gov_cl = "Cl. 9.8.6 (P >= φPcr)"
                    else:
                        by = Mc_y / max(Mry_use, 1e-9)
                        bz = Mc_z / max(Mrz_use, 1e-9)
                        if by > 1e-9 and bz > 1e-9:
                            # Biaxial (Cl. 9.8.1)
                            interaction_dc = axial_dc + by + bz
                            bending_dc = by + bz
                            gov_cl = "Cl. 9.8.1 (Biaxial Compression + Bending)"
                        else:
                            # Uniaxial (Cl. 9.8.1): (P/Pr)^2 + Mc/Mr <= 1.0
                            interaction_dc = (axial_dc ** 2) + max(by, bz)
                            bending_dc = max(by, bz)
                            gov_cl = "Cl. 9.8.1 (Compression + Bending)"
                        base_mode = "Compression + Bending"
                elif N > 1e-6:
                    Tf = N
                    axial_dc = Tf / max(rdict["Tr"], 1e-9)
                    by = abs(My) / max(Mry_use, 1e-9)
                    bz = abs(Mz) / max(Mrz_use, 1e-9)
                    bending_dc = by + bz
                    interaction_dc = axial_dc + bending_dc
                    base_mode = "Tension + Bending"
                    gov_cl = "Cl. 9.9 / 9.6 (Tension + Bending)"
                else:
                    axial_dc = 0.0
                    by = abs(My) / max(Mry_use, 1e-9)
                    bz = abs(Mz) / max(Mrz_use, 1e-9)
                    bending_dc = by + bz
                    interaction_dc = bending_dc
                    base_mode = "Flexure"
                    gov_cl = "Cl. 9.6.1 (Flexure)"

                # Pick governing mode among interaction, shear, bearing
                candidates = [
                    (interaction_dc, base_mode, gov_cl),
                    (shear_dc, "Shear", "Cl. 9.7.1 (Shear)"),
                    (bearing_dc, "Bearing", "Cl. 9.10 (Bearing)"),
                ]
                max_dc, mode, clause = max(candidates, key=lambda item: item[0])

                det = TimberEndCheckDetail(
                    end=st_lbl, combo=cname, KD=KD, N_kN=N, Vy_kN=Vy, Vz_kN=Vz,
                    My_kNm=My, Mz_kNm=Mz, Vf_eff_kN=Vf_eff,
                    Mc_y_kNm=Mc_y if math.isfinite(Mc_y) else 999999.0,
                    Mc_z_kNm=Mc_z if math.isfinite(Mc_z) else 999999.0,
                    delta_y=delta_y, delta_z=delta_z,
                    axial_dc=axial_dc, bending_dc=bending_dc,
                    interaction_dc=interaction_dc, shear_dc=shear_dc,
                    bearing_dc=bearing_dc, bearing_demand_kN=brg_dem,
                    bearing_Rr_kN=brg_Rr, max_dc=max_dc,
                    mode=mode, governing_clause=clause,
                )
                all_station_checks.append(det)
                if st_lbl == "I" and (best_i is None or det.max_dc > best_i.max_dc):
                    best_i = det
                elif st_lbl == "J" and (best_j is None or det.max_dc > best_j.max_dc):
                    best_j = det
                if combo_best is None or det.max_dc > combo_best.max_dc:
                    combo_best = det
                    if combo_best.max_dc >= (all_combo_bests[0].max_dc if all_combo_bests else -1.0):
                        gov_res_dict = rdict
                        gov_kzcp = kzcp_st

            if combo_best is not None:
                all_combo_bests.append(combo_best)

        assert best_i is not None and best_j is not None
        all_station_checks.sort(key=lambda d: -d.max_dc)
        all_combo_bests.sort(key=lambda d: -d.max_dc)
        governing = all_station_checks[0]

        has_comp = any(d.N_kN < -1e-6 for d in all_station_checks)
        slender_ok = (Cc_max <= 50.0 if has_comp else True) and (gov_res_dict["CB"] <= 50.0)

        if governing.mode == "Buckling":
            status = "FAIL (Buckling)"
        elif governing.max_dc > 1.0:
            status = "FAIL"
        elif not slender_ok:
            status = "FAIL (Slenderness)"
        else:
            status = "PASS"

        # Bearing resistance at governing KD for summary table
        fc_kzc_g = gov_res_dict["Fc_brg"] * min(KZc_y, KZc_z)
        fcp_kzcp_g = gov_res_dict["Fcp_brg"] * gov_kzcp
        denom_g = (fc_kzc_g * (math.sin(theta_rad) ** 2)
                   + fcp_kzcp_g * (math.cos(theta_rad) ** 2))
        Rr_brg_gov = (config.phi_cp * A_bearing * fc_kzc_g * fcp_kzcp_g
                      / max(denom_g, 1e-9)) * 1e-3

        results_map[tag] = TimberElementResult(
            elem_tag=tag,
            section_tag=sec.tag,
            section_name=sec.name or f"Section {sec.tag}",
            material_name=mat.name or f"Material {mat.tag}",
            elem_kind=e.kind,
            shape=sec.shape,
            timber_type=t_type,
            species_grade=f"{t_sp} — {t_gr}",
            b_mm=b_mm, d_mm=d_mm, A_mm2=A_mm2, Sy_mm3=Sy, Sz_mm3=Sz,
            L_elem_mm=L_elem, L_bay_mm=L_bay, bay_elements=bay_elems,
            Lu_mm=Lu_mm, Ky=Ky, Kz=Kz,
            Cc_y=Cc_y, Cc_z=Cc_z, Cc_max=Cc_max,
            CB=gov_res_dict["CB"], Ck=gov_res_dict["Ck"],
            KL_y=gov_res_dict["KL_y"], KL_z=gov_res_dict["KL_z"],
            KZb=KZb, KZv=KZv, KZc_y=KZc_y, KZc_z=KZc_z,
            KC_y=gov_res_dict["KC_y"], KC_z=gov_res_dict["KC_z"],
            KZt=KZt, KZcp=gov_kzcp,
            KS=KS, KT=KT, KT_E=KT_E, Km_bend=Km_bend, Km_comp=Km_comp,
            KD_gov=governing.KD,
            Tr_kN=gov_res_dict["Tr"],
            Pr_kN=gov_res_dict["Pr"],
            Pry_kN=gov_res_dict["Pry"],
            Prz_kN=gov_res_dict["Prz"],
            Mry_kNm=gov_res_dict["Mry_pos"],
            Mrz_kNm=gov_res_dict["Mrz"],
            Vry_kN=gov_res_dict["Vr"],
            Vrz_kN=gov_res_dict["Vr"],
            Rr_bearing_kN=Rr_brg_gov,
            bearing_area_mm2=A_bearing,
            bearing_angle_deg=config.bearing_angle_deg,
            end_i=best_i, end_j=best_j, governing=governing,
            top_combos=all_combo_bests[:8],
            slender_ok=slender_ok, status=status,
        )

    max_elem = max(results_map, key=lambda t: results_map[t].governing.max_dc, default=None)
    max_dc = results_map[max_elem].governing.max_dc if max_elem is not None else 0.0
    pass_count = sum(1 for r in results_map.values() if r.status == "PASS")
    fail_count = len(results_map) - pass_count

    return TimberDesignResults(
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
def format_timber_report_html(r: TimberElementResult,
                              config: Optional[TimberDesignConfig] = None) -> str:
    """Return a formatted HTML CSA S6-19 Section 9 calculation report for one element."""
    g = r.governing
    badge_bg = "#16a34a" if r.status == "PASS" else "#dc2626"
    esc = html.escape

    def _row(k: str, v: str) -> str:
        return f"<tr><td class='k'>{esc(k)}</td><td class='v'>{v}</td></tr>"

    top_rows = []
    for idx, d in enumerate(r.top_combos, start=1):
        cls = " style='color:#dc2626;font-weight:600;'" if d.max_dc > 1.0 else ""
        top_rows.append(
            f"<tr><td>{idx}</td><td>{esc(d.combo)}</td><td>{d.end}</td>"
            f"<td class='num'>{d.KD:.2f}</td>"
            f"<td class='num'>{d.N_kN:.2f}</td>"
            f"<td class='num'>{d.My_kNm:.2f}</td>"
            f"<td class='num'>{d.Mz_kNm:.2f}</td>"
            f"<td class='num'>{d.Vf_eff_kN:.2f}</td>"
            f"<td class='num'>{d.axial_dc:.3f}</td>"
            f"<td class='num'>{d.bending_dc:.3f}</td>"
            f"<td class='num'>{d.shear_dc:.3f}</td>"
            f"<td class='num'>{d.bearing_dc:.3f}</td>"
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
  <h1>CSA S6-19 Section 9 Timber Design Report — Element {r.elem_tag} &nbsp; <span class="badge">{esc(r.status)} (D/C = {g.max_dc:.3f})</span></h1>
  <div class="sub">Section: <b>{esc(r.section_name)}</b> ({esc(r.shape)}, {r.b_mm:.0f} × {r.d_mm:.0f} mm) &nbsp;|&nbsp; Material: <b>{esc(r.material_name)}</b> ({esc(r.timber_type)}: {esc(r.species_grade)}) &nbsp;|&nbsp; Governing: <b>{esc(g.combo)}</b> ({esc(g.end)}, {esc(g.governing_clause)})</div>

  <h2>1. Geometry &amp; Modification Factors (CSA S6-19 Cl. 9.5)</h2>
  <table>
    {_row("Section Dimensions b × d", f"{r.b_mm:.1f} × {r.d_mm:.1f} mm  (A = {r.A_mm2:,.1f} mm², Sy = {r.Sy_mm3:,.0f} mm³, Sz = {r.Sz_mm3:,.0f} mm³)")}
    {_row("Unbraced Bay Length L / Lu", f"L_bay = {r.L_bay_mm:.1f} mm, Lu = {r.Lu_mm:.1f} mm  (Ky = {r.Ky:.2f}, Kz = {r.Kz:.2f})")}
    {_row("Load Duration Factor KD (Cl. 9.5.3)", f"{r.KD_gov:.2f} (governing combo)")}
    {_row("Service Condition KS (Tables 9.2–9.3)", f"KSb={r.KS['KSb']:.2f}, KSv={r.KS['KSv']:.2f}, KSc={r.KS['KSc']:.2f}, KScp={r.KS['KScp']:.2f}, KSt={r.KS['KSt']:.2f}, KSE={r.KS['KSE']:.2f}")}
    {_row("Treatment & Load-Sharing (Cl. 9.5.6, 9.5.9)", f"KT={r.KT:.2f}, KT,E={r.KT_E:.2f}, Km(flex/shear)={r.Km_bend:.2f}, Km(comp)={r.Km_comp:.2f}")}
    {_row("Size Factors (Cl. 9.6.2, 9.7.2, 9.8.2, 9.9)", f"KZb={r.KZb:.3f}, KZv={r.KZv:.3f}, KZc(y/z)={r.KZc_y:.3f}/{r.KZc_z:.3f}, KZt={r.KZt:.3f}, KZcp={r.KZcp:.3f}")}
    {_row("Slenderness & Stability (Cl. 9.6.3, 9.8.3)", f"Cc(y/z/max)={r.Cc_y:.2f}/{r.Cc_z:.2f}/{r.Cc_max:.2f} (≤50), CB={r.CB:.2f} (≤50), Ck={r.Ck:.2f}, KL={r.KL_y:.3f}, KC(y/z)={r.KC_y:.3f}/{r.KC_z:.3f}")}
  </table>

  <h2>2. Factored Resistances at Governing KD = {r.KD_gov:.2f} (CSA S6-19 Cl. 9.6–9.10)</h2>
  <table>
    {_row("Factored Flexural Resistance Mry / Mrz (Cl. 9.6.1)", f"{r.Mry_kNm:,.2f} / {r.Mrz_kNm:,.2f} kN·m")}
    {_row("Factored Shear Resistance Vr (Cl. 9.7.1)", f"{r.Vrz_kN:,.2f} kN")}
    {_row("Factored Compression Resistance Pr (Cl. 9.8.2)", f"{r.Pr_kN:,.2f} kN  (Pry={r.Pry_kN:,.2f}, Prz={r.Prz_kN:,.2f} kN)")}
    {_row("Factored Tension Resistance Tr (Cl. 9.9)", f"{r.Tr_kN:,.2f} kN")}
    {_row("Factored Bearing Resistance Rr (Cl. 9.10)", f"{r.Rr_bearing_kN:,.2f} kN  (Ab = {r.bearing_area_mm2:,.0f} mm², θ = {r.bearing_angle_deg:.1f}°)")}
  </table>

  <h2>3. Governing Check ({esc(g.end)} — {esc(g.combo)})</h2>
  <div class="eq">
    Governing Clause: <b>{esc(g.governing_clause)}</b><br>
    Factored Demands: N = {g.N_kN:.2f} kN, My = {g.My_kNm:.2f} kN·m (Mc,y = {g.Mc_y_kNm:.2f}, δy = {g.delta_y:.3f}), Mz = {g.Mz_kNm:.2f} kN·m (Mc,z = {g.Mc_z_kNm:.2f}, δz = {g.delta_z:.3f}), Vf = {g.Vf_eff_kN:.2f} kN<br>
    Axial D/C = {g.axial_dc:.4f} &nbsp;|&nbsp; Bending D/C = {g.bending_dc:.4f} &nbsp;|&nbsp; Combined Axial+Bending D/C = <b>{g.interaction_dc:.4f}</b><br>
    Shear D/C = {g.Vf_eff_kN:.2f} / {r.Vrz_kN:.2f} = <b>{g.shear_dc:.4f}</b><br>
    Bearing D/C = {g.bearing_demand_kN:.2f} / {max(g.bearing_Rr_kN, r.Rr_bearing_kN):.2f} = <b>{g.bearing_dc:.4f}</b><br>
    Governing D/C = <b>{g.max_dc:.4f}</b> &rarr; <b>{esc(r.status)}</b>
  </div>

  <h2>4. Top Governing Load Combinations</h2>
  <table>
    <tr><th>#</th><th>Combination</th><th>End</th><th>KD</th><th>N (kN)</th><th>My (kN·m)</th><th>Mz (kN·m)</th><th>Vf (kN)</th><th>Axial</th><th>Bend</th><th>Shear</th><th>Bearing</th><th>Max D/C</th></tr>
    {"".join(top_rows)}
  </table>
</body>
</html>"""
