"""Synthetic preparation, policy and viewer checks. No solver process is launched."""
import json
from pathlib import Path

import gmsh  # Load the CAD kernel before any visualization libraries on Windows.
import numpy as np
import pytest

from structural.acceptance import assess_retained_report
from structural.cli import main, stage_input
from structural.execution import ExecutionPolicyError, require_compute_host
from structural.mesh import mesh_step
from structural.solver_history import parse_sta
from fempost.fields import principal, von_mises6


@pytest.mark.parametrize("case", ["tension", "bending", "contact"])
def test_decks_are_standalone_and_never_overwritten(tmp_path, case):
    deck = tmp_path / "input file.inp"
    assert main(["example", case, str(deck)]) == 0
    before = deck.read_bytes()
    assert main(["example", case, str(deck)]) != 0
    run = tmp_path / "run"
    staged = stage_input(deck, run)
    assert staged.read_bytes() == before == deck.read_bytes()
    with pytest.raises(FileExistsError):
        stage_input(deck, run)


def test_missing_policy_stops_before_staging(tmp_path, monkeypatch):
    monkeypatch.setenv("KURTSFEM_EXECUTION_POLICY", str(tmp_path / "missing"))
    output = tmp_path / "run"
    assert main(["solve", str(tmp_path / "absent.inp"), "--output", str(output)]) == 2
    assert not output.exists()


def test_wrong_host_refused(tmp_path, monkeypatch):
    policy = tmp_path / "local.json"
    policy.write_text(json.dumps({"allowed_host": "unauthorized.invalid"}))
    monkeypatch.setenv("KURTSFEM_EXECUTION_POLICY", str(policy))
    with pytest.raises(ExecutionPolicyError):
        require_compute_host()


def test_refuse_external_include(tmp_path):
    deck = tmp_path / "part.inp"
    deck.write_text("*include,input=nodes.inc\n*STEP\n*STATIC\n*END STEP\n")
    with pytest.raises(ValueError, match="self-contained"):
        stage_input(deck, tmp_path / "fresh")


def test_mesh_is_volume_only_and_retains_source(tmp_path):
    step = tmp_path / "box.step"
    gmsh.initialize([], readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("box")
        gmsh.model.occ.addBox(0, 0, 0, 12, 6, 5)
        gmsh.model.occ.synchronize()
        gmsh.write(str(step))
    finally:
        gmsh.finalize()
    original = step.read_bytes()
    directory = tmp_path / "volume"
    report = mesh_step(step, directory, 3.0)
    assert report["elements"] > 0 and report["volumes"]["SOLID_1"]["min_det_jac_mm3"] > 0
    assert np.allclose(report["volumes"]["SOLID_1"]["bounds_mm"], [0, 0, 0, 12, 6, 5], atol=1e-5)
    text = (directory / "mesh.inp").read_text()
    assert str(tmp_path) not in text
    assert "C3D10" in text and "SOLID_1" in text and "*STEP" not in text
    assert step.read_bytes() == original


def test_final_unconverged_attempt_retained(tmp_path):
    status = tmp_path / "example.sta"
    status.write_text("1 1 1 3 0.5 0.5 0.5\n1 2 1U 7 1 1 0.5\n")
    assert [r["converged"] for r in parse_sta(status)] == [True, False]


def test_external_claim_never_self_certifies(tmp_path):
    path = tmp_path / "assessment.json"
    path.write_text(json.dumps({"accepted": True}))
    assert not assess_retained_report(path)["accepted"]


def test_stress_invariants():
    stress = np.array([[10., 0., 0., 0., 0., 0.], [0., 0., 0., 4., 0., 0.]])
    np.testing.assert_allclose(principal(stress), [[0, 0, 10], [-4, 0, 4]])
    np.testing.assert_allclose(von_mises6(stress), [10., np.sqrt(48.)])
