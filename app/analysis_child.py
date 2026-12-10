"""Headless analysis child process.

Usage (source tree):
    python -m app.analysis_child job.json result.json
Frozen executable:
    OpenSeesStudio.exe --analysis-child job.json result.json

The child writes JSON progress lines to stdout and the result dataclass as
JSON to ``result.json``.  A non-zero exit code means the run failed; stderr
carries the traceback.
"""

from __future__ import annotations

import dataclasses
import json
import sys
import traceback
from pathlib import Path

from . import live_load, opsgen
from .model import Project


def _emit(event: str, **payload) -> None:
    print(json.dumps({"type": event, **payload}), flush=True)


def _progress(step: int, total: int) -> None:
    _emit("progress", step=int(step), total=int(total))


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 2:
        print("analysis_child: expected job.json and result.json", file=sys.stderr)
        return 2
    job_path, result_path = Path(args[0]), Path(args[1])
    try:
        job = json.loads(job_path.read_text(encoding="utf-8"))
        project = Project.from_dict(job["project"])
        kind = str(job["kind"])
        config = dict(job.get("config") or {})
        _emit("started", kind=kind)

        if kind == "static":
            results = opsgen.run_static(project, str(config["scenario"]))
            _progress(1, 1)
        elif kind == "modal":
            results = opsgen.run_modal(project, int(config.get("nmodes", 6)))
            _progress(1, 1)
        elif kind == "pushover":
            results = opsgen.run_pushover(project, config, progress=_progress)
        elif kind == "time_history":
            results = opsgen.run_time_history(project, config,
                                              progress=_progress)
        elif kind == "response_spectrum":
            results = opsgen.run_response_spectrum(project, config,
                                                   progress=_progress)
        elif kind == "moving_load":
            case_name = str(config.get("case_name") or "")
            case = project.live_load_cases.get(case_name)
            if case is None:
                if project.live_load_cases:
                    case = project.live_load_cases[sorted(project.live_load_cases)[0]]
                else:
                    raise ValueError("No moving load case is defined.")
            solver_mode = str(case.solver_mode or "auto").lower()
            ref_lanes = [project.lanes[t]
                         for sc in case.effective_subcases()
                         for t in sc.lane_tags if t in project.lanes]
            use_1d = (solver_mode == "1d_beam") or (
                solver_mode == "auto" and bool(ref_lanes)
                and all(ln.distribution_mode == "1d_beam" for ln in ref_lanes)
            )
            def _ml_prog(frac: float, _msg: str) -> None:
                _progress(int(max(0.0, min(1.0, frac)) * 100), 100)
            if use_1d:
                sc = case.effective_subcases()[0]
                veh = project.vehicles[sc.vehicle_tag]
                lane = project.lanes[sc.lane_tags[0]]
                tags = list(lane.element_tags) or [
                    t for t, e in project.elements.items() if e.kind == "beam"
                ]
                chain = live_load.beam_chain_from_project(project, tags)
                if chain is None:
                    raise ValueError("No continuous beam chain with supports found for 1D mode.")
                spans, e_pa, i_m4, _note = chain
                geom = live_load.chain_geometry(project, tags)
                axles = [live_load.Axle(a, s) for a, s in veh.axles]
                cfg = live_load.LiveLoadConfig(
                    E=e_pa, I=i_m4, elems_per_span=20,
                    truck_increment=max(0.05, case.sweep_increment),
                    load_case=case.load_mode,
                    dla_override=case.dla_override,
                    dla_multiplier=case.dla_multiplier,
                    lane_udl=veh.lane_udl,
                    truck_model=veh.model,
                    bcl_subdivision=veh.bcl_subdivision,
                    lane_name=lane.name,
                    lane_start=0.0,
                    lane_end=lane.length / 1000.0,
                    lane_offset=lane.offset / 1000.0,
                    direction_mode=lane.direction_mode,
                    wood_dla_reduction=case.wood_dla_reduction,
                    lane_truck_factor=veh.lane_truck_factor,
                )
                res_1d = live_load.analyze(spans, axles, cfg, progress=_ml_prog)
                payload = {
                    "kind": kind,
                    "result": {
                        "mode": "1d",
                        "case_name": case.name,
                        "results": dataclasses.asdict(res_1d),
                        "geometry": geom,
                    },
                }
                result_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
                _emit("done", kind=kind)
                return 0
            res_3d = live_load.analyze_3d_moving_load(project, case, progress=_ml_prog)
            raw_3d = dataclasses.asdict(res_3d)
            raw_3d["governing"] = [
                [int(k[0]), str(k[1]), str(k[2]), v]
                for k, v in res_3d.governing.items()
            ]
            payload = {"kind": kind, "result": {"mode": "3d", **raw_3d}}
            result_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            _emit("done", kind=kind)
            return 0
        else:
            raise ValueError(f"Unknown analysis kind: {kind}")

        payload = {"kind": kind, "result": dataclasses.asdict(results)}
        result_path.write_text(json.dumps(payload, indent=2),
                               encoding="utf-8")
        _emit("done", kind=kind)
        return 0
    except Exception as exc:
        _emit("error", message=str(exc))
        traceback.print_exc()
        try:
            result_path.write_text(
                json.dumps({"error": str(exc)}, indent=2), encoding="utf-8")
        except OSError:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
