"""Element & Node renumbering utilities and collinear traffic-path sorting."""

from __future__ import annotations

import math
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .model import Element, Node, Project

AXIS_CHOICES: Tuple[str, ...] = ("+X", "-X", "+Y", "-Y", "+Z", "-Z")


def _axis_key(xyz: Tuple[float, float, float], axis: str, tol: float = 1.0) -> float:
    idx = {"X": 0, "Y": 1, "Z": 2}[axis[-1].upper()]
    sign = -1.0 if axis.startswith("-") else 1.0
    val = xyz[idx] * sign
    return round(val / max(tol, 1e-6)) * max(tol, 1e-6)


def _axis_vec(axis: str) -> Tuple[float, float, float]:
    sign = -1.0 if axis.startswith("-") else 1.0
    a = axis[-1].upper()
    if a == "X":
        return (sign, 0.0, 0.0)
    if a == "Y":
        return (0.0, sign, 0.0)
    return (0.0, 0.0, sign)


def _unit_dir(a: Tuple[float, float, float],
              b: Tuple[float, float, float]) -> Tuple[float, float, float]:
    dx, dy, dz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    n = math.sqrt(dx * dx + dy * dy + dz * dz)
    if n <= 1e-12:
        return (1.0, 0.0, 0.0)
    return (dx / n, dy / n, dz / n)


