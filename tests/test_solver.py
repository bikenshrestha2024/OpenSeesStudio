"""Solver-bridge verification against closed-form solutions."""
import math
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.model import (Project, Element, Node, NodalLoad, LoadCase, Section,
                       HingeDefinition, TimeHistoryCase, GroundMotionRecord,
                       ResponseSpectrumCase, Lane, default_project)
from app import opsgen
from app import groundmotion

FAILS = []


def check(name, got, want, rtol=1e-6):
    ok = abs(got - want) <= rtol * max(abs(want), 1e-9)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}: got {got:.6g}, want {want:.6g}")
    if not ok:
        FAILS.append(name)


def cantilever(load_dir, area_dir):
    p = default_project()
    p.materials[1].E = 200.0
    p.materials[1].nu = 0.3
    p.materials[1].rho = 7.85e-9
    s = p.sections[1]
    s.shape, s.b, s.h = "Rectangle", 300.0, 600.0
    s.compute()
    p.nodes[1] = Node(1, 0, 0, 0, support=[True] * 6)
    p.nodes[2] = Node(2, 4000, 0, 0)
    p.elements[1] = Element(1, "beam", [1, 2], 1, 1, vecxz=[0, 0, 1])
    p.cases["DL"] = LoadCase("DL")
    p.elements[1].vecxz = [0, 0, 1]
    v = [0.0] * 6
    v[1 if load_dir == "Y" else 2] = 10.0
    p.nodal_loads.append(NodalLoad(1, 2, "DL", v))
    r = opsgen.run_static(p, "DL")
    d = r.displacements[2]
    E, I = 200.0, (s.Iy if area_dir == "strong" else s.Iz)
    want = 10.0 * 4000 ** 3 / (3 * E * I)
    got = d[1] if load_dir == "Y" else d[2]
    check(f"cantilever {load_dir} (I={'Iy' if area_dir=='strong' else 'Iz'})", got, want)
    f = r.element_forces[1]
    print("   localForce:", [round(x, 3) for x in f])
    return f, want


print("== static: cantilever ==")
fz, dz = cantilever("Z", "strong")
fy, dy = cantilever("Y", "weak")
check("base moment My under Z load", abs(fz[4]), 10.0 * 4000, 1e-6)
check("base moment Mz under Y load", abs(fy[5]), 10.0 * 4000, 1e-6)

print("== beam diagrams ==")
from app.beamdiagram import beam_load_records, diagram_series
from app.model import ElementLoad

p = default_project()
p.materials[1].E = 200.0
p.materials[1].rho = 7.85e-9
s = p.sections[1]
s.shape, s.b, s.h = "Rectangle", 300.0, 600.0
s.compute()
p.nodes[1] = Node(1, 0, 0, 0, support=[True] * 6)
p.nodes[2] = Node(2, 4000, 0, 0)
p.elements[1] = Element(1, "beam", [1, 2], 1, 1, vecxz=[0, 0, 1])
p.cases["DL"] = LoadCase("DL")
p.elem_loads.append(ElementLoad(1, 1, "DL", "uniform", "local-y", -0.01))
r = opsgen.run_static(p, "DL")
loads = beam_load_records(p, "DL")
vy = diagram_series(p, r, p.elements[1], "DL", "Vy", loads.get(1, []))
mz = diagram_series(p, r, p.elements[1], "DL", "Mz", loads.get(1, []))
check("diagram shear at fixed end", vy[0][1], -40.0, 1e-9)
check("diagram shear at free end", vy[-1][1], 0.0, 1e-9)
check("diagram moment at fixed end", mz[0][1], -0.01 * 4000 ** 2 / 2, 1e-9)
check("diagram moment at free end", mz[-1][1], 0.0, 1e-9)

print("== beam diagram My sign ==")
p = default_project()
p.materials[1].E = 200.0
s = p.sections[1]
s.shape, s.b, s.h = "Rectangle", 300.0, 600.0
s.compute()
p.nodes[1] = Node(1, 0, 0, 0,
                 support=[True, True, True, True, False, True])
p.nodes[2] = Node(2, 4000, 0, 0)
p.nodes[3] = Node(3, 8000, 0, 0,
                 support=[True, True, True, True, False, True])
p.elements[1] = Element(1, "beam", [1, 2], 1, 1, vecxz=[0, 0, 1])
p.elements[2] = Element(2, "beam", [2, 3], 1, 1, vecxz=[0, 0, 1])
p.cases["DL"] = LoadCase("DL")
p.nodal_loads.append(NodalLoad(1, 2, "DL", [0.0, 0.0, -10.0, 0.0, 0.0, 0.0]))
r = opsgen.run_static(p, "DL")
loads = beam_load_records(p, "DL")
my = diagram_series(p, r, p.elements[1], "DL", "My", loads.get(1, []))
check("diagram My at midspan (sagging positive)", my[-1][1], 20000.0)

print("== point load location ==")
for pos in (0.25, 0.75):
    p = default_project()
    p.materials[1].E = 200.0
    s = p.sections[1]
    s.shape, s.b, s.h = "Rectangle", 300.0, 600.0
    s.compute()
    p.nodes[1] = Node(1, 0, 0, 0, support=[True] * 6)
    p.nodes[2] = Node(2, 4000, 0, 0)
    p.elements[1] = Element(1, "beam", [1, 2], 1, 1, vecxz=[0, 0, 1])
    p.cases["DL"] = LoadCase("DL")
    p.elem_loads.append(ElementLoad(1, 1, "DL", "point", "local-y", -10.0,
                                    0.0, pos))
    r = opsgen.run_static(p, "DL")
    a = pos * 4000.0
    want = -10.0 * a ** 2 * (3 * 4000.0 - a) / (6 * 200.0 * s.Iz)
    check(f"point load at {pos:.2f}L deflection", r.displacements[2][1], want)
    loads = beam_load_records(p, "DL")
    mz = diagram_series(p, r, p.elements[1], "DL", "Mz", loads.get(1, []))
    check(f"point load at {pos:.2f}L base moment", mz[0][1], -10.0 * a)

print("== element subdivision ==")
p = default_project()
p.nodes[1] = Node(1, 0, 0, 0)
p.nodes[2] = Node(2, 1000, 0, 0)
p.elements[1] = Element(1, "beam", [1, 2], 1, 1, vecxz=[0, 0, 1])
p.elem_loads = [
    ElementLoad(1, 1, "DL", "uniform", "Global Z", -0.01, 0.0, 0.5),
    ElementLoad(2, 1, "DL", "point", "Global Z", -5.0, 0.0, 0.25),
]
sub_nodes, sub_elems = p.subdivide_elements([1], 4)
check("subdivision intermediate nodes", len(sub_nodes), 3)
check("subdivision new elements", len(sub_elems), 4)
check("subdivision removes original", 1 if 1 not in p.elements else 0, 1)
for i, node_tag in enumerate(sub_nodes):
    check(f"intermediate node {i + 1} position", p.nodes[node_tag].x, 250.0 * (i + 1))
check("subdivision preserves total length",
      sum(p.element_length(p.elements[t]) for t in sub_elems), 1000.0)
uniform = [l for l in p.elem_loads if l.kind == "uniform"]
point = [l for l in p.elem_loads if l.kind == "point"]
check("subdivision replicates uniform load", len(uniform), 4)
check("subdivision keeps uniform intensity", sum(l.value for l in uniform), -0.04)
check("subdivision keeps one point load", len(point), 1)
check("subdivision moves point load to its segment",
      1 if point and point[0].elem == sub_elems[1] else 0, 1)
check("subdivision converts point-load position",
      point[0].position if point else -1.0, 0.0)

for label, load in (
        ("uniform", ElementLoad(1, 1, "DL", "uniform", "local-y", -0.01)),
        ("point", ElementLoad(1, 1, "DL", "point", "local-y", -10.0, 0.0, 0.25))):
    p = default_project()
    p.materials[1].E = 200.0
    p.nodes[1] = Node(1, 0, 0, 0, support=[True] * 6)
    p.nodes[2] = Node(2, 4000, 0, 0)
    p.elements[1] = Element(1, "beam", [1, 2], 1, 1, vecxz=[0, 0, 1])
    p.cases["DL"] = LoadCase("DL")
    p.elem_loads = [load]
    before = opsgen.run_static(p, "DL")
    p.subdivide_elements([1], 5)
    after = opsgen.run_static(p, "DL")
    check(f"subdivision preserves {label}-load displacement",
          after.displacements[2][1], before.displacements[2][1], 1e-6)

print("== pushover with lumped plastic hinges ==")
p = default_project()
p.nodes[1] = Node(1, 0, 0, 0, support=[True] * 6)
p.nodes[2] = Node(2, 0, 0, 1000)
p.elements[1] = Element(1, "beam", [1, 2], 1, 2, vecxz=None)
p.cases["LAT"] = LoadCase("LAT")
p.nodal_loads.append(NodalLoad(1, 2, "LAT", [10.0, 0, 0, 0, 0, 0]))
p.hinge_defs[1] = HingeDefinition(
    1, "Hinge 1", "Hysteretic", "Hysteretic", 0.10,
    {"fy": 0.235, "b": 0.02, "ductility": 10.0, "pinchX": 0.8,
     "pinchY": 0.8, "damage1": 0.02, "damage2": 0.0, "beta": 0.4})
p.hinge_assignments[1] = 1
cfg = {"gravity_case": "", "lateral_case": "LAT", "control_node": 2,
       "control_dof": 1, "target_displacement": 20.0, "steps": 5}
push = opsgen.run_pushover(p, cfg)
check("pushover step count", len(push.steps), 6)
check("pushover target displacement", abs(push.steps[-1].displacement), 20.0)
check("pushover base shear increases",
      1 if push.steps[-1].base_shear > push.steps[0].base_shear + 1.0 else 0, 1)
check("pushover hinge rotation develops",
      1 if push.max_hinge_rotation(push.steps[-1]) > 0.0 else 0, 1)
check("only assigned hinge is used", len(push.hinge_yield), 1)
check("pushover hinges yield",
      sum(1 for tag, moments in push.steps[-1].hinge_moments.items()
          if max(moments) > 0.98 * push.hinge_yield.get(tag, 1e99)), 1)
check("pushover step state is reusable",
      1 if push.static_at(-1).displacements.get(2) else 0, 1)
cloned = p.clone()
check("hinge assignment persists",
      1 if cloned.hinge_defs.get(1)
      and cloned.hinge_defs[1].material == "Hysteretic"
      and cloned.hinge_assignments.get(1) == 1 else 0, 1)

p2 = p.clone()
p2.hinge_assignments.clear()
try:
    opsgen.run_pushover(p2, cfg)
    check("pushover rejects unassigned model", 0, 1)
except ValueError as exc:
    check("pushover rejects unassigned model",
          1 if "No hinges" in str(exc) else 0, 1)

print("== OpenSees hinge material catalogue ==")
from app.hinge_catalog import MATERIALS, defaults as hinge_defaults, build_command
import openseespy.opensees as ops
ops.wipe()
ops.model("BasicBuilder", "-ndm", 3, "-ndf", 6)
for tag, (key, spec) in enumerate(MATERIALS.items(), start=1):
    if spec.kind != "fiber":
        continue
    command, args = build_command(key, tag, hinge_defaults(key), 200.0)
    try:
        ops.uniaxialMaterial(command, tag, *args)
        check(f"{key} material command", 1, 1)
    except Exception as exc:
        check(f"{key} material command", 0, 1)
        print("   ", exc)

print("== custom section shapes ==")
s = Section(1, "Hex", "Hexagon", d=400.0)
s.compute()
check("hexagon area", s.A, 3.0 * math.sqrt(3.0) / 2.0 * 200.0 ** 2)
s = Section(2, "Oct", "Octagon", d=400.0)
s.compute()
check("octagon area", s.A, 2.0 * math.sqrt(2.0) * 200.0 ** 2)
s = Section(3, "Angle", "L-Shape", b=150.0, h=150.0, t=12.0)
s.compute()
check("angle area", s.A, 150.0 * 12.0 + 138.0 * 12.0)
check("angle centroid", s.cy, 41.9375, 1e-4)
s = Section(4, "Tee", "T-Shape", b=300.0, h=400.0, tw=12.0, tf=20.0)
s.compute()
check("tee area", s.A, 300.0 * 20.0 + 380.0 * 12.0)
check("tee centroid", s.cz, 303.6364, 1e-4)

print("== static: truss axial ==")
p = default_project()
p.nodes[1] = Node(1, 0, 0, 0, support=[True] * 6)
p.nodes[2] = Node(2, 1000, 0, 0)
p.nodes[2].support = [False, True, True, True, True, True]
p.elements[1] = Element(1, "truss", [1, 2], 1, 1)
p.elements[1].kind = "truss"
p.cases["DL"] = LoadCase("DL")
p.nodal_loads.append(NodalLoad(1, 2, "DL", [50.0, 0, 0, 0, 0, 0]))
r = opsgen.run_static(p, "DL")
check("truss axial force", r.element_forces[1][0], 50.0, 1e-9)
check("truss elongation", r.displacements[2][0],
      50.0 * 1000.0 / (200.0 * p.sections[1].A))
check("truss support reaction", r.reactions[1][0], -50.0, 1e-9)

print("== modal: cantilever frequencies (10 elements) ==")
p = default_project()
p.materials[1].E = 200.0
p.materials[1].rho = 7.85e-9
s = p.sections[1]
s.shape, s.b, s.h = "Rectangle", 300.0, 600.0
s.compute()
nel, L = 10, 4000.0
p.nodes[1] = Node(1, 0, 0, 0, support=[True] * 6)
for i in range(1, nel + 1):
    p.nodes[i + 1] = Node(i + 1, L * i / nel, 0, 0)
