"""OpenSees-backed shell meshing, solid meshing, and 3D line intersection tools."""

from __future__ import annotations

import math
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .model import (
    BRICK_KINDS,
    Element,
    ElementLoad,
    Node,
    Project,
    SHELL_QUAD_TYPES,
    SHELL_TRI_TYPES,
    SHELL_TYPES,
    SOLID_KINDS,
    SOLID_OPENSEES,
    TET_KINDS,
    flip_solid_nodes,
)

Vec3 = Tuple[float, float, float]

LINE_ELEMENT_KINDS = ("beam", "truss", "cable", "force_beam", "disp_beam")


# --------------------------------------------------------------------------- #
# 3D geometry helpers
# --------------------------------------------------------------------------- #
def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scale(a: Vec3, s: float) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(a: Vec3) -> float:
    return math.sqrt(_dot(a, a))


def _unit(a: Vec3) -> Vec3:
    n = _norm(a)
    if n <= 1e-12:
        return (1.0, 0.0, 0.0)
    return (a[0] / n, a[1] / n, a[2] / n)


def _local_plane(points: Sequence[Vec3]) -> Tuple[Vec3, Vec3, Vec3, Vec3]:
    """Return (origin, ex, ey, normal) for a planar 3D polygon."""
    p0 = points[0]
    ex = _unit(_sub(points[1], p0))
    normal = (0.0, 0.0, 1.0)
    for pt in points[2:]:
        c = _cross(_sub(points[1], p0), _sub(pt, p0))
        if _norm(c) > 1e-9:
            normal = _unit(c)
            break
    ey = _unit(_cross(normal, ex))
    return p0, ex, ey, normal


class _NodeMerger:
    """Reuse existing nodes within tolerance when inserting meshed nodes."""

    def __init__(self, project: Project, tol: float = 1e-2) -> None:
        self.project = project
        self.tol = max(float(tol), 1e-6)
        self.inv = 1.0 / max(self.tol * 2.0, 1e-6)
        self.buckets: Dict[Tuple[int, int, int], List[int]] = {}
        self.created_nodes: List[int] = []
        for tag, n in project.nodes.items():
            self._index(tag, n.xyz)

    def _cell(self, xyz: Vec3) -> Tuple[int, int, int]:
        return (
            int(math.floor(xyz[0] * self.inv)),
            int(math.floor(xyz[1] * self.inv)),
            int(math.floor(xyz[2] * self.inv)),
        )

    def _index(self, tag: int, xyz: Vec3) -> None:
        self.buckets.setdefault(self._cell(xyz), []).append(tag)

    def get_or_create(self, xyz: Vec3) -> int:
        cx, cy, cz = self._cell(xyz)
        best_tag = None
        best_d = self.tol
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for tag in self.buckets.get((cx + dx, cy + dy, cz + dz), ()):
                        n = self.project.nodes.get(tag)
                        if n is None:
                            continue
                        d = math.dist(n.xyz, xyz)
                        if d <= best_d:
                            best_d = d
                            best_tag = tag
        if best_tag is not None:
            return best_tag
        tag = self.project.next_node()
        self.project.nodes[tag] = Node(tag, float(xyz[0]), float(xyz[1]), float(xyz[2]))
        self._index(tag, xyz)
        self.created_nodes.append(tag)
        return tag


# --------------------------------------------------------------------------- #
# Line-element intermediate nodes & 3D segment intersection
# --------------------------------------------------------------------------- #
def intermediate_nodes_on_segment(
    project: Project,
    start: int,
    end: int,
    tol: Optional[float] = None,
) -> List[int]:
    """Return existing node tags strictly on the 3D segment ``start -> end``, ordered by t."""
    if start not in project.nodes or end not in project.nodes or start == end:
        return []
    p0 = project.node_xyz(start)
    p1 = project.node_xyz(end)
    v = _sub(p1, p0)
    length = _norm(v)
    if length <= 1e-9:
        return []
    eps = max(1e-2, 1e-5 * length) if tol is None else max(float(tol), 1e-6)
    inv_l2 = 1.0 / (length * length)
    found: List[Tuple[float, int]] = []
    for tag, n in project.nodes.items():
        if tag == start or tag == end:
            continue
        w = _sub(n.xyz, p0)
        t = _dot(w, v) * inv_l2
        if t * length <= eps or (1.0 - t) * length <= eps:
            continue
        proj = _add(p0, _scale(v, t))
        if math.dist(n.xyz, proj) <= eps:
            found.append((t, tag))
    found.sort(key=lambda item: item[0])
    return [tag for _t, tag in found]


