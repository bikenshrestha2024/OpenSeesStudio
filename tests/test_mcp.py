"""End-to-end MCP protocol test over stdio (headless mode)."""

import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []


def check(name, cond, detail=""):
    print(f"  {'PASS' if cond else 'FAIL'}  {name} {detail}")
    if not cond:
        FAILS.append(name)


def payload(res):
    sc = getattr(res, "structuredContent", None)
    if sc is None:
        sc = getattr(res, "structured_content", None)
    if sc:
        if isinstance(sc, dict) and set(sc) == {"result"}:
            return sc["result"]
        return sc
    items = []
    for c in res.content:
        if getattr(c, "type", "") == "text":
            try:
                items.append(json.loads(c.text))
            except Exception:
                items.append(c.text)
    if len(items) == 1:
        return items[0]
    return items


async def main():
    env = {**os.environ, "PYTHONPATH": ROOT}
    exe = os.environ.get("MCP_EXE", "")
    if exe:
        params = StdioServerParameters(command=exe, args=[], cwd=ROOT, env=env)
        print(f"using MCP executable: {exe}")
    else:
        params = StdioServerParameters(command=sys.executable,
                                       args=["-m", "mcp_server"],
                                       cwd=ROOT, env=env)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = await session.list_tools()
            names = {t.name for t in tools.tools}
            print("== tools ==")
            check("tool count >= 30", len(names) >= 30, f"({len(names)})")
            for required in ("add_nodes", "add_elements", "copy_nodes", "mirror_nodes",
                             "assign_supports", "add_nodal_loads", "add_element_loads",
                             "add_load_case", "add_load_combination", "run_static",
                             "run_modal", "get_static_results", "gui_connect",
                             "section_properties", "moment_curvature", "live_load",
                             "add_lane", "add_lane_from_elements",
                             "list_lanes", "update_lane", "delete_lane",
                             "gui_show_diagram", "generate_solid_block",
                             "mesh_shell", "mesh_solid", "intersect_elements",
                             "generate_s6_19_combos", "run_steel_design_s6_19",
                             "get_steel_design_results", "gui_show_design_ratios"):
                check(f"tool {required}", required in names)

            resources = await session.list_resources()
            uris = {str(r.uri) for r in resources.resources}
            check("project resource", "opensees://project" in uris, f"({uris})")

            async def call(name, args=None):
                return payload(await session.call_tool(name, args or {}))

            print("== build a cantilever through MCP ==")
            r = await call("project_new", {"title": "MCP cantilever"})
            check("project_new", r["title"] == "MCP cantilever")

            r = await call("add_section", {"name": "Rect 300x600", "shape": "Rectangle",
                                           "b": 300, "h": 600})
            sec = r["tag"]
            check("add_section", abs(r["Iy"] - 5.4e9) < 1.0)

            print("== design calculators ==")
            r = await call("section_properties",
                           {"shape": "IShape", "b": 200, "d": 400,
                            "tf": 20, "tw": 10})
            check("section_properties area", abs(r["A_mm2"] - 11600) < 1e-6,
                  f"({r['A_mm2']:.0f} mm2)")
            check("section_properties torsion",
                  abs(r["J_mm4"] - 1186666.6667) < 0.1,
                  f"({r['J_mm4']:.1f} mm4)")
            fields = r["section_fields"]
            r = await call("add_section",
                           {"name": "SPP I", "shape": "User",
                            "A": fields["A"], "Iy": fields["Iy"],
                            "Iz": fields["Iz"], "J": fields["J"],
                            "outline_outer": r["outlines"][0]["outer"]})
            check("add_section from properties",
                  r["tag"] > sec and r["J"] == fields["J"])

            r = await call("add_nodes", {"points": [[0, 0, 0], [4000, 0, 0]]})
            n1, n2 = r["nodes"]
            check("add_nodes", r["nodes"] == [1, 2])

            r = await call("add_elements", {"kind": "beam", "node_tags": [n1, n2],
                                            "material": 1, "section": sec})
            e1 = r["elements"][0]
            check("add_elements", r["elements"] == [1])

            r = await call("assign_supports", {"tags": [n1], "dof": "fixed"})
            check("assign_supports", r["dof"] == [1] * 6)

            r = await call("add_load_case", {"name": "WIND", "kind": "Wind"})
            check("add_load_case", "WIND" in r["cases"])

            r = await call("add_nodal_loads", {"node_tags": [n2], "case": "DL",
                                               "values": [0, 0, 10, 0, 0, 0]})
            check("add_nodal_loads", r["nodes"] == [n2])

            r = await call("check_model")
            check("check_model ok", r["ok"] is True, f"({r['errors']})")

            print("== analysis ==")
            r = await call("run_static", {"scenario": "DL"})
            check("run_static max disp", abs(r["max_disp_mm"] - 0.197531) < 1e-4,
                  f"({r['max_disp_mm']:.6f} mm)")

            r = await call("get_static_results", {"node_tags": [n2]})
            disp = r["displacements"][str(n2)]
            check("get_static_results uz", abs(disp[2] - 0.197531) < 1e-4,
                  f"(uz={disp[2]:.6f})")

            r = await call("get_static_results", {"element_tags": [e1],
                                                  "include_forces": True})
            forces = r["element_forces"][str(e1)]
            check("element force My", abs(abs(forces[4]) - 40000) < 1,
                  f"(My={forces[4]:.1f})")

            r = await call("add_load_combination",
                           {"name": "1.4DL", "factors": {"DL": 1.4}})
            check("add_load_combination", "1.4DL" in r["combinations"])
            r = await call("run_static", {"scenario": "1.4DL"})
            check("combination run", abs(r["max_disp_mm"] - 1.4 * 0.197531) < 1e-4,
                  f"({r['max_disp_mm']:.6f} mm)")

            r = await call("run_modal", {"n_modes": 3})
            check("run_modal", len(r["modes"]) == 3 and r["modes"][0]["period"] > 0,
                  f"(T1={r['modes'][0]['period']:.5f} s)")
            r = await call("get_mode_shape", {"mode": 1})
            check("get_mode_shape", str(n2) in r)

            print("== replication ==")
            r = await call("copy_nodes", {"tags": [n1, n2], "delta": [0, 6000, 0],
                                          "count": 1})
            check("copy_nodes", len(r["nodes"]) == 2 and len(r["elements"]) == 1,
                  f"({len(r['nodes'])} nodes, {len(r['elements'])} elements)")
            r = await call("mirror_nodes", {"tags": [n1, n2], "plane": "YZ",
                                            "copy": True})
            check("mirror_nodes", len(r["nodes"]) == 2, f"({len(r['nodes'])})")
            r = await call("move_nodes", {"tags": [n1], "delta": [0, 0, -500]})
            check("move_nodes", r["delta"] == [0.0, 0.0, -500.0])

            print("== project io ==")
            tmp = os.path.join(os.environ.get("TEMP", "."), "mcp_project.ospj")
            r = await call("project_save", {"path": tmp})
            check("project_save", os.path.exists(tmp), f"({r['path']})")
            r = await call("project_open", {"path": tmp})
            check("project_open", r["nodes"] == 6, f"({r['nodes']} nodes)")

            tcl = os.path.join(os.environ.get("TEMP", "."), "mcp_model.tcl")
            r = await call("export_tcl", {"path": tcl})
            text = open(tcl, encoding="utf-8").read()
            check("export_tcl", "elasticBeamColumn" in text, f"({r['lines']} lines)")

            print("== wizards, hinges and dynamics ==")
            r = await call("generate_frame_2d", {"bays_x": 2, "storeys": 2,
                                                 "replace": True})
            check("generate_frame_2d", r["nodes"] == 9 and r["elements"] == 10,
                  f"({r['nodes']} nodes, {r['elements']} elements)")
            r = await call("generate_frame_3d", {"bays_x": 2, "bays_y": 1,
                                                 "storeys": 1})
            check("generate_frame_3d", r["nodes"] == 12 and r["elements"] == 13,
                  f"({r['nodes']} nodes, {r['elements']} elements)")
            r = await call("generate_truss_2d", {"panels": 4})
            check("generate_truss_2d", r["nodes"] == 10 and r["elements"] == 17,
                  f"({r['nodes']} nodes, {r['elements']} elements)")
            r = await call("generate_truss_3d", {"panels": 3})
            check("generate_truss_3d", r["nodes"] == 16 and r["elements"] == 46,
                  f"({r['nodes']} nodes, {r['elements']} elements)")
            r = await call("generate_bridge", {"spans": 2, "girders": 3,
                                               "span_length": 20000,
                                               "cross_spacing": 5000})
            check("generate_bridge", r["nodes"] == 27 and r["elements"] == 42,
                  f"({r['nodes']} nodes, {r['elements']} elements)")

            r = await call("generate_frame_2d", {"bays_x": 2, "storeys": 2,
                                                 "replace": True})
            materials = await call("list_hinge_materials")
            check("list_hinge_materials", len(materials) >= 10)
            r = await call("add_hinge_definition",
                           {"name": "Steel hinge", "material": "Steel01",
                            "params": {"fy": 0.235}})
            hinge = r["tag"]
            check("add_hinge_definition", r["material"] == "Steel01")
            r = await call("assign_hinges", {"element_tags": [1, 2], "hinge": hinge})
            check("assign_hinges", r["elements"] == [1, 2])
            r = await call("list_hinge_assignments")
            check("list_hinge_assignments", len(r) == 2)
            r = await call("update_hinge_definition",
                           {"tag": hinge, "name": "H1", "length_ratio": 0.15})
            check("update_hinge_definition", r["length_ratio"] == 0.15)
            r = await call("add_hinge_definition",
                           {"name": "MB hinge", "material": "MomentBackbone",
                            "curve": [[0.005, 50000], [0.05, 60000],
                                      [0.10, 60000]]})
            mb_hinge = r["tag"]
            check("add MomentBackbone hinge", len(r["curve"]) == 3)
            r = await call("moment_curvature",
                           {"section": "rectangular", "B": 300, "H": 500,
                            "cover": 40, "nx": 3, "ny": 3, "db": 20,
                            "dbt": 10, "s": 100, "fc": 30, "fy": 420,
                            "P": 0, "L": 3000, "include_curve": False,
                            "create_hinge": True, "name": "MC hinge",
                            "assign_to": [1]})
            check("moment_curvature peak",
                  r["strong"]["peak_moment_kNm"] > 0,
                  f"({r['strong']['peak_moment_kNm']:.2f} kN m)")
            check("moment_curvature backbone",
                  len(r["strong"]["backbone"]) == 4
                  and len(r["hinge"]["curve"]) == 3)
            check("moment_curvature assigned", r["assigned_elements"] == [1])
            mc_hinge = r["hinge"]["tag"]
            r = await call("live_load",
                           {"spans": [8], "axles": [[100, 0]],
                            "truck_model": "Custom", "load_case": "truck",
                            "E_GPa": 200, "I_m4": 0.005,
                            "elems_per_span": 8, "truck_increment": 0.2,
                            "dla_override": 0.0, "include_curves": False})
            check("live_load moment envelope",
                  abs(r["cases"]["truck"]["moment"]["max"] - 200) < 1e-3,
                  f"({r['cases']['truck']['moment']['max']:.3f} kN m)")
            check("live_load reaction envelope",
                  abs(r["cases"]["truck"]["reactions"][0]["max_kN"] - 100) < 1e-3)
            lane = await call("add_lane",
                              {"name": "Lane A", "start": [0, 0, 0],
                               "end": [8000, 0, 0], "offset": 1500})
            check("add lane", lane.get("tag") == 1 and lane.get("offset") == 1500,
                  f"({lane})")
            lanes = await call("list_lanes")
            check("list lanes", len(lanes) == 1 and lanes[0]["name"] == "Lane A")
            lane = await call("update_lane",
                              {"tag": 1, "offset": 2000, "name": "Lane B"})
            check("update lane", lane.get("offset") == 2000
                  and lane.get("name") == "Lane B")
            r = await call("live_load",
                           {"spans": [8], "axles": [[100, 0]],
                            "truck_model": "Custom", "load_case": "truck",
                            "E_GPa": 200, "I_m4": 0.005,
                            "elems_per_span": 8, "truck_increment": 0.2,
                            "dla_override": 0.0, "include_curves": False,
                            "lane_start": 0, "lane_end": 8, "lane_offset": 2.0})
            check("live_load lane fields",
                  abs(r["lane"]["start_m"]) < 1e-9
                  and abs(r["lane"]["end_m"] - 8) < 1e-9
                  and abs(r["lane"]["offset_m"] - 2) < 1e-9)
            check("live_load lane keeps envelope",
                  abs(r["cases"]["truck"]["moment"]["max"] - 200) < 1e-3)
            r = await call("live_load",
                           {"axles": [[100, 0]], "truck_model": "Custom",
                            "load_case": "truck", "E_GPa": 200,
                            "I_m4": 0.005, "elems_per_span": 8,
                            "truck_increment": 0.2, "dla_override": 0.0,
                            "include_curves": False, "lane_tag": 1,
                            "beam_tags": [1]})
            check("live_load reads lane tag",
                  r["lane"]["name"] == "Lane B"
                  and abs(r["lane"]["offset_m"] - 2.0) < 1e-9
                  and len(r["spans_m"]) == 1 and r["spans_m"][0] > 0,
                  f"({r.get('lane')}, spans={r.get('spans_m')})")
            chain_lane = await call("add_lane_from_elements",
                                    {"name": "Chain Lane", "beam_tags": [1]})
            check("lane from element chain",
                  chain_lane.get("tag") == 2
                  and len(chain_lane.get("points", [])) == 2
                  and chain_lane.get("element_tags") == [1],
                  f"({chain_lane})")
            await call("delete_lane", {"tag": 2})
            await call("delete_lane", {"tag": 1})
            check("delete lane", len(await call("list_lanes")) == 0)
            await call("assign_hinges", {"element_tags": [1], "hinge": hinge})
            await call("delete_hinge_definition", {"tag": mb_hinge})
            await call("delete_hinge_definition", {"tag": mc_hinge})

            await call("add_load_case", {"name": "LAT", "kind": "Wind"})
            nodes = await call("list_nodes")
            top = max(nodes, key=lambda n: n["z"])["tag"]
            await call("add_nodal_loads", {"node_tags": [top], "case": "LAT",
                                           "values": [10, 0, 0, 0, 0, 0]})
            r = await call("run_pushover",
                           {"gravity_case": "DL", "lateral_case": "LAT",
                            "control_node": top, "target_displacement": 20,
                            "steps": 3})
            check("run_pushover", r["steps"] == 3 and r["points"] >= 4,
                  f"({r['points']} points)")
            r = await call("get_pushover_results", {"include_steps": True})
            check("get_pushover_results", len(r["steps"]) >= 3,
                  f"({len(r['steps'])} points)")
            r = await call("get_pushover_step", {"step": -1})
            check("get_pushover_step", "node_displacements" in r)
            check("delete_hinge_definition",
                  (await call("delete_hinge_definition", {"tag": hinge}))["ok"])

            r = await call("configure_time_history",
                           {"source": "sine", "dt": 0.01, "n_steps": 20,
                            "sine_amplitude": 0.1, "sine_period": 1.0})
            check("configure_time_history", r["n_steps"] == 20)
            r = await call("run_time_history")
            check("run_time_history", r["steps"] == 20, f"({r['steps']} steps)")
            r = await call("get_time_history_results", {"step": 5})
            check("get_time_history_results", r["step"] == 5)

            r = await call("configure_response_spectrum",
                           {"periods": [0.0, 0.2, 0.5],
                            "accelerations": [0.4, 0.8, 0.5],
                            "n_modes": 12})
            check("configure_response_spectrum", r["n_modes"] == 12)
            r = await call("run_response_spectrum")
            check("run_response_spectrum", r["modes"] >= 1,
                  f"({r['modes']} modes)")
            r = await call("get_response_spectrum_results", {"include_forces": True})
            check("get_response_spectrum_results", r["peak_disp"] > 0)

            gm_path = os.path.join(os.environ.get("TEMP", "."), "mcp_motion.txt")
            with open(gm_path, "w", encoding="utf-8") as fh:
                for i in range(40):
                    fh.write(f"{i * 0.01:.2f} {0.05 * (1 if i % 2 else -1):.4f}\n")
            r = await call("add_ground_motion", {"path": gm_path,
                                                 "name": "Test motion"})
            gm = r["tag"]
            check("add_ground_motion", r["npts"] == 40 and r["dt"] > 0)
            r = await call("record_response_spectrum",
                           {"tag": gm, "periods": [0.0, 0.2, 0.5]})
            check("record_response_spectrum", len(r["accelerations"]) == 3)
            check("delete_ground_motion",
                  (await call("delete_ground_motion", {"tag": gm}))["ok"])

            r = await call("import_tcl", {"path": tcl})
            check("import_tcl", r["nodes"] == 6, f"({r['nodes']} nodes)")

            r = await call("add_point_spring",
                           {"node": 2, "dof": 3, "kind": "linear", "k": 10.0,
                            "behavior": "tension"})
            spring = r["tag"]
            check("add_point_spring", r["kind"] == "linear"
                  and r["behavior"] == "tension")
            r = await call("add_constraint",
                           {"kind": "equal_dof", "master": 1,
                            "slaves": [2], "dofs": [1, 2]})
            constraint = r["tag"]
            check("add_constraint", r["kind"] == "equal_dof")
            check("list_springs", len(await call("list_springs")) == 1)
            check("list_constraints", len(await call("list_constraints")) == 1)
            check("delete_point_spring",
                  (await call("delete_point_spring", {"tag": spring}))["ok"])
            check("delete_constraint",
                  (await call("delete_constraint", {"tag": constraint}))["ok"])

            r = await call("gui_status")
            check("gui not connected", r["connected"] is False)

            print("== solid block, hollow dodecagon & CSA S6-19 steel design ==")
            await call("project_new", {"title": "MCP Solid"})
            r = await call("generate_solid_block",
                           {"solid_kind": "brick", "nx": 2, "ny": 1, "nz": 1,
                            "lx": 2000, "ly": 1000, "lz": 1000})
            check("generate_solid_block brick", r["elements"] == 2)
            r = await call("generate_solid_block",
                           {"solid_kind": "tet", "nx": 1, "ny": 1, "nz": 1,
                            "lx": 1000, "ly": 1000, "lz": 1000})
            check("generate_solid_block tet", r["elements"] == 5)
            r = await call("run_static", {"scenario": "DL"})
            check("solid block static solves", r["ok"] is True)

            await call("project_new", {"title": "MCP S6-19 Pole"})
            r = await call("add_section",
                           {"name": "Dodec 400x9.5", "shape": "HollowDodecagon",
                            "d": 400.0, "t": 9.5})
            dodec_sec = r["tag"]
            check("add_section HollowDodecagon", abs(r["A"] - 11928.29) < 0.2,
                  f"({r['A']:.2f})")
            r = await call("section_properties",
                           {"shape": "HollowDodecagon", "d": 400.0, "t": 9.5})
            check("section_properties HollowDodecagon",
                  abs(r["A_mm2"] - 11928.29) < 0.2)

            r = await call("add_nodes",
                           {"points": [[0, 0, 0], [0, 0, 2000], [0, 0, 4000]]})
            pn1, pn2, pn3 = r["nodes"]
            await call("assign_supports", {"tags": [pn1], "preset": "fixed"})
            r = await call("add_elements",
                           {"kind": "beam", "node_tags": [pn1, pn2, pn3],
                            "material": 1, "section": dodec_sec,
                            "vecxz": [1, 0, 0]})
            check("pole elements", len(r["elements"]) == 2)
            await call("add_load_case", {"name": "W00N", "kind": "Wind"})
            await call("add_load_case", {"name": "W00T", "kind": "Wind"})
            await call("add_nodal_loads",
                       {"node_tags": [pn3], "case": "DL",
                        "values": [0, 0, -50, 0, 0, 0]})
            await call("add_nodal_loads",
                       {"node_tags": [pn3], "case": "W00N",
                        "values": [25, 0, 0, 0, 0, 0]})
            await call("add_nodal_loads",
                       {"node_tags": [pn3], "case": "W00T",
                        "values": [0, 12, 0, 0, 0, 0]})

            r = await call("generate_s6_19_combos")
            check("generate_s6_19_combos",
                  r["added"] == 24 and len(r["uls_combos"]) == 16,
                  f"(added={r['added']})")
            r = await call("run_steel_design_s6_19", {"fy_mpa": 300.0})
            check("run_steel_design_s6_19",
                  r["checked_elements"] == 2 and 0.25 < r["max_dc"] < 0.45,
                  f"(max_dc={r['max_dc']:.3f})")
            r = await call("get_steel_design_results")
            check("get_steel_design_results table", len(r["rows"]) == 2)
            r = await call("get_steel_design_results",
                           {"element_tag": 1, "include_html": True})
            check("get_steel_design_results report",
                  "CSA S6-19" in r.get("html_report", "")
                  and abs(r["L_bay_mm"] - 4000.0) < 1e-6
                  and r["section"]["section_class"] == "Class 2")

            print("== shell meshing, solid meshing & line intersection via MCP ==")
            await call("project_new", {"title": "MCP Meshing"})
            r = await call("mesh_shell",
                           {"method": "block2d", "shell_type": "ShellDKGQ",
                            "plane": "xy", "width": 2000.0, "height": 2000.0,
                            "nx": 2, "ny": 2, "thickness": 200.0})
            check("mesh_shell block2d ShellDKGQ",
                  r["ok"] is True and len(r["created_elements"]) == 4)
            r = await call("mesh_shell",
                           {"method": "mesh_tri", "shell_type": "ShellDKGT",
                            "plane": "xz", "origin": [0, 3000, 0],
                            "width": 2000.0, "height": 2000.0,
                            "mesh_size": 1000.0, "thickness": 200.0})
            check("mesh_shell mesh_tri ShellDKGT",
                  r["ok"] is True and len(r["created_elements"]) >= 8)

            await call("project_new", {"title": "MCP Solid Mesh"})
            r = await call("mesh_solid",
                           {"method": "block3d", "solid_kind": "bbar_brick",
                            "lx": 2000.0, "ly": 1000.0, "lz": 1000.0,
                            "nx": 2, "ny": 1, "nz": 1})
            check("mesh_solid block3d bbar_brick",
                  r["ok"] is True and len(r["created_elements"]) == 2)
            r = await call("mesh_solid",
                           {"tags": [r["created_elements"][0]],
                            "method": "tet_freudenthal6",
                            "nx": 1, "ny": 1, "nz": 1})
            check("mesh_solid selected brick -> 6 tets",
                  r["ok"] is True and len(r["created_elements"]) == 6)

            await call("project_new", {"title": "MCP Intersect"})
            rn = await call("add_nodes",
                            {"points": [[0, 0, 0], [2000, 2000, 0],
                                        [0, 2000, 0], [2000, 0, 0],
                                        [1000, 0, 0]]})
            n1, n2, n3, n4, n5 = rn["nodes"]
            re1 = await call("add_elements", {"kind": "beam", "node_tags": [n1, n2]})
            re2 = await call("add_elements", {"kind": "beam", "node_tags": [n3, n4]})
            ri = await call("intersect_elements",
                            {"tags": [re1["elements"][0], re2["elements"][0]]})
            check("intersect_elements crossing beams",
                  ri["ok"] is True and len(ri["created_nodes"]) == 1
                  and len(ri["created_elements"]) == 4)
            re_split = await call("add_elements",
                                  {"kind": "beam", "node_tags": [n1, n4],
                                   "intersect_nodes": True})
            check("add_elements intersect_nodes splits at intermediate node",
                  len(re_split["elements"]) == 2)

            print("== material templates & standard catalog sections via MCP ==")
            r_rb = await call("add_material", {"name": "Rebar 400W", "category": "Rebar"})
            check("add_material Rebar template",
                  r_rb["ok"] is True and r_rb["category"] == "Rebar" and r_rb["G"] > 70.0)
            r_cu = await call("add_material", {"name": "Custom Mat", "category": "Custom"})
            check("add_material Custom template",
                  r_cu["ok"] is True and r_cu["category"] == "Custom")
            r_al = await call("add_material",
                              {"name": "Al 6082", "category": "Aluminum",
                               "alloy": "6082-T6 (Extrusion)"})
            check("add_material Aluminum alloy preset",
                  r_al["ok"] is True and r_al["category"] == "Aluminum")
            r_std = await call("add_section",
                               {"name": "W310x39", "catalog": "CISC",
                                "designation": "W310x39"})
            check("add_section standard CISC W310x39",
                  r_std["ok"] is True and r_std["catalog"] == "CISC"
                  and r_std["designation"] == "W310x39"
                  and abs(r_std["A"] - 4940.0) < 1e-3)

            print("== moving load 3D, vehicles & renumbering via MCP ==")
            await call("project_new", {"title": "MCP Moving Load 3D"})
            vehs0 = await call("list_vehicles")
            check("list_vehicles starts empty on new project", len(vehs0) == 0)
            rv_cl = await call("add_vehicle", {"name": "CL-625", "model": "CL-625"})
            rv = await call("add_vehicle", {
                "name": "Permit 2-Axle", "model": "Custom",
                "axles": [[100.0, 5.0], [100.0, 0.0]], "wheel_gauge": 2000.0,
            })
            vehs = await call("list_vehicles")
            check("add_vehicle CL-625 and custom",
                  rv_cl["ok"] is True and rv["ok"] is True
                  and rv["wheel_gauge"] == 2000.0 and len(vehs) == 2)
            r_cl800 = await call("live_load", {
                "spans": [20.0], "truck_model": "CL-800",
                "load_case": "truck", "dla_override": 0.25,
                "wood_dla_reduction": True, "direction_mode": "forward",
                "include_curves": False,
            })
            check("live_load CL-800 + wood DLA reduction",
                  r_cl800["truck_model"] == "CL-800"
                  and r_cl800["cases"]["truck"]["moment"]["max"] > 1000.0)

            # Build 2-girder crest bridge for 3D moving load + renumbering
            rn_b = await call("add_nodes", {"points": [
                [0, 0, 0], [5000, 0, 300], [10000, 0, 0],
                [0, 3000, 0], [5000, 3000, 300], [10000, 3000, 0],
            ]})
            b_nodes = rn_b["nodes"]
            await call("assign_supports", {"tags": [b_nodes[0], b_nodes[3]],
                                           "dofs": [True, True, True, False, False, False]})
            await call("assign_supports", {"tags": [b_nodes[2], b_nodes[5]],
                                           "dofs": [False, True, True, False, False, False]})
            re_g1 = await call("add_elements", {"kind": "beam", "node_tags": [b_nodes[1], b_nodes[2]]})
            re_g2 = await call("add_elements", {"kind": "beam", "node_tags": [b_nodes[0], b_nodes[1]]})
            re_g3 = await call("add_elements", {"kind": "beam", "node_tags": [b_nodes[3], b_nodes[4]]})
            re_g4 = await call("add_elements", {"kind": "beam", "node_tags": [b_nodes[4], b_nodes[5]]})
            re_cb = await call("add_elements", {"kind": "beam", "node_tags": [b_nodes[1], b_nodes[4]]})
            r_ren = await call("renumber_elements", {
                "element_tags": [re_g1["elements"][0], re_g2["elements"][0], re_cb["elements"][0]],
                "mode": "path", "start_tag": 10, "step": 1, "direction_axis": "+X",
            })
            check("renumber_elements path mode sorts collinear girder",
                  r_ren["ok"] is True and r_ren["count"] == 2)
            r_ln3 = await call("add_lane_from_elements", {
                "name": "Deck Lane 1", "beam_tags": [10, 11],
                "offset": 1500.0, "width": 3000.0, "wheel_spacing": 1800.0,
                "direction_mode": "both", "distribution_mode": "auto",
            })
            check("add_lane_from_elements 3D fields",
                  r_ln3["ok"] is True and r_ln3["width"] == 3000.0
                  and r_ln3["distribution_mode"] == "auto")
            r_ml3 = await call("run_moving_load_3d", {
                "name": "MCP_3D_LL", "vehicle_tag": 1,
                "lane_tags": [r_ln3["tag"]], "load_mode": "envelope",
                "sweep_increment": 0.5,
                "export_governing_component": "My",
            })
            check("run_moving_load_3d solves vertical-curve grillage & exports static case",
                  r_ml3["ok"] is True and len(r_ml3["top_My_kNmm"]) >= 4
                  and r_ml3["exported_static_case"] is not None)
            r_st_gov = await call("run_static", {"scenario": r_ml3["exported_static_case"]})
            check("exported governing moving-load static case runs in OpenSees",
                  r_st_gov["max_disp_mm"] > 0.0)

            print()
            if FAILS:
                print("FAILURES:", FAILS)
                raise SystemExit(1)
            print(f"ALL MCP TESTS PASSED ({len(names)} tools)")


asyncio.run(main())