for i in range(1, nel + 1):
    p.elements[i] = Element(i, "beam", [i, i + 1], 1, 1, vecxz=[0, 0, 1])
m = 7.85e-9 * s.A
f_weak = (1.875104068711961 ** 2) / (2 * math.pi) * math.sqrt(1000.0 * 200.0 * s.Iz / (m * L ** 4))
f_strong = (1.875104068711961 ** 2) / (2 * math.pi) * math.sqrt(1000.0 * 200.0 * s.Iy / (m * L ** 4))
mr = opsgen.run_modal(p, 6)
check("mode 1 (weak axis) frequency", mr.modes[0].frequency, f_weak, 1.5e-2)
check("mode 2 (strong axis) frequency", mr.modes[1].frequency, f_strong, 1.5e-2)
print("   periods:", [round(x.period, 5) for x in mr.modes])
print("   shape tip mode1:", [round(v, 4) for v in mr.shapes[1][nel + 1]])

print("== load combination scaling ==")
p = default_project()
p.nodes[1] = Node(1, 0, 0, 0, support=[True] * 6)
p.nodes[2] = Node(2, 1000, 0, 0, support=[False, True, True, True, True, True])
p.elements[1] = Element(1, "truss", [1, 2], 1, 1)
p.elements[1].kind = "truss"
p.cases["DL"] = LoadCase("DL")
p.cases["LL"] = LoadCase("LL")
p.nodal_loads.append(NodalLoad(1, 2, "DL", [10.0, 0, 0, 0, 0, 0]))
p.nodal_loads.append(NodalLoad(2, 2, "LL", [10.0, 0, 0, 0, 0, 0]))
from app.model import LoadCombination
p.combos["C"] = LoadCombination("C", [("DL", 1.2), ("LL", 1.6)])
r = opsgen.run_static(p, "C")
check("combination axial", r.element_forces[1][0], 1.2 * 10 + 1.6 * 10, 1e-9)

print("== vertical member with automatic orientation ==")
p = default_project()
p.materials[1].E = 200.0
s = p.sections[1]
s.shape, s.b, s.h = "Rectangle", 300.0, 600.0
s.compute()
p.nodes[1] = Node(1, 0, 0, 0, support=[True] * 6)
p.nodes[2] = Node(2, 0, 0, 1000)
p.elements[1] = Element(1, "beam", [1, 2], 1, 1)      # vecxz = None (auto)
p.cases["DL"] = LoadCase("DL")
p.nodal_loads.append(NodalLoad(1, 2, "DL", [10.0, 0, 0, 0, 0, 0]))
r = opsgen.run_static(p, "DL")
check("vertical column tip displacement", r.displacements[2][0],
      10.0 * 1000 ** 3 / (3 * 200.0 * s.Iy))

print("== tcl export ==")
pt = default_project()
pt.nodes[1] = Node(1, 0, 0, 0, support=[True] * 6)
pt.nodes[2] = Node(2, 1000, 0, 0, support=[False, True, True, True, True, True])
pt.elements[1] = Element(1, "truss", [1, 2], 1, 1)
pt.cases["DL"] = LoadCase("DL")
pt.nodal_loads.append(NodalLoad(1, 2, "DL", [50.0, 0, 0, 0, 0, 0]))
txt = opsgen.export_tcl(pt)
assert "element truss 1 1 2" in txt and "pattern Plain" in txt
print("   tcl lines:", len(txt.splitlines()))

print("== time-history ground-motion readers ==")
tmpdir = Path(tempfile.mkdtemp(prefix="osstudio_gm_"))
two_col = tmpdir / "two_col.txt"
two_col.write_text("0.0 0.0\n0.01 0.10\n0.02 0.0\n", encoding="utf-8")
dt, values, note = groundmotion.read_two_column(two_col)
check("two-column dt", dt, 0.01, 1e-12)
check("two-column point count", len(values), 3, 0)
check("two-column first acceleration", values[1], 0.10, 1e-12)
at2 = tmpdir / "record.at2"
at2.write_text("2 0.01 NPTS, DT\n0.0 1.0\n", encoding="utf-8")
dt2, values2, _ = groundmotion.read_at2(at2)
check("AT2 dt", dt2, 0.01, 1e-12)
check("AT2 point count", len(values2), 2, 0)
sine_case = TimeHistoryCase(source="sine", dt=0.01, n_steps=100,
                            sine_amplitude=0.10, sine_period=1.0)
sine = groundmotion.load_ground_motion(sine_case)
check("sine point count", len(sine.values), 100, 0)
check("sine starts at zero", sine.values[0], 0.0, 1e-12)
check("sine peak amplitude", max(abs(v) for v in sine.values), 0.10, 2e-2)

print("== time-history solver ==")
p = default_project()
p.materials[1].E = 200.0
p.materials[1].rho = 7.85e-9
s = p.sections[1]
s.shape, s.b, s.h = "Rectangle", 300.0, 600.0
s.compute()
p.nodes[1] = Node(1, 0, 0, 0, support=[True] * 6)
p.nodes[2] = Node(2, 0, 0, 3000)
p.elements[1] = Element(1, "beam", [1, 2], 1, 1, vecxz=[1, 0, 0])
p.cases["DL"] = LoadCase("DL")
p.time_history = TimeHistoryCase(source="sine", dt=0.01, n_steps=100,
                                 direction=1, damping_ratio=0.05,
                                 sine_amplitude=0.10, sine_period=1.0)
th = opsgen.run_time_history(p)
check("time-history completed steps", th.n_steps, 100, 0)
check("time-history requested steps", th.n_steps_requested, 100, 0)
check("time-history time rows", len(th.time), 100, 0)
check("time-history node rows", len(th.node_disp[2]), 100, 0)
check("time-history positive peak displacement",
      1 if th.peak_disp > 0.0 else 0, 1, 0)
check("time-history peak displacement bounded",
      1 if th.peak_disp < 10.0 else 0, 1, 0)
print(f"   peak displacement: {th.peak_disp:.6g} mm")
check("time-history peak velocity positive",
      1 if th.peak_vel > 0.0 else 0, 1, 0)
check("time-history peak acceleration positive",
      1 if th.peak_accel > 0.0 else 0, 1, 0)
cloned = Project.from_dict(p.to_dict())
check("time-history case persists", cloned.time_history.n_steps, 100, 0)
check("time-history source persists", 1 if cloned.time_history.source == "sine" else 0, 1, 0)

print("== ground-motion catalog and response spectrum ==")
p.ground_motions[1] = GroundMotionRecord(
    1, "Two-column demo", str(two_col), "two_column", 0.01, 3, 1.0, "test")
catalog_case = TimeHistoryCase(source="catalog", record=1, n_steps=3,
                               direction=1, damping_ratio=0.05)
p.time_history = catalog_case
th_catalog = opsgen.run_time_history(p)
check("catalog time-history steps", th_catalog.n_steps, 3, 0)
check("catalog time-history peak positive",
      1 if th_catalog.peak_disp > 0.0 else 0, 1, 0)
sa = groundmotion.spectrum_from_record(
    p.ground_motions[1], [0.0, 0.2, 0.5, 1.0], 0.05)
check("record spectrum point count", len(sa), 4, 0)
check("record spectrum non-negative",
      1 if all(v >= 0.0 and math.isfinite(v) for v in sa) else 0, 1, 0)
p.response_spectrum = ResponseSpectrumCase(
    name="RS test", direction=1, damping_ratio=0.05, combination="SRSS",
    n_modes=2, periods=[0.0, 0.2, 0.5, 1.0],
    accelerations=[0.40, 0.80, 0.60, 0.30])
rs = opsgen.run_response_spectrum(p)
check("response-spectrum modes", rs.n_modes, 2, 0)
check("response-spectrum peak positive",
      1 if rs.peak_disp > 0.0 else 0, 1, 0)
check("response-spectrum node DOFs", len(rs.node_disp[2]), 6, 0)
check("response-spectrum element forces", len(rs.element_forces[1]), 12, 0)
cloned_rs = Project.from_dict(p.to_dict())
check("ground-motion catalog persists",
      1 if 1 in cloned_rs.ground_motions else 0, 1, 0)
check("response-spectrum case persists",
      len(cloned_rs.response_spectrum.periods), 4, 0)

print("== structure wizard models solve ==")
from app import wizards  # noqa: E402


def wizard_model(kind):
    p = default_project()
    spec = {"kind": kind, "mat": 1}
    if kind.startswith("frame"):
        spec.update(bays_x=3, bays_y=2 if kind == "frame3d" else 0,
                    bay_width=6000.0, bay_depth=5000.0, storeys=3,
                    storey_height=3500.0, col_sec=1, beam_sec=1)
    elif kind.startswith("truss"):
        spec.update(panels=6, panel_width=4000.0, height=4000.0,
                    width=4000.0, sec=1)
    else:
        spec.update(spans=3, span_length=30000.0, width=12000.0, girders=5,
                    cross_spacing=5000.0, girder_sec=2, cross_sec=2)
    wizards.generate(p, spec)
    return p


for kind in ("frame2d", "frame3d", "truss2d", "truss3d", "bridge"):
    model = wizard_model(kind)
    res = opsgen.run_static(model, "DL")
    peak = max(abs(v) for vec in res.displacements.values() for v in vec)
    check(f"{kind} wizard solves under self weight",
          1 if math.isfinite(peak) and peak > 0.0 else 0, 1, 0)

print("== point springs and constraints ==")
from app.model import (BoundaryConstraint, SpringSupport, NodalLoad,  # noqa: E402
                       LoadCase)


def spring_model(kind: str):
    project = default_project()
    project.nodes = {1: Node(1, 0.0, 0.0, 0.0), 2: Node(2, 1000.0, 0.0, 0.0)}
    project.nodes[1].support = [True] * 6
    project.elements = {1: Element(1, "beam", [1, 2], 1, 1,
                                   [0.0, 0.0, 1.0])}
    project.cases = {"DL": LoadCase("DL", "Dead")}
    project.nodal_loads = [NodalLoad(1, 2, "DL", [0.0, 0.0, -10.0, 0, 0, 0])]
    if kind == "linear":
        spring = SpringSupport(1, 2, dof=3, kind="linear", k=10.0)
    elif kind == "curve":
        spring = SpringSupport(1, 2, dof=3, kind="multilinear", k=10.0,
                               curve=[[0.0, 0.0], [1.0, 5.0], [4.0, 15.0]])
    else:
        spring = SpringSupport(1, 2, dof=3, kind="py", pult=100.0,
                               y50=10.0, cd=0.5)
    project.springs = {1: spring}
    return project


plain = spring_model("linear")
plain.springs.clear()
r_plain = opsgen.run_static(plain, "DL")
u_plain = abs(r_plain.displacements[2][2])
for kind in ("linear", "curve", "py"):
    model = spring_model(kind)
    r = opsgen.run_static(model, "DL")
    u = abs(r.displacements[2][2])
    check(f"{kind} spring solves", 1 if math.isfinite(u) and u > 0 else 0, 1, 0)
    if kind == "linear":
        check("linear spring adds stiffness", u < u_plain, 1, 0)
        k_beam = 10.0 / u_plain
        check("linear spring stiffness", 10.0 / u - k_beam, 10.0, 1e-6)

for kind in ("rigid_beam", "equal_dof", "rigid_diaphragm"):
    model = spring_model("linear")
    model.nodes[3] = Node(3, 2000.0, 0.0, 0.0)
    model.elements[2] = Element(2, "beam", [2, 3], 1, 1, [0.0, 0.0, 1.0])
    model.nodal_loads = [NodalLoad(1, 3, "DL", [0.0, 0.0, -10.0, 0, 0, 0])]
    model.constraints = {1: BoundaryConstraint(
        1, kind, 2, [3], dofs=[1, 2, 3], perp=3)}
    r = opsgen.run_static(model, "DL")
    peak = max(abs(v) for vec in r.displacements.values() for v in vec)
    check(f"{kind} constraint solves", 1 if math.isfinite(peak) else 0, 1, 0)

round_trip = Project.from_dict(spring_model("curve").to_dict())
check("spring and constraint persistence",
      len(round_trip.springs) == 1
      and round_trip.springs[1].kind == "multilinear",
      1, 0)

print("== unilateral springs, trusses and cable ==")


def spring_direction(behavior: str, load: float):
    project = default_project()
    project.nodes = {1: Node(1, 0.0, 0.0, 0.0), 2: Node(2, 1000.0, 0.0, 0.0)}
    project.nodes[1].support = [True] * 6
    project.elements = {1: Element(1, "beam", [1, 2], 1, 1,
                                   [0.0, 0.0, 1.0])}
    project.cases = {"DL": LoadCase("DL", "Dead")}
    project.nodal_loads = [NodalLoad(1, 2, "DL", [0.0, 0.0, load, 0, 0, 0])]
    project.springs = {1: SpringSupport(1, 2, dof=3, kind="linear", k=10.0,
                                        behavior=behavior)}
    return opsgen.run_static(project, "DL").displacements[2][2]


tension_engaged = abs(spring_direction("tension", -10.0))
tension_released = abs(spring_direction("tension", 10.0))
compression_engaged = abs(spring_direction("compression", 10.0))
compression_released = abs(spring_direction("compression", -10.0))
check("tension-only spring engages tension only",
      tension_engaged < tension_released, 1, 0)
check("compression-only spring engages compression only",
      compression_engaged < compression_released, 1, 0)