def _segment_segment_intersection(
    a0: Vec3, a1: Vec3, b0: Vec3, b1: Vec3, tol: float
) -> Optional[Tuple[float, float, Vec3]]:
    """Return ``(s, t, point)`` if 3D segments intersect within ``tol`` (non-parallel)."""
    u = _sub(a1, a0)
    v = _sub(b1, b0)
    w = _sub(a0, b0)
    a = _dot(u, u)
    b = _dot(u, v)
    c = _dot(v, v)
    d = _dot(u, w)
    e = _dot(v, w)
    denom = a * c - b * b
    if a <= 1e-12 or c <= 1e-12:
        return None
    if denom <= 1e-12 * a * c:
        return None  # parallel or collinear; handled separately
    s = (b * e - c * d) / denom
    t = (a * e - b * d) / denom
    la = math.sqrt(a)
    lb = math.sqrt(c)
    s_tol = tol / la
    t_tol = tol / lb
    if s < -s_tol or s > 1.0 + s_tol or t < -t_tol or t > 1.0 + t_tol:
        return None
    s_clamped = min(max(s, 0.0), 1.0)
    t_clamped = min(max(t, 0.0), 1.0)
    pa = _add(a0, _scale(u, s_clamped))
    pb = _add(b0, _scale(v, t_clamped))
    if math.dist(pa, pb) > tol:
        return None
    mid = (0.5 * (pa[0] + pb[0]), 0.5 * (pa[1] + pb[1]), 0.5 * (pa[2] + pb[2]))
    return s_clamped, t_clamped, mid


def _point_param_on_segment(pt: Vec3, a0: Vec3, a1: Vec3, tol: float) -> Optional[float]:
    v = _sub(a1, a0)
    l2 = _dot(v, v)
    if l2 <= 1e-12:
        return None
    length = math.sqrt(l2)
    t = _dot(_sub(pt, a0), v) / l2
    if t * length <= tol or (1.0 - t) * length <= tol:
        return None
    proj = _add(a0, _scale(v, t))
    if math.dist(pt, proj) <= tol:
        return t
    return None


def _split_element_at_chain(
    project: Project,
    elem_tag: int,
    chain: List[int],
) -> List[int]:
    """Replace 2-node element ``elem_tag`` with segments along ``chain`` preserving loads."""
    e = project.elements[elem_tag]
    p0 = project.node_xyz(chain[0])
    total = max(project.element_length(e), 1e-9)
    fracs = [0.0]
    for node_tag in chain[1:-1]:
        fracs.append(min(max(math.dist(p0, project.node_xyz(node_tag)) / total, 0.0), 1.0))
    fracs.append(1.0)

    loads = [ld for ld in project.elem_loads if ld.elem == elem_tag]
    new_tags: List[int] = []
    for i in range(len(chain) - 1):
        new_tag = project.next_element()
        project.elements[new_tag] = Element(
            new_tag, e.kind, [chain[i], chain[i + 1]], e.mat, e.sec,
            list(e.vecxz) if e.vecxz else None, e.thickness, e.group,
            e.behavior, dict(e.device), e.integration, e.integration_points,
            e.shell_type,
        )
        new_tags.append(new_tag)

    project.elements.pop(elem_tag, None)
    project.elem_loads = [ld for ld in project.elem_loads if ld.elem != elem_tag]

    for load in loads:
        if load.kind == "point":
            pos = min(max(float(load.position), 0.0), 1.0)
            idx = len(new_tags) - 1
            for i in range(len(new_tags)):
                if pos <= fracs[i + 1] + 1e-9:
                    idx = i
                    break
            span = max(fracs[idx + 1] - fracs[idx], 1e-9)
            local = min(max((pos - fracs[idx]) / span, 0.0), 1.0)
            project.elem_loads.append(ElementLoad(
                project.next_load(), new_tags[idx], load.case, "point",
                load.direction, load.value, load.value2, local, False))
            continue
        trapezoid = bool(load.trapezoid and abs(load.value2) > 0)
        for i, new_tag in enumerate(new_tags):
            start_v = load.value
            end_v = load.value2
            if trapezoid:
                f0, f1 = fracs[i], fracs[i + 1]
                start_v = load.value + (load.value2 - load.value) * f0
                end_v = load.value + (load.value2 - load.value) * f1
            project.elem_loads.append(ElementLoad(
                project.next_load(), new_tag, load.case, "uniform",
                load.direction, start_v, end_v, load.position, trapezoid))

    # Update structure groups & hinge assignments cleanly
    for gname, members in project.structure_groups.items():
        if elem_tag in members:
            updated = [m for m in members if m != elem_tag] + new_tags
            project.structure_groups[gname] = sorted(set(updated))
    if elem_tag in project.hinge_assignments:
        hinge = project.hinge_assignments.pop(elem_tag)
        for new_tag in new_tags:
            project.hinge_assignments[new_tag] = hinge

    return new_tags


