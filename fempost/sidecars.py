"""Optional run metadata and mesh labels. Native files remain authoritative."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np


def load_json(path: Path | None) -> dict | None:
    if path is None or not Path(path).is_file():
        return None
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def load_npz(path: Path | None) -> dict[str, np.ndarray] | None:
    if path is None or not Path(path).is_file():
        return None
    try:
        with np.load(path, allow_pickle=False) as data:
            return {key: data[key] for key in data.files}
    except (OSError, ValueError):
        return None


def points_match(a: np.ndarray | None, b: np.ndarray | None, tolerance: float = 2e-3) -> bool:
    """True when two point arrays describe the same nodes in the same order (FRD is rounded)."""
    if a is None or b is None or a.shape != b.shape or a.size == 0:
        return False
    return bool(np.max(np.abs(np.asarray(a, dtype=float) - np.asarray(b, dtype=float))) <= tolerance)


def run_json_summary(run: dict | None) -> dict:
    if not run:
        return {}
    keys = ("status", "returncode", "elapsed_s", "expected_steps", "completed_steps", "solver_version", "threads",
            "accepted", "peak_rss_bytes", "recorded_utc", "units", "errors", "warnings", "critical_warnings",
            "execution", "source_revision", "job_id")
    return {k: run[k] for k in keys if k in run}


def custom_model_summary(model: dict | None) -> dict:
    if not model:
        return {}
    out = {k: model[k] for k in ("tag", "level", "mesh_sha256", "input_sha256", "body_names", "fix", "material_E_MPa",
                                  "preload_N", "contact_note", "applied_force_N", "applied_moment_Nmm") if k in model}
    pairs = []
    for entry in model.get("pairs", []):
        if isinstance(entry, (list, tuple)) and len(entry) >= 3:
            pairs.append({"slave": entry[0], "master": entry[1], "type": entry[2],
                          "label": entry[3] if len(entry) > 3 else ""})
    out["pairs"] = pairs
    out["load"] = model.get("load")
    out["loadparts"] = model.get("loadparts")
    return out


def custom_results_summary(results: dict | None) -> dict:
    if not results:
        return {}
    out = {k: results[k] for k in ("tag", "force_residual_N", "moment_residual_Nmm", "max_displacement_mm",
                                    "frd_complete", "hashes") if k in results}
    regions = results.get("regions")
    if isinstance(regions, dict):
        out["regions"] = {name: {k: v for k, v in values.items() if k != "elements"} for name, values in regions.items()
                          if isinstance(values, dict)}
    interfaces = results.get("interfaces")
    if isinstance(interfaces, list):
        out["interfaces"] = interfaces
    out["body_balance"] = results.get("body_balance")
    return out


def kurtsfem_results_summary(report: dict | None) -> dict:
    if not report:
        return {}
    out = {k: report[k] for k in ("schema_version", "solver_status", "diagnostic_only", "accepted", "source_run",
                                   "comparison_classification", "limitations", "metrics", "reader_errors",
                                   "critical_solver_warnings") if k in report}
    assessment = report.get("assessment") or report.get("acceptance") or {}
    out["assessment"] = {k: assessment[k] for k in ("status", "solver_status", "design_adequacy", "scope") if k in assessment}
    out["gates"] = assessment.get("gates", [])
    stages = {}
    for name, stage in (report.get("stages") or {}).items():
        if not isinstance(stage, dict):
            continue
        components = {}
        for component, values in (stage.get("components") or {}).items():
            if isinstance(values, dict):
                components[component] = {k: values.get(k) for k in ("vtu", "status", "max_displacement_mm",
                                                                      "raw_nodal_peak_von_mises_MPa", "stress_location")}
        stages[name] = {"time": stage.get("time"), "equilibrium": stage.get("equilibrium"),
                        "contact_status": (stage.get("contact") or {}).get("status"), "components": components}
    out["stages"] = stages
    return out


def kurtsfem_assembly_summary(assembly: dict | None) -> dict:
    if not assembly:
        return {}
    out = {k: assembly[k] for k in ("project_fingerprint", "coordinate_frame", "pretension", "contact_pairs",
                                     "pretension_formulation", "stages", "expected_step_times",
                                     "field_history", "rigid_bodies") if k in assembly}
    load = assembly.get("load")
    if isinstance(load, dict):
        out["load"] = {k: load.get(k) for k in ("area_mm2", "centroid_mm", "requested_resultant_n",
                                                "integrated_resultant_n", "integrated_moment_nmm", "moment_origin_mm",
                                                "integration")}
    out["applied_nodal_force_count"] = len(assembly.get("applied_nodal_forces") or {})
    out["final_artificial_supports"] = assembly.get("final_artificial_supports")
    return out


def mesh_json_summary(mesh_json: dict | None) -> dict:
    if not mesh_json:
        return {}
    return {k: mesh_json[k] for k in ("level", "nodes", "tet10", "body_names", "minDetJac_mm3", "elapsed_s",
                                      "sizes_mm", "surface_counts", "gmsh_version", "mesh_sha256") if k in mesh_json}