def truss_behavior(behavior: str, load: float):
    project = default_project()
    project.nodes = {1: Node(1, 0.0, 0.0, 0.0), 2: Node(2, 1000.0, 0.0, 0.0)}
    project.nodes[1].support = [True] * 6
    project.nodes[2].support = [False, True, True, True, True, True]
    project.elements = {1: Element(1, "truss", [1, 2], 1, 1,
                                   behavior=behavior)}
    project.cases = {"DL": LoadCase("DL", "Dead")}
    project.nodal_loads = [NodalLoad(1, 2, "DL", [load, 0, 0, 0, 0, 0])]
    return opsgen.run_static(project, "DL").displacements[2][0]


check("tension-only truss solves in tension",
      1 if abs(truss_behavior("tension", 10.0)) > 0 else 0, 1, 0)
check("compression-only truss solves in compression",
      1 if abs(truss_behavior("compression", -10.0)) > 0 else 0, 1, 0)

cable_project = default_project()
cable_project.nodes = {1: Node(1, 0.0, 0.0, 0.0),
                       2: Node(2, 1000.0, 0.0, -100.0)}
cable_project.nodes[1].support = [True] * 6
cable_project.nodes[2].support = [False, True, False, True, True, True]
cable_project.elements = {1: Element(1, "cable", [1, 2], 1, 1)}
cable_project.cases = {"DL": LoadCase("DL", "Dead")}
cable_project.nodal_loads = [NodalLoad(1, 2, "DL", [0, 0, -10, 0, 0, 0])]
cable_res = opsgen.run_static(cable_project, "DL")
check("cable element solves",
      1 if math.isfinite(cable_res.displacements[2][2]) else 0, 1, 0)

print("== nonlinear frame members and devices ==")


def frame_member(kind: str):
    project = default_project()
    project.materials[1].E = 200.0
    project.sections[1].shape = "Rectangle"
    project.sections[1].b, project.sections[1].h = 300.0, 600.0
    project.sections[1].compute()
    project.nodes = {1: Node(1, 0.0, 0.0, 0.0, support=[True] * 6),
                     2: Node(2, 4000.0, 0.0, 0.0)}
    project.elements = {1: Element(1, kind, [1, 2], 1, 1, vecxz=[0, 0, 1])}
    project.cases = {"DL": LoadCase("DL", "Dead")}
    project.nodal_loads = [NodalLoad(1, 2, "DL", [0.0, 0.0, 10.0, 0, 0, 0])]
    result = opsgen.run_static(project, "DL")
    want = 10.0 * 4000.0 ** 3 / (3.0 * 200.0 * project.sections[1].Iy)
    return result.displacements[2][2], want


for member in ("force_beam", "disp_beam"):
    got, want = frame_member(member)
    check(f"{member} cantilever", got, want, 0.01)


def bearing_support(device: dict):
    project = default_project()
    project.nodes = {
        1: Node(1, 0.0, 0.0, 0.0, support=[True] * 6),
        2: Node(2, 0.0, 0.0, 0.0,
                support=[True, True, False, True, True, True]),
    }
    kind = "isolator" if device.get("type") == "isolator" else "bearing"
    project.elements = {1: Element(1, kind, [1, 2], 1, 1, device=device)}
    project.cases = {"DL": LoadCase("DL", "Dead")}
    project.nodal_loads = [NodalLoad(1, 2, "DL", [0, 0, -100.0, 0, 0, 0])]
    return opsgen.run_static(project, "DL").displacements[2][2]


bearing = {"type": "bearing", "k_init": 2.0, "qd": 100.0,
           "alpha1": 0.02, "alpha2": 0.05, "mu": 2.0, "eta": 1.0,
           "beta": 0.5, "gamma": 0.5, "kv": 1000.0, "kt": 1e6,
           "kry": 1e8, "krz": 1e8}
check("elastomeric bearing vertical stiffness", bearing_support(bearing),
      -0.1, 1e-6)

isolator = {"type": "isolator", "fy": 500.0, "alpha": 0.1, "gr": 4e-4,
            "kbulk": 2.0, "d1": 200.0, "d2": 400.0, "ts": 3.0,
            "tr": 8.0, "n": 10}
check("LeadRubberX isolator solves",
      1 if math.isfinite(bearing_support(isolator)) else 0, 1, 0)

damper_project = default_project()
damper_project.nodes = {
    1: Node(1, 0.0, 0.0, 0.0, support=[True] * 6),
    2: Node(2, 0.0, 0.0, 3000.0),
    3: Node(3, 0.0, 0.0, 0.0, support=[True] * 6),
}
damper_project.elements = {
    1: Element(1, "beam", [1, 2], 1, 1, vecxz=[1, 0, 0]),
    2: Element(2, "damper", [3, 2], 1, 1,
               device={"type": "damper_viscous", "k_el": 500.0,
                       "cd": 10.0, "alpha": 0.5, "gap": 0.0,
                       "nm": 1, "direction": 1}),
}
damper_project.cases = {"DL": LoadCase("DL", "Dead")}
damper_project.nodal_loads = [NodalLoad(1, 2, "DL", [10.0, 0, 0, 0, 0, 0])]
import openseespy.opensees as ops  # noqa: E402

opsgen.build(damper_project, "DL")
check("damper builds as twoNodeLink",
      1 if ops.eleType(2) == "TwoNodeLink" else 0, 1, 0)

export_project = default_project()
export_project.nodes = {
    1: Node(1, 0.0, 0.0, 0.0, support=[True] * 6),
    2: Node(2, 1000.0, 0.0, 0.0),
    3: Node(3, 1000.0, 0.0, 0.0),
}
export_project.elements = {
    1: Element(1, "force_beam", [1, 2], 1, 1, vecxz=[0, 0, 1]),
    2: Element(2, "isolator", [2, 3], 1, 1, device=isolator),
}
tcl_text = opsgen.export_tcl(export_project)
check("tcl export writes forceBeamColumn",
      1 if "element forceBeamColumn 1 1 2" in tcl_text else 0, 1, 0)
check("tcl export writes LeadRubberX",
      1 if "element LeadRubberX 2 2 3" in tcl_text else 0, 1, 0)

print("== script console model capture ==")
from app import scriptmodel, tcl  # noqa: E402

script = '''
import openseespy.opensees as ops
ops.wipe()
ops.model("basic", "-ndm", 2, "-ndf", 3)
ops.node(1, 0.0, 0.0)
ops.node(2, 0.0, 3.0)
ops.node(3, 4.0, 3.0)
ops.fix(1, 1, 1, 1)
ops.geomTransf("Linear", 1)
ops.element("elasticBeamColumn", 1, 1, 2, 0.25, 34e6, 0.0052, 1)
ops.element("elasticBeamColumn", 2, 2, 3, 0.25, 34e6, 0.0052, 1)
ops.timeSeries("Linear", 1)
ops.pattern("Plain", 1, 1)
ops.eleLoad("-ele", 2, "-type", "-beamUniform", -25.0)
ops.load(3, 0.0, -10.0, 0.0)
'''
recorder = scriptmodel.ScriptModelRecorder("m")
tcl.run_python(script, recorder=recorder)
captured = recorder.build()
check("script capture node count", len(captured.nodes), 3, 0)
check("script capture element count", len(captured.elements), 2, 0)
check("script capture converts metres to mm",
      captured.nodes[2].z, 3000.0, 1e-9)
section = captured.section_of(captured.elements[1])
check("script capture converts area", section.A, 250000.0, 1e-12)
check("script capture converts inertia", section.Iz, 5.2e9, 1e-6)
check("script capture converts E", captured.material_of(captured.elements[1]).E,
      34.0, 1e-12)
check("script capture fixes 2D out-of-plane modes",
      1 if all(captured.nodes[1].support) else 0, 1, 0)
check("script capture converts beam UDL",
      captured.elem_loads[0].value, -0.025, 1e-12)
check("script capture converts nodal load",
      captured.nodal_loads[0].values[2], -10.0, 1e-12)
captured_res = opsgen.run_static(captured, "Pattern 1")
peak = max(abs(v) for vec in captured_res.displacements.values() for v in vec)
check("script captured model solves",
      1 if math.isfinite(peak) and 0.0 < peak < 1000.0 else 0, 1, 0)

print("== section property calculator ==")
from app.section_property import compute_section_properties  # noqa: E402
from app.moment_curvature import (MomentCurvatureInput,  # noqa: E402
                                  run_moment_curvature)
from app.hinge_catalog import defaults as hinge_defaults  # noqa: E402

r = compute_section_properties("IShape", {"b": 200, "d": 400, "tf": 20, "tw": 10})
area = 2 * 200 * 20 + (400 - 40) * 10
ix = (200 * 400 ** 3 - (200 - 10) * 360 ** 3) / 12
iy = (2 * 20 * 200 ** 3 + 360 * 10 ** 3) / 12
check("section property I area", r.A, area, 1e-9)
check("section property I strong inertia", r.Ix, ix, 1e-9)
check("section property I weak inertia", r.Iy, iy, 1e-9)
check("section property I torsion", r.J,
      2 / 3 * 200 * 20 ** 3 + 1 / 3 * 360 * 10 ** 3, 1e-9)
check("section property I warping", r.Cw, iy * (400 - 20) ** 2 / 4, 1e-9)
circle = compute_section_properties("SolidCircle", {"d": 400})
check("section property circle area", circle.A, math.pi * 200 ** 2, 1e-9)
check("section property circle torsion", circle.J,
      math.pi * 200 ** 4 / 2, 1e-9)
check("section property circle warping", circle.Cw, 0.0, 1e-9)
source = Section(99, "SPP", "User")
source.A, source.Iy, source.Iz, source.J = r.A, r.Ix, r.Iy, r.J
outer, inner = r.outline()
source.outline_outer = [[x, y] for x, y in outer]
clone = Project.from_dict(Project.to_dict(default_project()))
source.name = "ported"
clone.sections[99] = source
clone2 = Project.from_dict(Project.to_dict(clone))
check("custom section outline persists",
      1 if len(clone2.sections[99].outline_outer) == len(outer) else 0, 1, 0)

print("== moment curvature backbone ==")
mc = run_moment_curvature(MomentCurvatureInput(
    section="rectangular", B=400, H=600, cover=40, nx=4, ny=4,
    db=25, dbt=10, s=100, fc=30, fy=420, P=500, L=4000))
check("moment curvature points", 1 if len(mc.strong.moments) > 20 else 0, 1, 0)
check("moment curvature peak positive",
      1 if mc.strong.peak_moment > 0 else 0, 1, 0)
check("moment curvature backbone points", len(mc.strong.backbone), 4, 0)
check("moment curvature yield before ultimate",
      1 if 0 < mc.strong.yield_rotation < mc.strong.ultimate_rotation else 0, 1, 0)
check("moment curvature ductility", 1 if mc.strong.ductility > 1 else 0, 1, 0)
check("moment curvature weak axis present", 1 if mc.weak is not None else 0, 1, 0)
circular_mc = run_moment_curvature(MomentCurvatureInput(
    section="circular", D=600, cover=40, n_bars=12, db=25, dbt=10, s=100,
    fc=30, fy=420, P=500, L=4000))
check("circular moment curvature has no weak axis", 1 if circular_mc.weak is None else 0, 1, 0)
check("circular moment curvature peak", 1 if circular_mc.strong.peak_moment > 0 else 0, 1, 0)

print("== moment backbone spring hinge ==")
from app.hinge_catalog import build_command  # noqa: E402
curve = [[0.005, 50000.0], [0.05, 60000.0], [0.10, 60000.0]]
command, args = build_command("MomentBackbone", 77,
                              hinge_defaults("MomentBackbone"), 1.0, curve)
check("moment backbone material command", 1 if command == "Hysteretic" else 0, 1, 0)
ops.wipe()
ops.model("BasicBuilder", "-ndm", 3, "-ndf", 6)
try:
    ops.uniaxialMaterial(command, 77, *args)
    check("moment backbone material creates", 1, 1)
except Exception as exc:
    check("moment backbone material creates", 0, 1)
    print("   ", exc)

ps = default_project()
ps.nodes[1] = Node(1, 0, 0, 0, support=[True] * 6)
ps.nodes[2] = Node(2, 0, 0, 1000)
ps.elements[1] = Element(1, "beam", [1, 2], 1, 2, vecxz=None)
ps.cases["LAT"] = LoadCase("LAT")
ps.nodal_loads.append(NodalLoad(1, 2, "LAT", [10.0, 0, 0, 0, 0, 0]))
spring = HingeDefinition(1, "MC hinge", "MomentBackbone",
                         "Moment-rotation (spring)", 0.1,
                         hinge_defaults("MomentBackbone"))
spring.curve = [list(p) for p in curve]
ps.hinge_defs[1] = spring
ps.hinge_assignments[1] = 1
cfg = {"gravity_case": "", "lateral_case": "LAT", "control_node": 2,
       "control_dof": 1, "target_displacement": 20.0, "steps": 5}
spring_push = opsgen.run_pushover(ps, cfg)
check("spring hinge pushover steps", len(spring_push.steps), 6, 0)
check("spring hinge pushover base shear",
      1 if spring_push.steps[-1].base_shear > 1.0 else 0, 1, 0)
check("spring hinge pushover rotation",
      1 if spring_push.max_hinge_rotation(spring_push.steps[-1]) > 0 else 0, 1, 0)
check("spring hinge yield moment", spring_push.hinge_yield.get(1, 0.0), 50000.0)
check("spring hinge model label",
      1 if "MomentBackbone" in spring_push.hinge_model else 0, 1, 0)
ps.time_history = TimeHistoryCase(source="sine", dt=0.01, n_steps=20,
                                  direction=1, damping_ratio=0.05,
                                  sine_amplitude=0.10, sine_period=1.0)
spring_th = opsgen.run_time_history(ps)
check("spring hinge time-history steps", spring_th.n_steps, 20, 0)
check("spring hinge time-history peak",
      1 if spring_th.peak_disp > 0 else 0, 1, 0)