def _dot3(a: Tuple[float, float, float], b: Tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _elem_midpoint(project: Project, e: Element) -> Tuple[float, float, float]:
    pts = [project.node_xyz(n) for n in e.nodes if n in project.nodes]
    if not pts:
        return (0.0, 0.0, 0.0)
    inv = 1.0 / len(pts)
    return (sum(p[0] for p in pts) * inv,
            sum(p[1] for p in pts) * inv,
            sum(p[2] for p in pts) * inv)


def sort_elements_by_axes(project: Project,
                          element_tags: Iterable[int],
                          axes: Sequence[str] = ("+X", "+Y", "+Z"),
                          tol: float = 1.0) -> List[int]:
    """Order element tags by centroid coordinates along (primary, secondary, tertiary) axes."""
    tags = [int(t) for t in element_tags if int(t) in project.elements]
    ax = tuple(axes) if len(axes) == 3 else ("+X", "+Y", "+Z")

    def key(tag: int):
        mid = _elem_midpoint(project, project.elements[tag])
        return (_axis_key(mid, ax[0], tol),
                _axis_key(mid, ax[1], tol),
                _axis_key(mid, ax[2], tol),
                tag)

    return sorted(tags, key=key)


def sort_nodes_by_axes(project: Project,
                       node_tags: Iterable[int],
                       axes: Sequence[str] = ("+X", "+Y", "+Z"),
                       tol: float = 1.0) -> List[int]:
    """Order node tags by coordinates along (primary, secondary, tertiary) axes."""
    tags = [int(t) for t in node_tags if int(t) in project.nodes]
    ax = tuple(axes) if len(axes) == 3 else ("+X", "+Y", "+Z")

    def key(tag: int):
        xyz = project.node_xyz(tag)
        return (_axis_key(xyz, ax[0], tol),
                _axis_key(xyz, ax[1], tol),
                _axis_key(xyz, ax[2], tol),
                tag)

    return sorted(tags, key=key)


def sort_element_path(project: Project,
                      element_tags: Iterable[int],
                      start_node: Optional[int] = None,
                      axis: str = "+X",
                      min_collinearity: float = 0.65) -> Optional[dict]:
    """Trace an ordered continuous path of 2-node frame elements along traffic direction.

    Works both for clean unbranched girder chains AND branched selections
    (e.g. a girder line with attached transverse diaphragms) by following the
    most collinear continuation at junctions.

    Returns ``{"element_tags": [...], "node_tags": [...],
    "points": [(dist_m, xyz), ...], "is_branched": bool, "dropped_tags": [...]}``
    or ``None`` if no valid path exists.
    """
    tags = [int(t) for t in element_tags if int(t) in project.elements]
    edges: List[Tuple[int, int, int]] = []
    for tag in tags:
        e = project.elements[tag]
        if e.kind in ("beam", "force_beam", "disp_beam", "truss") and len(e.nodes) >= 2:
            edges.append((tag, int(e.nodes[0]), int(e.nodes[1])))
    if not edges:
        return None

    adj: Dict[int, List[Tuple[int, int]]] = {}
    for tag, a, b in edges:
        adj.setdefault(a, []).append((b, tag))
        adj.setdefault(b, []).append((a, tag))

    # Case 1: Clean single unbranched chain (all degrees <= 2, exactly 2 endpoints)
    max_deg = max(len(v) for v in adj.values())
    endpoints = [n for n, links in adj.items() if len(links) == 1]
    if max_deg <= 2 and len(endpoints) == 2:
        if start_node in endpoints:
            s_node = int(start_node)
        else:
            av = _axis_vec(axis)
            p0, p1 = project.node_xyz(endpoints[0]), project.node_xyz(endpoints[1])
            d01 = _dot3((p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]), av)
            s_node = endpoints[0] if d01 >= 0.0 else endpoints[1]
        node_path = [s_node]
        edge_path: List[int] = []
        used = set()
        cur = s_node
        while len(used) < len(edges):
            opts = [(nxt, tag) for nxt, tag in adj.get(cur, []) if tag not in used]
            if not opts:
                break
            nxt, tag = opts[0]
            used.add(tag)
            edge_path.append(tag)
            node_path.append(nxt)
            cur = nxt
        if len(edge_path) == len(edges) and node_path[0] != node_path[-1]:
            return _build_path_dict(project, node_path, edge_path, False, [])

    # Case 2: Branched selection (e.g. grillage girder + cross-beams)
    # Pick candidate longitudinal edges aligned with the chosen axis (or dominant direction)
    av = _axis_vec(axis)

    def trace_from(seed_node: int, init_dir: Tuple[float, float, float]) -> Tuple[List[int], List[int]]:
        npath = [seed_node]
        epath: List[int] = []
        used_e = set()
        used_n = {seed_node}
        cur = seed_node
        prev_d = init_dir
        while True:
            best = None
            best_score = -2.0
            for nxt, tag in adj.get(cur, []):
                if tag in used_e or nxt in used_n:
                    continue
                d = _unit_dir(project.node_xyz(cur), project.node_xyz(nxt))
                score = _dot3(prev_d, d)
                if score >= min_collinearity and score > best_score:
                    best_score = score
                    best = (nxt, tag, d)
            if best is None:
                break
            nxt, tag, d = best
            used_e.add(tag)
            used_n.add(nxt)
            epath.append(tag)
            npath.append(nxt)
            cur = nxt
            prev_d = d
        return npath, epath

    # Seed from specified start_node or the earliest node along `axis`
    best_npath: List[int] = []
    best_epath: List[int] = []
    best_len = -1.0
    candidate_starts = [int(start_node)] if (start_node in adj) else sorted(
        adj.keys(), key=lambda n: _dot3(project.node_xyz(n), av))[:min(12, len(adj))]

    for sn in candidate_starts:
        for nxt, _tag in adj.get(sn, []):
            d0 = _unit_dir(project.node_xyz(sn), project.node_xyz(nxt))
            if _dot3(d0, av) < 0.25 and start_node is None:
                continue
            np_c, ep_c = trace_from(sn, d0)
            total_l = sum(project.element_length(project.elements[t]) for t in ep_c)
            if total_l > best_len + 1e-6:
                best_len = total_l
                best_npath, best_epath = np_c, ep_c

    if not best_epath:
        # Fallback: relax axis alignment and pick longest collinear chain
        for sn in sorted(adj.keys()):
            for nxt, _tag in adj.get(sn, []):
                d0 = _unit_dir(project.node_xyz(sn), project.node_xyz(nxt))
                np_c, ep_c = trace_from(sn, d0)
                total_l = sum(project.element_length(project.elements[t]) for t in ep_c)
                if total_l > best_len + 1e-6:
                    best_len = total_l
                    best_npath, best_epath = np_c, ep_c

    if not best_epath:
        return None
    # Orient path so overall start -> end aligns positively with `axis`
    if start_node is None:
        p0, p1 = project.node_xyz(best_npath[0]), project.node_xyz(best_npath[-1])
        if _dot3((p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]), av) < 0.0:
            best_npath.reverse()
            best_epath.reverse()
    kept = set(best_epath)
    dropped = [t for t, _, _ in edges if t not in kept]
    return _build_path_dict(project, best_npath, best_epath, bool(dropped), dropped)


