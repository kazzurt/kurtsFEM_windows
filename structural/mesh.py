"""Create a quadratic tetrahedral mesh and a region index from user-provided STEP solids."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path


def mesh_step(source: Path, output: Path, size_mm: float) -> dict:
    if source.suffix.lower() not in {".stp", ".step"} or not source.is_file():
        raise ValueError("Expected an existing STEP file")
    if not math.isfinite(size_mm) or size_mm <= 0:
        raise ValueError("Mesh size must be finite and positive")
    import gmsh
    import numpy as np

    output.mkdir(parents=True, exist_ok=False)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    gmsh.initialize([], readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setNumber("General.NumThreads", 2)
        gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
        model = gmsh.model
        model.add("mesh")
        try:
            model.occ.importShapes(str(source.resolve()))
        except Exception as exc:
            raise ValueError(f"Could not import this STEP file: {exc}") from exc
        model.occ.synchronize()
        solids = model.getEntities(3)
        if not solids:
            raise ValueError("STEP file contains no solid volumes")
        groups = {}
        for dim, tag in solids:
            name = f"SOLID_{tag}"
            model.addPhysicalGroup(dim, [tag], name=name)
            groups[name] = {"bounds_mm": list(model.getBoundingBox(dim, tag))}
        gmsh.option.setNumber("Mesh.MeshSizeMax", size_mm)
        gmsh.option.setNumber("Mesh.ElementOrder", 2)
        try:
            model.mesh.generate(3)
        except Exception as exc:
            raise ValueError(f"Volume mesh generation failed: {exc}") from exc
        element_count = 0
        for dim, tag in solids:
            types, ids, _ = model.mesh.getElements(dim, tag)
            if list(types) != [11] or not len(ids[0]):
                raise ValueError(f"Volume {tag} did not yield a complete ten-node tetrahedral mesh")
            quality = model.mesh.getElementQualities(ids[0], "minDetJac")
            if not np.isfinite(quality).all() or np.min(quality) <= 0:
                raise ValueError(f"Nonpositive or nonfinite Jacobian in volume {tag}")
            count = len(ids[0])
            groups[f"SOLID_{tag}"].update(elements=count, min_det_jac_mm3=float(np.min(quality)))
            element_count += count
        # Only volumes are physical groups, so the deck has no artificial shell skin.
        mesh_file = output / "mesh.inp"
        gmsh.write(str(mesh_file.resolve()))
        # Gmsh puts the absolute output path in the heading. Keep decks portable.
        deck = mesh_file.read_bytes().splitlines()
        if len(deck) < 3 or deck[0].strip().upper() != b"*HEADING":
            raise ValueError("Unexpected Gmsh input deck header")
        deck[1] = b"Quadratic tetrahedral mesh, coordinates in mm"
        mesh_file.write_bytes(b"\n".join(deck) + b"\n")
        report = {"input_sha256": digest, "gmsh": gmsh.__version__, "size_mm": size_mm,
                  "mesh_sha256": hashlib.sha256(mesh_file.read_bytes()).hexdigest(),
                  "elements": element_count, "volumes": groups,
                  "scope": "Mesh only. Verify dimensions, quality, interfaces, loading and constraints before solving."}
        (output / "mesh.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        return report
    finally:
        gmsh.finalize()