check("spring hinge time-history forces",
      1 if spring_th.element_forces.get(1) else 0, 1, 0)
spring_json = spring.to_dict()
restored = HingeDefinition.from_dict(spring_json)
check("spring hinge curve persists",
      1 if restored.curve == spring.curve else 0, 1, 0)

print("== bridge live load ==")
from app.live_load import (Axle as LLAxle, Span as LLSpan,  # noqa: E402
                          LiveLoadConfig, analyze as live_analyze,
                          beam_chain_from_project, build_bcl_spacings,
                          compute_effective_increment, truck_positions)
ll_cfg = LiveLoadConfig(elems_per_span=8, truck_increment=0.2,
                        load_case="truck", dla_override=0.0,
                        dla_multiplier=1.0, truck_model="Custom")
ll = live_analyze([LLSpan(8.0)], [LLAxle(100.0, 0.0)], ll_cfg)
check("live load single-span moment", max(p.max for p in ll.moment), 200.0)
check("live load single-span shear", max(p.max for p in ll.shear), 100.0)
check("live load single-span shear minimum", min(p.min for p in ll.shear), -100.0)
check("live load single-span deflection",
      min(p.min for p in ll.deflection),
      -100000.0 * 8.0 ** 3 / (48.0 * 200e9 * 0.005), 1e-10)
check("live load support reaction", ll.reactions[0].max, 100.0)
check("live load support reaction minimum",
      1 if abs(ll.reactions[0].min) < 1e-9 else 0, 1, 0)
ll_cfg_lane = LiveLoadConfig(elems_per_span=8, truck_increment=0.2,
                             load_case="lane", dla_override=2.0,
                             dla_multiplier=1.0, lane_udl=9.0,
                             truck_model="Custom")
ll_lane = live_analyze([LLSpan(8.0)], [LLAxle(0.0, 0.0)], ll_cfg_lane)
check("live load lane UDL moment", max(p.max for p in ll_lane.moment), 72.0)
check("live load lane support reaction", ll_lane.reactions[0].max, 36.0)
check("live load lane deflection",
      min(p.min for p in ll_lane.deflection),
      -5.0 * 9000.0 * 8.0 ** 4 / (384.0 * 200e9 * 0.005), 2e-6)
check("live load lane has no DLA", ll_lane.dla_used, 0.0)

print("== traffic lanes and truck travel ==")
lane = Lane(1, "Lane A", (0.0, 0.0, 0.0), (10000.0, 0.0, 0.0), 2000.0)
check("lane length", lane.length, 10000.0)
check("lane lateral axis",
      1 if lane.lateral_axis == (0.0, 1.0, 0.0) else 0, 1)
check("lane shifted start",
      1 if lane.shifted_start == (0.0, 2000.0, 0.0) else 0, 1)
(left0, left1), (right0, right1) = lane.wheel_lines(1800.0)
check("lane left wheel line", 1 if left0 == (0.0, 2900.0, 0.0) else 0, 1)
check("lane right wheel line", 1 if right0 == (0.0, 1100.0, 0.0) else 0, 1)

lp = default_project()
lp.lanes[1] = lane
restored = Project.from_dict(lp.to_dict())
check("lane survives project round trip", len(restored.lanes), 1)
check("restored lane offset", restored.lanes[1].offset, 2000.0)

poly = Lane(2, "Curved lane",
            (0.0, 0.0, 0.0), (10000.0, 0.0, 0.0), 0.0,
            points=[(0.0, 0.0, 0.0), (5000.0, 1000.0, 0.0),
                    (10000.0, 0.0, 0.0)],
            element_tags=[1, 2])
lp.lanes[2] = poly
restored = Project.from_dict(lp.to_dict())
check("curved lane survives round trip",
      1 if len(restored.lanes[2].points) == 3 else 0, 1)
check("curved lane element tags survive round trip",
      1 if restored.lanes[2].element_tags == [1, 2] else 0, 1)

chain_project = Project()
chain_project.nodes[1] = Node(1, 0, 0, 0)
chain_project.nodes[2] = Node(2, 5000, 0, 0)
chain_project.nodes[3] = Node(3, 10000, 0, 0)
chain_project.elements[1] = Element(1, "beam", [1, 2], 1, 1)
chain_project.elements[2] = Element(2, "beam", [2, 3], 1, 1)
from app.live_load import chain_geometry  # noqa: E402
geometry = chain_geometry(chain_project, [1, 2])
check("element-chain geometry vertices",
      len(geometry["points"]) if geometry else 0, 3)
check("element-chain geometry elements",
      len(geometry["element_tags"]) if geometry else 0, 2)
check("element-chain geometry length",
      geometry["points"][-1][0] if geometry else 0.0, 10.0)

lane_spans = [LLSpan(20.0), LLSpan(25.0), LLSpan(20.0)]
lane_supports = [0.0, 20.0, 45.0, 65.0]
lane_axles = [LLAxle(50.0, 3.6), LLAxle(125.0, 1.2),
              LLAxle(125.0, 6.6), LLAxle(175.0, 6.6), LLAxle(150.0, 0.0)]
truck_len = sum(a.spacing for a in lane_axles[:-1])


def reference_positions(supports, axles, step):
    start = -sum(a.spacing for a in axles[:-1])
    end = supports[-1] - start
    count = max(2, int((end - start) / step + 1e-6) + 1)
    values = {min(end, start + i * step) for i in range(count)}
    values.add(end)
    from app.live_load import reverse_axles
    for direction in (list(axles), reverse_axles(axles)):
        for support in supports:
            distance = 0.0
            for i, axle in enumerate(direction):
                for sign in (1, -1):
                    lead = support + sign * distance
                    for offset in (-1e-6, 0.0, 1e-6):
                        if start <= lead + offset <= end:
                            values.add(lead + offset)
                if i < len(direction) - 1:
                    distance += axle.spacing
    return sorted(values)


default_positions = truck_positions(lane_supports, lane_axles, 0.25)
check("default travel matches reference algorithm",
      1 if default_positions == reference_positions(
          lane_supports, lane_axles, 0.25) else 0, 1)
check("default travel enters at minus truck length",
      default_positions[0], -truck_len)
check("default travel exits at span end plus truck length",
      default_positions[-1], lane_supports[-1] + truck_len)
lane_positions = truck_positions(lane_supports, lane_axles, 0.25, 10.0, 55.0)
check("lane start bounds the sweep", lane_positions[0], 10.0 - truck_len)
check("lane end bounds the sweep", lane_positions[-1], 55.0 + truck_len)

full_cfg = LiveLoadConfig(elems_per_span=8, truck_increment=0.5,
                          load_case="truck", dla_override=0.25,
                          truck_model="Custom")
full = live_analyze([LLSpan(35.0), LLSpan(35.0), LLSpan(35.0)],
                    [LLAxle(100.0, 8.0), LLAxle(80.0, 0.0)], full_cfg)
lane_cfg = LiveLoadConfig(elems_per_span=8, truck_increment=0.5,
                          load_case="truck", dla_override=0.25,
                          truck_model="Custom", lane_start=0.0, lane_end=105.0,
                          lane_offset=1.5, lane_name="Lane A")
lane_full = live_analyze([LLSpan(35.0), LLSpan(35.0), LLSpan(35.0)],
                         [LLAxle(100.0, 8.0), LLAxle(80.0, 0.0)], lane_cfg)
check("full-bridge lane preserves moment envelope",
      max(p.max for p in lane_full.moment), max(p.max for p in full.moment))
check("full-bridge lane preserves moment minimum",
      min(p.min for p in lane_full.moment), min(p.min for p in full.moment))
check("lane appears in result summary",
      1 if "Lane A" in lane_full.summary() else 0, 1)
short_cfg = LiveLoadConfig(elems_per_span=8, truck_increment=0.5,
                           load_case="truck", dla_override=0.25,
                           truck_model="Custom", lane_start=50.0,
                           lane_end=55.0)
short = live_analyze([LLSpan(35.0), LLSpan(35.0), LLSpan(35.0)],
                     [LLAxle(100.0, 8.0), LLAxle(80.0, 0.0)], short_cfg)
short_at_14 = min(short.moment, key=lambda p: abs(p.x - 14.0)).max
full_at_14 = min(full.moment, key=lambda p: abs(p.x - 14.0)).max
check("short lane restrains travel into span 1",
      1 if short_at_14 < full_at_14 else 0, 1)
ll_auto = live_analyze([LLSpan(8.0)], [LLAxle(100.0, 0.0)],
                       LiveLoadConfig(elems_per_span=8, truck_increment=0.2,
                                      load_case="truck", dla_override=None,
                                      dla_multiplier=1.0, truck_model="Custom"))
ll_off = live_analyze([LLSpan(8.0)], [LLAxle(100.0, 0.0)],
                      LiveLoadConfig(elems_per_span=8, truck_increment=0.2,
                                     load_case="truck", dla_override=None,
                                     dla_multiplier=0.0, truck_model="Custom"))
check("live load auto DLA 40 percent",
      max(p.max for p in ll_auto.moment),
      max(p.max for p in ll_off.moment) * 1.4)
check("BCL spacing configurations", len(build_bcl_spacings(1.0)), 13, 0)
check("BCL spacing range", build_bcl_spacings(1.0)[0], 6.6, 1e-9)
check("BCL spacing upper bound", build_bcl_spacings(1.0)[-1], 18.0, 1e-9)
step, _reason = compute_effective_increment(
    [LLSpan(1000.0), LLSpan(1000.0)],
    [LLAxle(50, 3.6), LLAxle(100, 0.0)], 0.001, 40)
check("live load sweep step floor", step >= 0.02, 1, 0)
check("live load sweep step cap", (2000.0 + 2 * 3.6) / step <= 6000, 1, 0)
chain_project = default_project()
chain_project.nodes = {
    1: Node(1, 0, 0, 0, support=[True] * 6),
    2: Node(2, 10000, 0, 0),
    3: Node(3, 20000, 0, 0, support=[True] * 6),
}
chain_project.elements = {
    1: Element(1, "beam", [1, 2], 1, 1, vecxz=None),
    2: Element(2, "beam", [2, 3], 1, 1, vecxz=None),
}
chain = beam_chain_from_project(chain_project, [1, 2])
check("live load beam chain spans", len(chain[0]) if chain else 0, 1, 0)
check("live load beam chain length", chain[0][0].length if chain else 0, 20.0, 0)
check("live load beam chain E", chain[1] if chain else 0, 200e9, 1e-9)
chain_project.nodes[2].support = [True] * 6
chain2 = beam_chain_from_project(chain_project, [1, 2])
check("live load beam chain intermediate support",
      1 if chain2 and len(chain2[0]) == 2 else 0, 1, 0)

print("== 3D solid elements (bricks & tetrahedra) ==")
from app import tcl as tcl_mod, wizards as wizards_mod

def _uniaxial_brick_project(kind: str):
    p = default_project()
    p.materials[1].E = 30.0
    p.materials[1].nu = 0.2
    p.materials[1].rho = 2.4e-9
    L = 1000.0
    coords = [
        (0, 0, 0), (L, 0, 0), (L, L, 0), (0, L, 0),
        (0, 0, L), (L, 0, L), (L, L, L), (0, L, L),
    ]
    # Uniaxial compression with Poisson expansion free:
    # node 1 fixed XYZ; node 2 fixed YZ; node 3 fixed Z; node 4 fixed XZ.
    sup = {
        1: [True, True, True, False, False, False],
        2: [False, True, True, False, False, False],
        3: [False, False, True, False, False, False],
        4: [True, False, True, False, False, False],
    }
    for i, c in enumerate(coords, 1):
        p.nodes[i] = Node(i, *c, support=sup.get(i, [False] * 6))
    p.elements[1] = Element(1, kind, [1, 2, 3, 4, 5, 6, 7, 8], 1, 1)
    p.cases["DL"] = LoadCase("DL")
    for n in (5, 6, 7, 8):
        p.nodal_loads.append(NodalLoad(p.next_load(), n, "DL", [0, 0, -25.0, 0, 0, 0]))
    return p

for bkind in ("brick", "bbar_brick", "ssp_brick"):
    pb = _uniaxial_brick_project(bkind)
    rb = opsgen.run_static(pb, "DL")
    uz_want = -100.0 * 1000.0 / (30.0 * 1000.0 * 1000.0)
    check(f"{bkind} uniaxial displacement", rb.displacements[5][2], uz_want, 1e-5)
    rz_sum = sum(rb.reactions[i][2] for i in (1, 2, 3, 4))
    check(f"{bkind} reaction sum", rz_sum, 100.0, 1e-5)
    check(f"{bkind} stress szz", rb.element_forces[1][2], -100.0 / 1e6, 1e-5)

# Tetrahedra uniaxial compression on 5-tet cube (check equilibrium & volume-weighted stress)
ptet = default_project()
ptet.materials[1].E = 30.0
ptet.materials[1].nu = 0.2
ptet.materials[1].rho = 2.4e-9
wizards_mod.generate(ptet, {
    "kind": "solid_block", "solid_kind": "tet", "mat": 1,
    "lx": 1000.0, "ly": 1000.0, "lz": 1000.0,
    "nx": 1, "ny": 1, "nz": 1, "base_support": "none",
})
for tag, node in ptet.nodes.items():
    if abs(node.z) < 1e-6:
        node.support = [
            abs(node.x) < 1e-6,
            abs(node.y) < 1e-6,
            True, False, False, False,
        ]
    else:
        ptet.nodal_loads.append(NodalLoad(ptet.next_load(), tag, "DL", [0, 0, -25.0, 0, 0, 0]))