def intersect_line_elements(
    project: Project,
    elem_tags: Sequence[int],
    tol: Optional[float] = None,
) -> Tuple[List[int], List[int], List[int]]:
    """Find 3D intersections among selected line elements, insert nodes, and split elements.

    Returns ``(new_node_tags, split_original_elem_tags, created_elem_tags)``.
    """
    eligible: List[int] = []
    for tag in sorted(set(int(t) for t in elem_tags)):
        e = project.elements.get(tag)
        if (e is not None and e.kind in LINE_ELEMENT_KINDS and len(e.nodes) == 2
                and all(n in project.nodes for n in e.nodes)
                and project.element_length(e) > 1e-9):
            eligible.append(tag)
    if len(eligible) < 2:
        return [], [], []

    lengths = {t: project.element_length(project.elements[t]) for t in eligible}
    max_len = max(lengths.values(), default=1.0)
    eps = max(1e-2, 1e-5 * max_len) if tol is None else max(float(tol), 1e-6)

    merger = _NodeMerger(project, tol=eps)
    splits: Dict[int, List[Tuple[float, int]]] = {t: [] for t in eligible}

    for i in range(len(eligible)):
        t1 = eligible[i]
        e1 = project.elements[t1]
        a0, a1 = project.node_xyz(e1.nodes[0]), project.node_xyz(e1.nodes[1])
        l1 = lengths[t1]
        for j in range(i + 1, len(eligible)):
            t2 = eligible[j]
            e2 = project.elements[t2]
            if set(e1.nodes) & set(e2.nodes):
                continue
            b0, b1 = project.node_xyz(e2.nodes[0]), project.node_xyz(e2.nodes[1])
            l2 = lengths[t2]

            hit = _segment_segment_intersection(a0, a1, b0, b1, eps)
            if hit is not None:
                s, t, pt = hit
                s_in = s * l1 > eps and (1.0 - s) * l1 > eps
                t_in = t * l2 > eps and (1.0 - t) * l2 > eps
                if not (s_in or t_in):
                    continue
                if not s_in:
                    node_tag = e1.nodes[0] if s < 0.5 else e1.nodes[1]
                elif not t_in:
                    node_tag = e2.nodes[0] if t < 0.5 else e2.nodes[1]
                else:
                    node_tag = merger.get_or_create(pt)
                if s_in:
                    splits[t1].append((s, node_tag))
                if t_in:
                    splits[t2].append((t, node_tag))
                continue

            # Collinear / endpoint-on-interior checks
            for ntag in e2.nodes:
                s_hit = _point_param_on_segment(project.node_xyz(ntag), a0, a1, eps)
                if s_hit is not None:
                    splits[t1].append((s_hit, ntag))
            for ntag in e1.nodes:
                t_hit = _point_param_on_segment(project.node_xyz(ntag), b0, b1, eps)
                if t_hit is not None:
                    splits[t2].append((t_hit, ntag))

    split_originals: List[int] = []
    created_elems: List[int] = []
    for tag in eligible:
        pts = splits[tag]
        if not pts:
            continue
        e = project.elements[tag]
        pts.sort(key=lambda item: item[0])
        chain = [e.nodes[0]]
        for _param, ntag in pts:
            if ntag != chain[-1] and ntag != e.nodes[1]:
                chain.append(ntag)
        chain.append(e.nodes[1])
        if len(chain) <= 2:
            continue
        new_tags = _split_element_at_chain(project, tag, chain)
        split_originals.append(tag)
        created_elems.extend(new_tags)

    return merger.created_nodes, split_originals, created_elems


