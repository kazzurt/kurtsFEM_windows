"""Prepare a mesh, write an analytical example or solve a user-defined static deck."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import sys

from .backends.calculix import CalculixRunner
from .execution import require_compute_host


def stage_input(source: Path, output: Path) -> Path:
    """Keep the original input intact and reserve a fresh directory for this run."""
    if source.suffix.lower() != ".inp":
        raise ValueError("Expected a self-contained CalculiX .inp file")
    data = source.read_bytes()
    text = data.decode("utf-8")
    if re.search(r"(?im)^\s*\*INCLUDE\b", text):
        raise ValueError("Provide a self-contained deck with includes expanded")
    steps = len(re.findall(r"(?im)^\*STEP(?:\s|,|$)", text))
    if not steps or steps != len(re.findall(r"(?im)^\*STATIC(?:\s|,|$)", text)):
        raise ValueError("Expected one *STATIC procedure per *STEP, with keywords starting in column one")
    output.mkdir(parents=True, exist_ok=False)
    staged = output / "model.inp"
    staged.write_bytes(data)
    return staged


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m structural", description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    example = commands.add_parser("example", help="write a new self-contained example deck")
    example.add_argument("case", choices=["tension", "bending", "contact"])
    example.add_argument("destination", type=Path)
    mesh = commands.add_parser("mesh", help="mesh solid STEP geometry without assigning loads or materials")
    mesh.add_argument("geometry", type=Path)
    mesh.add_argument("--size-mm", type=float, required=True, help="target maximum edge length")
    mesh.add_argument("--output", type=Path, required=True, help="new output directory")
    solve = commands.add_parser("solve", help="run a self-contained static .inp in a new directory")
    solve.add_argument("deck", type=Path)
    solve.add_argument("--output", type=Path, required=True)
    solve.add_argument("--threads", type=int, default=2)
    solve.add_argument("--timeout", type=float, default=600, help="timeout in seconds")
    solve.add_argument("--step-times", type=float, nargs="+", help="one duration per step, default 1 each")
    args = parser.parse_args(argv)
    try:
        if args.action == "example":
            from .fixtures import tension_deck, bending_deck, contact_deck
            if args.destination.suffix.lower() != ".inp":
                raise ValueError("Use an .inp destination")
            deck, targets = {"tension": tension_deck, "bending": bending_deck,
                             "contact": contact_deck}[args.case]()
            with args.destination.open("x", encoding="ascii") as stream:
                stream.write(deck)
            print(json.dumps({"deck": str(args.destination.resolve()), "targets": targets}, indent=2))
        elif args.action == "mesh":
            from .mesh import mesh_step
            print(json.dumps(mesh_step(args.geometry, args.output, args.size_mm), indent=2))
        else:
            require_compute_host()
            if not math.isfinite(args.timeout) or args.timeout <= 0:
                raise ValueError("Provide a positive timeout")
            runner = CalculixRunner(threads=args.threads)
            deck = stage_input(args.deck, args.output)
            result = runner.run(deck, expected_step_times=args.step_times, timeout_s=args.timeout)
            print(json.dumps({"status": result.status, "errors": result.errors,
                              "warnings": result.warnings, "completed_steps": result.completed_steps,
                              "record": str(deck.with_suffix(".run.json").resolve())}, indent=2))
            return 0 if result.completed else 1
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