ptet.self_weight.clear()
rtet = opsgen.run_static(ptet, "DL")
check("tet reaction sum", sum(rtet.reactions[t][2] for t in ptet.nodes), 100.0, 1e-5)
total_tet_vol = sum(ptet.element_volume(e) for e in ptet.elements.values())
avg_tet_szz = sum(ptet.element_volume(e) * rtet.element_forces[eid][2]
                  for eid, e in ptet.elements.items()) / total_tet_vol
check("tet volume-avg stress szz", avg_tet_szz, -100.0 / 1e6, 1e-5)

# Solid block wizard (brick + tet): positive volume, total volume, static self-weight, modal
for skind, expected_elems in (("brick", 16), ("tet", 80)):
    pw = default_project()
    pw.materials[1].E = 30.0
    pw.materials[1].nu = 0.2
    pw.materials[1].rho = 2.4e-9
    nc, ec = wizards_mod.generate(pw, {
        "kind": "solid_block", "solid_kind": skind, "mat": 1,
        "lx": 4000.0, "ly": 2000.0, "lz": 2000.0,
        "nx": 4, "ny": 2, "nz": 2, "base_support": "fixed",
    })
    check(f"solid_block {skind} counts", ec, expected_elems, 0)
    check(f"solid_block {skind} positive jacobian",
          1 if all(pw.element_signed_volume(e) > 0 for e in pw.elements.values()) else 0, 1, 0)
    check(f"solid_block {skind} total volume",
          sum(pw.element_volume(e) for e in pw.elements.values()), 1.6e10, 1e-6)
    rw = opsgen.run_static(pw, "DL")
    check(f"solid_block {skind} static self weight", 1 if rw.max_disp > 0 else 0, 1, 0)
    mw = opsgen.run_modal(pw, 3)
    check(f"solid_block {skind} modal frequencies",
          1 if len(mw.modes) == 3 and mw.modes[0].frequency > 0 else 0, 1, 0)

# Mixed model: 6-DOF cantilever beam attached to top corner of 3-DOF brick block
pmix = _uniaxial_brick_project("brick")
for i in (1, 2, 3, 4):
    pmix.nodes[i].support = [True, True, True, False, False, False]
pmix.nodes[5].support = [False, False, False, True, True, True]
pmix.nodes[9] = Node(9, 0.0, 0.0, 3000.0)
pmix.elements[2] = Element(2, "beam", [5, 9], 1, 1, vecxz=[1.0, 0.0, 0.0])
pmix.nodal_loads = [NodalLoad(1, 9, "DL", [5.0, 0.0, -20.0, 0.0, 0.0, 0.0])]
rmix = opsgen.run_static(pmix, "DL")
check("mixed solid+beam static solves",
      1 if rmix.displacements[9][0] > 0 and rmix.displacements[9][0] > rmix.displacements[5][0] else 0,
      1, 0)
mmix = opsgen.run_modal(pmix, 3)
check("mixed solid+beam modal solves", 1 if len(mmix.modes) == 3 and mmix.modes[0].frequency > 0 else 0, 1, 0)

# Tcl export + import round-trip for brick and tet
tcl_text = opsgen.export_tcl(ptet)
ptet_imp, tcl_warn = tcl_mod.import_text(tcl_text)
check("tcl round-trip tet element count", len(ptet_imp.elements), len(ptet.elements), 0)
check("tcl round-trip tet kind", 1 if all(e.kind == "tet" for e in ptet_imp.elements.values()) else 0, 1, 0)
tcl_brick = opsgen.export_tcl(_uniaxial_brick_project("ssp_brick"))
pbrick_imp, _ = tcl_mod.import_text(tcl_brick)
check("tcl round-trip ssp_brick kind", pbrick_imp.elements[1].kind == "ssp_brick", 1, 0)

# --------------------------------------------------------------------------- #
# Hollow Dodecagon Section & CSA S6-19 Steel Design Check
# --------------------------------------------------------------------------- #
from app import section_property as secprop_mod
from app import steel_design as sdesign_mod
from app.model import Material

dodec_refs = [
    ("400x9.5", 400.0, 9.5, 11928.29, 232947800.0, 454737141.0),
    ("350x9.5", 350.0, 9.5, 10400.98, 154464194.0, 301473166.0),
    ("350x8",   350.0, 8.0,  8797.31, 131771294.0, 257242080.0),
    ("200x8",   200.0, 8.0,  4938.84,  23343283.0,  45516345.0),
    ("160x8",   160.0, 8.0,  3909.91,  11594100.0,  22583667.0),
]
for label, d_af, t_w, ref_a, ref_i, ref_j in dodec_refs:
    sec_d = Section(1, label, "HollowDodecagon", d=d_af, t=t_w)
    sec_d.compute()
    check(f"HollowDodecagon {label} A", sec_d.A, ref_a, 1e-3)
    check(f"HollowDodecagon {label} Iy", sec_d.Iy, ref_i, 1e-4)
    check(f"HollowDodecagon {label} J", sec_d.J, ref_j, 1e-4)
    outer, inner = sec_d.outline()
    check(f"HollowDodecagon {label} outline pts", 1 if (len(outer) == 12 and inner and len(inner) == 12) else 0, 1, 0)
    rec = sdesign_mod.infer_hollow_dodecagon(sec_d.A, sec_d.Iy)
    check(f"infer_hollow_dodecagon {label} D", rec[0] if rec else 0.0, d_af, 1e-4)
    check(f"infer_hollow_dodecagon {label} t", rec[1] if rec else 0.0, t_w, 1e-4)
    spp = secprop_mod.compute_section_properties("HollowDodecagon", {"d": d_af, "t": t_w}, use_fem=False)
    check(f"SectionPropertyPro HollowDodecagon {label} A", spp.A, ref_a, 1e-3)
    check(f"SectionPropertyPro HollowDodecagon {label} Ix", spp.Ix, ref_i, 1e-4)
    fibs = opsgen._section_fiber_mesh(sec_d)
    check(f"HollowDodecagon {label} fiber mesh", 1 if len(fibs) > 10 else 0, 1, 0)

# CSA S6-19 Parsons Spreadsheet Benchmark Verification (Col 1-I, Tie 281-I, Arm 146-J, Brace 348-J)
def _bench_dodec_check(d_af, t_w, l_bay, k_fac, n_kn, vy_kn, vz_kn, my_knm, mz_knm):
    sec_b = Section(1, f"Dodec {d_af}x{t_w}", "HollowDodecagon", d=d_af, t=t_w)
    sec_b.compute()
    sp = sdesign_mod.extract_steel_section_props(sec_b, 300.0)
    kl_r = k_fac * l_bay / sp.ry
    lam = (kl_r / math.pi) * math.sqrt(300.0 / 200000.0)
    tr = 0.95 * sp.A * 0.300
    cr = 0.90 * sp.A * 0.300 * (1.0 + lam ** (2.0 * 1.34)) ** (-1.0 / 1.34)
    ce = (math.pi ** 2) * 200.0 * sp.Iy / ((k_fac * l_bay) ** 2)
    mr = 0.95 * 300.0 * sp.Sy * 1e-6
    vr = 0.95 * sp.Avy * 0.577 * 0.300
    return sdesign_mod.evaluate_end_forces(
        "I", "BENCH", (n_kn, vy_kn, vz_kn, 0.0, my_knm, mz_knm), (0.0,) * 6,
        Tr_kN=tr, Cr_kN=cr, Cey_kN=ce, Cez_kN=ce, Mry_kNm=mr, Mrz_kNm=mr,
        Vry_kN=vr, Vrz_kN=vr, is_tubular_shear=True,
    )

check("CSA S6-19 Col 1-I D/C",
      _bench_dodec_check(400.0, 9.5, 1800.0, 1.0, -1376.26, 73.7679, 68.1053, 104.42836, 125.67742).max_dc,
      1.154297, 2e-3)
check("CSA S6-19 Tie 281-I D/C",
      _bench_dodec_check(160.0, 8.0, 1480.0, 1.0, 0.118336, 76.060206, 19.185622, 10.232005, 37.955633).max_dc,
      1.207920, 2e-3)
check("CSA S6-19 Arm 146-J D/C",
      _bench_dodec_check(350.0, 9.5, 2250.0, 1.0, -661.546662, 53.545070, 54.676006, -117.759996, -125.626575).max_dc,
      1.251673, 2e-3)
check("CSA S6-19 Brace 348-J D/C",
      _bench_dodec_check(160.0, 8.0, 2657.4, 1.0, -657.635911, -1.282684, -3.016406, 4.506226, 6.187321).max_dc,
      1.074824, 2e-3)

# CSA S6-19 Sign Pole Load Combo Generator + End-to-End Check with Collinear Bays
p_pole = default_project()
p_pole.materials[1] = Material(1, "Steel 300W", "Elastic", 200.0, 0.3, 7.85e-9, fy=0.300)
p_pole.sections[1] = Section(1, "400x9.5", "HollowDodecagon", d=400.0, t=9.5)
p_pole.sections[1].compute()
p_pole.nodes[1] = Node(1, 0.0, 0.0, 0.0, [True] * 6)
p_pole.nodes[2] = Node(2, 0.0, 0.0, 2000.0)
p_pole.nodes[3] = Node(3, 0.0, 0.0, 4000.0)
p_pole.elements[1] = Element(1, "beam", [1, 2], 1, 1, vecxz=[1.0, 0.0, 0.0])
p_pole.elements[2] = Element(2, "beam", [2, 3], 1, 1, vecxz=[1.0, 0.0, 0.0])
for cname, ckind in (("DL", "Dead"), ("DL_CONC", "Dead"),
                     ("W00N", "Wind"), ("W00T", "Wind"), ("W00X", "Wind"),
                     ("ICE15", "Dead"), ("W15N", "Wind"), ("W15T", "Wind"), ("W15X", "Wind"),
                     ("ICE31", "Dead"), ("W31N", "Wind"), ("W31T", "Wind"), ("W31X", "Wind")):
    p_pole.cases[cname] = LoadCase(cname, ckind)
p_pole.self_weight["DL"] = 1.0
p_pole.nodal_loads.append(NodalLoad(1, 3, "DL_CONC", [0.0, 0.0, -15.0, 0.0, 0.0, 0.0]))
p_pole.nodal_loads.append(NodalLoad(2, 3, "W00N", [20.0, 0.0, 0.0, 0.0, 0.0, 0.0]))
p_pole.nodal_loads.append(NodalLoad(3, 3, "W00T", [0.0, 10.0, 0.0, 0.0, 0.0, 0.0]))
p_pole.nodal_loads.append(NodalLoad(4, 3, "W00X", [15.0, 15.0, 0.0, 0.0, 0.0, 0.0]))
p_pole.nodal_loads.append(NodalLoad(5, 3, "ICE15", [0.0, 0.0, -5.0, 0.0, 0.0, 0.0]))
p_pole.nodal_loads.append(NodalLoad(6, 3, "W15N", [12.0, 0.0, 0.0, 0.0, 0.0, 0.0]))
p_pole.nodal_loads.append(NodalLoad(7, 3, "ICE31", [0.0, 0.0, -8.0, 0.0, 0.0, 0.0]))
p_pole.nodal_loads.append(NodalLoad(8, 3, "W31N", [10.0, 0.0, 0.0, 0.0, 0.0, 0.0]))

spec_pole = sdesign_mod.detect_s6_19_cases(p_pole)
combos_pole = sdesign_mod.generate_s6_19_sign_pole_combos(spec_pole)
for c in combos_pole:
    p_pole.combos[c.name] = c
uls_names = [c.name for c in combos_pole if not c.name.startswith("SLS_")]
check("CSA S6-19 combo count (4x30 ULS + 10 SLS)", len(combos_pole), 130, 0)

cfg_pole = sdesign_mod.DesignConfig(combos=uls_names[:12], fy_mpa=300.0)
res_pole = sdesign_mod.run_csa_s6_19_check(p_pole, cfg_pole)
check("Pole design check element count", len(res_pole.elements), 2, 0)
check("Pole collinear cantilever bay L", res_pole.elements[1].L_bay_mm, 4000.0, 1e-6)
check("Pole cantilever K=2.0", res_pole.elements[1].Ky, 2.0, 1e-6)
html_rep = sdesign_mod.format_element_report_html(res_pole.elements[1], cfg_pole)
check("HTML report contains CSA S6-19 & Elem 1",
      1 if ("Element 1" in html_rep and "CSA S6-19" in html_rep) else 0, 1, 0)

# --------------------------------------------------------------------------- #
# CSA S6-19 Section 10 Comprehensive Verification (Dodecagon, W/I, HSS, Braces)
# --------------------------------------------------------------------------- #
print("== CSA S6-19 Section 10: Classification, LTB, Beams, Columns & Braces ==")

# 1. HollowDodecagon Class 2 vs Class 3 vs Class 4
sec_dod2 = Section(1, "Dodec400x9.5", "HollowDodecagon", d=400.0, t=9.5)
sec_dod2.compute()
sp_dod2 = sdesign_mod.extract_steel_section_props(sec_dod2, 300.0)
check("Dodec 400x9.5 is Class 2", 1 if sp_dod2.section_class == "Class 2" else 0, 1, 0)
check("Dodec 400x9.5 Zy > 1.3 * Sy", 1 if sp_dod2.Zy > 1.3 * sp_dod2.Sy else 0, 1, 0)
mr_dod2 = sdesign_mod.compute_moment_resistances(sp_dod2, 300.0, 200000.0, 0.95, 4000.0, 1.0)
check("Dodec 400x9.5 Mry uses Zy (427.5 kNm)", mr_dod2["Mry_ltb"], 0.95 * 300.0 * sp_dod2.Zy * 1e-6, 1e-5)