# --------------------------------------------------------------------------- #
# OpenSees shell meshing (block2D, mesh('quad'), mesh('tri'), structured tri)
# --------------------------------------------------------------------------- #
def _run_ops_block2d(
    corners: Sequence[Vec3], nx: int, ny: int, shell_type: str
) -> Tuple[Dict[int, Vec3], List[List[int]]]:
    """Generate a quad shell mesh using OpenSees ``block2D``."""
    import openseespy.opensees as ops

    if len(corners) != 4:
        raise ValueError("block2D requires 4 corner points.")
    et = shell_type if shell_type in SHELL_QUAD_TYPES else "ShellMITC4"
    ops.wipe()
    try:
        ops.model("basic", "-ndm", 3, "-ndf", 6)
        ops.nDMaterial("ElasticIsotropic", 1, 30.0, 0.2)
        ops.section("PlateFiber", 1, 1, 200.0)
        coords_args: List[object] = []
        for idx, pt in enumerate(corners, start=1):
            coords_args.extend([idx, float(pt[0]), float(pt[1]), float(pt[2])])
        ops.block2D(int(nx), int(ny), 1, 1, et, 1, *coords_args)
        nodes = {int(t): tuple(float(v) for v in ops.nodeCoord(t)[:3])
                 for t in ops.getNodeTags()}
        elems = [[int(n) for n in ops.eleNodes(t)] for t in ops.getEleTags()]
        return nodes, elems
    finally:
        ops.wipe()


def _run_ops_mesh_surface(
    corners: Sequence[Vec3], mesh_size: float, mesh_kind: str, shell_type: str
) -> Tuple[Dict[int, Vec3], List[List[int]]]:
    """Generate a shell mesh using OpenSees ``mesh('quad')`` or ``mesh('tri')``.

    Projects planar 3D corners onto a local 2D plane so OpenSees's Triangle /
    QuadMesh works reliably on horizontal, vertical, and arbitrarily tilted 3D
    surfaces, then maps all generated nodes back into 3D.
    """
    import openseespy.opensees as ops

    if len(corners) < 3:
        raise ValueError("Surface mesh requires at least 3 corner points.")
    size = max(float(mesh_size), 1e-3)
    origin, ex, ey, _normal = _local_plane(corners)

    def to_2d(pt: Vec3) -> Tuple[float, float]:
        d = _sub(pt, origin)
        return (_dot(d, ex), _dot(d, ey))

    def to_3d(u: float, v: float) -> Vec3:
        return (
            origin[0] + u * ex[0] + v * ey[0],
            origin[1] + u * ex[1] + v * ey[1],
            origin[2] + u * ex[2] + v * ey[2],
        )

    if mesh_kind == "tri":
        et = shell_type if shell_type in SHELL_TRI_TYPES else "ShellDKGT"
    else:
        et = shell_type if shell_type in SHELL_QUAD_TYPES else "ShellMITC4"

    ops.wipe()
    try:
        ops.model("basic", "-ndm", 3, "-ndf", 6)
        ops.nDMaterial("ElasticIsotropic", 1, 30.0, 0.2)
        ops.section("PlateFiber", 1, 1, 200.0)
        n_corners = len(corners)
        for idx, pt in enumerate(corners, start=1):
            u, v = to_2d(pt)
            ops.node(idx, float(u), float(v), 0.0)
        line_tags: List[int] = []
        for idx in range(1, n_corners + 1):
            nxt = (idx % n_corners) + 1
            ops.mesh("line", idx, 2, idx, nxt, 1, 6, size)
            line_tags.append(idx)
        ops.mesh(mesh_kind, 100, len(line_tags), *line_tags, 1, 6, size, et, 1)
        nodes = {}
        for t in ops.getNodeTags():
            c = ops.nodeCoord(t)
            nodes[int(t)] = to_3d(float(c[0]), float(c[1]))
        elems = [[int(n) for n in ops.eleNodes(t)] for t in ops.getEleTags()]
        return nodes, elems
    finally:
        ops.wipe()


