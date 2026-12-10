"""Bridge live-load analysis: moving truck, lane UDL and envelopes.

The engine follows the influence-line approach used by the Live Load Analyzer
for Bridges: a continuous Euler-Bernoulli beam is factorized once, four unit
point-load solves per element give the cubic influence coefficients, truck
axles are moved over the bridge in both orientations, and lane UDL envelopes
are assembled from the positive/negative parts of the influence functions.

Units are the conventional bridge units used by the source application:
span lengths in m, E in Pa, I in m4, axle loads and reactions in kN, moments in
kN m, deflections in m.  The GUI converts model section/material values.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

DEFAULT_SPANS = (20.0, 25.0, 20.0)
DEFAULT_E = 200.0e9          # Pa
DEFAULT_I = 0.005            # m4
DEFAULT_ELEMS_PER_SPAN = 20
DEFAULT_TRUCK_INCREMENT = 0.25
DEFAULT_LANE_UDL = 9.0       # kN/m
MAX_SPANS = 12
MAX_AXLES = 20
MAX_ELEMENTS = 600
MAX_SWEEP_STEPS = 6000
MIN_SWEEP_STEP = 0.02
LANE_TRUCK_FACTOR = 0.8
DLA_FACTOR = 0.25
UDL_SAMPLES = 64

CL_AXLES: Tuple[Tuple[float, float], ...] = (
    (50.0, 3.6), (125.0, 1.2), (125.0, 6.6), (175.0, 6.6), (150.0, 0.0),
)
BCL_AXLES: Tuple[Tuple[float, float], ...] = (
    (50.0, 3.6), (140.0, 1.2), (140.0, 6.6), (175.0, 6.6), (120.0, 0.0),
)
CL800_AXLES: Tuple[Tuple[float, float], ...] = (
    (64.0, 3.6), (160.0, 1.2), (160.0, 6.6), (224.0, 6.6), (192.0, 0.0),
)
VEHICLE_PRESETS: Dict[str, Tuple[Tuple[float, float], ...]] = {
    "CL-625": CL_AXLES,
    "BCL-625": BCL_AXLES,
    "CL-800": CL800_AXLES,
}
BCL_SUBDIVISIONS = (0.5, 1.0, 2.0)
WOOD_DLA_FACTOR = 0.70


@dataclass
class Span:
    length: float


@dataclass
class Axle:
    load: float
    spacing: float = 0.0


@dataclass
class LiveLoadConfig:
    E: float = DEFAULT_E
    I: float = DEFAULT_I
    elems_per_span: int = DEFAULT_ELEMS_PER_SPAN
    truck_increment: float = DEFAULT_TRUCK_INCREMENT
    load_case: str = "truck"       # truck | lane | envelope
    dla_override: Optional[float] = None
    dla_multiplier: float = 1.0
    lane_udl: float = DEFAULT_LANE_UDL
    truck_model: str = "Custom"
    bcl_subdivision: float = 1.0
    lane_name: str = "Lane 1"
    lane_start: Optional[float] = None   # m, start of lane travel
    lane_end: Optional[float] = None     # m, end of lane travel
    lane_offset: float = 0.0             # m, lateral shift (informational)
    direction_mode: str = "both"         # both | forward | backward
    wood_dla_reduction: bool = False     # CSA S6-19 Cl. 3.8.4.5.4 (0.70x DLA)
    lane_truck_factor: float = LANE_TRUCK_FACTOR
    variable_axle: int = -1              # 0-based axle index with variable spacing
    variable_min: float = 0.0
    variable_max: float = 0.0


@dataclass
class EnvelopePoint:
    x: float
    max: float
    min: float


@dataclass
class ReactionEnvelope:
    x: float
    max: float
    min: float
    governing_position: float = 0.0
    governing_spacing: Optional[float] = None


@dataclass
class CaseResults:
    shear: List[EnvelopePoint] = field(default_factory=list)
    moment: List[EnvelopePoint] = field(default_factory=list)
    deflection: List[EnvelopePoint] = field(default_factory=list)
    reactions: List[ReactionEnvelope] = field(default_factory=list)
    reaction_diagrams: List[List[EnvelopePoint]] = field(default_factory=list)
    dla_used: float = 0.0
    dla_auto: bool = True
    dla_base: float = 0.0
    dla_multiplier: float = 1.0


@dataclass
class LiveLoadResults:
    load_case: str
    cases: Dict[str, CaseResults]
    spans: List[Span]
    axles: List[Axle]
    config: LiveLoadConfig
    x_nodes: List[float]
    support_positions: List[float]
    truck_positions: List[float]
    increment_used: float
    base_increment: float
    increment_reason: str
    bcl_spacings: List[float]
    influence: Dict[str, List[Tuple[float, float]]] = field(default_factory=dict)
    log: str = ""

    @property
    def selected(self) -> CaseResults:
        return self.cases[self.load_case]

    @property
    def shear(self) -> List[EnvelopePoint]:
        return self.selected.shear

    @property
    def moment(self) -> List[EnvelopePoint]:
        return self.selected.moment

    @property
    def deflection(self) -> List[EnvelopePoint]:
        return self.selected.deflection

    @property
    def reactions(self) -> List[ReactionEnvelope]:
        return self.selected.reactions

    @property
    def reaction_diagrams(self) -> List[List[EnvelopePoint]]:
        return self.selected.reaction_diagrams

    @property
    def dla_used(self) -> float:
        return self.selected.dla_used

    def summary(self) -> str:
        selected = self.selected
        if selected.dla_auto:
            dla_text = ("Auto selected-axle DLA (40/30/25%) "
                        f"x d={self.config.dla_multiplier:g}")
        elif self.load_case == "lane":
            dla_text = "No DLA on the lane case"
        else:
            dla_text = f"DLA {selected.dla_used * 100:.2f}%"
        lines = [
            f"Load case: {self.load_case}",
            f"Spans: {', '.join(f'{s.length:g}' for s in self.spans)} m",
            f"Truck: {self.config.truck_model}  ({len(self.axles)} axles)",
            ("Lane: " + self.config.lane_name
             + (f"  x={self.config.lane_start:g}..{self.config.lane_end:g} m"
                if self.config.lane_start is not None
                and self.config.lane_end is not None else "")
             + f"  lateral shift {self.config.lane_offset:g} m"),
            f"Effective sweep: {self.increment_used:.4g} m ({self.increment_reason})",
            dla_text,
            f"Positions: {len(self.truck_positions)}",
        ]
        if self.bcl_spacings:
            lines.append("BCL axle 3-4 spacings: "
                         + ", ".join(f"{v:g}" for v in self.bcl_spacings) + " m")
        if self.log:
            lines.extend(self.log.splitlines())
        return "\n".join(lines)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def preset_axles(model: str) -> List[Axle]:
    rows = VEHICLE_PRESETS.get(model, CL_AXLES)
    return [Axle(float(load), float(spacing)) for load, spacing in rows]


def reverse_axles(axles: Sequence[Axle]) -> List[Axle]:
    return [Axle(axles[len(axles) - 1 - i].load,
                 axles[len(axles) - 2 - i].spacing if i < len(axles) - 1 else 0.0)
            for i in range(len(axles))]


def build_variable_spacings(vmin: float, vmax: float,
                            subdivision: float) -> List[float]:
    vmin = float(vmin)
    vmax = float(vmax)
    subdivision = float(subdivision)
    if subdivision <= 0 or vmax <= vmin + 1e-9:
        return [round(vmin, 3)]
    n = int(math.floor((vmax - vmin) / subdivision + 1e-9))
    values = [round(vmin + i * subdivision, 3) for i in range(n + 1)]
    if not values or values[-1] < vmax - 1e-6:
        values.append(round(vmax, 3))
    return values


def build_bcl_spacings(subdivision: float) -> List[float]:
    if subdivision not in BCL_SUBDIVISIONS:
        raise ValueError("BCL spacing subdivision must be 0.5, 1 or 2 m.")
    return build_variable_spacings(6.6, 18.0, subdivision)


def _directions_for(rows: Sequence[Axle],
                    direction_mode: str) -> List[Tuple[List[Axle], bool, str]]:
    """Return list of (ordered_axles, is_reversed, label) for direction_mode."""
    mode = str(direction_mode or "both").lower()
    if mode == "forward":
        return [(list(rows), False, "forward")]
    if mode == "backward":
        return [(reverse_axles(rows), True, "backward")]
    return [(list(rows), False, "forward"),
            (reverse_axles(rows), True, "backward")]


def _front_three_active(mask: np.ndarray, n_axles: int,
                        is_reversed: bool) -> np.ndarray:
    """CSA S6-19 Cl. 3.8.4.5.3(c): True where original Axles 1, 2, 3 are active."""
    if n_axles < 3:
        if mask.ndim == 1:
            return np.bool_(False)
        return np.zeros(mask.shape[1:], dtype=bool)
    sl = slice(n_axles - 3, n_axles) if is_reversed else slice(0, 3)
    return mask[sl].all(axis=0)


def truck_group_dla(count: int, front_three: bool) -> float:
    if count <= 0:
        return 0.0
    if count == 1:
        return 0.40
    if count == 2:
        return 0.30
    if count == 3:
        return 0.30 if front_three else DLA_FACTOR
    return DLA_FACTOR


def resolve_dla(config: LiveLoadConfig) -> Tuple[bool, float, float]:
    multiplier = float(config.dla_multiplier)
    if not math.isfinite(multiplier):
        multiplier = 1.0
    multiplier = max(0.0, min(1.0, multiplier))
    if getattr(config, "wood_dla_reduction", False):
        multiplier *= WOOD_DLA_FACTOR
    is_auto = config.dla_override is None
    base = 0.0 if is_auto else max(0.0, float(config.dla_override))
    return is_auto, base, base * multiplier


def _max_axles_on_length(length: float, axles: Sequence[Axle]) -> int:
    best = 1
    for first in range(len(axles)):
        distance = 0.0
        count = 1
        for nxt in range(first, len(axles) - 1):
            distance += axles[nxt].spacing
            if distance > length + 1e-6:
                break
            count += 1
        best = max(best, count)
    return best


def auto_dla_info(spans: Sequence[Span], axles: Sequence[Axle]) -> Tuple[float, str]:
    best = 0.25
    count = 3
    governing = spans[0].length if spans else 0.0
    for span in spans:
        n = _max_axles_on_length(span.length, axles)
        candidate = 0.40 if n <= 1 else 0.30 if n == 2 else 0.25
        if candidate > best:
            best, count, governing = candidate, n, span.length
    text = ("1 axle on a span" if count <= 1 else
            "2 axles on a span (tandem)" if count == 2 else
            "3 or more axles on a span")
    return best, f"Auto DLA {best * 100:g}%: {text}; governing span {governing:g} m"


def compute_effective_increment(spans: Sequence[Span], axles: Sequence[Axle],
                                base: float, elems_per_span: int
                                ) -> Tuple[float, str]:
    if (not math.isfinite(base) or base <= 0 or elems_per_span < 2
            or not spans or any(s.length <= 0 for s in spans)):
        return base, "base setting"
    min_span = min(s.length for s in spans)
    gaps = [a.spacing for a in axles[:-1]
            if math.isfinite(a.spacing) and a.spacing > 0]
    truck_length = sum(a.spacing for a in axles[:-1])
    sweep_length = sum(s.length for s in spans) + 2 * truck_length
    effective = base
    reason = "base setting"
    for candidate, label in ((min_span / 40.0, "short-span control"),
                             (min_span / elems_per_span, "element control"),
                             (min(gaps) / 8.0 if gaps else math.inf,
                              "axle-spacing control")):
        if candidate < effective:
            effective, reason = candidate, label
    if effective < MIN_SWEEP_STEP:
        effective, reason = MIN_SWEEP_STEP, "minimum 0.02 m step"
    if sweep_length / effective > MAX_SWEEP_STEPS:
        effective = sweep_length / MAX_SWEEP_STEPS
        reason = "6,000 interval step cap"
    effective = math.ceil(effective * 200.0 - 1e-10) / 200.0
    return effective, reason


def validate(spans: Sequence[Span], axles: Sequence[Axle],
             config: LiveLoadConfig) -> None:
    if not spans:
        raise ValueError("At least one span is required.")
    if len(spans) > MAX_SPANS:
        raise ValueError(f"At most {MAX_SPANS} spans are supported.")
    for i, span in enumerate(spans, 1):
        if not math.isfinite(span.length) or span.length <= 0:
            raise ValueError(f"Span {i} length must be greater than zero.")
    if not math.isfinite(config.E) or config.E <= 0:
        raise ValueError("Elastic modulus E must be greater than zero.")
    if not math.isfinite(config.I) or config.I <= 0:
        raise ValueError("Moment of inertia I must be greater than zero.")
    if int(config.elems_per_span) < 2:
        raise ValueError("Elements per span must be at least 2.")
    if len(spans) * int(config.elems_per_span) > MAX_ELEMENTS:
        raise ValueError(f"The model is limited to {MAX_ELEMENTS} beam elements.")
    if not math.isfinite(config.truck_increment) or config.truck_increment <= 0:
        raise ValueError("Truck increment must be greater than zero.")
    if config.load_case not in ("truck", "lane", "envelope"):
        raise ValueError("Choose Truck, Lane or Envelope.")
    if not 1 <= len(axles) <= MAX_AXLES:
        raise ValueError(f"Enter between 1 and {MAX_AXLES} axles.")
    for i, axle in enumerate(axles, 1):
        if not math.isfinite(axle.load) or axle.load < 0:
            raise ValueError(f"Axle {i} load must be non-negative.")
        if i < len(axles) and (not math.isfinite(axle.spacing)
                               or axle.spacing < 0):
            raise ValueError(f"Axle {i} spacing must be non-negative.")
    if config.dla_override is not None and (
            not math.isfinite(config.dla_override) or config.dla_override < 0):
        raise ValueError("DLA must be non-negative.")
    if not 0.0 <= config.dla_multiplier <= 1.0:
        raise ValueError("DLA multiplier d must be between 0 and 1.")
    if not math.isfinite(config.lane_udl) or config.lane_udl < 0:
        raise ValueError("Lane UDL must be non-negative.")
    if not math.isfinite(config.lane_offset):
        raise ValueError("Lane lateral shift must be finite.")
    if (config.lane_start is not None or config.lane_end is not None):
        if config.lane_start is None or config.lane_end is None:
            raise ValueError("Provide both lane start and lane end.")
        if not (math.isfinite(config.lane_start)
                and math.isfinite(config.lane_end)):
            raise ValueError("Lane start/end must be finite.")
        if config.lane_end <= config.lane_start:
            raise ValueError("Lane end must be greater than lane start.")


def truck_positions(supports: Sequence[float], axles: Sequence[Axle],
                    step: float, lane_start: Optional[float] = None,
                    lane_end: Optional[float] = None) -> List[float]:
    """Truck lead-axle positions for the lane or the full bridge.

    The vehicle is allowed to enter and leave the lane, so the lead axle
    sweeps from ``lane_start - truck_length`` to ``lane_end + truck_length``.
    This matches the reference Live-Load-Analyzer sweep when the lane covers
    the full bridge (lane_start=0, lane_end=total span).
    """
    length = sum(a.spacing for a in axles[:-1])
    first = supports[0] if lane_start is None else float(lane_start)
    last = supports[-1] if lane_end is None else float(lane_end)
    if last <= first:
        raise ValueError("Lane end must be greater than lane start.")
    start = first - length
    end = last + length
    count = max(2, int(math.floor((end - start) / step + 1e-6)) + 1)
    values = {min(end, start + i * step) for i in range(count)}
    values.add(end)
    # Support, lane-end and axle alignment positions improve extrema.
    for edge in (list(supports) + [first, last]):
        for direction in (list(axles), reverse_axles(axles)):
            distance = 0.0
            for i, axle in enumerate(direction):
                for sign in (1, -1):
                    lead = edge + sign * distance
                    for offset in (-1e-6, 0.0, 1e-6):
                        value = lead + offset
                        if start <= value <= end:
                            values.add(value)
                if i < len(direction) - 1:
                    distance += axle.spacing
    return sorted(values)


def _fit_cubic(y0: np.ndarray, y1: np.ndarray, y2: np.ndarray,
               y3: np.ndarray) -> np.ndarray:
    d1 = y1 - y0
    d2 = y2 - 2.0 * y1 + y0
    d3 = y3 - 3.0 * y2 + 3.0 * y1 - y0
    return np.stack((
        y0 - 0.5 * d1 + 0.375 * d2 - 0.3125 * d3,
        4.0 * d1 - 4.0 * d2 + 23.0 * d3 / 6.0,
        8.0 * d2 - 12.0 * d3,
        32.0 * d3 / 3.0,
    ), axis=-1)


def _influence(coeff: np.ndarray, xi: float) -> np.ndarray:
    return ((coeff[..., 3] * xi + coeff[..., 2]) * xi + coeff[..., 1]) * xi + coeff[..., 0]


# --------------------------------------------------------------------------- #
# beam system
# --------------------------------------------------------------------------- #
class BeamSystem:
    def __init__(self, spans: Sequence[Span], config: LiveLoadConfig) -> None:
        self.spans = list(spans)
        self.config = config
        self.n_per_span = int(config.elems_per_span)
        self.n_elems = len(self.spans) * self.n_per_span
        self.n_nodes = self.n_elems + 1
        self.n_dof = self.n_nodes * 2
        self.moment_offset = 2 * self.n_elems
        self.deflection_offset = self.moment_offset + self.n_nodes
        self.reaction_offset = self.deflection_offset + self.n_nodes
        self.support_nodes = [i * self.n_per_span
                              for i in range(len(self.spans) + 1)]
        self.support_dofs = [2 * n for n in self.support_nodes]
        self.n_supports = len(self.support_nodes)
        self.n_responses = self.reaction_offset + self.n_supports
        self.x_nodes = np.zeros(self.n_nodes)
        self.lengths = np.zeros(self.n_elems)
        self.local_k = np.zeros((self.n_elems, 4, 4))
        self.K = np.zeros((self.n_dof, self.n_dof))
        self.x_shear: List[float] = []

        node = 0
        for span in self.spans:
            le = float(span.length) / self.n_per_span
            for _ in range(self.n_per_span):
                x0 = self.x_nodes[node]
                x1 = x0 + le
                self.lengths[node] = le
                self.x_shear.extend((x0, x1))
                coeff = float(config.E) * float(config.I) / le ** 3
                le2 = le * le
                matrix = np.array([
                    [12.0, 6.0 * le, -12.0, 6.0 * le],
                    [6.0 * le, 4.0 * le2, -6.0 * le, 2.0 * le2],
                    [-12.0, -6.0 * le, 12.0, -6.0 * le],
                    [6.0 * le, 2.0 * le2, -6.0 * le, 4.0 * le2],
                ]) * coeff
                self.local_k[node] = matrix
                dofs = np.arange(2 * node, 2 * node + 4)
                self.K[np.ix_(dofs, dofs)] += matrix
                self.x_nodes[node + 1] = x1
                node += 1
        self.free = np.array([i for i in range(self.n_dof)
                              if i not in set(self.support_dofs)], dtype=int)
        self.Kff = self.K[np.ix_(self.free, self.free)]
        self.supports = [float(self.x_nodes[n]) for n in self.support_nodes]
        self.coeffs = self._influence_cache()

    def _point_load_vector(self, element: int, xi: float,
                           magnitude: float) -> np.ndarray:
        le = self.lengths[element]
        x2 = xi * xi
        x3 = x2 * xi
        shapes = np.array([1.0 - 3.0 * x2 + 2.0 * x3,
                           le * (xi - 2.0 * x2 + x3),
                           3.0 * x2 - 2.0 * x3,
                           le * (-x2 + x3)])
        return -magnitude * shapes * 1000.0

    def _influence_cache(self) -> np.ndarray:
        n_cols = 4 * self.n_elems
        loads = np.zeros((self.n_dof, n_cols))
        elem_loads = np.zeros((self.n_elems, 4, n_cols))
        xs = (0.125, 0.375, 0.625, 0.875)
        for e in range(self.n_elems):
            for p, xi in enumerate(xs):
                col = 4 * e + p
                values = self._point_load_vector(e, xi, 1.0)
                dofs = np.arange(2 * e, 2 * e + 4)
                loads[dofs, col] += values
                elem_loads[e, :, col] += values
        displacement = np.zeros((self.n_dof, n_cols))
        displacement[self.free, :] = np.linalg.solve(self.Kff, loads[self.free, :])

        # End forces for every element and unit-load column.
        u_nodes = displacement.reshape(self.n_nodes, 2, n_cols)
        u_elem = np.concatenate((u_nodes[:-1], u_nodes[1:]), axis=1)
        end_forces = np.einsum("eij,ejc->eic", self.local_k, u_elem) - elem_loads

        responses = np.zeros((self.n_responses, n_cols))
        reactions = (self.K @ displacement - loads)[self.support_dofs, :] / 1000.0
        for col in range(n_cols):
            responses[0:2 * self.n_elems:2, col] = end_forces[:, 0, col] / 1000.0
            responses[1:2 * self.n_elems:2, col] = -end_forces[:, 2, col] / 1000.0
            moments = np.empty(self.n_nodes)
            moments[0] = end_forces[0, 1, col]
            moments[-1] = -end_forces[-1, 3, col]
            if self.n_nodes > 2:
                moments[1:-1] = (end_forces[1:, 1, col]
                                 - end_forces[:-1, 3, col]) / 2.0
            responses[self.moment_offset:self.moment_offset + self.n_nodes, col] = -moments / 1000.0
            responses[self.deflection_offset:self.deflection_offset + self.n_nodes, col] = displacement[0::2, col]
            responses[self.reaction_offset:, col] = reactions[:, col]

        coeffs = np.zeros((self.n_elems, self.n_responses, 4))
        for e in range(self.n_elems):
            block = responses[:, 4 * e:4 * e + 4]
            coeffs[e] = _fit_cubic(block[:, 0], block[:, 1],
                                   block[:, 2], block[:, 3])
        return coeffs

    # ------------------------------------------------------------------ loads
    def _axle_locations(self, lead: float, axles: Sequence[Axle]):
        positions = []
        distance = 0.0
        for i, axle in enumerate(axles):
            positions.append(lead - distance)
            if i < len(axles) - 1:
                distance += axle.spacing
        elements = []
        xis = []
        for pos in positions:
            if pos < -1e-9 or pos > self.x_nodes[-1] + 1e-9:
                elements.append(-1)
                xis.append(0.0)
                continue
            e = int(np.searchsorted(self.x_nodes, pos, side="right") - 1)
            e = max(0, min(self.n_elems - 1, e))
            le = self.lengths[e]
            xi = 0.0 if le <= 0 else (pos - self.x_nodes[e]) / le
            elements.append(e)
            xis.append(float(max(0.0, min(1.0, xi))))
        return elements, xis

    def response_at(self, lead: float, response: int,
                    weights: Sequence[float], axles: Sequence[Axle],
                    config: LiveLoadConfig, case: str,
                    is_reversed: bool = False
                    ) -> Tuple[float, float]:
        """Return (max, min) for one response at a truck lead position.

        Follows CSA S6-19 Cl. 3.8.4.1(a): axles that reduce the load effect
        are neglected when evaluating max (positive) and min (negative) effects.
        """
        elements, xis = self._axle_locations(lead, axles)
        values = np.empty(len(axles))
        for i, (e, xi) in enumerate(zip(elements, xis)):
            if e < 0:
                values[i] = 0.0
            else:
                values[i] = float(_influence(self.coeffs[e, response], xi))
        w = np.asarray(weights, dtype=float)
        contrib = values * w
        pos = values > 1e-12
        neg = values < -1e-12
        pos_sum = float(np.sum(contrib[pos]))
        neg_sum = float(np.sum(contrib[neg]))
        if case == "lane":
            ltf = float(getattr(config, "lane_truck_factor", LANE_TRUCK_FACTOR))
            return pos_sum * ltf, neg_sum * ltf
        is_auto, _base, effective = resolve_dla(config)
        if not is_auto:
            return pos_sum * (1.0 + effective), neg_sum * (1.0 + effective)
        count_pos = int(np.count_nonzero(pos))
        count_neg = int(np.count_nonzero(neg))
        front_pos = bool(_front_three_active(pos, len(axles), is_reversed))
        front_neg = bool(_front_three_active(neg, len(axles), is_reversed))
        mult = max(0.0, min(1.0, float(config.dla_multiplier)))
        if getattr(config, "wood_dla_reduction", False):
            mult *= WOOD_DLA_FACTOR
        max_value = pos_sum * (1.0 + truck_group_dla(count_pos, front_pos) * mult)
        min_value = neg_sum * (1.0 + truck_group_dla(count_neg, front_neg) * mult)
        return max_value, min_value

    # ----------------------------------------------------------- envelopes
    def udl_envelopes(self, w: float) -> Tuple[np.ndarray, np.ndarray]:
        maximum = np.zeros(self.n_responses)
        minimum = np.zeros(self.n_responses)
        if w <= 0:
            return maximum, minimum
        xis = (np.arange(UDL_SAMPLES) + 0.5) / UDL_SAMPLES
        for e in range(self.n_elems):
            c = self.coeffs[e]
            values = (((c[:, 3, None] * xis + c[:, 2, None]) * xis
                       + c[:, 1, None]) * xis + c[:, 0, None])
            weight = w * self.lengths[e] / UDL_SAMPLES
            maximum += np.sum(np.maximum(values, 0.0), axis=1) * weight
            minimum += np.sum(np.minimum(values, 0.0), axis=1) * weight
        return maximum, minimum

    def influence_line(self, response: int, samples_per_element: int = 16
                       ) -> List[Tuple[float, float]]:
        points: List[Tuple[float, float]] = []
        xis = np.linspace(0.0, 1.0, samples_per_element + 1)
        for e in range(self.n_elems):
            c = self.coeffs[e, response]
            values = (((c[3] * xis + c[2]) * xis + c[1]) * xis + c[0])
            for xi, value in zip(xis, values):
                points.append((float(self.x_nodes[e] + self.lengths[e] * xi),
                               float(value)))
        return points


# --------------------------------------------------------------------------- #
# analysis
# --------------------------------------------------------------------------- #
Progress = Optional[Callable[[float, str], None]]


def _combine_cases(truck: CaseResults, lane: CaseResults) -> CaseResults:
    def combine(a: List[EnvelopePoint], b: List[EnvelopePoint]) -> List[EnvelopePoint]:
        return [EnvelopePoint(pa.x, max(pa.max, pb.max), min(pa.min, pb.min))
                for pa, pb in zip(a, b)]

    reactions = []
    for a, b in zip(truck.reactions, lane.reactions):
        use_lane = b.max > a.max
        reactions.append(ReactionEnvelope(
            a.x, max(a.max, b.max), min(a.min, b.min),
            b.governing_position if use_lane else a.governing_position,
            b.governing_spacing if use_lane else a.governing_spacing))
    diagrams = []
    for a, b in zip(truck.reaction_diagrams, lane.reaction_diagrams):
        diagrams.append([EnvelopePoint(pa.x, max(pa.max, pb.max),
                                       min(pa.min, pb.min))
                         for pa, pb in zip(a, b)])
    return CaseResults(
        shear=combine(truck.shear, lane.shear),
        moment=combine(truck.moment, lane.moment),
        deflection=combine(truck.deflection, lane.deflection),
        reactions=reactions,
        reaction_diagrams=diagrams,
        dla_used=truck.dla_used, dla_auto=truck.dla_auto,
        dla_base=truck.dla_base, dla_multiplier=truck.dla_multiplier)


def analyze(spans: Sequence[Span], axles: Sequence[Axle],
            config: LiveLoadConfig, progress: Progress = None) -> LiveLoadResults:
    if config.truck_model in VEHICLE_PRESETS:
        axles = preset_axles(config.truck_model)
    validate(spans, axles, config)
    config = LiveLoadConfig(**config.__dict__)
    bcl_spacings: List[float] = []
    var_idx = int(getattr(config, "variable_axle", -1))
    if config.truck_model == "BCL-625":
        bcl_spacings = build_bcl_spacings(config.bcl_subdivision)
        var_idx = 2
    elif (0 <= var_idx < len(axles) - 1
          and float(config.variable_max) > float(config.variable_min) + 1e-6):
        bcl_spacings = build_variable_spacings(
            config.variable_min, config.variable_max, config.bcl_subdivision)
    configurations = []
    if bcl_spacings and 0 <= var_idx < len(axles) - 1:
        for spacing in bcl_spacings:
            rows = [Axle(a.load, a.spacing) for a in axles]
            rows[var_idx].spacing = spacing
            configurations.append(rows)
    else:
        configurations = [list(axles)]
    longest = max(configurations, key=lambda rows: sum(a.spacing for a in rows[:-1]))

    if progress:
        progress(0.02, "Assembling beam stiffness...")
    system = BeamSystem(spans, config)
    step, reason = compute_effective_increment(
        spans, longest, config.truck_increment, config.elems_per_span)
    positions = truck_positions(system.supports, longest, step,
                                config.lane_start, config.lane_end)
    progress and progress(0.15, f"Building influence functions ({system.n_elems} elements)...")

    udl_cache: Dict[float, Tuple[np.ndarray, np.ndarray]] = {}

    def udl(w: float):
        if w not in udl_cache:
            udl_cache[w] = system.udl_envelopes(w)
        return udl_cache[w]

    def truck_case(label: str, factor: float, w_udl: float,
                   auto_dla: bool) -> CaseResults:
        n_pos = len(positions)
        maxima = np.zeros(system.n_responses)
        minima = np.zeros(system.n_responses)
        gov_max = np.zeros(system.n_responses)
        gov_min = np.zeros(system.n_responses)
        hist_max = np.full((n_pos, system.n_supports), -np.inf)
        hist_min = np.full((n_pos, system.n_supports), np.inf)
        gov_spacing_max = np.zeros(system.n_supports)
        gov_spacing_min = np.zeros(system.n_supports)
        _, _, eff_dla = resolve_dla(config)
        mult = max(0.0, min(1.0, float(config.dla_multiplier)))
        if getattr(config, "wood_dla_reduction", False):
            mult *= WOOD_DLA_FACTOR
        for idx, lead in enumerate(positions):
            if progress and idx % max(1, n_pos // 30) == 0:
                progress(0.18 + 0.64 * idx / max(1, n_pos),
                         f"{label}: truck position {idx + 1}/{n_pos}")
            local_max = np.full(system.n_responses, -np.inf)
            local_min = np.full(system.n_responses, np.inf)
            local_spacing_max = np.zeros(system.n_supports)
            local_spacing_min = np.zeros(system.n_supports)
            for ci, rows in enumerate(configurations):
                spacing = bcl_spacings[ci] if bcl_spacings else 0.0
                for direction, is_rev, _dname in _directions_for(rows, config.direction_mode):
                    elements, xis = system._axle_locations(lead, direction)
                    vals = np.zeros((len(direction), system.n_responses))
                    for i, (e, xi) in enumerate(zip(elements, xis)):
                        if e >= 0:
                            vals[i] = _influence(system.coeffs[e], xi)
                    weights = np.array([a.load for a in direction]) * factor
                    contrib = vals * weights[:, None]
                    # CSA S6-19 Cl. 3.8.4.1(a): neglect axles that reduce load effect
                    pos_mask = vals > 1e-12
                    neg_mask = vals < -1e-12
                    pos_sum = np.where(pos_mask, contrib, 0.0).sum(axis=0)
                    neg_sum = np.where(neg_mask, contrib, 0.0).sum(axis=0)
                    if label == "Lane":
                        case_max = pos_sum
                        case_min = neg_sum
                    elif not auto_dla:
                        case_max = pos_sum * (1.0 + eff_dla)
                        case_min = neg_sum * (1.0 + eff_dla)
                    else:
                        count_pos = pos_mask.sum(axis=0)
                        count_neg = neg_mask.sum(axis=0)
                        front_pos = _front_three_active(
                            pos_mask, len(direction), is_rev)
                        front_neg = _front_three_active(
                            neg_mask, len(direction), is_rev)
                        dla_max = _dla_vec(count_pos, front_pos)
                        dla_min = _dla_vec(count_neg, front_neg)
                        case_max = pos_sum * (1.0 + dla_max * mult)
                        case_min = neg_sum * (1.0 + dla_min * mult)
                    better = case_max > local_max
                    local_max[better] = case_max[better]
                    local_spacing_max[better[system.reaction_offset:]] = spacing
                    better = case_min < local_min
                    local_min[better] = case_min[better]
                    local_spacing_min[better[system.reaction_offset:]] = spacing
            better = local_max > maxima
            maxima[better] = local_max[better]
            gov_max[better] = lead
            reaction_better = better[system.reaction_offset:]
            gov_spacing_max[reaction_better] = local_spacing_max[reaction_better]
            better = local_min < minima
            minima[better] = local_min[better]
            gov_min[better] = lead
            reaction_better = better[system.reaction_offset:]
            gov_spacing_min[reaction_better] = local_spacing_min[reaction_better]
            hist_max[idx] = local_max[system.reaction_offset:]
            hist_min[idx] = local_min[system.reaction_offset:]

        udl_max, udl_min = udl(w_udl)
        maxima += udl_max
        minima += udl_min
        hist_max += udl_max[system.reaction_offset:]
        hist_min += udl_min[system.reaction_offset:]

        # Refine every sampled extremum with a local 9-point search.
        if progress:
            progress(0.84, f"{label}: refining governing truck positions...")
        for r in range(system.n_responses):
            p = gov_max[r]
            lo = max(positions[0], p - step)
            hi = min(positions[-1], p + step)
            best = maxima[r]
            best_p = p
            for q in np.linspace(lo, hi, 9):
                if abs(q - p) < 1e-12:
                    continue
                candidate = _case_scalar(system, q, r, configurations, factor,
                                         config, label, auto_dla)
                if candidate[0] + udl_max[r] > best:
                    best, best_p = candidate[0] + udl_max[r], float(q)
            maxima[r] = best
            gov_max[r] = best_p

            p = gov_min[r]
            lo = max(positions[0], p - step)
            hi = min(positions[-1], p + step)
            best = minima[r]
            best_p = p
            for q in np.linspace(lo, hi, 9):
                if abs(q - p) < 1e-12:
                    continue
                candidate = _case_scalar(system, q, r, configurations, factor,
                                         config, label, auto_dla)
                if candidate[1] + udl_min[r] < best:
                    best, best_p = candidate[1] + udl_min[r], float(q)
            minima[r] = best
            gov_min[r] = best_p

        maxima = np.maximum(maxima, minima)
        shear = [EnvelopePoint(float(system.x_shear[i]), float(maxima[i]),
                               float(minima[i]))
                 for i in range(2 * system.n_elems)]
        moment = [EnvelopePoint(float(system.x_nodes[i]),
                                float(maxima[system.moment_offset + i]),
                                float(minima[system.moment_offset + i]))
                  for i in range(system.n_nodes)]
        deflection = [EnvelopePoint(float(system.x_nodes[i]),
                                    float(maxima[system.deflection_offset + i]),
                                    float(minima[system.deflection_offset + i]))
                      for i in range(system.n_nodes)]
        reactions = [
            ReactionEnvelope(
                support,
                float(maxima[system.reaction_offset + s]),
                float(minima[system.reaction_offset + s]),
                float(gov_max[system.reaction_offset + s]),
                (float(gov_spacing_max[s]) if bcl_spacings else None))
            for s, support in enumerate(system.supports)]
        diagrams = [
            [EnvelopePoint(float(positions[i]), float(hist_max[i, s]),
                           float(hist_min[i, s]))
             for i in range(n_pos)]
            for s in range(system.n_supports)]
        if label == "Lane":
            dla_used, dla_auto, dla_base, dla_mult = 0.0, False, 0.0, 1.0
        else:
            auto, base, eff = resolve_dla(config)
            dla_used = 0.0 if auto else eff
            dla_auto, dla_base, dla_mult = auto, base, mult
        return CaseResults(shear, moment, deflection, reactions, diagrams,
                           dla_used, dla_auto, dla_base, dla_mult)

    truck: Optional[CaseResults] = None
    lane: Optional[CaseResults] = None
    if config.load_case in ("truck", "envelope"):
        auto = config.dla_override is None
        truck = truck_case("Truck", 1.0, 0.0, auto)
    if config.load_case in ("lane", "envelope"):
        ltf = float(getattr(config, "lane_truck_factor", LANE_TRUCK_FACTOR))
        lane = truck_case("Lane", ltf, config.lane_udl, False)
    cases: Dict[str, CaseResults] = {}
    if truck:
        cases["truck"] = truck
    if lane:
        cases["lane"] = lane
    if truck and lane:
        cases["envelope"] = _combine_cases(truck, lane)
    if config.load_case not in cases:
        raise ValueError("The selected load case was not calculated.")
    selected = cases[config.load_case]
    influence = {
        "moment_mid": system.influence_line(
            system.moment_offset + system.n_nodes // 2),
        "shear_left": system.influence_line(0),
        "reaction_0": system.influence_line(system.reaction_offset),
    }
    if progress:
        progress(1.0, "Live load analysis complete.")
    return LiveLoadResults(
        load_case=config.load_case, cases=cases, spans=list(spans),
        axles=list(axles), config=config,
        x_nodes=[float(v) for v in system.x_nodes],
        support_positions=list(system.supports),
        truck_positions=positions, increment_used=step,
        base_increment=config.truck_increment, increment_reason=reason,
        bcl_spacings=bcl_spacings, influence=influence,
        log=f"Responses: {system.n_responses}, unit-load influence solves: "
            f"{4 * system.n_elems}, UDL samples: {UDL_SAMPLES} per element.")


def _dla_vec(counts: np.ndarray, front_three: np.ndarray) -> np.ndarray:
    result = np.full(counts.shape, DLA_FACTOR, dtype=float)
    result = np.where(counts == 1, 0.40, result)
    result = np.where(counts == 2, 0.30, result)
    result = np.where((counts == 3) & front_three, 0.30, result)
    result = np.where(counts <= 0, 0.0, result)
    return result


def _case_scalar(system: BeamSystem, lead: float, response: int,
                 configurations: Sequence[Sequence[Axle]], factor: float,
                 config: LiveLoadConfig, label: str, auto_dla: bool
                 ) -> Tuple[float, float]:
    best_max = -np.inf
    best_min = np.inf
    _, _, eff = resolve_dla(config)
    mult = max(0.0, min(1.0, float(config.dla_multiplier)))
    if getattr(config, "wood_dla_reduction", False):
        mult *= WOOD_DLA_FACTOR
    for rows in configurations:
        for direction, is_rev, _dname in _directions_for(rows, config.direction_mode):
            elements, xis = system._axle_locations(lead, direction)
            values = np.empty(len(direction))
            for i, (e, xi) in enumerate(zip(elements, xis)):
                values[i] = (0.0 if e < 0
                             else float(_influence(system.coeffs[e, response], xi)))
            weights = np.array([a.load for a in direction]) * factor
            contrib = values * weights
            pos = values > 1e-12
            neg = values < -1e-12
            pos_sum = float(np.sum(contrib[pos]))
            neg_sum = float(np.sum(contrib[neg]))
            if label == "Lane":
                best_max = max(best_max, pos_sum)
                best_min = min(best_min, neg_sum)
                continue
            if not auto_dla:
                best_max = max(best_max, pos_sum * (1.0 + eff))
                best_min = min(best_min, neg_sum * (1.0 + eff))
                continue
            count_pos = int(np.count_nonzero(pos))
            count_neg = int(np.count_nonzero(neg))
            front_pos = bool(_front_three_active(pos, len(direction), is_rev))
            front_neg = bool(_front_three_active(neg, len(direction), is_rev))
            max_value = pos_sum * (1.0 + truck_group_dla(count_pos, front_pos) * mult)
            min_value = neg_sum * (1.0 + truck_group_dla(count_neg, front_neg) * mult)
            best_max = max(best_max, max_value)
            best_min = min(best_min, min_value)
    return best_max, best_min


# --------------------------------------------------------------------------- #
# import from a selected beam chain
# --------------------------------------------------------------------------- #
def chain_geometry(project, selected: Iterable[int],
                   direction_axis: str = "auto"):
    """Order selected beam elements into a single-node-wide path.

    Handles both unbranched chains and collinear girder lines inside a
    branched grillage (delegating to :func:`app.renumber.sort_element_path`).
    Returns ``{"points": [(distance_m, xyz), ...], "element_tags": [...],
    "node_tags": [...]}`` or ``None`` when no continuous path exists.
    """
    from .renumber import sort_element_path
    tags = [int(t) for t in selected if int(t) in project.elements]
    edges = []
    for tag in tags:
        e = project.elements[tag]
        if e.kind in ("beam", "force_beam", "disp_beam") and len(e.nodes) >= 2:
            edges.append((tag, int(e.nodes[0]), int(e.nodes[1])))
    if not edges:
        return None
    adjacency: Dict[int, List[Tuple[int, int]]] = {}
    for tag, a, b in edges:
        adjacency.setdefault(a, []).append((b, tag))
        adjacency.setdefault(b, []).append((a, tag))
    endpoints = [node for node, links in adjacency.items() if len(links) == 1]
    if len(endpoints) == 2 and all(len(v) <= 2 for v in adjacency.values()):
        # Fast exact unbranched chain path
        start = min(endpoints)
        node_path = [start]
        edge_path: List[int] = []
        used = set()
        current = start
        while len(used) < len(edges):
            options = [(nxt, tag) for nxt, tag in adjacency.get(current, [])
                       if tag not in used]
            if not options:
                break
            nxt, tag = options[0]
            used.add(tag)
            edge_path.append(tag)
            node_path.append(nxt)
            current = nxt
        if len(used) == len(edges) and len(node_path) == len(edges) + 1 and node_path[0] != node_path[-1]:
            points = [(0.0, project.node_xyz(node_path[0]))]
            distance = 0.0
            for i in range(1, len(node_path)):
                distance += project.element_length(
                    project.elements[edge_path[i - 1]]) / 1000.0
                points.append((distance, project.node_xyz(node_path[i])))
            return {"points": points, "element_tags": edge_path,
                    "node_tags": node_path}
    # Branched selection (e.g., girder with cross-beams): trace collinear path
    ax = direction_axis if direction_axis in ("+X", "-X", "+Y", "-Y", "+Z", "-Z") else "+X"
    res = sort_element_path(project, [t for t, _, _ in edges], axis=ax)
    if res is None or not res.get("element_tags"):
        return None
    return {
        "points": res["points"],
        "element_tags": res["element_tags"],
        "node_tags": res["node_tags"],
    }


def beam_chain_from_project(project, selected: Iterable[int]
                            ) -> Optional[Tuple[List[Span], float, float, str]]:
    """Return spans, E (Pa), I (m4) and a note for a selected beam chain."""
    tags = [int(t) for t in selected if int(t) in project.elements]
    edges = []
    for tag in tags:
        e = project.elements[tag]
        if e.kind == "beam" and len(e.nodes) >= 2:
            edges.append((tag, int(e.nodes[0]), int(e.nodes[1])))
    if not edges:
        return None
    adjacency: Dict[int, List[Tuple[int, int]]] = {}
    for tag, a, b in edges:
        adjacency.setdefault(a, []).append((b, tag))
        adjacency.setdefault(b, []).append((a, tag))
    # Largest connected component of the selected beams.
    seen = set()
    components: List[set] = []
    for node in adjacency:
        if node in seen:
            continue
        stack = [node]
        comp = set()
        seen.add(node)
        while stack:
            cur = stack.pop()
            comp.add(cur)
            for nxt, _tag in adjacency[cur]:
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        components.append(comp)
    nodes = max(components, key=len)

    def farthest(start: int) -> Tuple[int, Dict[int, int]]:
        queue = [(start, None)]
        distance = {start: 0.0}
        previous: Dict[int, Optional[int]] = {start: None}
        while queue:
            cur, parent = queue.pop(0)
            for nxt, tag in adjacency.get(cur, []):
                if nxt == parent or nxt not in nodes or nxt in distance:
                    continue
                distance[nxt] = distance[cur] + project.element_length(
                    project.elements[tag]) / 1000.0
                previous[nxt] = cur
                queue.append((nxt, cur))
        end = max(distance, key=distance.get)
        return end, previous

    start = next(iter(nodes))
    end1, _ = farthest(start)
    end2, previous = farthest(end1)
    path = []
    cur = end2
    while cur is not None:
        path.append(cur)
        cur = previous.get(cur)
    path.reverse()
    if len(path) < 2:
        return None
    support_positions = [0.0]
    distances = [0.0]
    cumulative = 0.0
    e_by_pair = {(min(a, b), max(a, b)): tag for tag, a, b in edges}
    e_tag = None
    material = None
    section = None
    for a, b in zip(path[:-1], path[1:]):
        tag = e_by_pair.get((min(a, b), max(a, b)))
        if tag is None:
            return None
        element = project.elements[tag]
        if e_tag is None:
            e_tag = tag
        cumulative += project.element_length(element) / 1000.0
        distances.append(cumulative)
        if any(project.nodes[b].support):
            support_positions.append(cumulative)
    if support_positions[-1] < cumulative - 1e-9:
        support_positions.append(cumulative)
    support_positions = sorted(set(round(v, 9) for v in support_positions))
    spans = [Span(b - a) for a, b in zip(support_positions[:-1],
                                        support_positions[1:])
             if b - a > 1e-9]
    if not spans:
        return None
    e_values = []
    i_values = []
    for tag, a, b in edges:
        if tag not in tags:
            continue
        element = project.elements[tag]
        material = project.material_of(element)
        section = project.section_of(element)
        e_values.append(float(material.E) * 1.0e9)  # kN/mm2 -> Pa
        i_values.append(float(section.Iy) * 1.0e-12)  # mm4 -> m4
    if not e_values or not i_values:
        return None
    E = sum(e_values) / len(e_values)
    I = sum(i_values) / len(i_values)
    note = (f"Beam chain: {len(edges)} element(s), {len(spans)} span(s), "
            f"{sum(s.length for s in spans):g} m; E={E / 1e9:g} GPa, "
            f"I={I:.6g} m4 (mean of the chain members).")
    return spans, E, I, note


# =========================================================================== #
# 3D OpenSees Moving-Load Engine (Transverse Distribution & Vertical Curves)
# =========================================================================== #
STATIONS_3D: Tuple[float, ...] = (0.0, 0.25, 0.5, 0.75, 1.0)
COMPONENTS_3D: Tuple[str, ...] = ("Fx", "Vy", "Vz", "Mx", "My", "Mz")


def _v_sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _v_dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _v_cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def _v_norm(a):
    mag = math.sqrt(_v_dot(a, a))
    if mag < 1e-12:
        return (0.0, 0.0, 0.0)
    return (a[0] / mag, a[1] / mag, a[2] / mag)


def _tri_barycentric_xy(px: float, py: float, p0, p1, p2) -> Optional[Tuple[float, float, float]]:
    """Return 2D barycentric weights (l0, l1, l2) in XY if point is inside triangle."""
    x0, y0 = p0[0], p0[1]
    x1, y1 = p1[0], p1[1]
    x2, y2 = p2[0], p2[1]
    det = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
    if abs(det) < 1e-9:
        return None
    l0 = ((y1 - y2) * (px - x2) + (x2 - x1) * (py - y2)) / det
    l1 = ((y2 - y0) * (px - x2) + (x0 - x2) * (py - y2)) / det
    l2 = 1.0 - l0 - l1
    tol = -1e-4
    if l0 < tol or l1 < tol or l2 < tol:
        return None
    l0, l1, l2 = max(0.0, l0), max(0.0, l1), max(0.0, l2)
    s = l0 + l1 + l2
    if s <= 1e-12:
        return None
    return (l0 / s, l1 / s, l2 / s)


def _quad_shape_xy(px: float, py: float, p0, p1, p2, p3
                   ) -> Optional[Tuple[float, float, float, float]]:
    """Return 4-node bilinear shape functions (N0..N3) for (px, py) inside quad."""
    xs = (p0[0], p1[0], p2[0], p3[0])
    ys = (p0[1], p1[1], p2[1], p3[1])
    if (px < min(xs) - 1.0 or px > max(xs) + 1.0
            or py < min(ys) - 1.0 or py > max(ys) + 1.0):
        return None
    xi, eta = 0.0, 0.0
    for _ in range(10):
        n0 = 0.25 * (1.0 - xi) * (1.0 - eta)
        n1 = 0.25 * (1.0 + xi) * (1.0 - eta)
        n2 = 0.25 * (1.0 + xi) * (1.0 + eta)
        n3 = 0.25 * (1.0 - xi) * (1.0 + eta)
        fx = n0 * xs[0] + n1 * xs[1] + n2 * xs[2] + n3 * xs[3] - px
        fy = n0 * ys[0] + n1 * ys[1] + n2 * ys[2] + n3 * ys[3] - py
        if abs(fx) < 1e-6 and abs(fy) < 1e-6:
            break
        dx_dxi = 0.25 * (-(1.0 - eta) * xs[0] + (1.0 - eta) * xs[1]
                         + (1.0 + eta) * xs[2] - (1.0 + eta) * xs[3])
        dx_deta = 0.25 * (-(1.0 - xi) * xs[0] - (1.0 + xi) * xs[1]
                          + (1.0 + xi) * xs[2] + (1.0 - xi) * xs[3])
        dy_dxi = 0.25 * (-(1.0 - eta) * ys[0] + (1.0 - eta) * ys[1]
                         + (1.0 + eta) * ys[2] - (1.0 + eta) * ys[3])
        dy_deta = 0.25 * (-(1.0 - xi) * ys[0] - (1.0 + xi) * ys[1]
                          + (1.0 + xi) * ys[2] + (1.0 - xi) * ys[3])
        det = dx_dxi * dy_deta - dx_deta * dy_dxi
        if abs(det) < 1e-9:
            break
        dxi = (dy_deta * fx - dx_deta * fy) / det
        deta = (-dy_dxi * fx + dx_dxi * fy) / det
        xi -= dxi
        eta -= deta
        if abs(xi) > 5.0 or abs(eta) > 5.0:
            break
    if -1.002 <= xi <= 1.002 and -1.002 <= eta <= 1.002:
        xi = max(-1.0, min(1.0, xi))
        eta = max(-1.0, min(1.0, eta))
        n0 = 0.25 * (1.0 - xi) * (1.0 - eta)
        n1 = 0.25 * (1.0 + xi) * (1.0 - eta)
        n2 = 0.25 * (1.0 + xi) * (1.0 + eta)
        n3 = 0.25 * (1.0 - xi) * (1.0 + eta)
        return (n0, n1, n2, n3)
    # Fallback: two-triangle decomposition
    b1 = _tri_barycentric_xy(px, py, p0, p1, p2)
    if b1 is not None:
        return (b1[0], b1[1], b1[2], 0.0)
    b2 = _tri_barycentric_xy(px, py, p0, p2, p3)
    if b2 is not None:
        return (b2[0], 0.0, b2[1], b2[2])
    return None


@dataclass
class WheelTransferTarget:
    """Statics-preserving load transfer of a unit downward wheel (1 kN in -Z)."""
    mode_used: str = "none"
    beam_points: List[Tuple[int, float, float]] = field(default_factory=list)
    nodal_loads: List[Tuple[int, Tuple[float, float, float, float, float, float]]] = field(default_factory=list)


def _beam_deck_candidates(project, candidate_elements: Optional[Sequence[int]] = None):
    """Return non-vertical beam elements eligible for deck load transfer."""
    pool = (list(candidate_elements) if candidate_elements
            else list(project.elements.keys()))
    beams = []
    for tag in pool:
        e = project.elements.get(int(tag))
        if e is None or e.kind not in ("beam", "force_beam", "disp_beam"):
            continue
        if len(e.nodes) < 2 or e.nodes[0] not in project.nodes or e.nodes[1] not in project.nodes:
            continue
        p = project.node_xyz(e.nodes[0])
        q = project.node_xyz(e.nodes[1])
        d = _v_sub(q, p)
        L = math.sqrt(_v_dot(d, d))
        if L < 1e-6:
            continue
        # Exclude steep columns/piers (slope > ~45 deg)
        if abs(d[2]) / L > 0.72:
            continue
        beams.append((e, p, q, d, L))
    return beams


def _shell_deck_candidates(project, candidate_elements: Optional[Sequence[int]] = None):
    """Return non-vertical shell elements eligible for deck load transfer."""
    pool = (list(candidate_elements) if candidate_elements
            else list(project.elements.keys()))
    shells = []
    for tag in pool:
        e = project.elements.get(int(tag))
        if e is None or e.kind != "shell" or len(e.nodes) < 3:
            continue
        if any(n not in project.nodes for n in e.nodes):
            continue
        pts = [project.node_xyz(n) for n in e.nodes[:4]]
        nrm = _v_norm(_v_cross(_v_sub(pts[1], pts[0]), _v_sub(pts[2], pts[0])))
        if abs(nrm[2]) < 0.35:
            continue  # wall / web shell, not bridge deck
        shells.append((e, pts))
    return shells


def wheel_load_transfer(
    project,
    wheel_xyz: Tuple[float, float, float],
    tangent: Tuple[float, float, float],
    lateral: Tuple[float, float, float],
    mode: str = "auto",
    candidate_elements: Optional[Sequence[int]] = None,
    ref_elements: Sequence[int] = (),
    _cache: Optional[dict] = None,
) -> WheelTransferTarget:
    """Transfer a unit downward wheel load (1.0 kN in -Z) at *wheel_xyz* to 3D elements.

    Supports:
    - ``"shell"``: direct 3D deck shell barycentric / bilinear shape-function transfer.
    - ``"lever"``: multi-girder transverse lever rule (including cantilever overhang).
    - ``"cross_beam"``: transfer onto transverse cross-beams / diaphragms.
    - ``"spine"``: single-girder eccentric transfer with exact 3D ``r x F`` torque.
    - ``"auto"``: shell if covered -> lever rule if >=2 girders -> cross-beam -> spine.
    """
    if _cache is None:
        _cache = {}
    if "shells" not in _cache:
        _cache["shells"] = _shell_deck_candidates(project, candidate_elements)
    if "beams" not in _cache:
        _cache["beams"] = _beam_deck_candidates(project, candidate_elements)
    if "ref_beams" not in _cache:
        _cache["ref_beams"] = (
            _beam_deck_candidates(project, ref_elements) if ref_elements else []
        )
    shells = _cache["shells"]
    beams = _cache["beams"]
    ref_beams = _cache["ref_beams"]

    wx, wy, wz = float(wheel_xyz[0]), float(wheel_xyz[1]), float(wheel_xyz[2])
    t_xy = _v_norm((tangent[0], tangent[1], 0.0))
    if _v_dot(t_xy, t_xy) < 0.5:
        t_xy = (1.0, 0.0, 0.0)
    n_xy = (-t_xy[1], t_xy[0], 0.0)
    if _v_dot(n_xy, (lateral[0], lateral[1], 0.0)) < 0.0:
        n_xy = (-n_xy[0], -n_xy[1], 0.0)

    mode_raw = str(mode or "auto").lower()
    mode_l = {
        "direct_3d": "shell",
        "lever_rule": "lever",
        "spine_eccentric": "spine",
    }.get(mode_raw, mode_raw)

    # 1. Deck shell surface transfer -----------------------------------------
    if mode_l in ("auto", "shell") and shells:
        best_shell = None
        best_dz = float("inf")
        for e, pts in shells:
            if len(pts) >= 4:
                weights = _quad_shape_xy(wx, wy, pts[0], pts[1], pts[2], pts[3])
                used_nodes = e.nodes[:4]
            else:
                weights = _tri_barycentric_xy(wx, wy, pts[0], pts[1], pts[2])
                used_nodes = e.nodes[:3]
            if weights is None:
                continue
            z_surf = sum(w * p[2] for w, p in zip(weights, pts))
            dz = abs(z_surf - wz)
            if dz < best_dz:
                best_dz = dz
                best_shell = (used_nodes, weights)
        if best_shell is not None:
            used_nodes, weights = best_shell
            nloads = []
            for ntag, w in zip(used_nodes, weights):
                if abs(w) > 1e-9:
                    nloads.append((int(ntag), (0.0, 0.0, -float(w), 0.0, 0.0, 0.0)))
            return WheelTransferTarget(mode_used="shell", nodal_loads=nloads)

    # Partition deck beams into longitudinal girders & transverse cross-beams
    long_beams = []
    cross_beams = []
    for item in beams:
        _e, _p, _q, d, _L = item
        d_xy = _v_norm((d[0], d[1], 0.0))
        align_t = abs(_v_dot(d_xy, t_xy))
        align_n = abs(_v_dot(d_xy, n_xy))
        if align_t >= 0.50 and align_t >= align_n:
            long_beams.append(item)
        elif align_n >= 0.50:
            cross_beams.append(item)

    # 2. Cross-beam transfer --------------------------------------------------
    if mode_l == "cross_beam" and cross_beams:
        hits = []
        for e, p, q, d, _L in cross_beams:
            dxy_len2 = d[0] * d[0] + d[1] * d[1]
            if dxy_len2 < 1e-6:
                continue
            u = ((wx - p[0]) * d[0] + (wy - p[1]) * d[1]) / dxy_len2
            if u < -0.05 or u > 1.05:
                continue
            u_c = max(0.0, min(1.0, u))
            qx = p[0] + u_c * d[0]
            qy = p[1] + u_c * d[1]
            qz = p[2] + u_c * d[2]
            s_diff = (qx - wx) * t_xy[0] + (qy - wy) * t_xy[1]
            dz = abs(qz - wz)
            hits.append((s_diff, dz, e.tag, u_c))
        if hits:
            left = [h for h in hits if h[0] <= 1e-3]
            right = [h for h in hits if h[0] >= -1e-3]
            if left and right:
                hl = max(left, key=lambda h: (h[0], -h[1]))
                hr = min(right, key=lambda h: (h[0], h[1]))
                span = hr[0] - hl[0]
                if span > 1e-3:
                    wl = hr[0] / span
                    wr = -hl[0] / span
                    return WheelTransferTarget(
                        mode_used="cross_beam",
                        beam_points=[(hl[2], hl[3], wl), (hr[2], hr[3], wr)],
                    )
                return WheelTransferTarget(
                    mode_used="cross_beam",
                    beam_points=[(hl[2], hl[3], 1.0)],
                )
            closest = min(hits, key=lambda h: (abs(h[0]), h[1]))
            return WheelTransferTarget(
                mode_used="cross_beam",
                beam_points=[(closest[2], closest[3], 1.0)],
            )

    # 3. Multi-girder transverse Lever Rule ----------------------------------
    if mode_l in ("auto", "lever") and long_beams:
        slice_hits = []
        for e, p, q, d, _L in long_beams:
            sa = (p[0] - wx) * t_xy[0] + (p[1] - wy) * t_xy[1]
            sb = (q[0] - wx) * t_xy[0] + (q[1] - wy) * t_xy[1]
            if (sa > 1.0 and sb > 1.0) or (sa < -1.0 and sb < -1.0):
                continue
            denom = sb - sa
            if abs(denom) < 1e-6:
                continue
            u = -sa / denom
            if u < -0.005 or u > 1.005:
                continue
            u_c = max(0.0, min(1.0, u))
            qx = p[0] + u_c * d[0]
            qy = p[1] + u_c * d[1]
            qz = p[2] + u_c * d[2]
            y_rel = (qx - wx) * n_xy[0] + (qy - wy) * n_xy[1]
            dz = abs(qz - wz)
            slice_hits.append((y_rel, dz, e.tag, u_c, (qx, qy, qz)))

        # Deduplicate hits on shared girder interior nodes (same transverse line)
        if slice_hits:
            slice_hits.sort(key=lambda h: (h[0], h[1]))
            girders = []
            for h in slice_hits:
                if girders and abs(h[0] - girders[-1][0]) < 50.0:
                    # Keep the one with smaller dz or closer to interior u
                    if h[1] < girders[-1][1] - 1.0:
                        girders[-1] = h
                else:
                    girders.append(h)

            if len(girders) >= 2:
                # Check if wheel (y_rel == 0) is bracketed between two girders
                neg = [g for g in girders if g[0] <= 1e-6]
                pos = [g for g in girders if g[0] >= -1e-6]
                if neg and pos:
                    g_r = neg[-1]   # closest girder to right (y_rel <= 0)
                    g_l = pos[0]    # closest girder to left  (y_rel >= 0)
                    if g_l[2] == g_r[2] and abs(g_l[0] - g_r[0]) < 1e-3:
                        return WheelTransferTarget(
                            mode_used="lever",
                            beam_points=[(g_l[2], g_l[3], 1.0)],
                        )
                    spacing = g_l[0] - g_r[0]
                    if spacing > 1e-3:
                        w_r = g_l[0] / spacing
                        w_l = -g_r[0] / spacing
                        pts = []
                        if abs(w_r) > 1e-9:
                            pts.append((g_r[2], g_r[3], w_r))
                        if abs(w_l) > 1e-9:
                            pts.append((g_l[2], g_l[3], w_l))
                        return WheelTransferTarget(mode_used="lever", beam_points=pts)
                # Cantilever overhang beyond outermost girder: statics lever rule
                if not neg:
                    # Wheel is to the right of all girders: g0 < g1
                    g0, g1 = girders[0], girders[1]
                    spacing = g1[0] - g0[0]
                    d_ov = g0[0]
                else:
                    # Wheel is to the left of all girders: g_{-2} < g_{-1} < 0
                    g0, g1 = girders[-1], girders[-2]
                    spacing = g0[0] - g1[0]
                    d_ov = -g0[0]
                if spacing > 1e-3 and d_ov <= 1.5 * spacing:
                    w_outer = (spacing + d_ov) / spacing
                    w_inner = -d_ov / spacing
                    return WheelTransferTarget(
                        mode_used="lever",
                        beam_points=[(g0[2], g0[3], w_outer),
                                     (g1[2], g1[3], w_inner)],
                    )

    # 4. Single-girder Spine Eccentric Transfer (with exact 3D r x F torque) --
    pool = ref_beams if (mode_l == "spine" and ref_beams) else (long_beams or beams)
    best = None
    best_dist = float("inf")
    for e, p, q, d, _L in pool:
        dxy2 = d[0] * d[0] + d[1] * d[1]
        if dxy2 < 1e-6:
            continue
        u = ((wx - p[0]) * d[0] + (wy - p[1]) * d[1]) / dxy2
        u_c = max(0.0, min(1.0, u))
        qx = p[0] + u_c * d[0]
        qy = p[1] + u_c * d[1]
        qz = p[2] + u_c * d[2]
        # Prefer elements covering the longitudinal coordinate
        s_pen = abs((qx - wx) * t_xy[0] + (qy - wy) * t_xy[1])
        lat_d = abs((qx - wx) * n_xy[0] + (qy - wy) * n_xy[1])
        score = s_pen * 10.0 + lat_d + 0.1 * abs(qz - wz)
        if score < best_dist:
            best_dist = score
            best = (e, u_c, (qx, qy, qz))
    if best is None:
        return WheelTransferTarget(mode_used="none")
    e, u_c, qpt = best
    # Eccentric moment M = r x F where r = (W - Q), F = (0, 0, -1) kN
    rx, ry = wx - qpt[0], wy - qpt[1]
    mx = -ry      # (ry * (-1) - rz * 0)
    my = rx       # (rz * 0 - rx * (-1))
    nloads = []
    if abs(mx) > 1.0 or abs(my) > 1.0:
        w_i = 1.0 - u_c
        w_j = u_c
        if w_i > 1e-6:
            nloads.append((int(e.nodes[0]), (0.0, 0.0, 0.0, mx * w_i, my * w_i, 0.0)))
        if w_j > 1e-6:
            nloads.append((int(e.nodes[1]), (0.0, 0.0, 0.0, mx * w_j, my * w_j, 0.0)))
    return WheelTransferTarget(
        mode_used="spine",
        beam_points=[(e.tag, u_c, 1.0)],
        nodal_loads=nloads,
    )


@dataclass
class MovingLoad3DResults:
    """Full 3D OpenSees moving-load envelope results across all bridge members."""
    case_name: str
    stations: Tuple[float, ...] = STATIONS_3D
    # elem_tag -> component ("Fx".."Mz") -> [val at s0, ..., val at s4]
    element_max: Dict[int, Dict[str, List[float]]] = field(default_factory=dict)
    element_min: Dict[int, Dict[str, List[float]]] = field(default_factory=dict)
    element_kind: Dict[int, str] = field(default_factory=dict)
    disp_max: Dict[int, List[float]] = field(default_factory=dict)
    disp_min: Dict[int, List[float]] = field(default_factory=dict)
    reaction_max: Dict[int, List[float]] = field(default_factory=dict)
    reaction_min: Dict[int, List[float]] = field(default_factory=dict)
    # (elem_tag, component, "max"|"min") -> governing placement dict
    governing: Dict[Tuple[int, str, str], dict] = field(default_factory=dict)
    lane_summaries: Dict[int, dict] = field(default_factory=dict)
    max_disp: float = 0.0
    log: str = ""

    def _build_static_results(self, extreme: str):
        from .opsgen import StaticResults
        is_max = (extreme == "max")
        e_map = self.element_max if is_max else self.element_min
        d_map = self.disp_max if is_max else self.disp_min
        r_map = self.reaction_max if is_max else self.reaction_min
        element_forces: Dict[int, List[float]] = {}
        for tag, comps in e_map.items():
            kind = self.element_kind.get(tag, "beam")
            if kind in ("truss", "cable"):
                fx = comps.get("Fx", [0.0])
                element_forces[tag] = [float(fx[0])]
                continue
            # Pack 12 local end-force entries consistent with beamdiagram._station_value:
            # At i-end (idx 0): Fx=-f[0], Vy=-f[1], Vz=-f[2], Mx=-f[3], My=f[4], Mz=-f[5]
            # At j-end (idx -1): mirror signs into f[6..11]
            fx = comps.get("Fx", [0.0, 0.0])
            vy = comps.get("Vy", [0.0, 0.0])
            vz = comps.get("Vz", [0.0, 0.0])
            mx = comps.get("Mx", [0.0, 0.0])
            my = comps.get("My", [0.0, 0.0])
            mz = comps.get("Mz", [0.0, 0.0])
            # For end-force compatibility with design checks that scan max(abs(ends)),
            # use station peak at end i when interior governs and ends are smaller.
            def _peak(vals):
                return max(vals) if is_max else min(vals)
            element_forces[tag] = [
                -float(fx[0]), -float(vy[0]), -float(vz[0]),
                -float(mx[0]), float(my[0]), -float(mz[0]),
                float(_peak(fx)), float(_peak(vy)), float(_peak(vz)),
                float(_peak(mx)), -float(_peak(my)), float(_peak(mz)),
            ]
        disps = {t: list(v) for t, v in d_map.items()}
        reacts = {t: list(v) for t, v in r_map.items()}
        md = max((max(abs(x) for x in v) for v in disps.values()), default=0.0)
        suffix = "Max" if is_max else "Min"
        return StaticResults(
            scenario=f"{self.case_name} ({suffix})",
            displacements=disps,
            reactions=reacts,
            element_forces=element_forces,
            element_kind=dict(self.element_kind),
            max_disp=md,
            log=self.log,
        )

    def max_static_results(self):
        return self._build_static_results("max")

    def min_static_results(self):
        return self._build_static_results("min")

    def envelope_summary_rows(self, component: str = "My") -> List[dict]:
        """Return per-element max/min rows sorted by descending peak magnitude."""
        rows = []
        for tag in sorted(self.element_max):
            mx_vals = self.element_max[tag].get(component)
            mn_vals = self.element_min[tag].get(component)
            if not mx_vals or not mn_vals:
                continue
            vmax = max(mx_vals)
            vmin = min(mn_vals)
            gov_max = self.governing.get((tag, component, "max"), {})
            gov_min = self.governing.get((tag, component, "min"), {})
            rows.append({
                "elem": tag,
                "kind": self.element_kind.get(tag, "beam"),
                "component": component,
                "max": float(vmax),
                "min": float(vmin),
                "abs_peak": float(max(abs(vmax), abs(vmin))),
                "gov_max": gov_max,
                "gov_min": gov_min,
            })
        rows.sort(key=lambda r: r["abs_peak"], reverse=True)
        return rows

    def summary(self) -> str:
        lines = [f"3D Moving Load Case: {self.case_name}"]
        my_rows = self.envelope_summary_rows("My")
        if my_rows:
            top_pos = max(my_rows, key=lambda r: r["max"])
            top_neg = min(my_rows, key=lambda r: r["min"])
            lines.append(
                f"Peak +My: {top_pos['max'] / 1e3:.2f} kN·m (Elem {top_pos['elem']}) | "
                f"Peak -My: {top_neg['min'] / 1e3:.2f} kN·m (Elem {top_neg['elem']})"
            )
        vz_rows = self.envelope_summary_rows("Vz")
        if vz_rows:
            top_v = max(vz_rows, key=lambda r: r["abs_peak"])
            lines.append(
                f"Peak Vz: +{top_v['max']:.2f} / {top_v['min']:.2f} kN (Elem {top_v['elem']})"
            )
        if self.reaction_max:
            rz_peaks = [(t, v[2], self.reaction_min[t][2])
                        for t, v in self.reaction_max.items()]
            best_r = max(rz_peaks, key=lambda item: max(abs(item[1]), abs(item[2])))
            lines.append(
                f"Peak Rz: +{best_r[1]:.2f} / {best_r[2]:.2f} kN (Node {best_r[0]})"
            )
        lines.append(f"Peak nodal displacement: {self.max_disp:.3f} mm")
        if self.lane_summaries:
            for ltag, info in sorted(self.lane_summaries.items()):
                lines.append(
                    f"  Lane {ltag} ({info.get('name', '')}): "
                    f"L={info.get('length_m', 0.0):.2f} m, "
                    f"transfer={info.get('modes', '')}, "
                    f"stations={info.get('stations', 0)}"
                )
        if self.log:
            lines.append(self.log)
        return "\n".join(lines)


def _beam_station_forces(
    local_force: Sequence[float],
    length_mm: float,
    point_loads: Sequence[Tuple[float, float, float, float]],
    stations: Sequence[float] = STATIONS_3D,
) -> np.ndarray:
    """Return shape ``(len(stations), 6)`` of (Fx, Vy, Vz, Mx, My, Mz) in kN / kN·mm.

    Matches :func:`app.beamdiagram._station_value` sign conventions, with axial
    jump ``-px`` included for sloped / vertical-curve members.
    """
    out = np.zeros((len(stations), 6), dtype=float)
    if len(local_force) < 12 or length_mm <= 1e-9:
        return out
    f0, f1, f2, f3, f4, f5 = (float(local_force[i]) for i in range(6))
    for si, x in enumerate(stations):
        xm = x * length_mm
        px = 0.0
        py = 0.0
        pz = 0.0
        my_pt = 0.0
        mz_pt = 0.0
        for p_y, p_z, p_x, a in point_loads:
            if a <= x + 1e-12:
                px += p_x
                py += p_y
                pz += p_z
                arm = xm - a * length_mm
                my_pt += p_z * arm
                mz_pt += p_y * arm
        out[si, 0] = -f0 - px
        out[si, 1] = -f1 - py
        out[si, 2] = -f2 - pz
        out[si, 3] = -f3
        out[si, 4] = f4 + f2 * xm + my_pt
        out[si, 5] = -f5 + f1 * xm + mz_pt
    return out


def _vehicle_configurations(vehicle, bcl_subdivision: float = 1.0
                            ) -> Tuple[List[List[Axle]], List[float]]:
    """Build axle list(s) and variable spacings for a model.Vehicle."""
    base_axles = [Axle(float(w), float(s)) for w, s in vehicle.axles]
    if not base_axles:
        base_axles = preset_axles("CL-625")
    raw_va = getattr(vehicle, "variable_axle", None)
    var_idx = -1 if raw_va is None else int(raw_va)
    vmin = float(getattr(vehicle, "variable_min", 0.0))
    vmax = float(getattr(vehicle, "variable_max", 0.0))
    if vehicle.name.upper().startswith("BCL") and var_idx < 0 and len(base_axles) >= 4:
        var_idx, vmin, vmax = 2, 6.6, 18.0
    if 0 <= var_idx < len(base_axles) - 1 and vmax > vmin + 1e-6:
        sub = float(getattr(vehicle, "bcl_subdivision", bcl_subdivision) or bcl_subdivision or 1.0)
        spacings = build_variable_spacings(vmin, vmax, sub)
        configs = []
        for sp in spacings:
            rows = [Axle(a.load, a.spacing) for a in base_axles]
            rows[var_idx].spacing = sp
            configs.append(rows)
        return configs, spacings
    return [base_axles], [0.0]


def analyze_3d_moving_load(
    project,
    case,
    progress: Progress = None,
) -> MovingLoad3DResults:
    """Run full 3D OpenSeesPy moving-load analysis with transverse distribution
    and 3D vertical-curve / superelevation support.

    Uses a single ``Linear -factorOnce`` LU factorization of the 3D structural
    model to compute exact 3D influence matrices along every traffic lane, then
    performs vectorized truck + lane UDL sweeps and CSA S6-19 Table 3.6
    multi-lane MPF combinations.
    """
    import openseespy.opensees as ops
    from . import opsgen

    errors, _warnings = opsgen.check_model(project)
    # Moving load analysis does not require pre-existing static load cases
    errors = [e for e in errors if "no load cases" not in e.lower()]
    if errors:
        raise ValueError("Model check failed:\n• " + "\n• ".join(errors))

    subcases = case.effective_subcases()
    if not subcases:
        raise ValueError("Moving load case has no traffic lanes assigned.")

    # Resolve vehicles and lanes
    for sc in subcases:
        if sc.vehicle_tag not in project.vehicles:
            raise ValueError(f"Vehicle tag {sc.vehicle_tag} does not exist.")
        if not sc.lane_tags:
            raise ValueError("Every moving load sub-case needs at least one lane.")
        for ltag in sc.lane_tags:
            if ltag not in project.lanes:
                raise ValueError(f"Lane tag {ltag} does not exist.")

    if progress:
        progress(0.02, "Building 3D OpenSees elastic model...")

    node_ndf, solid_shadow = opsgen._node_dof_layout(project)
    build_log = opsgen.build(project, scenario=None)

    ops.wipeAnalysis()
    ops.constraints("Transformation" if (project.constraints or solid_shadow) else "Plain")
    ops.numberer("RCM")
    ops.system("UmfPack")
    ops.algorithm("Linear", "-factorOnce")
    ops.integrator("LoadControl", 1.0)
    ops.analysis("Static")
    ts_tag = 900_001
    ops.timeSeries("Constant", ts_tag)

    # Response vector layout --------------------------------------------------
    beam_tags = sorted(
        t for t, e in project.elements.items()
        if e.kind in ("beam", "force_beam", "disp_beam")
        and len(e.nodes) >= 2
        and e.nodes[0] in project.nodes and e.nodes[1] in project.nodes
    )
    truss_tags = sorted(
        t for t, e in project.elements.items()
        if e.kind in ("truss", "cable")
        and len(e.nodes) >= 2
        and e.nodes[0] in project.nodes and e.nodes[1] in project.nodes
    )
    node_tags = sorted(project.nodes.keys())
    support_tags = sorted(
        t for t, n in project.nodes.items() if any(n.support)
    )

    n_st = len(STATIONS_3D)
    n_beams = len(beam_tags)
    n_truss = len(truss_tags)
    n_nodes = len(node_tags)
    n_sup = len(support_tags)

    off_beam = 0
    off_truss = off_beam + n_beams * n_st * 6
    off_disp = off_truss + n_truss
    off_react = off_disp + n_nodes * 6
    n_resp = off_react + n_sup * 6

    if n_resp == 0:
        raise ValueError("Model has no beam/truss elements or nodes to evaluate.")

    # Precompute beam local axes and lengths
    beam_geom: Dict[int, Tuple[float, Tuple[float, ...], Tuple[float, ...], Tuple[float, ...], int, int]] = {}
    for et in beam_tags:
        e = project.elements[et]
        p = project.node_xyz(e.nodes[0])
        q = project.node_xyz(e.nodes[1])
        L = project.element_length(e)
        vx = tuple(e.vecxz) if e.vecxz else tuple(opsgen.auto_vecxz(p, q))
        ax, ay, az = opsgen.local_axes(p, q, vx)
        beam_geom[et] = (L, ax, ay, az, int(e.nodes[0]), int(e.nodes[1]))

    # 1. Build 3D influence matrices for each unique (lane_tag, wheel_gauge) --
    lane_keys: List[Tuple[int, float]] = []
    for sc in subcases:
        veh = project.vehicles[sc.vehicle_tag]
        for ltag in sc.lane_tags:
            lane = project.lanes[ltag]
            gauge = float(lane.wheel_spacing or getattr(veh, "wheel_gauge", 1800.0))
            key = (int(ltag), round(gauge, 1))
            if key not in lane_keys:
                lane_keys.append(key)

    influence_cache: Dict[Tuple[int, float], Tuple[np.ndarray, np.ndarray]] = {}
    lane_summaries: Dict[int, dict] = {}
    pid = 910_000
    total_keys = max(1, len(lane_keys))

    for ki, (ltag, gauge) in enumerate(lane_keys):
        lane = project.lanes[ltag]
        L_mm = lane.length
        if L_mm <= 1e-3:
            raise ValueError(f"Lane {ltag} ({lane.name}) has zero length.")
        n_stations = max(16, min(120, int(math.ceil(L_mm / 600.0)) + 1))
        s_grid_mm = np.linspace(0.0, L_mm, n_stations)
        s_grid_m = s_grid_mm / 1000.0
        infl = np.zeros((n_stations, n_resp), dtype=float)

        transfer_cache: dict = {}
        modes_used = set()
        cand_elems = list(lane.distribution_elements) if lane.distribution_elements else None
        dist_mode = str(getattr(lane, "distribution_mode", "auto") or "auto")
        half_g = 0.5 * gauge

        for si, s_mm in enumerate(s_grid_mm):
            if progress and si % max(1, n_stations // 12) == 0:
                frac = 0.05 + 0.55 * (ki + si / max(1, n_stations)) / total_keys
                progress(frac, f"3D influence solves: {lane.name} ({si + 1}/{n_stations})")

            c_pt, t_vec, n_vec, _up = lane.sample_at_station(float(s_mm))
            if half_g > 1.0:
                wheels = [
                    ((c_pt[0] + half_g * n_vec[0],
                      c_pt[1] + half_g * n_vec[1],
                      c_pt[2] + half_g * n_vec[2]), 0.5),
                    ((c_pt[0] - half_g * n_vec[0],
                      c_pt[1] - half_g * n_vec[1],
                      c_pt[2] - half_g * n_vec[2]), 0.5),
                ]
            else:
                wheels = [(c_pt, 1.0)]

            # Aggregate beam points & nodal loads for this unit axle (1.0 kN)
            beam_pts_local: Dict[int, List[Tuple[float, float, float, float]]] = {}
            nodal_accum: Dict[int, List[float]] = {}
            for w_xyz, w_frac in wheels:
                tgt = wheel_load_transfer(
                    project, w_xyz, t_vec, n_vec,
                    mode=dist_mode,
                    candidate_elements=cand_elems,
                    ref_elements=lane.element_tags,
                    _cache=transfer_cache,
                )
                if tgt.mode_used != "none":
                    modes_used.add(tgt.mode_used)
                for et, u_frac, bw in tgt.beam_points:
                    wt = w_frac * bw
                    if abs(wt) < 1e-12 or et not in beam_geom:
                        continue
                    L_b, ax, ay, az, ni, nj = beam_geom[et]
                    if u_frac <= 1e-4:
                        acc = nodal_accum.setdefault(ni, [0.0] * 6)
                        acc[2] += -wt
                    elif u_frac >= 1.0 - 1e-4:
                        acc = nodal_accum.setdefault(nj, [0.0] * 6)
                        acc[2] += -wt
                    else:
                        # Global force (0, 0, -wt) projected into local (y, z, x)
                        py = -wt * ay[2]
                        pz = -wt * az[2]
                        px = -wt * ax[2]
                        beam_pts_local.setdefault(et, []).append((py, pz, px, u_frac))
                for ntag, vec6 in tgt.nodal_loads:
                    acc = nodal_accum.setdefault(int(ntag), [0.0] * 6)
                    for c_i in range(6):
                        acc[c_i] += w_frac * vec6[c_i]

            if not beam_pts_local and not nodal_accum:
                continue

            pid += 1
            ops.pattern("Plain", pid, ts_tag)
            for et, pts in beam_pts_local.items():
                for py, pz, px, u_frac in pts:
                    ops.eleLoad("-ele", et, "-type", "-beamPoint",
                                py, pz, u_frac, px)
            for ntag, vec6 in nodal_accum.items():
                if node_ndf.get(ntag, 6) == 3:
                    ops.load(ntag, vec6[0], vec6[1], vec6[2])
                else:
                    ops.load(ntag, *vec6)

            code = ops.analyze(1)
            if code != 0:
                ops.remove("loadPattern", pid)
                ops.reset()
                raise RuntimeError(
                    f"3D moving-load OpenSees solve failed on {lane.name} "
                    f"at s={s_mm / 1000.0:.2f} m (code {code})."
                )
            ops.reactions()

            row = infl[si]
            # Extract beam 5-station forces
            for bi, et in enumerate(beam_tags):
                lf = ops.eleResponse(et, "localForce") or []
                L_b = beam_geom[et][0]
                st_mat = _beam_station_forces(
                    lf, L_b, beam_pts_local.get(et, ()), STATIONS_3D
                )
                base = off_beam + bi * n_st * 6
                row[base:base + n_st * 6] = st_mat.ravel()
            # Extract truss axial forces
            for ti, et in enumerate(truss_tags):
                af = ops.eleResponse(et, "axialForce") or [0.0]
                row[off_truss + ti] = float(af[0]) if af else 0.0
            # Extract nodal displacements
            for ni_idx, ntag in enumerate(node_tags):
                base = off_disp + ni_idx * 6
                row[base:base + 6] = opsgen._node_disp6(ntag)
            # Extract support reactions
            for ri_idx, ntag in enumerate(support_tags):
                base = off_react + ri_idx * 6
                row[base:base + 6] = opsgen._node_reaction6(ntag)

            ops.remove("loadPattern", pid)
            ops.reset()

        influence_cache[(ltag, gauge)] = (s_grid_m, infl)
        lane_summaries[ltag] = {
            "name": lane.name,
            "length_m": L_mm / 1000.0,
            "stations": n_stations,
            "modes": ", ".join(sorted(modes_used)) if modes_used else "none",
            "offset_mm": lane.offset,
            "width_mm": lane.width,
        }

    # 2. Single-lane truck + lane UDL sweep for each (lane, vehicle) ----------
    load_mode = str(getattr(case, "load_mode", "envelope") or "envelope").lower()
    if load_mode not in ("truck", "lane", "envelope"):
        load_mode = "envelope"
    dla_auto = case.dla_override is None
    dla_mult = max(0.0, min(1.0, float(case.dla_multiplier)))
    wood_mult = WOOD_DLA_FACTOR if getattr(case, "wood_dla_reduction", False) else 1.0
    eff_mult = dla_mult * wood_mult
    eff_manual_dla = 0.0 if dla_auto else max(0.0, float(case.dla_override)) * eff_mult
    sweep_inc = max(0.05, float(getattr(case, "sweep_increment", 0.5) or 0.5))

    # Cache single-lane envelopes keyed by (ltag, vtag)
    single_lane_cache: Dict[Tuple[int, int], Tuple[np.ndarray, np.ndarray, List[dict], List[dict]]] = {}
    pair_list: List[Tuple[int, int]] = []
    for sc in subcases:
        for ltag in sc.lane_tags:
            pair = (int(ltag), int(sc.vehicle_tag))
            if pair not in pair_list:
                pair_list.append(pair)

    for pi, (ltag, vtag) in enumerate(pair_list):
        if progress:
            progress(0.62 + 0.28 * pi / max(1, len(pair_list)),
                     f"Sweeping vehicle {project.vehicles[vtag].name} on {project.lanes[ltag].name}...")
        lane = project.lanes[ltag]
        veh = project.vehicles[vtag]
        gauge = float(lane.wheel_spacing or getattr(veh, "wheel_gauge", 1800.0))
        s_grid_m, infl = influence_cache[(ltag, round(gauge, 1))]
        L_m = float(s_grid_m[-1])
        n_st_grid = len(s_grid_m)
        ds_grid = float(s_grid_m[1] - s_grid_m[0]) if n_st_grid > 1 else 1.0

        configs, spacings = _vehicle_configurations(
            veh, float(getattr(veh, "bcl_subdivision", 1.0) or 1.0))
        longest_len = max(sum(a.spacing for a in rows[:-1]) for rows in configs)
        step = min(sweep_inc, max(0.1, L_m / 40.0))
        start_s = -longest_len
        end_s = L_m + longest_len
        n_pos = max(2, int(math.floor((end_s - start_s) / step + 1e-6)) + 1)
        leads = np.linspace(start_s, end_s, n_pos)
        dir_mode = str(getattr(lane, "direction_mode", "both") or "both")

        # Helper to sample infl at scalar position pos (in meters)
        def _sample_infl(pos_m: float) -> Optional[np.ndarray]:
            if pos_m < -1e-9 or pos_m > L_m + 1e-9:
                return None
            pos_c = max(0.0, min(L_m, pos_m))
            f_idx = pos_c / ds_grid
            i0 = int(f_idx)
            if i0 >= n_st_grid - 1:
                return infl[-1]
            alpha = f_idx - i0
            if alpha <= 1e-9:
                return infl[i0]
            return (1.0 - alpha) * infl[i0] + alpha * infl[i0 + 1]

        # Compute UDL envelope (trapezoidal integration of positive/negative parts)
        udl_w = float(getattr(veh, "lane_udl", case.lane_udl))
        if udl_w <= 0.0 and load_mode != "truck":
            udl_w = float(case.lane_udl)
        trap_w = np.full(n_st_grid, ds_grid, dtype=float)
        trap_w[0] *= 0.5
        trap_w[-1] *= 0.5
        udl_max = (np.maximum(infl, 0.0) * trap_w[:, None]).sum(axis=0) * udl_w
        udl_min = (np.minimum(infl, 0.0) * trap_w[:, None]).sum(axis=0) * udl_w

        truck_max = np.zeros(n_resp, dtype=float)
        truck_min = np.zeros(n_resp, dtype=float)
        lane_truck_max = np.zeros(n_resp, dtype=float)
        lane_truck_min = np.zeros(n_resp, dtype=float)

        # Governing metadata index arrays (stored compactly as arrays)
        t_lead_max = np.zeros(n_resp, dtype=float)
        t_lead_min = np.zeros(n_resp, dtype=float)
        t_dir_max = np.zeros(n_resp, dtype=np.int8)   # 0=fwd, 1=bwd
        t_dir_min = np.zeros(n_resp, dtype=np.int8)
        t_sp_max = np.zeros(n_resp, dtype=float)
        t_sp_min = np.zeros(n_resp, dtype=float)
        l_lead_max = np.zeros(n_resp, dtype=float)
        l_lead_min = np.zeros(n_resp, dtype=float)
        l_dir_max = np.zeros(n_resp, dtype=np.int8)
        l_dir_min = np.zeros(n_resp, dtype=np.int8)
        l_sp_max = np.zeros(n_resp, dtype=float)
        l_sp_min = np.zeros(n_resp, dtype=float)

        ltf = float(getattr(veh, "lane_truck_factor", LANE_TRUCK_FACTOR))
        need_truck = load_mode in ("truck", "envelope")
        need_lane = load_mode in ("lane", "envelope")

        for ci, rows in enumerate(configs):
            sp_val = spacings[ci]
            for direction, is_rev, _dname in _directions_for(rows, dir_mode):
                n_ax = len(direction)
                w_ax = np.array([a.load for a in direction], dtype=float)
                dists = np.zeros(n_ax, dtype=float)
                for ai in range(1, n_ax):
                    dists[ai] = dists[ai - 1] + direction[ai - 1].spacing
                dir_code = 1 if is_rev else 0

                for lead in leads:
                    vals = np.zeros((n_ax, n_resp), dtype=float)
                    any_on = False
                    for ai in range(n_ax):
                        sampled = _sample_infl(float(lead) - float(dists[ai]))
                        if sampled is not None:
                            vals[ai] = sampled
                            any_on = True
                    if not any_on:
                        continue
                    contrib = vals * w_ax[:, None]
                    # CSA S6-19 Cl. 3.8.4.1(a): neglect unfavorable axles
                    pos_mask = vals > 1e-12
                    neg_mask = vals < -1e-12
                    pos_sum = np.where(pos_mask, contrib, 0.0).sum(axis=0)
                    neg_sum = np.where(neg_mask, contrib, 0.0).sum(axis=0)

                    if need_truck:
                        if dla_auto:
                            c_pos = pos_mask.sum(axis=0)
                            c_neg = neg_mask.sum(axis=0)
                            f_pos = _front_three_active(pos_mask, n_ax, is_rev)
                            f_neg = _front_three_active(neg_mask, n_ax, is_rev)
                            cand_max = pos_sum * (1.0 + _dla_vec(c_pos, f_pos) * eff_mult)
                            cand_min = neg_sum * (1.0 + _dla_vec(c_neg, f_neg) * eff_mult)
                        else:
                            cand_max = pos_sum * (1.0 + eff_manual_dla)
                            cand_min = neg_sum * (1.0 + eff_manual_dla)
                        bm = cand_max > truck_max
                        if np.any(bm):
                            truck_max[bm] = cand_max[bm]
                            t_lead_max[bm] = lead
                            t_dir_max[bm] = dir_code
                            t_sp_max[bm] = sp_val
                        bn = cand_min < truck_min
                        if np.any(bn):
                            truck_min[bn] = cand_min[bn]
                            t_lead_min[bn] = lead
                            t_dir_min[bn] = dir_code
                            t_sp_min[bn] = sp_val

                    if need_lane:
                        c_lmax = pos_sum * ltf
                        c_lmin = neg_sum * ltf
                        bm = c_lmax > lane_truck_max
                        if np.any(bm):
                            lane_truck_max[bm] = c_lmax[bm]
                            l_lead_max[bm] = lead
                            l_dir_max[bm] = dir_code
                            l_sp_max[bm] = sp_val
                        bn = c_lmin < lane_truck_min
                        if np.any(bn):
                            lane_truck_min[bn] = c_lmin[bn]
                            l_lead_min[bn] = lead
                            l_dir_min[bn] = dir_code
                            l_sp_min[bn] = sp_val

        lane_total_max = lane_truck_max + udl_max
        lane_total_min = lane_truck_min + udl_min

        if load_mode == "truck":
            best_max = truck_max
            best_min = truck_min
            use_lane_max = np.zeros(n_resp, dtype=bool)
            use_lane_min = np.zeros(n_resp, dtype=bool)
        elif load_mode == "lane":
            best_max = lane_total_max
            best_min = lane_total_min
            use_lane_max = np.ones(n_resp, dtype=bool)
            use_lane_min = np.ones(n_resp, dtype=bool)
        else:
            use_lane_max = lane_total_max > truck_max
            use_lane_min = lane_total_min < truck_min
            best_max = np.where(use_lane_max, lane_total_max, truck_max)
            best_min = np.where(use_lane_min, lane_total_min, truck_min)

        meta_max = {
            "lane": ltag, "vehicle": vtag,
            "lead": np.where(use_lane_max, l_lead_max, t_lead_max),
            "dir": np.where(use_lane_max, l_dir_max, t_dir_max),
            "spacing": np.where(use_lane_max, l_sp_max, t_sp_max),
            "is_lane": use_lane_max,
        }
        meta_min = {
            "lane": ltag, "vehicle": vtag,
            "lead": np.where(use_lane_min, l_lead_min, t_lead_min),
            "dir": np.where(use_lane_min, l_dir_min, t_dir_min),
            "spacing": np.where(use_lane_min, l_sp_min, t_sp_min),
            "is_lane": use_lane_min,
        }
        single_lane_cache[(ltag, vtag)] = (best_max, best_min, meta_max, meta_min)

    # 3. Multi-lane combinations with CSA S6-19 Table 3.6 MPF -----------------
    if progress:
        progress(0.92, "Combining lanes with CSA S6-19 Multi-Presence Factors...")

    case_scale = float(getattr(case, "scale_factor", 1.0) or 1.0)
    final_max = np.zeros(n_resp, dtype=float)
    final_min = np.zeros(n_resp, dtype=float)
    # Track governing sub-case & active lanes for export (at element peaks)
    gov_max_lanes: Dict[int, dict] = {}
    gov_min_lanes: Dict[int, dict] = {}

    def _combine_subcase(sc):
        k_lanes = len(sc.lane_tags)
        sf = float(sc.scale_factor) * case_scale
        min_l = max(1, min(int(sc.min_loaded), k_lanes))
        max_l = max(min_l, min(int(sc.max_loaded), k_lanes))
        mat_max = np.zeros((k_lanes, n_resp), dtype=float)
        mat_min = np.zeros((k_lanes, n_resp), dtype=float)
        for j, lt in enumerate(sc.lane_tags):
            bmx, bmn, _, _ = single_lane_cache[(int(lt), int(sc.vehicle_tag))]
            mat_max[j] = bmx * sf
            mat_min[j] = bmn * sf
        # Descending order along lanes for max; ascending for min
        ord_max = np.argsort(-mat_max, axis=0)
        ord_min = np.argsort(mat_min, axis=0)
        sorted_max = np.take_along_axis(mat_max, ord_max, axis=0)
        sorted_min = np.take_along_axis(mat_min, ord_min, axis=0)
        csum_max = np.cumsum(sorted_max, axis=0)
        csum_min = np.cumsum(sorted_min, axis=0)

        sc_max = np.full(n_resp, -np.inf, dtype=float)
        sc_min = np.full(n_resp, np.inf, dtype=float)
        best_n_max = np.full(n_resp, min_l, dtype=int)
        best_n_min = np.full(n_resp, min_l, dtype=int)
        for n in range(min_l, max_l + 1):
            mpf = case.mpf_for(n)
            c_mx = csum_max[n - 1] * mpf
            c_mn = csum_min[n - 1] * mpf
            bm = c_mx > sc_max
            sc_max[bm] = c_mx[bm]
            best_n_max[bm] = n
            bn = c_mn < sc_min
            sc_min[bn] = c_mn[bn]
            best_n_min[bn] = n
        return sc_max, sc_min, ord_max, ord_min, best_n_max, best_n_min

    # Check whether sub-cases have disjoint lanes
    all_sc_lanes = [set(int(t) for t in sc.lane_tags) for sc in subcases]
    disjoint = (len(subcases) > 1
                and sum(len(s) for s in all_sc_lanes) == len(set().union(*all_sc_lanes)))

    sc_evals = [_combine_subcase(sc) for sc in subcases]
    if len(subcases) == 1:
        sc_max, sc_min, ord_max, ord_min, bn_max, bn_min = sc_evals[0]
        final_max = np.maximum(0.0, sc_max)
        final_min = np.minimum(0.0, sc_min)
        win_sc_max = np.zeros(n_resp, dtype=int)
        win_sc_min = np.zeros(n_resp, dtype=int)
    elif disjoint:
        # Combine disjoint sub-cases simultaneously with global MPF(total_lanes)
        # Precompute sorted cumulative sums per subcase
        sc_data = []
        for sc in subcases:
            k_lanes = len(sc.lane_tags)
            sf = float(sc.scale_factor) * case_scale
            mat_max = np.zeros((k_lanes, n_resp), dtype=float)
            mat_min = np.zeros((k_lanes, n_resp), dtype=float)
            for j, lt in enumerate(sc.lane_tags):
                bmx, bmn, _, _ = single_lane_cache[(int(lt), int(sc.vehicle_tag))]
                mat_max[j] = bmx * sf
                mat_min[j] = bmn * sf
            ord_mx = np.argsort(-mat_max, axis=0)
            ord_mn = np.argsort(mat_min, axis=0)
            cs_mx = np.vstack([np.zeros((1, n_resp)),
                               np.cumsum(np.take_along_axis(mat_max, ord_mx, axis=0), axis=0)])
            cs_mn = np.vstack([np.zeros((1, n_resp)),
                               np.cumsum(np.take_along_axis(mat_min, ord_mn, axis=0), axis=0)])
            counts = [0] + list(range(max(1, sc.min_loaded),
                                      min(k_lanes, sc.max_loaded) + 1))
            sc_data.append((sc, cs_mx, cs_mn, ord_mx, ord_mn, counts))
        import itertools
        final_max = np.zeros(n_resp, dtype=float)
        final_min = np.zeros(n_resp, dtype=float)
        for combo in itertools.product(*(d[5] for d in sc_data)):
            n_tot = sum(combo)
            if n_tot <= 0:
                continue
            mpf = case.mpf_for(n_tot)
            tot_mx = sum(d[1][cnt] for d, cnt in zip(sc_data, combo)) * mpf
            tot_mn = sum(d[2][cnt] for d, cnt in zip(sc_data, combo)) * mpf
            final_max = np.maximum(final_max, tot_mx)
            final_min = np.minimum(final_min, tot_mn)
        win_sc_max = np.zeros(n_resp, dtype=int)
        win_sc_min = np.zeros(n_resp, dtype=int)
    else:
        # Overlapping lanes: envelope across sub-cases
        final_max = np.zeros(n_resp, dtype=float)
        final_min = np.zeros(n_resp, dtype=float)
        win_sc_max = np.zeros(n_resp, dtype=int)
        win_sc_min = np.zeros(n_resp, dtype=int)
        for sci, (sc_max, sc_min, *_rest) in enumerate(sc_evals):
            bm = sc_max > final_max
            final_max[bm] = sc_max[bm]
            win_sc_max[bm] = sci
            bn = sc_min < final_min
            final_min[bn] = sc_min[bn]
            win_sc_min[bn] = sci

    # 4. Unpack results into MovingLoad3DResults ------------------------------
    element_max: Dict[int, Dict[str, List[float]]] = {}
    element_min: Dict[int, Dict[str, List[float]]] = {}
    element_kind: Dict[int, str] = {}
    governing: Dict[Tuple[int, str, str], dict] = {}

    def _gov_info(r_idx: int, extreme: str) -> dict:
        sci = int(win_sc_max[r_idx] if extreme == "max" else win_sc_min[r_idx])
        sc = subcases[sci]
        _smx, _smn, ord_mx, ord_mn, bn_mx, bn_mn = sc_evals[sci]
        n_act = int(bn_mx[r_idx] if extreme == "max" else bn_mn[r_idx])
        order = ord_mx[:n_act, r_idx] if extreme == "max" else ord_mn[:n_act, r_idx]
        mpf = case.mpf_for(n_act)
        placements = []
        for idx_l in order:
            lt = int(sc.lane_tags[int(idx_l)])
            vt = int(sc.vehicle_tag)
            _, _, mmx, mmn = single_lane_cache[(lt, vt)]
            m = mmx if extreme == "max" else mmn
            placements.append({
                "lane_tag": lt,
                "lane_name": project.lanes[lt].name,
                "vehicle_tag": vt,
                "vehicle_name": project.vehicles[vt].name,
                "lead_m": float(m["lead"][r_idx]),
                "direction": "backward" if int(m["dir"][r_idx]) else "forward",
                "spacing_m": float(m["spacing"][r_idx]),
                "load_kind": "lane" if bool(m["is_lane"][r_idx]) else "truck",
                "scale_factor": float(sc.scale_factor) * case_scale,
            })
        return {
            "n_lanes": n_act,
            "mpf": float(mpf),
            "dla_auto": bool(dla_auto),
            "dla_override": case.dla_override,
            "dla_multiplier": float(eff_mult),
            "placements": placements,
        }

    for bi, et in enumerate(beam_tags):
        base = off_beam + bi * n_st * 6
        mx_mat = final_max[base:base + n_st * 6].reshape(n_st, 6)
        mn_mat = final_min[base:base + n_st * 6].reshape(n_st, 6)
        element_kind[et] = project.elements[et].kind
        element_max[et] = {}
        element_min[et] = {}
        for ci, comp in enumerate(COMPONENTS_3D):
            col_mx = [float(mx_mat[si, ci]) for si in range(n_st)]
            col_mn = [float(mn_mat[si, ci]) for si in range(n_st)]
            element_max[et][comp] = col_mx
            element_min[et][comp] = col_mn
            best_si_mx = int(np.argmax(mx_mat[:, ci]))
            best_si_mn = int(np.argmin(mn_mat[:, ci]))
            governing[(et, comp, "max")] = _gov_info(base + best_si_mx * 6 + ci, "max")
            governing[(et, comp, "min")] = _gov_info(base + best_si_mn * 6 + ci, "min")

    for ti, et in enumerate(truss_tags):
        r_idx = off_truss + ti
        element_kind[et] = project.elements[et].kind
        v_mx = float(final_max[r_idx])
        v_mn = float(final_min[r_idx])
        element_max[et] = {"Fx": [v_mx, v_mx]}
        element_min[et] = {"Fx": [v_mn, v_mn]}
        governing[(et, "Fx", "max")] = _gov_info(r_idx, "max")
        governing[(et, "Fx", "min")] = _gov_info(r_idx, "min")

    disp_max: Dict[int, List[float]] = {}
    disp_min: Dict[int, List[float]] = {}
    max_disp = 0.0
    for ni_idx, ntag in enumerate(node_tags):
        base = off_disp + ni_idx * 6
        dmx = [float(final_max[base + c]) for c in range(6)]
        dmn = [float(final_min[base + c]) for c in range(6)]
        disp_max[ntag] = dmx
        disp_min[ntag] = dmn
        max_disp = max(max_disp, max(abs(x) for x in dmx), max(abs(x) for x in dmn))

    reaction_max: Dict[int, List[float]] = {}
    reaction_min: Dict[int, List[float]] = {}
    for ri_idx, ntag in enumerate(support_tags):
        base = off_react + ri_idx * 6
        reaction_max[ntag] = [float(final_max[base + c]) for c in range(6)]
        reaction_min[ntag] = [float(final_min[base + c]) for c in range(6)]

    if progress:
        progress(1.0, "3D moving-load analysis complete.")

    log_lines = [
        f"3D OpenSees solves: {sum(s['stations'] for s in lane_summaries.values())} unit-load stations "
        f"across {len(lane_summaries)} lane(s), {n_resp} tracked responses.",
        f"Load mode: {load_mode} | DLA: {'Auto CSA S6-19' if dla_auto else f'{eff_manual_dla*100:.1f}%'}"
        + (" (Wood 0.70x)" if getattr(case, "wood_dla_reduction", False) else ""),
    ]
    return MovingLoad3DResults(
        case_name=case.name,
        stations=STATIONS_3D,
        element_max=element_max,
        element_min=element_min,
        element_kind=element_kind,
        disp_max=disp_max,
        disp_min=disp_min,
        reaction_max=reaction_max,
        reaction_min=reaction_min,
        governing=governing,
        lane_summaries=lane_summaries,
        max_disp=max_disp,
        log="\n".join(log_lines),
    )


def export_governing_static_case(
    project,
    results: MovingLoad3DResults,
    elem_tag: Optional[int] = None,
    component: str = "My",
    extreme: str = "max",
    case_name: Optional[str] = None,
) -> str:
    """Materialize a governing truck placement as a real static OpenSees load case.

    Adds ``ElementLoad`` / ``NodalLoad`` records to ``project`` under a new
    ``LoadCase`` (with MPF and truck DLA applied) so the user can inspect the
    loads in 3D, solve statically, or export to OpenSees Tcl.
    """
    from .model import ElementLoad, LoadCase, NodalLoad

    if elem_tag is None:
        rows = results.envelope_summary_rows(component)
        if not rows:
            raise ValueError(f"No envelope results available for component {component}.")
        elem_tag = int(rows[0]["elem"])
    gov = results.governing.get((int(elem_tag), component, extreme))
    if not gov or not gov.get("placements"):
        raise ValueError(
            f"No governing placement recorded for element {elem_tag} ({component} {extreme})."
        )

    cname = case_name or f"{results.case_name}_Gov_E{elem_tag}_{component}_{extreme}"
    if cname not in project.cases:
        project.cases[cname] = LoadCase(cname, "Live")
    else:
        project.nodal_loads = [nl for nl in project.nodal_loads if nl.case != cname]
        project.elem_loads = [el for el in project.elem_loads if el.case != cname]

    mpf = float(gov.get("mpf", 1.0))
    dla_auto = bool(gov.get("dla_auto", True))
    dla_override = gov.get("dla_override")
    dla_mult = float(gov.get("dla_multiplier", 1.0))

    next_nl_tag = max((nl.tag for nl in project.nodal_loads), default=0) + 1
    next_el_tag = max((el.tag for el in project.elem_loads), default=0) + 1

    for pl in gov["placements"]:
        lane = project.lanes.get(int(pl["lane_tag"]))
        veh = project.vehicles.get(int(pl["vehicle_tag"]))
        if lane is None or veh is None:
            continue
        lead_m = float(pl["lead_m"])
        is_rev = (pl.get("direction") == "backward")
        sp_m = float(pl.get("spacing_m", 0.0))
        is_lane = (pl.get("load_kind") == "lane")
        sf = float(pl.get("scale_factor", 1.0)) * mpf

        axles = [Axle(float(w), float(s)) for w, s in veh.axles]
        raw_va = getattr(veh, "variable_axle", None)
        var_idx = -1 if raw_va is None else int(raw_va)
        if veh.name.upper().startswith("BCL") and var_idx < 0 and len(axles) >= 4:
            var_idx = 2
        if sp_m > 0 and 0 <= var_idx < len(axles) - 1:
            axles[var_idx].spacing = sp_m
        if is_rev:
            axles = reverse_axles(axles)

        # Count axles on bridge for truck DLA factor
        L_m = lane.length / 1000.0
        dists = [0.0]
        for a in axles[:-1]:
            dists.append(dists[-1] + a.spacing)
        on_mask = [(-1e-6 <= lead_m - d <= L_m + 1e-6) for d in dists]
        n_on = sum(1 for ok in on_mask if ok)
        if is_lane:
            truck_factor = float(getattr(veh, "lane_truck_factor", LANE_TRUCK_FACTOR))
        else:
            if dla_auto:
                f3 = (len(axles) >= 3 and (all(on_mask[-3:]) if is_rev else all(on_mask[:3])))
                dla = truck_group_dla(n_on, f3) * dla_mult
            else:
                dla = max(0.0, float(dla_override or 0.0)) * dla_mult
            truck_factor = 1.0 + dla

        gauge = float(lane.wheel_spacing or getattr(veh, "wheel_gauge", 1800.0))
        half_g = 0.5 * gauge
        t_cache: dict = {}
        cand_elems = list(lane.distribution_elements) if lane.distribution_elements else None
        dist_mode = str(getattr(lane, "distribution_mode", "auto") or "auto")

        for ax, d_m, on in zip(axles, dists, on_mask):
            if not on or ax.load <= 0.0:
                continue
            s_mm = max(0.0, min(lane.length, (lead_m - d_m) * 1000.0))
            c_pt, t_vec, n_vec, _up = lane.sample_at_station(s_mm)
            axle_P = ax.load * truck_factor * sf
            wheels = (
                [((c_pt[0] + half_g * n_vec[0],
                   c_pt[1] + half_g * n_vec[1],
                   c_pt[2] + half_g * n_vec[2]), 0.5 * axle_P),
                 ((c_pt[0] - half_g * n_vec[0],
                   c_pt[1] - half_g * n_vec[1],
                   c_pt[2] - half_g * n_vec[2]), 0.5 * axle_P)]
                if half_g > 1.0 else [(c_pt, axle_P)]
            )
            for w_xyz, w_P in wheels:
                tgt = wheel_load_transfer(
                    project, w_xyz, t_vec, n_vec,
                    mode=dist_mode,
                    candidate_elements=cand_elems,
                    ref_elements=lane.element_tags,
                    _cache=t_cache,
                )
                for et, u_frac, bw in tgt.beam_points:
                    val = -w_P * bw
                    if abs(val) < 1e-6:
                        continue
                    e = project.elements.get(et)
                    if e is None:
                        continue
                    if u_frac <= 1e-4:
                        project.nodal_loads.append(
                            NodalLoad(next_nl_tag, int(e.nodes[0]), cname,
                                      [0.0, 0.0, val, 0.0, 0.0, 0.0])
                        )
                        next_nl_tag += 1
                    elif u_frac >= 1.0 - 1e-4:
                        project.nodal_loads.append(
                            NodalLoad(next_nl_tag, int(e.nodes[1]), cname,
                                      [0.0, 0.0, val, 0.0, 0.0, 0.0])
                        )
                        next_nl_tag += 1
                    else:
                        project.elem_loads.append(
                            ElementLoad(next_el_tag, et, cname,
                                        kind="point", direction="Global Z",
                                        value=val, position=u_frac)
                        )
                        next_el_tag += 1
                for ntag, v6 in tgt.nodal_loads:
                    sc_v6 = [c * w_P for c in v6]
                    if any(abs(c) > 1e-6 for c in sc_v6):
                        project.nodal_loads.append(
                            NodalLoad(next_nl_tag, int(ntag), cname, sc_v6)
                        )
                        next_nl_tag += 1
    return cname