# Class 3 dodecagon: 500/sqrt(300)=28.87 < b'/t <= 560/sqrt(300)=32.33 -> D=400, t=3.3 -> b'/t ~ 31.94
sec_dod3 = Section(1, "Dodec400x3.3", "HollowDodecagon", d=400.0, t=3.3)
sec_dod3.compute()
sp_dod3 = sdesign_mod.extract_steel_section_props(sec_dod3, 300.0)
check("Dodec 400x3.3 is Class 3", 1 if sp_dod3.section_class == "Class 3" else 0, 1, 0)
mr_dod3 = sdesign_mod.compute_moment_resistances(sp_dod3, 300.0, 200000.0, 0.95, 4000.0, 1.0)
check("Dodec 400x3.3 Mry uses Sy", mr_dod3["Mry_ltb"], 0.95 * 300.0 * sp_dod3.Sy * 1e-6, 1e-5)

# Class 4 dodecagon: D=500, t=3.0 -> b'/t ~ 42.3 > 32.33
sec_dod4 = Section(1, "Dodec500x3.0", "HollowDodecagon", d=500.0, t=3.0)
sec_dod4.compute()
sp_dod4 = sdesign_mod.extract_steel_section_props(sec_dod4, 300.0)
check("Dodec 500x3.0 is Class 4", 1 if sp_dod4.section_class == "Class 4" else 0, 1, 0)
check("Dodec 500x3.0 class4_supported False", 1 if not sp_dod4.class4_supported else 0, 1, 0)

# 2. Simply supported 1-element W-beam with UDL: midspan M_max & LTB omega2
from app.model import ElementLoad
p_wbeam = default_project()
p_wbeam.materials[1] = Material(1, "350W", "Elastic", 200.0, 0.3, 7.85e-9, fy=0.350)
# Class 1 W-shape at Fy=350 MPa: (305/2)/20.5 = 7.44 <= 145/sqrt(350) = 7.75
p_wbeam.sections[1] = Section(1, "W310x129", "I-Shape", b=305.0, h=318.0, tw=12.0, tf=20.5,
                              catalog="CISC", designation="W310x129", family="W")
p_wbeam.sections[1].compute()
p_wbeam.nodes[1] = Node(1, 0.0, 0.0, 0.0, [True, True, True, True, False, False])
p_wbeam.nodes[2] = Node(2, 6000.0, 0.0, 0.0, [False, True, True, False, False, False])
p_wbeam.elements[1] = Element(1, "beam", [1, 2], 1, 1, vecxz=[0.0, 0.0, 1.0])
p_wbeam.cases["DL"] = LoadCase("DL", "Dead")
# UDL wz = -0.040 kN/mm (-40 kN/m) -> M_mid = 40 * 6^2 / 8 = 180 kNm, V_end = 120 kN
p_wbeam.elem_loads.append(ElementLoad(1, 1, "DL", "uniform", "Global Z", -0.040))

cfg_wb_unbr = sdesign_mod.DesignConfig(combos=["DL"], fy_mpa=350.0, member_type="beam", ltb_bracing="auto_bay")
res_wb_unbr = sdesign_mod.run_csa_s6_19_check(p_wbeam, cfg_wb_unbr)
r_wb = res_wb_unbr.elements[1]
check("W310x129 Class 1", 1 if r_wb.sec_props.section_class == "Class 1" else 0, 1, 0)
check("W310x129 Role Beam", 1 if r_wb.member_role == "Beam" else 0, 1, 0)
check("W310x129 midspan My ~ 180 kNm", abs(r_wb.governing.My_kNm), 180.0, 1e-3)
check("W310x129 UDL omega2 ~ 1.136", r_wb.omega2, 1.136, 0.02)
check("W310x129 LTB Mr < Braced Mr", 1 if r_wb.Mry_ltb_kNm < r_wb.Mry_braced_kNm else 0, 1, 0)

cfg_wb_cont = sdesign_mod.DesignConfig(combos=["DL"], fy_mpa=350.0, member_type="beam", ltb_bracing="continuous")
res_wb_cont = sdesign_mod.run_csa_s6_19_check(p_wbeam, cfg_wb_cont)
r_wb_c = res_wb_cont.elements[1]
check("W310x129 continuous Mr = phi*Zy*Fy", r_wb_c.Mry_ltb_kNm,
      0.95 * 350.0 * r_wb_c.sec_props.Zy * 1e-6, 1e-5)
check("W310x129 continuous DC < unbraced DC",
      1 if r_wb_c.governing.max_dc < r_wb.governing.max_dc else 0, 1, 0)

# 3. Class 3, Class 4 flange, and Class 4 unstiffened web I-Shape
# Class 3 flange at Fy=350: 170/sqrt(350)=9.087 < (b/2)/tf <= 200/sqrt(350)=10.69
sec_i3 = Section(1, "I-Class3", "I-Shape", b=200.0, h=300.0, tw=10.0, tf=10.0)
sec_i3.compute()
sp_i3 = sdesign_mod.extract_steel_section_props(sec_i3, 350.0)
check("I-Class3 is Class 3", 1 if sp_i3.section_class == "Class 3" else 0, 1, 0)
mr_i3 = sdesign_mod.compute_moment_resistances(sp_i3, 350.0, 200000.0, 0.95, 0.0, 1.0, ltb_bracing="continuous")
check("I-Class3 braced Mr = phi*Sy*Fy", mr_i3["Mry_braced"], 0.95 * 350.0 * sp_i3.Sy * 1e-6, 1e-5)

# Class 4 flange at Fy=350: (b/2)/tf = 150/10 = 15.0 > 10.69
sec_i4f = Section(1, "I-Class4F", "I-Shape", b=300.0, h=300.0, tw=10.0, tf=10.0)
sec_i4f.compute()
sp_i4f = sdesign_mod.extract_steel_section_props(sec_i4f, 350.0)
check("I-Class4F is Class 4", 1 if sp_i4f.section_class == "Class 4" else 0, 1, 0)
check("I-Class4F Sey < Sy", 1 if sp_i4f.Sey < sp_i4f.Sy else 0, 1, 0)
check("I-Class4F supported", 1 if sp_i4f.class4_supported else 0, 1, 0)

# Class 4 unstiffened web (hw/tw = 120 <= 150, > 1900/sqrt(350)=101.56)
sec_i4w = Section(1, "I-Class4W", "I-Shape", b=200.0, h=744.0, tw=6.0, tf=12.0)
sec_i4w.compute()
sp_i4w = sdesign_mod.extract_steel_section_props(sec_i4w, 350.0)
check("I-Class4W is Class 4", 1 if sp_i4w.section_class == "Class 4" else 0, 1, 0)
check("I-Class4W web_rg < 1.0", 1 if sp_i4w.web_rg < 1.0 else 0, 1, 0)
check("I-Class4W supported", 1 if sp_i4w.class4_supported else 0, 1, 0)

# Shear buckling in slender web (hw/tw = 120 > 621*sqrt(5.34/350) = 76.7)
_, vrz_i4w = sdesign_mod.compute_shear_resistances(sp_i4w, 350.0, 0.95, 5000.0)
vrz_yield = 0.95 * sp_i4w.Avz * 0.577 * 0.350
check("I-Class4W elastic shear buckling < yield shear", 1 if vrz_i4w < vrz_yield else 0, 1, 0)

# 4. Class 1/2 I-Shape Column under Compression + Biaxial Bending (Cl. 10.9.4.4)
p_col = default_project()
p_col.materials[1] = Material(1, "350W", "Elastic", 200.0, 0.3, 7.85e-9, fy=0.350)
p_col.sections[1] = Section(1, "W310x129", "I-Shape", b=305.0, h=318.0, tw=12.0, tf=20.5,
                            catalog="CISC", designation="W310x129", family="W")
p_col.sections[1].compute()
p_col.nodes[1] = Node(1, 0.0, 0.0, 0.0, [True] * 6)
p_col.nodes[2] = Node(2, 0.0, 0.0, 4000.0, [True, True, False, False, False, False])
p_col.elements[1] = Element(1, "beam", [1, 2], 1, 1, vecxz=[1.0, 0.0, 0.0])
p_col.cases["ULS"] = LoadCase("ULS", "Dead")
p_col.nodal_loads.append(NodalLoad(1, 2, "ULS", [20.0, 10.0, -1200.0, 0.0, 0.0, 0.0]))
cfg_col = sdesign_mod.DesignConfig(combos=["ULS"], fy_mpa=350.0, omega1_mode="auto")
res_col = sdesign_mod.run_csa_s6_19_check(p_col, cfg_col)
r_col = res_col.elements[1]
check("W310x97 Col uses Cl. 10.9.4.4", 1 if "10.9.4.4" in r_col.governing.governing_clause else 0, 1, 0)
check("W310x97 Col LTB check active (dc_ltb > 0)", 1 if r_col.governing.dc_ltb > 0.0 else 0, 1, 0)

# Verify omega1 sign convention: single curvature -> 1.0, double curvature -> 0.4
check("omega1 single curvature = 1.0",
      sdesign_mod._omega1_from_moments(100.0, 100.0, 1.0, "auto"), 1.0, 1e-9)
check("omega1 double curvature = 0.4",
      sdesign_mod._omega1_from_moments(100.0, -100.0, 1.0, "auto"), 0.4, 1e-9)

# 5. Box (HSS Rect) & Pipe (HSS Rnd): Class H n=2.24 vs Class C n=1.34, LTB exempt, Pipe Class 1-4
sec_hs = Section(1, "HS203x203x9.5", "Box", b=203.2, h=203.2, t=9.53,
                 catalog="CISC", designation="HS203x203x9.5", family="HSS Sq")
sec_hs.compute()
sp_hs = sdesign_mod.extract_steel_section_props(sec_hs, 350.0)
check("HS203x203x9.5 is Class 1", 1 if sp_hs.section_class == "Class 1" else 0, 1, 0)
cr_h = sdesign_mod.compute_compression_resistances(sp_hs, 350.0, 200000.0, 0.90, 2.24, 1.0, 1.0, 4000.0)["Cr"]
cr_c = sdesign_mod.compute_compression_resistances(sp_hs, 350.0, 200000.0, 0.90, 1.34, 1.0, 1.0, 4000.0)["Cr"]
check("Class H (n=2.24) Cr > Class C (n=1.34) Cr", 1 if cr_h > cr_c else 0, 1, 0)

# Pipe flexural Class 2 (D/t = 40 <= 18000/350 = 51.4) vs axial Class 3 (40 <= 23000/350 = 65.7)
sec_p2 = Section(1, "Pipe200x5", "Pipe", d=200.0, t=5.0)
sec_p2.compute()
sp_p2 = sdesign_mod.extract_steel_section_props(sec_p2, 350.0)
check("Pipe D/t=40 at 350MPa is Class 2 flexure", 1 if sp_p2.section_class == "Class 2" else 0, 1, 0)
check("Pipe D/t=40 at 350MPa is Class 3 axial", 1 if sp_p2.class_axial_num == 3 else 0, 1, 0)

# Pipe slender in axial compression (D/t = 80 > 23000/350 = 65.7, <= 66000/350 = 188.6)
sec_p3 = Section(1, "Pipe400x5", "Pipe", d=400.0, t=5.0)
sec_p3.compute()
sp_p3 = sdesign_mod.extract_steel_section_props(sec_p3, 350.0)
check("Pipe D/t=80 at 350MPa is Class 3 flexure", 1 if sp_p3.section_class == "Class 3" else 0, 1, 0)
check("Pipe D/t=80 at 350MPa is Class 4 axial", 1 if sp_p3.class_axial_num == 4 else 0, 1, 0)

# 6. Tension + Bending (Cl. 10.8.3) with net-compression LTB & Brace slenderness
det_tb = sdesign_mod.evaluate_end_forces(
    "I", "TB", (10.0, 0.0, 0.0, 0.0, 200.0, 0.0), (0.0,) * 6,
    Tr_kN=3000.0, Cr_kN=2000.0, Cey_kN=8000.0, Cez_kN=4000.0,
    Mry_kNm=250.0, Mrz_kNm=100.0, Vry_kN=500.0, Vrz_kN=500.0,
    is_tubular_shear=False, sec_props=r_wb.sec_props,
    Mry_braced_kNm=450.0, Mry_ltb_kNm=250.0, Mrz_braced_kNm=150.0, Mrz_ltb_kNm=150.0,
    combo_class_y=1, combo_class_z=1,
)
check("Tension + Bending LTB governs over cross-section",
      1 if "LTB" in det_tb.governing_clause else 0, 1, 0)

# Truss brace slenderness > 160 in compression -> FAIL (Slenderness)
p_br = default_project()
p_br.materials[1] = Material(1, "350W", "Elastic", 200.0, 0.3, 7.85e-9, fy=0.350)
p_br.sections[1] = Section(1, "HS102x102x6.4", "Box", b=101.6, h=101.6, t=6.35)
p_br.sections[1].compute()
p_br.nodes[1] = Node(1, 0.0, 0.0, 0.0, [True] * 6)
p_br.nodes[2] = Node(2, 6500.0, 0.0, 0.0, [False, True, True, True, True, True])
p_br.elements[1] = Element(1, "truss", [1, 2], 1, 1)
p_br.cases["C"] = LoadCase("C", "Dead")
p_br.nodal_loads.append(NodalLoad(1, 2, "C", [-50.0, 0.0, 0.0, 0.0, 0.0, 0.0]))
res_br = sdesign_mod.run_csa_s6_19_check(p_br, sdesign_mod.DesignConfig(combos=["C"], fy_mpa=350.0))
check("Brace slenderness > 160 fails", 1 if res_br.elements[1].status == "FAIL (Slenderness)" else 0, 1, 0)