def _build_path_dict(project: Project, node_path: List[int],
                     edge_path: List[int], is_branched: bool,
                     dropped_tags: List[int]) -> dict:
    points = [(0.0, project.node_xyz(node_path[0]))]
    dist = 0.0
    for i in range(1, len(node_path)):
        dist += project.element_length(project.elements[edge_path[i - 1]]) / 1000.0
        points.append((dist, project.node_xyz(node_path[i])))
    return {
        "points": points,
        "element_tags": edge_path,
        "node_tags": node_path,
        "is_branched": is_branched,
        "dropped_tags": dropped_tags,
    }


def _compute_tag_mapping(all_existing: Sequence[int],
                         ordered_targets: Sequence[int],
                         start_tag: int = 1,
                         step: int = 1) -> Dict[int, int]:
    """Build a collision-free full tag remapping for *ordered_targets*."""
    start_tag = max(1, int(start_tag))
    step = max(1, int(step))
    targets = [int(t) for t in ordered_targets]
    target_set = set(targets)
    mapping: Dict[int, int] = {}
    used_new = set()

    for idx, old in enumerate(targets):
        new_t = start_tag + idx * step
        mapping[old] = new_t
        used_new.add(new_t)

    # Keep untouched entities at their old tag unless they collide with the new range
    others = [int(t) for t in all_existing if int(t) not in target_set]
    next_free = max(max(used_new, default=0), max(all_existing, default=0)) + 1
    for old in others:
        if old not in used_new:
            mapping[old] = old
            used_new.add(old)
        else:
            while next_free in used_new:
                next_free += 1
            mapping[old] = next_free
            used_new.add(next_free)
            next_free += 1
    return mapping


def renumber_elements(project: Project,
                      ordered_tags: Sequence[int],
                      start_tag: int = 1,
                      step: int = 1) -> Dict[int, int]:
    """Renumber selected elements sequentially and update all references atomically."""
    valid = [int(t) for t in ordered_tags if int(t) in project.elements]
    if not valid:
        return {}
    mapping = _compute_tag_mapping(sorted(project.elements), valid, start_tag, step)

    new_elements: Dict[int, Element] = {}
    for old, elem in project.elements.items():
        nt = mapping[old]
        elem.tag = nt
        new_elements[nt] = elem
    project.elements = dict(sorted(new_elements.items()))

    for load in project.elem_loads:
        if load.elem in mapping:
            load.elem = mapping[load.elem]

    if project.hinge_assignments:
        project.hinge_assignments = {
            mapping.get(et, et): ht for et, ht in project.hinge_assignments.items()
        }

    for lane in project.lanes.values():
        if lane.element_tags:
            lane.element_tags = [mapping.get(t, t) for t in lane.element_tags]
        if lane.distribution_elements:
            lane.distribution_elements = [mapping.get(t, t) for t in lane.distribution_elements]

    for gname, tags in list(project.structure_groups.items()):
        project.structure_groups[gname] = sorted(mapping.get(t, t) for t in tags)

    return mapping


def renumber_nodes(project: Project,
                   ordered_tags: Sequence[int],
                   start_tag: int = 1,
                   step: int = 1) -> Dict[int, int]:
    """Renumber selected nodes sequentially and update all references atomically."""
    valid = [int(t) for t in ordered_tags if int(t) in project.nodes]
    if not valid:
        return {}
    mapping = _compute_tag_mapping(sorted(project.nodes), valid, start_tag, step)

    new_nodes: Dict[int, Node] = {}
    for old, node in project.nodes.items():
        nt = mapping[old]
        node.tag = nt
        new_nodes[nt] = node
    project.nodes = dict(sorted(new_nodes.items()))

    for elem in project.elements.values():
        elem.nodes = [mapping.get(n, n) for n in elem.nodes]

    for load in project.nodal_loads:
        if load.node in mapping:
            load.node = mapping[load.node]

    for sp in project.springs.values():
        if sp.node in mapping:
            sp.node = mapping[sp.node]

    for con in project.constraints.values():
        if con.master in mapping:
            con.master = mapping[con.master]
        con.slaves = [mapping.get(n, n) for n in con.slaves]

    for gname, tags in list(project.boundary_groups.items()):
        project.boundary_groups[gname] = sorted(mapping.get(t, t) for t in tags)

    po = project.settings.get("pushover")
    if isinstance(po, dict) and po.get("control_node") in mapping:
        po["control_node"] = mapping[po["control_node"]]

    return mapping