def _structured_tri_patch(
    corners: Sequence[Vec3], nx: int, ny: int
) -> Tuple[Dict[int, Vec3], List[List[int]]]:
    """Subdivide a 4-corner patch into ``nx x ny`` cells, 2 triangles per cell."""
    p0, p1, p2, p3 = corners[:4]
    nodes: Dict[int, Vec3] = {}
    grid: List[List[int]] = []
    nid = 1
    for j in range(ny + 1):
        v = j / ny
        row: List[int] = []
        for i in range(nx + 1):
            u = i / nx
            xyz = tuple(
                (1 - u) * (1 - v) * p0[k]
                + u * (1 - v) * p1[k]
                + u * v * p2[k]
                + (1 - u) * v * p3[k]
                for k in range(3)
            )
            nodes[nid] = xyz
            row.append(nid)
            nid += 1
        grid.append(row)
    elems: List[List[int]] = []
    for j in range(ny):
        for i in range(nx):
            n00 = grid[j][i]
            n10 = grid[j][i + 1]
            n11 = grid[j + 1][i + 1]
            n01 = grid[j + 1][i]
            if (i + j) % 2 == 0:
                elems.append([n00, n10, n11])
                elems.append([n00, n11, n01])
            else:
                elems.append([n00, n10, n01])
                elems.append([n10, n11, n01])
    return nodes, elems


def generate_shell_mesh(
    project: Project,
    corners: Sequence[Vec3],
    method: str = "block2d",
    nx: int = 4,
    ny: int = 4,
    mesh_size: float = 500.0,
    mat: int = 1,
    thickness: float = 200.0,
    shell_type: str = "ShellMITC4",
    sec: int = 1,
    merger: Optional[_NodeMerger] = None,
) -> Tuple[List[int], List[int]]:
    """Mesh a 3D planar shell patch using OpenSees meshing methods.

    Methods:
      - ``"block2d"``: OpenSees ``block2D`` structured quad mesh (``nx × ny``)
      - ``"mesh_quad"``: OpenSees ``mesh('quad')`` mapped quad mesh (target size)
      - ``"mesh_tri"``: OpenSees ``mesh('tri')`` Delaunay triangular mesh (target size)
      - ``"structured_tri"``: structured ``nx × ny`` diagonal-split triangular mesh
    """
    nx = max(1, int(nx))
    ny = max(1, int(ny))
    if method == "block2d":
        st = shell_type if shell_type in SHELL_QUAD_TYPES else "ShellMITC4"
        raw_nodes, raw_elems = _run_ops_block2d(corners, nx, ny, st)
    elif method == "mesh_quad":
        st = shell_type if shell_type in SHELL_QUAD_TYPES else "ShellMITC4"
        raw_nodes, raw_elems = _run_ops_mesh_surface(corners, mesh_size, "quad", st)
    elif method == "mesh_tri":
        st = shell_type if shell_type in SHELL_TRI_TYPES else "ShellDKGT"
        raw_nodes, raw_elems = _run_ops_mesh_surface(corners, mesh_size, "tri", st)
    elif method == "structured_tri":
        st = shell_type if shell_type in SHELL_TRI_TYPES else "ShellDKGT"
        raw_nodes, raw_elems = _structured_tri_patch(corners, nx, ny)
    else:
        raise ValueError(f"Unknown shell mesh method: {method}")

    if not raw_elems:
        raise ValueError("OpenSees generated 0 shell elements for the given parameters.")

    if merger is None:
        merger = _NodeMerger(project, tol=1e-2)
    before = len(merger.created_nodes)
    tag_map: Dict[int, int] = {}
    for nid, xyz in raw_nodes.items():
        tag_map[nid] = merger.get_or_create(xyz)

    created_elems: List[int] = []
    for enodes in raw_elems:
        mapped = [tag_map[n] for n in enodes]
        if len(set(mapped)) != len(mapped):
            continue
        etag = project.next_element()
        project.elements[etag] = Element(
            etag, "shell", mapped, int(mat), int(sec),
            None, float(thickness), shell_type=st,
        )
        created_elems.append(etag)

    return merger.created_nodes[before:], created_elems