# ========================================================================= #
# CSA S6-19 Section 17 Aluminum, Section 8 Concrete (P-M-M), Section 9 Timber
# ========================================================================= #
print("== CSA S6-19 Section 17: Aluminum Design ==")
from app import aluminum_design as al_mod
from app import concrete_design as rc_mod
from app import moment_curvature as mc_mod
from app import timber_design as tm_mod

# 17.11.2.3 Buckling curve hand-check
check("Al F_bar(lam<=lam0) = 1.0",
      al_mod.normalized_buckling_stress(0.25, alpha=0.2, lam0=0.3), 1.0, 1e-9)
# lam_bar=1.0, alpha=0.2, lam0=0.3 -> beta = (1+0.14+1)/2 = 1.07 -> F_bar = 1.07 - sqrt(1.07^2 - 1) = 0.6893426
check("Al F_bar(1.0, alpha=0.2, lam0=0.3)",
      al_mod.normalized_buckling_stress(1.0, alpha=0.2, lam0=0.3), 0.6893426, 1e-4)

# 6061-T6 Aluminum I-Beam simply supported 4 m span with UDL
p_al = default_project()
p_al.materials[1] = Material(1, "Aluminum 6061-T6", "Elastic", E=70.0, nu=0.33, rho=2.7e-9, fy=0.240)
p_al.sections[1] = Section(1, "Al-I250x120", "I-Shape", b=120.0, h=250.0, tw=12.0, tf=20.0)
p_al.sections[1].compute()
p_al.nodes[1] = Node(1, 0.0, 0.0, 0.0, [True, True, True, True, False, False])
p_al.nodes[2] = Node(2, 4000.0, 0.0, 0.0, [False, True, True, True, False, False])
p_al.elements[1] = Element(1, "beam", [1, 2], 1, 1)
p_al.cases["ULS"] = LoadCase("ULS", "Live")
p_al.elem_loads.append(ElementLoad(1, 1, "ULS", "uniform", "Global Z", -0.025))  # 25 kN/m -> Mmax=50 kNm, Vmax=50 kN
p_al.combos["ULS1"] = LoadCombination("ULS1", [("ULS", 1.0)])

res_al_unb = al_mod.run_csa_s6_19_aluminum_check(
    p_al, al_mod.AluminumDesignConfig(combos=["ULS1"], ltb_bracing="auto_bay"))
res_al_br = al_mod.run_csa_s6_19_aluminum_check(
    p_al, al_mod.AluminumDesignConfig(combos=["ULS1"], ltb_bracing="continuous"))
res_al_weld = al_mod.run_csa_s6_19_aluminum_check(
    p_al, al_mod.AluminumDesignConfig(combos=["ULS1"], ltb_bracing="continuous",
                                      weld_condition="transverse_interior"))
r_al_u = res_al_unb.elements[1]
r_al_b = res_al_br.elements[1]
r_al_w = res_al_weld.elements[1]
check("Al 6061-T6 beam midspan My ~ 50 kNm", abs(r_al_b.governing.My_kNm), 50.0, 0.02)
check("Al 6061-T6 braced is Class 1", 1 if r_al_b.alum_class == "Class 1" else 0, 1, 0)
check("Al 6061-T6 unbraced LTB Mr < Braced Mr", 1 if r_al_u.Mry_ltb_kNm < r_al_b.Mry_braced_kNm else 0, 1, 0)
check("Al 6061-T6 welded HAZ reduces Fo to Fwy=105 MPa", r_al_w.fo_mpa, 105.0, 1e-6)
check("Al 6061-T6 welded D/C > unwelded D/C", 1 if r_al_w.governing.max_dc > r_al_b.governing.max_dc else 0, 1, 0)
al_html = al_mod.format_aluminum_report_html(r_al_u, res_al_unb.config)
check("Al HTML report contains Section 17 & 6061-T6",
      1 if ("Section 17" in al_html and "6061-T6" in al_html) else 0, 1, 0)

print("== CSA S6-19 Section 8: Reinforced Concrete & P-M-M Interaction ==")
# 1. P-M-M Interaction module tests (rectangular & circular)
mc_rect = mc_mod.MomentCurvatureInput(
    section="rectangular", B=400.0, H=600.0, cover=40.0, nx=4, ny=4,
    db=25.2, dbt=10.0, s=150.0, fc=35.0, fy=400.0)
pmm_tied = mc_mod.calculate_interaction_diagram(
    mc_rect, phic=0.75, phis=0.90, confinement_type="tied", theta_steps=16, p_steps=21)
pmm_spiral = mc_mod.calculate_interaction_diagram(
    mc_rect, phic=0.75, phis=0.90, confinement_type="spiral", theta_steps=16, p_steps=21)
check("CSA S6-19 Cl. 8.8.5.6 tied Pr_max = 0.75 Po", pmm_tied.p_r_max / pmm_tied.p_ro, 0.75, 1e-6)
check("CSA S6-19 Cl. 8.8.5.6 spiral Pr_max = 0.80 Po", pmm_spiral.p_r_max / pmm_spiral.p_ro, 0.80, 1e-6)
check("P-M-M strong curve non-empty", 1 if len(pmm_tied.pm_strong) > 10 else 0, 1, 0)

# Biaxial check inside & outside interaction surface
ev_in = mc_mod.evaluate_pmm_capacity(1500.0, 120.0, 80.0, mc_rect, phic=0.75, phis=0.90, confinement_type="tied")
ev_out = mc_mod.evaluate_pmm_capacity(1500.0, 600.0, 400.0, mc_rect, phic=0.75, phis=0.90, confinement_type="tied")
check("P-M-M biaxial safe point D/C < 1", 1 if 0.2 < ev_in["pmm_dc"] < 1.0 else 0, 1, 0)
check("P-M-M biaxial overloaded point D/C > 1", 1 if ev_out["pmm_dc"] > 1.0 else 0, 1, 0)

# Circular column P-M-M symmetry: Mx capacity == My capacity
mc_circ = mc_mod.MomentCurvatureInput(
    section="circular", D=600.0, cover=40.0, n_bars=12, db=25.2, dbt=10.0, s=150.0, fc=35.0, fy=400.0)
ev_c = mc_mod.evaluate_pmm_capacity(1000.0, 150.0, 150.0, mc_circ, phic=0.75, phis=0.90, confinement_type="spiral")
check("Circular P-M-M Mrx == Mry at Pf=1000 kN", ev_c["Mrx_at_P"], ev_c["Mry_at_P"], 0.01)

# 2. RC Beam flexure & shear hand-check
# 300x600 beam, f'c=35 MPa, fy=400 MPa, 4x25M bottom (2000 mm^2), 2x20M top (600 mm^2), cover=40, dbt=10
# d = 600 - 40 - 10 - 12.5 = 537.5 mm; single-reinf approx Mr ~ 0.9*2000*400*(537.5 - a/2) ~ 340 kNm
mr_pos, c_pos, cd_pos = rc_mod.compute_rc_beam_flexure(
    300.0, 600.0, 2000.0, 537.5, 600.0, 60.0, 35.0, 400.0, 0.75, 0.90)
check("RC Beam Mr+ ~ 355 kNm", 1 if 335.0 < mr_pos < 375.0 else 0, 1, 0)
check("RC Beam c/d < 0.50 ductility", 1 if cd_pos < 0.5 else 0, 1, 0)

# RC Frame with concrete beam (elem 2) + concrete column (elem 1)
p_rc = default_project()
p_rc.materials[1] = Material(1, "Concrete C35", "Concrete02", E=30.0, nu=0.2, rho=2.4e-9, fc=0.035)
p_rc.sections[1] = Section(1, "Col 500x500", "Rectangle", b=500.0, h=500.0)
p_rc.sections[1].compute()
p_rc.sections[2] = Section(2, "Beam 350x650", "Rectangle", b=350.0, h=650.0)
p_rc.sections[2].compute()
p_rc.nodes[1] = Node(1, 0.0, 0.0, 0.0, [True] * 6)
p_rc.nodes[2] = Node(2, 0.0, 0.0, 4000.0)
p_rc.nodes[3] = Node(3, 6000.0, 0.0, 4000.0, [False, True, True, True, False, False])
p_rc.elements[1] = Element(1, "beam", [1, 2], 1, 1)  # vertical column
p_rc.elements[2] = Element(2, "beam", [2, 3], 1, 2)  # horizontal beam
p_rc.cases["ULS"] = LoadCase("ULS", "Live")
p_rc.nodal_loads.append(NodalLoad(1, 2, "ULS", [40.0, 20.0, -800.0, 0.0, 0.0, 0.0]))
p_rc.elem_loads.append(ElementLoad(1, 2, "ULS", "uniform", "Global Z", -0.045))
p_rc.combos["ULS1"] = LoadCombination("ULS1", [("ULS", 1.0)])

res_rc = rc_mod.run_csa_s6_19_concrete_check(
    p_rc, rc_mod.ConcreteDesignConfig(combos=["ULS1"], fc_mpa=35.0, fy_mpa=400.0, shear_method="general"))
check("RC Elem 1 auto-detected as Column", 1 if res_rc.elements[1].member_role == "Column" else 0, 1, 0)
check("RC Elem 2 auto-detected as Beam", 1 if res_rc.elements[2].member_role == "Beam" else 0, 1, 0)
check("RC Column uses P-M-M interaction", 1 if "P-M" in res_rc.elements[1].governing.governing_clause else 0, 1, 0)
check("RC Beam shear Vr > 0", 1 if res_rc.elements[2].governing.shear_z.Vr_kN > 100.0 else 0, 1, 0)
rc_html = rc_mod.format_concrete_report_html(res_rc.elements[1], res_rc.config)
check("RC HTML report contains Section 8 & P-M-M",
      1 if ("Section 8" in rc_html and "P-M-M" in rc_html) else 0, 1, 0)

print("== CSA S6-19 Section 9: Timber Material & Design ==")
# Timber material serialization & G = 0.065 * E50 (Cl. 9.7.4)
t_mat = Material(3, "Timber D.Fir-L No. 1")
t_spec = tm_mod.lookup_timber_spec("Sawn Lumber", "Beam and Stringer", "Douglas Fir-Larch", "No. 1")
tm_mod.apply_timber_spec_to_material(t_mat, t_spec)
check("Timber material kind == Timber", 1 if t_mat.kind == "Timber" else 0, 1, 0)
check("Timber G == 0.065 * E50 (Cl. 9.7.4)", t_mat.G, 0.065 * 12.0, 1e-6)
t_mat_rt = Material.from_dict(t_mat.to_dict())
check("Timber material JSON round-trip preserves fcp", t_mat_rt.fcp, 0.007, 1e-9)

# Timber beam (200x400 D.Fir-L No. 1, wet service, 4 m span, UDL 20 kN/m)
p_tm = default_project()
p_tm.materials[1] = t_mat
p_tm.sections[1] = Section(1, "Timber 200x400", "Rectangle", b=200.0, h=400.0)
p_tm.sections[1].compute()
p_tm.nodes[1] = Node(1, 0.0, 0.0, 0.0, [True, True, True, True, False, False])
p_tm.nodes[2] = Node(2, 4000.0, 0.0, 0.0, [False, True, True, True, False, False])
p_tm.elements[1] = Element(1, "beam", [1, 2], 1, 1)
p_tm.cases["DL"] = LoadCase("DL", "Dead")
p_tm.cases["LL"] = LoadCase("LL", "Live")
p_tm.elem_loads.append(ElementLoad(1, 1, "DL", "uniform", "Global Z", -0.010))
p_tm.elem_loads.append(ElementLoad(2, 1, "LL", "uniform", "Global Z", -0.015))
p_tm.combos["DL_ONLY"] = LoadCombination("DL_ONLY", [("DL", 1.2)])
p_tm.combos["DL_LL"] = LoadCombination("DL_LL", [("DL", 1.2), ("LL", 1.7)])

res_tm = tm_mod.run_csa_s6_19_timber_check(
    p_tm, tm_mod.TimberDesignConfig(
        combos=["DL_ONLY", "DL_LL"], service_condition="wet",
        bearing_length_mm=150.0, bearing_angle_deg=90.0))
r_tm = res_tm.elements[1]
# Hand check for 200x400 D.Fir-L No. 1 (b=200 > 89 -> wet KSb=1.0, KSv=1.0, KScp=0.67; Table 9.7 KZb=0.9):
# At KD=1.0: Vr = 0.9 * 1.5 * (2/3)*80000 * 0.9 * 1e-3 = 64.8 kN
# Bearing at 90 deg: Rr = 0.8 * (7.0 * 1.0 * 0.67) * (200 * 150) * 1.0 * 1e-3 = 112.56 kN
check("Timber Beam Vr = 64.8 kN (Cl. 9.7.1)", r_tm.Vrz_kN, 64.8, 0.01)
check("Timber Beam Bearing Rr = 112.56 kN (Cl. 9.10)", r_tm.Rr_bearing_kN, 112.56, 0.01)
check("Timber KD auto-detect: DL_ONLY=0.65", tm_mod.detect_kd_for_combo(p_tm, "DL_ONLY"), 0.65, 1e-6)
check("Timber KD auto-detect: DL_LL=1.00", tm_mod.detect_kd_for_combo(p_tm, "DL_LL"), 1.00, 1e-6)
check("Timber Beam bearing D/C computed (>0)", 1 if r_tm.end_i.bearing_dc > 0.3 else 0, 1, 0)
tm_html = tm_mod.format_timber_report_html(r_tm, res_tm.config)
check("Timber HTML report contains Section 9 & Bearing",
      1 if ("Section 9" in tm_html and "Bearing" in tm_html) else 0, 1, 0)

# Glulam column check (compression + bending + Cl. 9.7.3 glulam shear)
p_gl = default_project()
g_mat = Material(1, "Glulam 24f-EX")
tm_mod.apply_timber_spec_to_material(
    g_mat, tm_mod.lookup_timber_spec("Glulam", "Glulam", "Douglas Fir-Larch", "24f-EX"))
