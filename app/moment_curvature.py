"""Moment-curvature analysis of reinforced-concrete sections.

Ported from the Moment Curvature Pro solver.  The strain-plane integration
uses Mander confined/unconfined concrete and a Park steel envelope.  Results
are returned in the application's base units (kN, mm, rad) together with an
idealised trilinear moment-rotation backbone that can be stored as a spring
hinge definition.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np

Point = Tuple[float, float]


# --------------------------------------------------------------------------- #
# Material envelopes
# --------------------------------------------------------------------------- #
def mander_confined(strain: float, fc: float, fcc: float, ecc: float,
                    ec: float, ecu: float) -> float:
    eps = abs(strain)
    spall_end = ecu + 0.005
    if eps > spall_end:
        return 0.0
    e_sec = fcc / ecc
    r = ec / max(ec - e_sec, 1e-12)
    x = eps / ecc
    stress = fcc * x * r / max(r - 1.0 + x ** r, 1e-12)
    if eps > ecu:
        stress *= (spall_end - eps) / max(spall_end - ecu, 1e-12)
    return -stress


def mander_unconfined(strain: float, fc: float) -> float:
    eps = abs(strain)
    eco = 0.002
    spall_start = 0.0035
    spall_end = 0.005
    if eps > spall_end:
        return 0.0
    ec = 5000.0 * math.sqrt(max(fc, 0.0))
    e_sec = fc / eco
    r = ec / max(ec - e_sec, 1e-12)
    x = eps / eco
    stress = fc * x * r / max(r - 1.0 + x ** r, 1e-12)
    if eps > spall_start:
        stress *= (spall_end - eps) / (spall_end - spall_start)
    return -stress


def park_steel(strain: float, fy: float) -> float:
    es = 200000.0
    ey = fy / es
    eps = abs(strain)
    sign = 1.0 if strain >= 0 else -1.0
    if eps <= ey:
        return sign * eps * es
    esh = 0.015
    esu = 0.14
    fu = 1.35 * fy
    if eps <= esh:
        return sign * fy
    if eps >= esu:
        return sign * fu
    ratio = (esu - eps) / (esu - esh)
    return sign * (fu - (fu - fy) * ratio ** 2)


def _integrate(func, start: float, end: float, steps: int = 100) -> float:
    dx = (end - start) / steps
    area = 0.0
    for i in range(steps):
        area += 0.5 * (abs(func(start + i * dx))
                       + abs(func(start + (i + 1) * dx))) * dx
    return area


# --------------------------------------------------------------------------- #
# Inputs and results
# --------------------------------------------------------------------------- #
@dataclass
class MomentCurvatureInput:
    section: str = "rectangular"       # rectangular | circular
    B: float = 400.0                   # mm
    H: float = 600.0                   # mm
    D: float = 600.0                   # mm
    cover: float = 40.0                # mm
    nx: int = 4
    ny: int = 4
    n_bars: int = 12
    db: float = 25.0                   # mm
    dbt: float = 10.0                  # mm
    s: float = 100.0                   # mm
    fc: float = 30.0                   # MPa
    fy: float = 420.0                  # MPa
    P: float = 0.0                     # kN, positive compression
    L: float = 4000.0                  # mm
    Lp_mm: float = 0.0                 # mm, 0 = calculate

    def validate(self) -> Optional[str]:
        if self.fc <= 0 or self.fy <= 0:
            return "Concrete and steel strengths must be positive."
        if self.L <= 0:
            return "Member length must be positive."
        if self.cover <= 0 or self.db <= 0 or self.dbt <= 0 or self.s <= 0:
            return "Cover, bar diameter, tie diameter and spacing must be positive."
        if self.section == "circular":
            if self.D <= 0:
                return "Diameter must be positive."
            if self.n_bars < 4:
                return "At least 4 bars are required for a circular section."
            if self.D < 2 * self.cover:
                return "The reinforcement cage must be inside the section."
        else:
            if self.B <= 0 or self.H <= 0:
                return "Section dimensions must be positive."
            if self.nx < 2 or self.ny < 2:
                return "At least 2 bars per side are required."
            if self.B < 2 * self.cover or self.H < 2 * self.cover:
                return "The reinforcement cage must be inside the section."
        return None


@dataclass
class SectionGeometry:
    bar_coords: List[dict]
    concrete_cells: List[dict]
    Ag: float
    Ast: float
    depth_total: float
    width_total: float
    x_pc: float
    y_pc: float
    cell_x: np.ndarray = field(default_factory=lambda: np.zeros(0))
    cell_y: np.ndarray = field(default_factory=lambda: np.zeros(0))
    cell_area: np.ndarray = field(default_factory=lambda: np.zeros(0))
    cell_core: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=bool))
    bar_x: np.ndarray = field(default_factory=lambda: np.zeros(0))
    bar_y: np.ndarray = field(default_factory=lambda: np.zeros(0))
    bar_area: np.ndarray = field(default_factory=lambda: np.zeros(0))
    bar_core: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=bool))


@dataclass
class MomentCurve:
    curvatures: List[float] = field(default_factory=list)      # 1/m
    moments: List[float] = field(default_factory=list)         # kN m
    steel_strain: List[float] = field(default_factory=list)    # %
    concrete_strain: List[float] = field(default_factory=list)  # %
    rotations: List[float] = field(default_factory=list)       # rad
    converged: int = 0
    total: int = 0
    backbone: List[Point] = field(default_factory=list)        # (rad, kN mm)
    yield_moment: float = 0.0                                  # kN mm
    peak_moment: float = 0.0
    ultimate_moment: float = 0.0
    yield_rotation: float = 0.0
    peak_rotation: float = 0.0
    ultimate_rotation: float = 0.0
    initial_stiffness: float = 0.0                             # kN mm/rad
    post_yield_ratio: float = 0.0
    ductility: float = 0.0


@dataclass
class MomentCurvatureResult:
    inputs: MomentCurvatureInput
    geometry: SectionGeometry
    confinement: dict
    Lp_mm: float
    strong: MomentCurve
    weak: Optional[MomentCurve]
    warnings: List[str] = field(default_factory=list)

    @property
    def Ag(self) -> float:
        return self.geometry.Ag

    @property
    def Ast(self) -> float:
        return self.geometry.Ast

    @property
    def reinforcement_ratio(self) -> float:
        return self.geometry.Ast / max(self.geometry.Ag, 1e-12)


# --------------------------------------------------------------------------- #
# Section integration
# --------------------------------------------------------------------------- #
def analytical_dmax(inputs: MomentCurvatureInput, theta: float) -> float:
    if inputs.section == "circular":
        return inputs.D / 2.0
    return (inputs.B / 2.0) * abs(math.cos(theta)) + (inputs.H / 2.0) * abs(math.sin(theta))


def build_geometry(inputs: MomentCurvatureInput) -> SectionGeometry:
    bar_area = math.pi * (inputs.db / 2.0) ** 2
    bars: List[dict] = []
    if inputs.section == "circular":
        depth = width = inputs.D
        ag = math.pi * (inputs.D / 2.0) ** 2
        core_r = (inputs.D - 2.0 * inputs.cover - inputs.dbt) / 2.0
        ds = inputs.D - 2.0 * inputs.cover - inputs.dbt
        r_rebar = (ds - inputs.dbt - inputs.db) / 2.0
        step = 2.0 * math.pi / inputs.n_bars
        for i in range(inputs.n_bars):
            theta = i * step
            x = r_rebar * math.cos(theta)
            y = r_rebar * math.sin(theta)
            bars.append({"x": x, "y": y, "As": bar_area,
                         "in_core": math.hypot(x, y) <= core_r})
    else:
        depth, width = inputs.H, inputs.B
        ag = inputs.B * inputs.H
        x_lim = inputs.B / 2.0 - inputs.cover - inputs.dbt - inputs.db / 2.0
        y_lim = inputs.H / 2.0 - inputs.cover - inputs.dbt - inputs.db / 2.0
        core_w = inputs.B - 2.0 * inputs.cover - inputs.dbt
        core_h = inputs.H - 2.0 * inputs.cover - inputs.dbt

        def add(x: float, y: float) -> None:
            bars.append({"x": x, "y": y, "As": bar_area,
                         "in_core": abs(x) <= core_w / 2.0 and abs(y) <= core_h / 2.0})

        if inputs.nx > 1:
            dx = 2.0 * x_lim / (inputs.nx - 1)
            for i in range(inputs.nx):
                add(-x_lim + i * dx, y_lim)
                add(-x_lim + i * dx, -y_lim)
        if inputs.ny > 2:
            dy = 2.0 * y_lim / (inputs.ny - 1)
            for j in range(1, inputs.ny - 1):
                add(-x_lim, -y_lim + j * dy)
                add(x_lim, -y_lim + j * dy)

    grid = 80
    dx = width / grid
    dy = depth / grid
    d_area = dx * dy
    cells: List[dict] = []
    core_r = (inputs.D - 2.0 * inputs.cover - inputs.dbt) / 2.0 if inputs.section == "circular" else 0.0
    core_w = inputs.B - 2.0 * inputs.cover - inputs.dbt
    core_h = inputs.H - 2.0 * inputs.cover - inputs.dbt
    for i in range(grid):
        for j in range(grid):
            x = -width / 2.0 + (i + 0.5) * dx
            y = -depth / 2.0 + (j + 0.5) * dy
            if inputs.section == "circular":
                if math.hypot(x, y) <= inputs.D / 2.0:
                    cells.append({"x": x, "y": y, "area": d_area,
                                  "in_core": math.hypot(x, y) <= core_r})
            else:
                cells.append({"x": x, "y": y, "area": d_area,
                              "in_core": abs(x) <= core_w / 2.0
                              and abs(y) <= core_h / 2.0})

    alpha1 = max(0.67, 0.85 - 0.0015 * inputs.fc)
    total_p = total_mx = total_my = 0.0
    for cell in cells:
        p = alpha1 * inputs.fc * cell["area"]
        total_p += p
        total_mx += p * cell["y"]
        total_my += p * cell["x"]
    for bar in bars:
        p = inputs.fy * bar_area
        total_p += p
        total_mx += p * bar["y"]
        total_my += p * bar["x"]
        p_disp = alpha1 * inputs.fc * bar_area
        total_p -= p_disp
        total_mx -= p_disp * bar["y"]
        total_my -= p_disp * bar["x"]
    x_pc = total_my / total_p if total_p > 0 else 0.0
    y_pc = total_mx / total_p if total_p > 0 else 0.0
    return SectionGeometry(
        bars, cells, ag, len(bars) * bar_area, depth, width, x_pc, y_pc,
        cell_x=np.asarray([c["x"] for c in cells], dtype=float),
        cell_y=np.asarray([c["y"] for c in cells], dtype=float),
        cell_area=np.asarray([c["area"] for c in cells], dtype=float),
        cell_core=np.asarray([c["in_core"] for c in cells], dtype=bool),
        bar_x=np.asarray([b["x"] for b in bars], dtype=float),
        bar_y=np.asarray([b["y"] for b in bars], dtype=float),
        bar_area=np.full(len(bars), bar_area, dtype=float),
        bar_core=np.asarray([b["in_core"] for b in bars], dtype=bool))


def _mander_confined_vec(strain: np.ndarray, fc: float, fcc: float,
                         ecc: float, ec: float, ecu: float) -> np.ndarray:
    eps = np.abs(strain)
    spall_end = ecu + 0.005
    e_sec = fcc / ecc
    r = ec / max(ec - e_sec, 1e-12)
    x = eps / ecc
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        stress = fcc * x * r / np.maximum(r - 1.0 + x ** r, 1e-12)
    stress = np.where(eps > ecu,
                      stress * (spall_end - eps) / max(spall_end - ecu, 1e-12),
                      stress)
    return np.where(eps > spall_end, 0.0, -stress)


def _mander_unconfined_vec(strain: np.ndarray, fc: float) -> np.ndarray:
    eps = np.abs(strain)
    eco = 0.002
    spall_start = 0.0035
    spall_end = 0.005
    ec = 5000.0 * math.sqrt(max(fc, 0.0))
    e_sec = fc / eco
    r = ec / max(ec - e_sec, 1e-12)
    x = eps / eco
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        stress = fc * x * r / np.maximum(r - 1.0 + x ** r, 1e-12)
    stress = np.where(eps > spall_start,
                      stress * (spall_end - eps) / (spall_end - spall_start),
                      stress)
    return np.where(eps > spall_end, 0.0, -stress)


def _park_steel_vec(strain: np.ndarray, fy: float) -> np.ndarray:
    es = 200000.0
    ey = fy / es
    eps = np.abs(strain)
    sign = np.where(strain >= 0.0, 1.0, -1.0)
    esh = 0.015
    esu = 0.14
    fu = 1.35 * fy
    elastic = sign * eps * es
    plateau = sign * fy
    ratio = (esu - eps) / (esu - esh)
    hardening = sign * (fu - (fu - fy) * ratio ** 2)
    return np.where(eps <= ey, elastic,
                    np.where(eps <= esh, plateau,
                             np.where(eps >= esu, sign * fu, hardening)))


def section_forces(geometry: SectionGeometry, inputs: MomentCurvatureInput,
                   fcc: float, ecc: float, ecu: float, eps_top: float,
                   eps_bot: float, theta: float, d_max: float,
                   ignore_fracture: bool = False) -> dict:
    fc, fy = inputs.fc, inputs.fy
    ec = 5000.0 * math.sqrt(max(fc, 0.0))
    cos_t, sin_t = math.cos(theta), math.sin(theta)
    scale = (eps_top - eps_bot) / (2.0 * d_max)
    strain_c = eps_bot + scale * (geometry.cell_x * cos_t
                                  + geometry.cell_y * sin_t + d_max)
    mask = strain_c < 0
    p_total = mx = my = 0.0
    max_c = max_core_c = 0.0
    if np.any(mask):
        stress = np.zeros_like(strain_c)
        core_mask = mask & geometry.cell_core
        unc_mask = mask & ~geometry.cell_core
        if np.any(core_mask):
            stress[core_mask] = _mander_confined_vec(
                strain_c[core_mask], fc, fcc, ecc, ec, ecu)
        if np.any(unc_mask):
            stress[unc_mask] = _mander_unconfined_vec(
                strain_c[unc_mask], fc)
        force = stress * geometry.cell_area
        p_total = float(np.sum(force))
        mx = float(-np.sum(force * (geometry.cell_y - geometry.y_pc)))
        my = float(-np.sum(force * (geometry.cell_x - geometry.x_pc)))
        max_c = float(np.max(-strain_c[mask]))
        core_mask = mask & geometry.cell_core
        if np.any(core_mask):
            max_core_c = float(np.max(-strain_c[core_mask]))

    strain_b = eps_bot + scale * (geometry.bar_x * cos_t
                                  + geometry.bar_y * sin_t + d_max)
    stress_b = _park_steel_vec(strain_b, fy)
    if ignore_fracture:
        stress_b = np.where(np.abs(strain_b) > 0.14,
                            np.where(strain_b > 0, 1.35 * fy, -1.35 * fy),
                            stress_b)
    force_b = stress_b * geometry.bar_area
    p_total += float(np.sum(force_b))
    mx += float(-np.sum(force_b * (geometry.bar_y - geometry.y_pc)))
    my += float(-np.sum(force_b * (geometry.bar_x - geometry.x_pc)))
    tension = strain_b > 0
    max_t = float(np.max(strain_b[tension])) if np.any(tension) else 0.0
    comp = strain_b < 0
    if np.any(comp):
        conc = np.zeros_like(strain_b)
        core_mask = comp & geometry.bar_core
        unc_mask = comp & ~geometry.bar_core
        if np.any(core_mask):
            conc[core_mask] = _mander_confined_vec(
                strain_b[core_mask], fc, fcc, ecc, ec, ecu)
        if np.any(unc_mask):
            conc[unc_mask] = _mander_unconfined_vec(strain_b[unc_mask], fc)
        displaced = conc * geometry.bar_area
        p_total -= float(np.sum(displaced))
        mx += float(np.sum(displaced * (geometry.bar_y - geometry.y_pc)))
        my += float(np.sum(displaced * (geometry.bar_x - geometry.x_pc)))
    return {"P": p_total, "Mx": mx, "My": my,
            "max_t": max_t, "max_c": max_c, "max_core_c": max_core_c}


def ultimate_strain(inputs: MomentCurvatureInput, pcc: float, ps: float,
                    f_lp: float) -> dict:
    fc, fy = inputs.fc, inputs.fy
    ec = 5000.0 * math.sqrt(max(fc, 0.0))
    fcc = fc * (2.254 * math.sqrt(max(0.0, 1.0 + 7.94 * f_lp / fc))
                - 2.0 * f_lp / fc - 1.254)
    eco = 0.002059
    ecc = eco * (1.0 + 5.0 * (fcc / fc - 1.0))
    confined = lambda strain: mander_confined(-strain, fc, fcc, ecc, ec, 1.0)
    steel = lambda strain: park_steel(strain, fy)
    lo, hi = 0.01, 0.15
    final = 0.03
    energies: dict = {}
    for _ in range(50):
        trial = (lo + hi) / 2.0
        u_sh = 110.0 * ps
        u_cc = _integrate(confined, 0.0, trial, 100)
        u_sl = _integrate(steel, 0.0, trial, 100) * pcc
        u_co = 0.017 * math.sqrt(max(fc, 0.0))
        balance = u_sh - (u_cc + u_sl - u_co)
        energies = {"Ush": u_sh, "Ucc": u_cc, "Usl": u_sl, "Uco": u_co,
                    "Balance": balance}
        final = trial
        if abs(balance) < 1e-6:
            break
        if balance > 0:
            lo = trial
        else:
            hi = trial
    return {"ecu": final, "fcc": fcc, "ecc": ecc, "energies": energies}


def analyze_curve(inputs: MomentCurvatureInput, geometry: SectionGeometry,
                  confinement: dict, axis: str = "strong") -> MomentCurve:
    target_f = -inputs.P * 1000.0
    theta = math.pi / 2.0 if axis == "strong" else 0.0
    d_max = analytical_dmax(inputs, theta)
    points = 300
    max_curv = (confinement["ecu"] * 1.5) / (0.15 * geometry.depth_total)
    curve = MomentCurve(total=points + 1)
    for i in range(points + 1):
        curv = max_curv * (i / points) ** 1.5
        lo, hi = -0.05, 0.05
        eps_center = 0.0
        final = None
        converged = False
        for _ in range(60):
            eps_top = eps_center - curv * d_max
            eps_bot = eps_center + curv * d_max
            forces = section_forces(geometry, inputs, confinement["fcc"],
                                    confinement["ecc"], confinement["ecu"],
                                    eps_top, eps_bot, theta, d_max)
            diff = forces["P"] - target_f
            tol = 1e-6 * max(1.0, abs(target_f), inputs.fc * geometry.Ag)
            if abs(diff) < tol or (hi - lo) < 1e-12:
                converged = True
                final = forces
                break
            if diff > 0:
                hi = eps_center
                eps_center = (eps_center + lo) / 2.0
            else:
                lo = eps_center
                eps_center = (eps_center + hi) / 2.0
        if converged or i == 0:
            if final is None:
                final = section_forces(
                    geometry, inputs, confinement["fcc"], confinement["ecc"],
                    confinement["ecu"], eps_center - curv * d_max,
                    eps_center + curv * d_max, theta, d_max)
            curve.curvatures.append(curv * 1000.0)       # 1/m
            curve.moments.append((final["Mx"] if axis == "strong"
                                  else final["My"]) / 1e6)  # kN m
            curve.steel_strain.append(final["max_t"] * 100.0)
            curve.concrete_strain.append(final["max_c"] * 100.0)
            curve.converged += 1
            if i > 0 and (final["max_core_c"] > confinement["ecu"]
                          or final["max_t"] > 0.09):
                break
    _rotations(curve, inputs)
    return curve


def _rotations(curve: MomentCurve, inputs: MomentCurvatureInput) -> None:
    ey = inputs.fy / 200000.0
    phi_y = 0.0
    for i, strain in enumerate(curve.steel_strain):
        if strain / 100.0 >= ey:
            phi_y = curve.curvatures[i] / 1000.0
            break
    if phi_y == 0.0 and curve.curvatures:
        phi_y = curve.curvatures[-1] / 1000.0
    lp = inputs.Lp_mm or max(0.08 * inputs.L + 0.022 * inputs.fy * inputs.db,
                             0.044 * inputs.fy * inputs.db)
    rotations = []
    for phi_m in curve.curvatures:
        phi = phi_m / 1000.0
        if phi <= phi_y:
            rotations.append(phi * inputs.L / 3.0)
        else:
            rotations.append(phi_y * inputs.L / 3.0 + (phi - phi_y) * lp)
    curve.rotations = rotations


def _idealise(curve: MomentCurve, inputs: MomentCurvatureInput) -> None:
    if not curve.moments:
        return
    moments = curve.moments
    peak_index = max(range(len(moments)), key=lambda i: moments[i])
    yield_index = 0
    ey = inputs.fy / 200000.0
    for i, strain in enumerate(curve.steel_strain):
        if strain / 100.0 >= ey:
            yield_index = i
            break
    else:
        target = 0.75 * moments[peak_index]
        yield_index = next((i for i, m in enumerate(moments) if m >= target),
                           peak_index)
    if yield_index > peak_index:
        yield_index = peak_index
    ultimate_index = len(moments) - 1
    while ultimate_index > peak_index and moments[ultimate_index] <= 0:
        ultimate_index -= 1

    def safe_rotation(index: int) -> float:
        if not curve.rotations:
            return 0.0
        index = max(0, min(index, len(curve.rotations) - 1))
        return max(0.0, curve.rotations[index])

    my = max(0.0, moments[yield_index])
    mp = max(my, moments[peak_index])
    mu = max(0.0, moments[ultimate_index])
    ty = safe_rotation(yield_index)
    tp = safe_rotation(peak_index)
    tu = safe_rotation(ultimate_index)
    if ty <= 0.0:
        ty = max(curve.curvatures[yield_index] / 1000.0 * inputs.L / 3.0, 1e-9)
    if tp <= ty:
        tp = ty * 1.05
    if tu <= tp:
        tu = tp * 1.05
    if mu <= 0.0:
        mu = my
    curve.backbone = [(0.0, 0.0), (ty, my * 1000.0),
                      (tp, mp * 1000.0), (tu, mu * 1000.0)]
    curve.yield_moment = my * 1000.0
    curve.peak_moment = mp * 1000.0
    curve.ultimate_moment = mu * 1000.0
    curve.yield_rotation = ty
    curve.peak_rotation = tp
    curve.ultimate_rotation = tu
    curve.initial_stiffness = my * 1000.0 / max(ty, 1e-12)
    denominator = (mp - my)
    if denominator > 0 and ty > 0:
        curve.post_yield_ratio = max(
            0.0, ((mp - my) / max(tp - ty, 1e-12)) / (my / ty))
    curve.ductility = tu / max(ty, 1e-12)


def run_moment_curvature(inputs: MomentCurvatureInput) -> MomentCurvatureResult:
    error = inputs.validate()
    if error:
        raise ValueError(error)
    geometry = build_geometry(inputs)
    ec = 5000.0 * math.sqrt(max(inputs.fc, 0.0))
    if inputs.section == "circular":
        ds = inputs.D - 2.0 * inputs.cover - inputs.dbt
        asc = math.pi * (inputs.dbt / 2.0) ** 2
        ps = 4.0 * asc / max(ds * inputs.s, 1e-12)
        r_core = ds / 2.0
        pcc = inputs.n_bars * math.pi * (inputs.db / 2.0) ** 2 / max(
            math.pi * r_core ** 2, 1e-12)
        sc = inputs.s - inputs.dbt
        ae = 0.25 * math.pi * ds * max(ds - sc / 2.0, 0.0)
        acc = 0.25 * math.pi * ds ** 2 * (1.0 - pcc)
        ke = ae / max(acc, 1e-12)
        f_lp = ke * ps * inputs.fy / 2.0
        confinement = {"pcc": pcc, "ps": ps, "ds": ds, "Ke": ke,
                       "fLp": f_lp, "coreArea": acc}
    else:
        bc = inputs.B - 2.0 * inputs.cover - inputs.dbt
        dc = inputs.H - 2.0 * inputs.cover - inputs.dbt
        ac = bc * dc
        pcc = ((2 * inputs.nx + 2 * (inputs.ny - 2))
               * math.pi * (inputs.db / 2.0) ** 2) / max(ac, 1e-12)
        rho_x = (4.0 * math.pi * (inputs.dbt / 2.0) ** 2) / max(inputs.s * dc, 1e-12)
        rho_y = (4.0 * math.pi * (inputs.dbt / 2.0) ** 2) / max(inputs.s * bc, 1e-12)
        sum_sq = ((inputs.nx - 1) * (bc / max(inputs.nx - 1, 1)) ** 2
                  + (inputs.ny - 1) * (dc / max(inputs.ny - 1, 1)) ** 2)
        ke = ((1.0 - sum_sq / max(6.0 * bc * dc, 1e-12))
              * (1.0 - (inputs.s - inputs.dbt) / max(2.0 * bc, 1e-12))
              * (1.0 - (inputs.s - inputs.dbt) / max(2.0 * dc, 1e-12))
              / max(1.0 - pcc, 1e-12))
        confinement = {"pcc": pcc, "ps": rho_x + rho_y, "ds": 0.0,
                       "Ke": ke,
                       "fLp": (ke * rho_x * inputs.fy + ke * rho_y * inputs.fy) / 2.0,
                       "coreArea": ac}
    confinement.update(ultimate_strain(inputs, confinement["pcc"],
                                       confinement["ps"], confinement["fLp"]))
    lp = inputs.Lp_mm or max(0.08 * inputs.L + 0.022 * inputs.fy * inputs.db,
                             0.044 * inputs.fy * inputs.db)
    strong = analyze_curve(inputs, geometry, confinement, "strong")
    weak = analyze_curve(inputs, geometry, confinement, "weak") if inputs.section == "rectangular" else None
    _idealise(strong, inputs)
    if weak is not None:
        _idealise(weak, inputs)
    warnings: List[str] = []
    if strong.converged < strong.total * 0.8:
        warnings.append("Only the early part of the moment-curvature curve converged.")
    return MomentCurvatureResult(inputs, geometry, confinement, lp,
                                 strong, weak, warnings)


# --------------------------------------------------------------------------- #
# P-M-M Biaxial Interaction Module (ported from Moment-Curvature-Pro)
# CSA S6-19 Cl. 8.8.3 & Cl. 8.8.5.6 rectangular stress block integration
# --------------------------------------------------------------------------- #
def _clip_polygon_halfplane(
    polygon: List[Tuple[float, float]], A: float, B: float, C: float
) -> List[Tuple[float, float]]:
    """Sutherland-Hodgman polygon clip keeping A*x + B*y + C >= 0."""
    if not polygon:
        return []

    def inside(pt: Tuple[float, float]) -> bool:
        return (A * pt[0] + B * pt[1]) >= -C - 1e-6

    def intersect(p1: Tuple[float, float], p2: Tuple[float, float]) -> Tuple[float, float]:
        d1 = A * p1[0] + B * p1[1] + C
        d2 = A * p2[0] + B * p2[1] + C
        denom = d1 - d2
        t = d1 / denom if abs(denom) > 1e-15 else 0.0
        return (p1[0] + t * (p2[0] - p1[0]), p1[1] + t * (p2[1] - p1[1]))

    clipped: List[Tuple[float, float]] = []
    n = len(polygon)
    for i in range(n):
        cur = polygon[i]
        prev = polygon[(i - 1) % n]
        cur_in = inside(cur)
        prev_in = inside(prev)
        if cur_in:
            if not prev_in:
                clipped.append(intersect(prev, cur))
            clipped.append(cur)
        elif prev_in:
            clipped.append(intersect(prev, cur))
    return clipped


def _polygon_area_centroid(polygon: List[Tuple[float, float]]) -> Tuple[float, float, float]:
    """Return (area, cx, cy) of a CCW polygon."""
    n = len(polygon)
    if n < 3:
        return 0.0, 0.0, 0.0
    area2 = 0.0
    cx6 = 0.0
    cy6 = 0.0
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        cross = x1 * y2 - x2 * y1
        area2 += cross
        cx6 += (x1 + x2) * cross
        cy6 += (y1 + y2) * cross
    signed_area = 0.5 * area2
    if abs(signed_area) < 1e-12:
        return 0.0, 0.0, 0.0
    return abs(signed_area), cx6 / (6.0 * signed_area), cy6 / (6.0 * signed_area)


def build_pmm_bars(inputs: MomentCurvatureInput) -> List[dict]:
    """Generate longitudinal bar coordinates (x, y, As) for P-M-M analysis."""
    a_bar = math.pi * (inputs.db / 2.0) ** 2
    dcover = inputs.cover + inputs.dbt + inputs.db / 2.0
    bars: List[dict] = []
    if inputs.section == "circular":
        r_center = max(inputs.D / 2.0 - dcover, 1.0)
        for i in range(inputs.n_bars):
            theta = i * (2.0 * math.pi) / inputs.n_bars
            bars.append({
                "x": r_center * math.cos(theta),
                "y": r_center * math.sin(theta),
                "As": a_bar,
            })
    else:
        x_lim = max(inputs.B / 2.0 - dcover, 0.0)
        y_lim = max(inputs.H / 2.0 - dcover, 0.0)
        if inputs.nx > 1:
            dx = (2.0 * x_lim) / (inputs.nx - 1)
            for i in range(inputs.nx):
                bars.append({"x": -x_lim + i * dx, "y": y_lim, "As": a_bar})
                bars.append({"x": -x_lim + i * dx, "y": -y_lim, "As": a_bar})
        else:
            bars.append({"x": 0.0, "y": y_lim, "As": a_bar})
            bars.append({"x": 0.0, "y": -y_lim, "As": a_bar})
        if inputs.ny > 2:
            dy = (2.0 * y_lim) / (inputs.ny - 1)
            for j in range(1, inputs.ny - 1):
                bars.append({"x": -x_lim, "y": y_lim - j * dy, "As": a_bar})
                bars.append({"x": x_lim, "y": y_lim - j * dy, "As": a_bar})
    return bars


def calc_rectangular_pm_point(
    theta_deg: float, c: float, inputs: MomentCurvatureInput,
    phic: float, phis: float, bars: List[dict],
) -> Dict[str, float]:
    """Exact CSA S6-19 Cl. 8.8.3 rectangular stress-block (P, Mx, My) point.

    P is in kN (+ compression); Mx (about x, bending in H) and My (about y,
    bending in B) are in kN*m.
    """
    fc, B, H, fy = inputs.fc, inputs.B, inputs.H, inputs.fy
    rad = math.radians(theta_deg)
    cos_t = math.cos(rad)
    sin_t = math.sin(rad)

    a1 = max(0.67, 0.85 - 0.0015 * fc)
    b1 = max(0.67, 0.97 - 0.0025 * fc)
    ecu = 0.0035

    u_max = (H / 2.0) * abs(cos_t) + (B / 2.0) * abs(sin_t)
    a = b1 * c

    rect_poly = [
        (B / 2.0, H / 2.0), (-B / 2.0, H / 2.0),
        (-B / 2.0, -H / 2.0), (B / 2.0, -H / 2.0),
    ]
    clipped = _clip_polygon_halfplane(rect_poly, sin_t, cos_t, -(u_max - a))
    area, cx, cy = _polygon_area_centroid(clipped)
    Cc = (a1 * phic * fc * area) / 1000.0
    Mcx = Cc * cy
    Mcy = Cc * cx

    Fs_tot = Msx_tot = Msy_tot = 0.0
    for bar in bars:
        u = bar["y"] * cos_t + bar["x"] * sin_t
        eps_s = ecu * (u - (u_max - c)) / max(c, 1e-12)
        fs = eps_s * 200000.0
        if abs(fs) > fy:
            fs = math.copysign(fy, fs)
        Fs = (phis * fs * bar["As"]) / 1000.0
        if u > u_max - a:
            Fs -= (a1 * phic * fc * bar["As"]) / 1000.0
        Fs_tot += Fs
        Msx_tot += Fs * bar["y"]
        Msy_tot += Fs * bar["x"]

    return {
        "P": Cc + Fs_tot,
        "Mx": (Mcx + Msx_tot) / 1000.0,
        "My": (Mcy + Msy_tot) / 1000.0,
    }


def calc_circular_pm_point(
    theta_deg: float, c: float, inputs: MomentCurvatureInput,
    phic: float, phis: float, bars: List[dict],
) -> Dict[str, float]:
    """Exact CSA S6-19 Cl. 8.8.3 circular-segment stress-block (P, Mx, My) point."""
    fc, D, fy = inputs.fc, inputs.D, inputs.fy
    rad = math.radians(theta_deg)
    cos_t = math.cos(rad)
    sin_t = math.sin(rad)

    a1 = max(0.67, 0.85 - 0.0015 * fc)
    b1 = max(0.67, 0.97 - 0.0025 * fc)
    ecu = 0.0035

    R = D / 2.0
    u_max = R
    a = b1 * c
    d = u_max - a

    area = 0.0
    local_cu = 0.0
    if d <= -R:
        area = math.pi * R * R
        local_cu = 0.0
    elif d < R:
        abs_d = abs(d)
        alpha = math.acos(max(-1.0, min(1.0, abs_d / R)))
        a_small = R * R * alpha - abs_d * math.sqrt(max(0.0, R * R - abs_d * abs_d))
        if a_small > 1e-12:
            cx_small = (2.0 / (3.0 * a_small)) * ((max(0.0, R * R - abs_d * abs_d)) ** 1.5)
        else:
            cx_small = 0.0
        if d > 0.0:
            area = a_small
            local_cu = cx_small
        else:
            area = math.pi * R * R - a_small
            local_cu = (a_small / max(area, 1e-12)) * cx_small

    Cc = (a1 * phic * fc * area) / 1000.0
    cx = local_cu * sin_t
    cy = local_cu * cos_t
    Mcx = Cc * cy
    Mcy = Cc * cx

    Fs_tot = Msx_tot = Msy_tot = 0.0
    for bar in bars:
        u = bar["y"] * cos_t + bar["x"] * sin_t
        eps_s = ecu * (u - (u_max - c)) / max(c, 1e-12)
        fs = eps_s * 200000.0
        if abs(fs) > fy:
            fs = math.copysign(fy, fs)
        Fs = (phis * fs * bar["As"]) / 1000.0
        if u > u_max - a:
            Fs -= (a1 * phic * fc * bar["As"]) / 1000.0
        Fs_tot += Fs
        Msx_tot += Fs * bar["y"]
        Msy_tot += Fs * bar["x"]

    return {
        "P": Cc + Fs_tot,
        "Mx": (Mcx + Msx_tot) / 1000.0,
        "My": (Mcy + Msy_tot) / 1000.0,
    }


def find_interaction_point_at_p(
    theta_rad: float,
    target_p: float,
    inputs: MomentCurvatureInput,
    phic: float,
    phis: float,
    bars: List[dict],
    p_r_max: float,
    p_r_tension: float,
) -> Dict[str, float]:
    """Bisect neutral axis depth *c* to find (mx, my, p) on the interaction surface at *target_p*."""
    theta_deg = math.degrees(theta_rad)
    if target_p > p_r_max + 1e-6:
        return {"mx": 0.0, "my": 0.0, "p": target_p}
    if target_p <= p_r_tension:
        return {"mx": 0.0, "my": 0.0, "p": p_r_tension}

    calc_pt = (calc_circular_pm_point if inputs.section == "circular"
               else calc_rectangular_pm_point)
    dim_ref = inputs.D if inputs.section == "circular" else max(inputs.B, inputs.H)
    c_min = 0.05
    c_max = dim_ref * 4.0
    final_pt = {"Mx": 0.0, "My": 0.0, "P": target_p}

    for _ in range(55):
        c = 0.5 * (c_min + c_max)
        pt = calc_pt(theta_deg, c, inputs, phic, phis, bars)
        diff = pt["P"] - target_p
        final_pt = pt
        if abs(diff) < 1e-3 * max(1.0, abs(target_p)):
            break
        if diff > 0.0:
            c_max = c
        else:
            c_min = c

    return {"mx": final_pt["Mx"], "my": final_pt["My"], "p": final_pt["P"]}


@dataclass
class PMMInteractionResult:
    p_ro: float                                 # kN concentric axial resistance Po
    p_r_max: float                              # kN capped axial resistance (0.75 Po tied / 0.80 Po spiral)
    p_r_tension: float                          # kN pure tension resistance (negative)
    phic: float
    phis: float
    confinement_type: str                       # "tied" | "spiral"
    pm_strong: List[Tuple[float, float]]        # [(M_kNm, P_kN), ...] at theta = 0 deg
    pm_weak: List[Tuple[float, float]]          # [(M_kNm, P_kN), ...] at theta = 90 deg
    surface: List[Dict[str, float]]             # [{"p", "mx", "my", "theta"}, ...]
    bars: List[dict]


def _pmm_axial_limits(
    inputs: MomentCurvatureInput,
    bars: List[dict],
    phic: float,
    phis: float,
    confinement_type: str = "tied",
) -> Tuple[float, float, float]:
    """Return (P_ro, P_r_max, P_r_tension) in kN per CSA S6-19 Cl. 8.8.5.6."""
    total_ast = sum(b["As"] for b in bars)
    ag = (math.pi * (inputs.D ** 2) / 4.0 if inputs.section == "circular"
          else inputs.B * inputs.H)
    a1 = max(0.67, 0.85 - 0.0015 * inputs.fc)
    p_ro = (phic * a1 * inputs.fc * max(ag - total_ast, 0.0) + phis * total_ast * inputs.fy) / 1000.0
    cap = 0.80 if confinement_type == "spiral" else 0.75
    p_r_max = cap * p_ro
    p_r_tension = -(phis * inputs.fy * total_ast) / 1000.0
    return p_ro, p_r_max, p_r_tension


def calculate_interaction_diagram(
    inputs: MomentCurvatureInput,
    *,
    phic: float = 0.75,
    phis: float = 0.90,
    confinement_type: str = "tied",
    theta_steps: int = 36,
    p_steps: int = 35,
    bars: Optional[List[dict]] = None,
) -> PMMInteractionResult:
    """Compute the full 3D CSA S6-19 P-Mx-My interaction surface and 2D P-M curves."""
    bar_list = list(bars) if bars is not None else build_pmm_bars(inputs)
    p_ro, p_r_max, p_r_tension = _pmm_axial_limits(
        inputs, bar_list, phic, phis, confinement_type)

    p_vals = [
        p_r_max - ((1.0 - math.cos(math.pi * (i + 1) / (p_steps + 1))) / 2.0) * (p_r_max - p_r_tension)
        for i in range(p_steps)
    ]

    # 2D curves along strong (theta=0) and weak (theta=90) axes
    pm_strong: List[Tuple[float, float]] = [(0.0, p_r_max)]
    pm_weak: List[Tuple[float, float]] = [(0.0, p_r_max)]
    for p_target in [p_r_max] + p_vals:
        pt_s = find_interaction_point_at_p(
            0.0, p_target, inputs, phic, phis, bar_list, p_r_max, p_r_tension)
        pm_strong.append((abs(pt_s["mx"]), p_target))
        pt_w = find_interaction_point_at_p(
            math.pi / 2.0, p_target, inputs, phic, phis, bar_list, p_r_max, p_r_tension)
        pm_weak.append((abs(pt_w["my"]), p_target))
    pm_strong.append((0.0, p_r_tension))
    pm_weak.append((0.0, p_r_tension))

    surface: List[Dict[str, float]] = []
    for k in range(theta_steps):
        th = k * (2.0 * math.pi / theta_steps)
        for p_target in p_vals:
            pt = find_interaction_point_at_p(
                th, p_target, inputs, phic, phis, bar_list, p_r_max, p_r_tension)
            surface.append({"p": p_target, "mx": pt["mx"], "my": pt["my"], "theta": th})

    return PMMInteractionResult(
        p_ro=p_ro, p_r_max=p_r_max, p_r_tension=p_r_tension,
        phic=phic, phis=phis, confinement_type=confinement_type,
        pm_strong=pm_strong, pm_weak=pm_weak, surface=surface, bars=bar_list,
    )


def evaluate_pmm_capacity(
    Pf_kN: float,
    Mfx_kNm: float,
    Mfy_kNm: float,
    inputs: MomentCurvatureInput,
    *,
    phic: float = 0.75,
    phis: float = 0.90,
    confinement_type: str = "tied",
    bars: Optional[List[dict]] = None,
) -> Dict[str, float]:
    """Evaluate exact 3D P-M-M biaxial capacity & D/C at factored (Pf, Mfx, Mfy).

    Pf_kN is positive for axial compression, negative for axial tension.
    Mfx_kNm is bending about x-axis (strong, bending across H).
    Mfy_kNm is bending about y-axis (weak, bending across B).
    """
    bar_list = list(bars) if bars is not None else build_pmm_bars(inputs)
    p_ro, p_r_max, p_r_tension = _pmm_axial_limits(
        inputs, bar_list, phic, phis, confinement_type)

    if Pf_kN >= 0.0:
        axial_dc = Pf_kN / max(p_r_max, 1e-9)
    else:
        axial_dc = abs(Pf_kN) / max(abs(p_r_tension), 1e-9)

    p_clamped = max(p_r_tension, min(p_r_max, Pf_kN))
    pt_s_pos = find_interaction_point_at_p(
        0.0, p_clamped, inputs, phic, phis, bar_list, p_r_max, p_r_tension)
    pt_s_neg = find_interaction_point_at_p(
        math.pi, p_clamped, inputs, phic, phis, bar_list, p_r_max, p_r_tension)
    pt_w_pos = find_interaction_point_at_p(
        math.pi / 2.0, p_clamped, inputs, phic, phis, bar_list, p_r_max, p_r_tension)
    pt_w_neg = find_interaction_point_at_p(
        1.5 * math.pi, p_clamped, inputs, phic, phis, bar_list, p_r_max, p_r_tension)

    Mrx_at_P = abs(pt_s_pos["mx"]) if Mfx_kNm >= 0.0 else abs(pt_s_neg["mx"])
    Mry_at_P = abs(pt_w_pos["my"]) if Mfy_kNm >= 0.0 else abs(pt_w_neg["my"])

    Mf_res = math.hypot(Mfx_kNm, Mfy_kNm)
    if Pf_kN > p_r_max + 1e-6 or Pf_kN < p_r_tension - 1e-6:
        Mr_biax = 0.0
        moment_dc = 999.99 if Mf_res > 1e-6 else axial_dc
        pmm_dc = max(axial_dc, moment_dc)
        return {
            "P_ro": p_ro, "P_r_max": p_r_max, "P_r_tension": p_r_tension,
            "Mrx_at_P": Mrx_at_P, "Mry_at_P": Mry_at_P, "Mr_biax": Mr_biax,
            "axial_dc": axial_dc, "moment_dc": moment_dc, "pmm_dc": pmm_dc,
        }

    if Mf_res <= 1e-9:
        Mr_biax = max(Mrx_at_P, Mry_at_P)
        return {
            "P_ro": p_ro, "P_r_max": p_r_max, "P_r_tension": p_r_tension,
            "Mrx_at_P": Mrx_at_P, "Mry_at_P": Mry_at_P, "Mr_biax": Mr_biax,
            "axial_dc": axial_dc, "moment_dc": 0.0, "pmm_dc": axial_dc,
        }

    if abs(Mfy_kNm) <= 1e-9:
        Mr_biax = Mrx_at_P
    elif abs(Mfx_kNm) <= 1e-9:
        Mr_biax = Mry_at_P
    else:
        # Target direction in (Mx, My) plane: atan2(My, Mx) matches theta definition
        # (at theta=0, Mx>0, My=0; at theta=pi/2, Mx=0, My>0)
        target_phi = math.atan2(Mfy_kNm, Mfx_kNm)

        def _angle_err(theta: float) -> Tuple[float, float]:
            pt = find_interaction_point_at_p(
                theta, p_clamped, inputs, phic, phis, bar_list, p_r_max, p_r_tension)
            m_mag = math.hypot(pt["mx"], pt["my"])
            ang = math.atan2(pt["my"], pt["mx"])
            err = (ang - target_phi + math.pi) % (2.0 * math.pi) - math.pi
            return err, m_mag

        # Bracket target_phi using coarse 16-sector ring around the contour
        n_ring = 16
        step = 2.0 * math.pi / n_ring
        th_lo = target_phi - step
        th_hi = target_phi + step
        e_lo, m_lo = _angle_err(th_lo)
        e_hi, m_hi = _angle_err(th_hi)
        if e_lo * e_hi > 0.0:
            # Expand search across full circle
            best_th = target_phi
            best_err = abs(e_lo)
            best_m = m_lo
            for i in range(n_ring):
                th0 = i * step
                th1 = (i + 1) * step
                err0, mm0 = _angle_err(th0)
                err1, mm1 = _angle_err(th1)
                if abs(err0) < best_err:
                    best_err, best_th, best_m = abs(err0), th0, mm0
                if err0 * err1 <= 0.0 and abs(err1 - err0) < math.pi:
                    th_lo, th_hi, e_lo, e_hi = th0, th1, err0, err1
                    break
            else:
                Mr_biax = best_m
                th_lo = th_hi = best_th

        if th_hi > th_lo:
            Mr_biax = 0.5 * (m_lo + m_hi)
            for _ in range(20):
                th_mid = 0.5 * (th_lo + th_hi)
                e_mid, m_mid = _angle_err(th_mid)
                Mr_biax = m_mid
                if abs(e_mid) < 1e-4:
                    break
                if e_lo * e_mid <= 0.0:
                    th_hi, e_hi = th_mid, e_mid
                else:
                    th_lo, e_lo = th_mid, e_mid

    moment_dc = Mf_res / max(Mr_biax, 1e-9)
    pmm_dc = max(moment_dc, axial_dc)
    return {
        "P_ro": p_ro, "P_r_max": p_r_max, "P_r_tension": p_r_tension,
        "Mrx_at_P": Mrx_at_P, "Mry_at_P": Mry_at_P, "Mr_biax": Mr_biax,
        "axial_dc": axial_dc, "moment_dc": moment_dc, "pmm_dc": pmm_dc,
    }