def mesh_selected_shells(
    project: Project,
    elem_tags: Sequence[int],
    method: str = "block2d",
    nx: int = 2,
    ny: int = 2,
    mesh_size: float = 500.0,
    shell_type: str = "ShellMITC4",
) -> Tuple[List[int], List[int], List[int]]:
    """Mesh selected shell elements in-place, replacing each with finer shell elements."""
    targets = []
    for tag in sorted(set(int(t) for t in elem_tags)):
        e = project.elements.get(tag)
        if e is not None and e.kind == "shell" and len(e.nodes) >= 3:
            if all(n in project.nodes for n in e.nodes):
                targets.append(tag)
    if not targets:
        return [], [], []

    merger = _NodeMerger(project, tol=1e-2)
    created_nodes: List[int] = []
    created_elems: List[int] = []
    replaced: List[int] = []

    for tag in targets:
        e = project.elements[tag]
        corners = [project.node_xyz(n) for n in e.nodes]
        eff_method = method
        if len(corners) == 3 and eff_method in ("block2d", "mesh_quad", "structured_tri"):
            eff_method = "mesh_tri"
        new_n, new_e = generate_shell_mesh(
            project, corners, method=eff_method, nx=nx, ny=ny,
            mesh_size=mesh_size, mat=e.mat, thickness=e.thickness,
            shell_type=shell_type, sec=e.sec, merger=merger,
        )
        if not new_e:
            continue
        # Transfer uniform shell pressure loads onto child shells
        old_loads = [ld for ld in project.elem_loads if ld.elem == tag]
        project.elements.pop(tag, None)
        project.elem_loads = [ld for ld in project.elem_loads if ld.elem != tag]
        for ld in old_loads:
            for ce in new_e:
                project.elem_loads.append(ElementLoad(
                    project.next_load(), ce, ld.case, ld.kind, ld.direction,
                    ld.value, ld.value2, ld.position, ld.trapezoid,
                ))
        for gname, members in project.structure_groups.items():
            if tag in members:
                project.structure_groups[gname] = sorted(
                    set([m for m in members if m != tag] + new_e))
        replaced.append(tag)
        created_nodes.extend(new_n)
        created_elems.extend(new_e)

    return created_nodes, replaced, created_elems


# --------------------------------------------------------------------------- #
# OpenSees solid meshing (block3D, 5-tet Kuhn, 6-tet Freudenthal, 1->8 tet)
# --------------------------------------------------------------------------- #
def _run_ops_block3d(
    corners8: Sequence[Vec3], nx: int, ny: int, nz: int, solid_kind: str
) -> Tuple[Dict[int, Vec3], List[List[int]]]:
    """Generate an 8-node brick mesh using OpenSees ``block3D``."""
    import openseespy.opensees as ops

    if len(corners8) != 8:
        raise ValueError("block3D requires 8 corner points.")
    et = SOLID_OPENSEES.get(solid_kind, "stdBrick")
    if et not in ("stdBrick", "bbarBrick", "SSPbrick"):
        et = "stdBrick"
    ops.wipe()
    try:
        ops.model("basic", "-ndm", 3, "-ndf", 3)
        ops.nDMaterial("ElasticIsotropic", 1, 30.0, 0.2)
        coords_args: List[object] = []
        for idx, pt in enumerate(corners8, start=1):
            coords_args.extend([idx, float(pt[0]), float(pt[1]), float(pt[2])])
        ops.block3D(int(nx), int(ny), int(nz), 1, 1, et, 1, *coords_args)
        nodes = {int(t): tuple(float(v) for v in ops.nodeCoord(t)[:3])
                 for t in ops.getNodeTags()}
        elems = [[int(n) for n in ops.eleNodes(t)] for t in ops.getEleTags()]
        return nodes, elems
    finally:
        ops.wipe()


def _trilinear_hex_point(c: Sequence[Vec3], u: float, v: float, w: float) -> Vec3:
    """Trilinear interpolation over 8 brick corners (bottom CCW 0..3, top CCW 4..7)."""
    weights = (
        (1 - u) * (1 - v) * (1 - w),
        u * (1 - v) * (1 - w),
        u * v * (1 - w),
        (1 - u) * v * (1 - w),
        (1 - u) * (1 - v) * w,
        u * (1 - v) * w,
        u * v * w,
        (1 - u) * v * w,
    )
    return (
        sum(wt * c[k][0] for k, wt in enumerate(weights)),
        sum(wt * c[k][1] for k, wt in enumerate(weights)),
        sum(wt * c[k][2] for k, wt in enumerate(weights)),
    )