p_gl.materials[1] = g_mat
p_gl.sections[1] = Section(1, "Glulam 215x304", "Rectangle", b=215.0, h=304.0)
p_gl.sections[1].compute()
p_gl.nodes[1] = Node(1, 0.0, 0.0, 0.0, [True] * 6)
p_gl.nodes[2] = Node(2, 0.0, 0.0, 4000.0, [False, True, False, True, False, True])
p_gl.elements[1] = Element(1, "beam", [1, 2], 1, 1)
p_gl.cases["W"] = LoadCase("W", "Wind")
p_gl.nodal_loads.append(NodalLoad(1, 2, "W", [15.0, 0.0, -300.0, 0.0, 0.0, 0.0]))
p_gl.combos["ULS_W"] = LoadCombination("ULS_W", [("W", 1.0)])
res_gl = tm_mod.run_csa_s6_19_timber_check(
    p_gl, tm_mod.TimberDesignConfig(combos=["ULS_W"], service_condition="dry"))
check("Glulam Wind combo KD = 1.15", res_gl.elements[1].KD_gov, 1.15, 1e-6)
check("Glulam Column compression + bending evaluated",
      1 if res_gl.elements[1].governing.axial_dc > 0.1 and res_gl.elements[1].governing.bending_dc > 0.1 else 0, 1, 0)

print("== CSA S6-19 moving load overhaul, renumbering, 3D transverse & vertical curves ==")
from app.live_load import (  # noqa: E402
    CL800_AXLES, analyze_3d_moving_load, export_governing_static_case,
    preset_axles, wheel_load_transfer, _front_three_active,
)
from app.model import LiveLoadCase, LiveLoadSubCase  # noqa: E402
from app.renumber import (  # noqa: E402
    renumber_elements, renumber_nodes, sort_element_path, sort_elements_by_axes,
)

# 1. CL-800 preset & 1.28x scaling vs CL-625
cl800 = preset_axles("CL-800")
check("CL-800 total weight = 800 kN", sum(a.load for a in cl800), 800.0, 1e-6)
r625 = live_analyze([LLSpan(20.0)], [], LiveLoadConfig(
    elems_per_span=10, truck_increment=0.5, load_case="truck",
    dla_override=0.25, truck_model="CL-625"))
r800 = live_analyze([LLSpan(20.0)], [], LiveLoadConfig(
    elems_per_span=10, truck_increment=0.5, load_case="truck",
    dla_override=0.25, truck_model="CL-800"))
check("CL-800 peak moment == 1.28 * CL-625",
      max(p.max for p in r800.moment),
      max(p.max for p in r625.moment) * 1.28, 1e-4)

# 2. CSA S6-19 Cl. 3.8.4.1(a): unfavorable axle neglect on 2-span bridge
# Two 100 kN axles spaced 10 m apart on two 10 m spans -> when axle 1 is at x=5m
# (max +M in span 1), axle 2 is at x=15m (negative influence on span 1 midspan).
# With Cl. 3.8.4.1(a) neglect, peak +M equals single 100 kN axle!
r_1ax = live_analyze([LLSpan(10.0), LLSpan(10.0)], [LLAxle(100.0, 0.0)],
                     LiveLoadConfig(elems_per_span=10, truck_increment=0.25,
                                    load_case="truck", dla_override=0.0,
                                    truck_model="Custom"))
r_2ax = live_analyze([LLSpan(10.0), LLSpan(10.0)],
                     [LLAxle(100.0, 10.0), LLAxle(100.0, 0.0)],
                     LiveLoadConfig(elems_per_span=10, truck_increment=0.25,
                                    load_case="truck", dla_override=0.0,
                                    truck_model="Custom"))
check("CSA S6-19 Cl. 3.8.4.1(a) neglects unfavorable axle",
      max(p.max for p in r_2ax.moment),
      max(p.max for p in r_1ax.moment), 1e-4)

# 3. CSA S6-19 Cl. 3.8.4.5.3(c): reverse-direction front-three axle check
import numpy as _np  # noqa: E402
mask_rev_123 = _np.array([[False], [False], [True], [True], [True]])   # orig axles 1,2,3 when reversed
mask_rev_345 = _np.array([[True], [True], [True], [False], [False]])   # orig axles 3,4,5 when reversed
check("Reverse direction front-three detects orig axles 1,2,3",
      1 if bool(_front_three_active(mask_rev_123, 5, True)[0]) else 0, 1, 0)
check("Reverse direction ignores orig axles 3,4,5 as front-three",
      1 if not bool(_front_three_active(mask_rev_345, 5, True)[0]) else 0, 1, 0)

# 4. Wood DLA 0.70x reduction (Cl. 3.8.4.5.4)
r_steel_dla = live_analyze([LLSpan(8.0)], [LLAxle(100.0, 0.0)],
                           LiveLoadConfig(elems_per_span=8, truck_increment=0.2,
                                          load_case="truck", dla_override=None,
                                          truck_model="Custom", wood_dla_reduction=False))
r_wood_dla = live_analyze([LLSpan(8.0)], [LLAxle(100.0, 0.0)],
                          LiveLoadConfig(elems_per_span=8, truck_increment=0.2,
                                         load_case="truck", dla_override=None,
                                         truck_model="Custom", wood_dla_reduction=True))
check("Wood DLA 0.70x reduction (1 + 0.70*0.40 = 1.28 vs 1.40)",
      max(p.max for p in r_wood_dla.moment),
      max(p.max for p in r_steel_dla.moment) * (1.28 / 1.40), 1e-5)

# 5. Element & Node renumbering + branched grillage collinear path sorting
p_rn = default_project()
p_rn.nodes.clear(); p_rn.elements.clear(); p_rn.lanes.clear()
p_rn.elem_loads.clear(); p_rn.nodal_loads.clear()
# 3-segment girder along X with out-of-order tags + transverse cross-beam branch
p_rn.nodes[10] = Node(10, 0.0, 0.0, 0.0, [True] * 6)
p_rn.nodes[30] = Node(30, 5000.0, 0.0, 0.0)
p_rn.nodes[20] = Node(20, 10000.0, 0.0, 0.0)
p_rn.nodes[40] = Node(40, 15000.0, 0.0, 0.0, [False, True, True, False, False, False])
p_rn.nodes[50] = Node(50, 5000.0, 3000.0, 0.0)
p_rn.elements[99] = Element(99, "beam", [20, 40], 1, 1)
p_rn.elements[55] = Element(55, "beam", [10, 30], 1, 1)
p_rn.elements[77] = Element(77, "beam", [30, 20], 1, 1)
p_rn.elements[88] = Element(88, "beam", [30, 50], 1, 1)  # transverse diaphragm
p_rn.elem_loads.append(ElementLoad(1, 77, "DL", "uniform", "Global Z", -0.01))
p_rn.lanes[1] = Lane(1, "L1", (0, 0, 0), (15000, 0, 0), element_tags=[55, 77, 99])
path_info = sort_element_path(p_rn, [99, 55, 77, 88], axis="+X")
check("Branched grillage collinear path sorts girder only",
      1 if path_info and path_info["element_tags"] == [55, 77, 99] else 0, 1, 0)
emap = renumber_elements(p_rn, [55, 77, 99], start_tag=1, step=1)
check("Renumber elements sequential tags",
      1 if (emap.get(55) == 1 and emap.get(77) == 2 and emap.get(99) == 3) else 0, 1, 0)
check("Renumber remaps element load tag", p_rn.elem_loads[0].elem, 2, 0)
check("Renumber remaps lane element_tags",
      1 if p_rn.lanes[1].element_tags == [1, 2, 3] else 0, 1, 0)
nmap = renumber_nodes(p_rn, [10, 30, 20, 40], start_tag=1, step=1)
check("Renumber nodes remaps element connectivity",
      1 if p_rn.elements[1].nodes == [1, 2] and p_rn.elements[2].nodes == [2, 3] else 0, 1, 0)

# 6. 3D OpenSees Moving-Load Engine: vertical-curve 3-girder grillage + MPF + export
from app.model import default_vehicles as _default_vehicles  # noqa: E402
p_vc = default_project()
p_vc.nodes.clear(); p_vc.elements.clear(); p_vc.lanes.clear()
p_vc.vehicles = _default_vehicles()
p_vc.nodal_loads.clear(); p_vc.elem_loads.clear()
xs_vc = [0.0, 2500.0, 5000.0, 7500.0, 10000.0, 12500.0, 15000.0, 17500.0, 20000.0]
ys_vc = [0.0, 3000.0, 6000.0]
g_grid = {}
nid = 1
for j, y in enumerate(ys_vc):
    for i, x in enumerate(xs_vc):
        u = (x - 10000.0) / 10000.0
        z = 1200.0 * (1.0 - u * u)   # 1.2 m parabolic crest vertical curve
        sup = [i == 0, i in (0, 4, 8), i in (0, 4, 8), False, False, False]
        p_vc.nodes[nid] = Node(nid, x, y, z, support=sup)
        g_grid[(i, j)] = nid; nid += 1
eid = 1
g_lines = {0: [], 1: [], 2: []}
for j in range(3):
    for i in range(len(xs_vc) - 1):
        p_vc.elements[eid] = Element(eid, "beam", [g_grid[(i, j)], g_grid[(i + 1, j)]], 1, 1)
        g_lines[j].append(eid); eid += 1
for i in (0, 2, 4, 6, 8):
    for j in range(2):
        p_vc.elements[eid] = Element(eid, "beam", [g_grid[(i, j)], g_grid[(i, j + 1)]], 1, 1)
        eid += 1
pts_vc = [p_vc.node_xyz(g_grid[(i, 1)]) for i in range(len(xs_vc))]
p_vc.lanes[1] = Lane(1, "L1", pts_vc[0], pts_vc[-1], offset=1500.0, width=3000.0,
                     wheel_spacing=1800.0, points=pts_vc, element_tags=g_lines[1])
p_vc.lanes[2] = Lane(2, "L2", pts_vc[0], pts_vc[-1], offset=-1500.0, width=3000.0,
                     wheel_spacing=1800.0, points=pts_vc, element_tags=g_lines[1])
case_1l = LiveLoadCase("LL_1L", 1, 1, load_mode="truck",
                       subcases=[LiveLoadSubCase(1, [1], 1.0, 1, 1)], sweep_increment=0.5)
case_2l = LiveLoadCase("LL_2L", 1, 1, load_mode="truck",
                       subcases=[LiveLoadSubCase(1, [1, 2], 1.0, 1, 2)], sweep_increment=0.5)
res_1l = analyze_3d_moving_load(p_vc, case_1l)
res_2l = analyze_3d_moving_load(p_vc, case_2l)
mid_g = g_lines[1][1]  # interior girder span 1
max_my_1l = max(res_1l.element_max[mid_g]["My"])
max_my_2l = max(res_2l.element_max[mid_g]["My"])
check("3D vertical-curve grillage lever-rule transfer used",
      1 if "lever" in res_2l.lane_summaries[1]["modes"] else 0, 1, 0)
check("3D multi-lane (2L MPF=0.90) > 1-lane on interior girder",
      1 if max_my_2l > max_my_1l * 1.4 else 0, 1, 0)
exp_cname = export_governing_static_case(p_vc, res_2l, elem_tag=mid_g, component="My", extreme="max")
exp_sres = opsgen.run_static(p_vc, exp_cname)
check("Exported governing 3D static case solves with positive total Rz",
      1 if sum(r[2] for r in exp_sres.reactions.values()) > 200.0 else 0, 1, 0)

# 7. 3D Shell deck wheel load transfer & Spine eccentric torsion
p_sh = default_project()
p_sh.nodes.clear(); p_sh.elements.clear()
p_sh.nodes[1] = Node(1, 0.0, 0.0, 0.0, [True, True, True, False, False, False])
p_sh.nodes[2] = Node(2, 4000.0, 0.0, 0.0, [False, True, True, False, False, False])
p_sh.nodes[3] = Node(3, 4000.0, 4000.0, 0.0, [False, False, True, False, False, False])
p_sh.nodes[4] = Node(4, 0.0, 4000.0, 0.0, [True, False, True, False, False, False])
p_sh.elements[1] = Element(1, "shell", [1, 2, 3, 4], 1, 1, thickness=250.0, shell_type="ShellMITC4")
tgt_sh = wheel_load_transfer(p_sh, (2000.0, 2000.0, 0.0), (1, 0, 0), (0, 1, 0), mode="auto")
check("3D Shell wheel transfer mode == shell", 1 if tgt_sh.mode_used == "shell" else 0, 1, 0)
check("3D Shell wheel transfer total Fz == -1.0 kN",
      sum(v[2] for _nt, v in tgt_sh.nodal_loads), -1.0, 1e-6)
# Spine eccentric torsion
p_sp = default_project()
p_sp.nodes.clear(); p_sp.elements.clear()
p_sp.nodes[1] = Node(1, 0.0, 0.0, 0.0, [True] * 6)
p_sp.nodes[2] = Node(2, 10000.0, 0.0, 0.0, [False, True, True, True, False, False])
p_sp.elements[1] = Element(1, "beam", [1, 2], 1, 1)
tgt_sp = wheel_load_transfer(p_sp, (5000.0, 2000.0, 0.0), (1, 0, 0), (0, 1, 0), mode="spine_eccentric")
check("Spine eccentric transfer creates torsional moment Mx = -2000 kN*mm",
      sum(v[3] for _nt, v in tgt_sp.nodal_loads), -2000.0, 1e-6)

print()
if FAILS:
    print("FAILURES:", FAILS)
    sys.exit(1)
print("ALL SOLVER TESTS PASSED")