def _hex_grid_to_tets(
    corners8: Sequence[Vec3], nx: int, ny: int, nz: int, split: str = "kuhn5"
) -> Tuple[Dict[int, Vec3], List[List[int]]]:
    """Subdivide an 8-corner hexahedron into conforming 4-node tetrahedra."""
    nodes: Dict[int, Vec3] = {}
    grid: List[List[List[int]]] = []
    nid = 1
    for ix in range(nx + 1):
        u = ix / nx
        plane: List[List[int]] = []
        for iy in range(ny + 1):
            v = iy / ny
            col: List[int] = []
            for iz in range(nz + 1):
                w = iz / nz
                nodes[nid] = _trilinear_hex_point(corners8, u, v, w)
                col.append(nid)
                nid += 1
            plane.append(col)
        grid.append(plane)

    elems: List[List[int]] = []
    for ix in range(nx):
        for iy in range(ny):
            for iz in range(nz):
                n0 = grid[ix][iy][iz]
                n1 = grid[ix + 1][iy][iz]
                n2 = grid[ix + 1][iy + 1][iz]
                n3 = grid[ix][iy + 1][iz]
                n4 = grid[ix][iy][iz + 1]
                n5 = grid[ix + 1][iy][iz + 1]
                n6 = grid[ix + 1][iy + 1][iz + 1]
                n7 = grid[ix][iy + 1][iz + 1]
                if split == "freudenthal6":
                    tets = (
                        (n0, n1, n2, n6),
                        (n0, n2, n3, n6),
                        (n0, n3, n7, n6),
                        (n0, n7, n4, n6),
                        (n0, n4, n5, n6),
                        (n0, n5, n1, n6),
                    )
                else:
                    if (ix + iy + iz) % 2 == 0:
                        tets = (
                            (n0, n1, n3, n4),
                            (n1, n2, n3, n6),
                            (n1, n4, n5, n6),
                            (n3, n4, n6, n7),
                            (n1, n3, n4, n6),
                        )
                    else:
                        tets = (
                            (n0, n1, n2, n5),
                            (n0, n2, n3, n7),
                            (n0, n4, n5, n7),
                            (n2, n5, n6, n7),
                            (n0, n5, n2, n7),
                        )
                elems.extend(list(tet) for tet in tets)
    return nodes, elems


def generate_solid_mesh(
    project: Project,
    corners8: Sequence[Vec3],
    method: str = "block3d",
    nx: int = 2,
    ny: int = 2,
    nz: int = 2,
    mat: int = 1,
    solid_kind: str = "brick",
    sec: int = 1,
    merger: Optional[_NodeMerger] = None,
) -> Tuple[List[int], List[int]]:
    """Mesh an 8-corner 3D solid region using OpenSees ``block3D`` or conforming tetrahedra.

    Methods:
      - ``"block3d"``: OpenSees ``block3D`` hexahedral mesh (``brick``, ``bbar_brick``, ``ssp_brick``)
      - ``"tet_kuhn5"``: 5-tet alternating Kuhn decomposition into ``FourNodeTetrahedron``
      - ``"tet_freudenthal6"``: 6-tet Freudenthal decomposition into ``FourNodeTetrahedron``
    """
    nx = max(1, int(nx))
    ny = max(1, int(ny))
    nz = max(1, int(nz))

    if method == "block3d":
        kind = solid_kind if solid_kind in BRICK_KINDS else "brick"
        raw_nodes, raw_elems = _run_ops_block3d(corners8, nx, ny, nz, kind)
    elif method in ("tet_kuhn5", "tet_freudenthal6"):
        kind = "tet"
        split = "freudenthal6" if method == "tet_freudenthal6" else "kuhn5"
        raw_nodes, raw_elems = _hex_grid_to_tets(corners8, nx, ny, nz, split=split)
    else:
        raise ValueError(f"Unknown solid mesh method: {method}")

    if not raw_elems:
        raise ValueError("Generated 0 solid elements for the given parameters.")

    if merger is None:
        merger = _NodeMerger(project, tol=1e-2)
    before = len(merger.created_nodes)
    tag_map: Dict[int, int] = {}
    for nid, xyz in raw_nodes.items():
        tag_map[nid] = merger.get_or_create(xyz)

    created_elems: List[int] = []
    for enodes in raw_elems:
        mapped = [tag_map[n] for n in enodes]
        if len(set(mapped)) != len(mapped):
            continue
        probe = Element(0, kind, mapped, int(mat), int(sec))
        if project.element_signed_volume(probe) < 0.0:
            mapped = flip_solid_nodes(kind, mapped)
        etag = project.next_element()
        project.elements[etag] = Element(etag, kind, mapped, int(mat), int(sec))
        created_elems.append(etag)

    return merger.created_nodes[before:], created_elems


def _bey_refine_tet(
    project: Project,
    nodes4: Sequence[int],
    merger: _NodeMerger,
) -> List[List[int]]:
    """1-to-8 Bey refinement of a single 4-node tetrahedron (shared edge midpoints)."""
    n0, n1, n2, n3 = nodes4[:4]
    p = [project.node_xyz(t) for t in (n0, n1, n2, n3)]

    def mid(i: int, j: int) -> int:
        a, b = p[i], p[j]
        return merger.get_or_create((0.5 * (a[0] + b[0]),
                                     0.5 * (a[1] + b[1]),
                                     0.5 * (a[2] + b[2])))

    m01 = mid(0, 1)
    m02 = mid(0, 2)
    m03 = mid(0, 3)
    m12 = mid(1, 2)
    m13 = mid(1, 3)
    m23 = mid(2, 3)

    # 4 corner tets + 4 interior octahedron tets split along shortest diagonal
    d_01_23 = math.dist(project.node_xyz(m01), project.node_xyz(m23))
    d_02_13 = math.dist(project.node_xyz(m02), project.node_xyz(m13))
    d_03_12 = math.dist(project.node_xyz(m03), project.node_xyz(m12))

    corners = [
        [n0, m01, m02, m03],
        [m01, n1, m12, m13],
        [m02, m12, n2, m23],
        [m03, m13, m23, n3],
    ]
    if d_01_23 <= d_02_13 and d_01_23 <= d_03_12:
        inner = [
            [m01, m23, m02, m03],
            [m01, m23, m03, m13],
            [m01, m23, m13, m12],
            [m01, m23, m12, m02],
        ]
    elif d_02_13 <= d_03_12:
        inner = [
            [m02, m13, m01, m03],
            [m02, m13, m03, m23],
            [m02, m13, m23, m12],
            [m02, m13, m12, m01],
        ]
    else:
        inner = [
            [m03, m12, m01, m02],
            [m03, m12, m02, m23],
            [m03, m12, m23, m13],
            [m03, m12, m13, m01],
        ]
    return corners + inner


def mesh_selected_solids(
    project: Project,
    elem_tags: Sequence[int],
    method: str = "block3d",
    nx: int = 2,
    ny: int = 2,
    nz: int = 2,
    solid_kind: str = "brick",
    tet_levels: int = 1,
) -> Tuple[List[int], List[int], List[int]]:
    """Mesh/refine selected 8-node brick and/or 4-node tetrahedral solid elements."""
    targets = []
    for tag in sorted(set(int(t) for t in elem_tags)):
        e = project.elements.get(tag)
        if e is not None and e.kind in SOLID_KINDS and all(n in project.nodes for n in e.nodes):
            targets.append(tag)
    if not targets:
        return [], [], []

    merger = _NodeMerger(project, tol=1e-2)
    created_nodes: List[int] = []
    created_elems: List[int] = []
    replaced: List[int] = []

    for tag in targets:
        e = project.elements[tag]
        if e.kind in BRICK_KINDS and len(e.nodes) >= 8:
            corners8 = [project.node_xyz(n) for n in e.nodes[:8]]
            new_n, new_e = generate_solid_mesh(
                project, corners8, method=method, nx=nx, ny=ny, nz=nz,
                mat=e.mat, solid_kind=solid_kind, sec=e.sec, merger=merger,
            )
            if not new_e:
                continue
            project.elements.pop(tag, None)
            for gname, members in project.structure_groups.items():
                if tag in members:
                    project.structure_groups[gname] = sorted(
                        set([m for m in members if m != tag] + new_e))
            replaced.append(tag)
            created_nodes.extend(new_n)
            created_elems.extend(new_e)
        elif e.kind in TET_KINDS and len(e.nodes) >= 4:
            before = len(merger.created_nodes)
            tets = [list(e.nodes[:4])]
            levels = max(1, min(3, int(tet_levels)))
            for _ in range(levels):
                nxt: List[List[int]] = []
                for tet in tets:
                    nxt.extend(_bey_refine_tet(project, tet, merger))
                tets = nxt
            new_e: List[int] = []
            for tet in tets:
                probe = Element(0, "tet", tet, e.mat, e.sec)
                if project.element_signed_volume(probe) < 0.0:
                    tet = flip_solid_nodes("tet", tet)
                etag = project.next_element()
                project.elements[etag] = Element(etag, "tet", tet, e.mat, e.sec)
                new_e.append(etag)
            project.elements.pop(tag, None)
            for gname, members in project.structure_groups.items():
                if tag in members:
                    project.structure_groups[gname] = sorted(
                        set([m for m in members if m != tag] + new_e))
            replaced.append(tag)
            created_nodes.extend(merger.created_nodes[before:])
            created_elems.extend(new_e)

    return created_nodes, replaced, created_elems
