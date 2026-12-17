"""Heuristic field and hot-spot indicators for tetrahedral meshes. Scores do not establish accuracy."""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .dat import DatReader
from .fields import stress6
from .frd import CACHE_DIR, FRD_TYPE_NAMES, SOLID_TYPES

VERSION = 3                     # bump when the calculation changes: old cache files are then ignored
SLOPE = 2.0                     # score points lost per percent of combined error (50 % error reads 0)
STRESS_ERROR_FACTOR = 1.4       # heuristic scaling, no error bound
HOT_FRACTION = 0.01             # hot spots: the most stressed share of the volume
POOR_SCALED_JACOBIAN = 0.2      # corner scaled Jacobian below this counts as a poorly shaped element
SINGLE_MESH_CAP = 90            # no mesh-refinement partner: one mesh cannot show convergence
NO_SOLVER_RECORD_CAP = 70       # no .sta/.cvg/log beside the results: convergence is unknown
FAILED_ACCEPTANCE_CAP = 50      # the run's own acceptance report has failed gates
MIN_COVERAGE = 0.99             # share of the stress-carrying solid elements the estimate must cover
LIGHTLY_LOADED = 0.25           # a body whose mean von Mises is below this share of the model's is flagged
MAP_STRESS_FLOOR = 0.10         # error map: percent of the local stress, or of this share of the hot-spot threshold if larger
TET10 = 6                       # FRD element type code of C3D10
TRUST_BANDS = ((90, "low diagnostic indicator"), (80, "moderate diagnostic indicator"),
               (60, "check stress recovery and mesh resolution"), (0, "review this mesh and the solver logs"))
BASIS = "Heuristic based on stress variation, element quality and equilibrium. Confirm convergence separately."

# Node order: 4 corners, then mid-side nodes of edges (0,1) (1,2) (2,0) (0,3) (1,3) (2,3).
# Integration point k (1-based, as numbered in the DAT) has barycentric coordinates _L[k - 1]; weight 1/24.
_EDGES = ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3))
_A, _B = 0.585410196624968, 0.138196601125011
_L = np.array([[_A, _B, _B, _B], [_B, _A, _B, _B], [_B, _B, _A, _B], [_B, _B, _B, _A]])
_DL = np.array([[-1.0, -1.0, -1.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
SHAPE = np.array([np.r_[l * (2 * l - 1), [4 * l[i] * l[j] for i, j in _EDGES]] for l in _L])                     # (4 points, 10 nodes)
SHAPE_GRADIENT = np.array([np.vstack(((4 * l - 1)[:, None] * _DL, [4 * (l[i] * _DL[j] + l[j] * _DL[i]) for i, j in _EDGES]))
                           for l in _L])                                                                         # (4, 10, 3)
GAUSS_WEIGHT = 1.0 / 24.0
_TET_FACES = ((0, 1, 2, 4, 5, 6), (0, 1, 3, 4, 8, 7), (1, 2, 3, 5, 9, 8), (0, 2, 3, 6, 9, 7))                    # 3 corners + 3 mid-side nodes


class Unavailable(Exception):
    """The stress error cannot be estimated for this frame; the message says why in plain words."""


# ---- small numerics ----------------------------------------------------------------------------
def frob2(s: np.ndarray) -> np.ndarray:
    """Squared tensor norm of stresses stored as xx yy zz xy xz yz (shear terms count twice)."""
    return np.sum(s[..., :3] ** 2, axis=-1) + 2.0 * np.sum(s[..., 3:] ** 2, axis=-1)


def von_mises(s: np.ndarray) -> np.ndarray:
    return np.sqrt(0.5 * ((s[..., 0] - s[..., 1]) ** 2 + (s[..., 1] - s[..., 2]) ** 2 + (s[..., 2] - s[..., 0]) ** 2)
                   + 3.0 * np.sum(s[..., 3:] ** 2, axis=-1))


def tet_scaled_jacobian(points: np.ndarray, corners: np.ndarray) -> np.ndarray:
    """Scaled Jacobian of straight-sided tetrahedra from their corner nodes (VTK/Verdict definition).

    1 for a regular tetrahedron, 0.707 for the right-angled corner tetrahedron, 0 for a flat one,
    negative for an inverted one. Same numbers as ``mesh_stats.quality`` without the VTK filter, so
    it is safe to call from a worker thread.
    """
    p = points[corners]
    s0, s1, s2 = p[:, 1] - p[:, 0], p[:, 2] - p[:, 1], p[:, 0] - p[:, 2]
    s3, s4, s5 = p[:, 3] - p[:, 0], p[:, 3] - p[:, 1], p[:, 3] - p[:, 2]
    jacobian = np.einsum("ei,ei->e", s3, np.cross(s2, s0))
    l0, l1, l2, l3, l4, l5 = (np.einsum("ei,ei->e", s, s) for s in (s0, s1, s2, s3, s4, s5))
    length = np.sqrt(np.max(np.stack([l0 * l2 * l3, l0 * l1 * l4, l1 * l2 * l5, l3 * l4 * l5]), axis=0))
    length = np.maximum(length, np.abs(jacobian))
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(length > 0, np.sqrt(2.0) * jacobian / length, np.nan)


def interpolate_to_points(points: np.ndarray, conn: np.ndarray, nodal: np.ndarray, chunk: int = 20000):
    """C3D10 elements: per element and integration point, the physical weight (mm^3) and the nodal
    field interpolated to that point with the element's quadratic shape functions.

    ``conn`` is (elements, 10) node rows, ``nodal`` is (nodes, k). Returns ``(w (e, 4), values (e, 4, k))``.
    """
    count = len(conn)
    weights = np.empty((count, 4))
    values = np.empty((count, 4, nodal.shape[1]))
    for start in range(0, count, chunk):
        c = conn[start:start + chunk]
        x = points[c]
        v = nodal[c]
        for k in range(4):
            jacobian = np.einsum("eni,nj->eij", x, SHAPE_GRADIENT[k])
            weights[start:start + len(c), k] = np.linalg.det(jacobian) * GAUSS_WEIGHT
            values[start:start + len(c), k] = np.einsum("n,enk->ek", SHAPE[k], v)
    return weights, values


def exterior_nodes(conn: np.ndarray, n_nodes: int) -> np.ndarray | None:
    """Mask of the nodes on a free face of a C3D10 mesh (a face that belongs to one element only).

    ``None`` when the node rows do not fit the packed face key (more than about two million nodes).
    """
    if n_nodes >= 1 << 21 or not len(conn):
        return None
    keys = []
    for face in _TET_FACES:
        corners = np.sort(conn[:, face[:3]], axis=1).astype(np.int64)
        keys.append((corners[:, 0] << 42) | (corners[:, 1] << 21) | corners[:, 2])
    keys = np.concatenate(keys)
    _, inverse, counts = np.unique(keys, return_inverse=True, return_counts=True)
    free = (counts[inverse] == 1).reshape(len(_TET_FACES), len(conn))
    mask = np.zeros(n_nodes, dtype=bool)
    for face, on_surface in zip(_TET_FACES, free):
        mask[conn[on_surface][:, face].ravel()] = True
    return mask


def hot_points(von_mises_star: np.ndarray, weights: np.ndarray, fraction: float = HOT_FRACTION) -> np.ndarray:
    """Indices of the points with the highest von Mises that together make up ``fraction`` of the volume."""
    order = np.argsort(-von_mises_star, kind="stable")
    cumulative = np.cumsum(weights[order])
    count = min(int(np.searchsorted(cumulative, fraction * cumulative[-1])) + 1, len(order))
    return order[:count]


def score_from_error(error_pct: float) -> float:
    """100 minus SLOPE points per percent of combined error, clipped to 0..100."""
    if not np.isfinite(error_pct):
        return 0.0
    return float(min(100.0, max(0.0, 100.0 - SLOPE * error_pct)))


def band_text(score: float) -> str:
    return next(text for limit, text in TRUST_BANDS if score >= limit)


_STOPS = ((163, 45, 45), (239, 159, 39), (59, 109, 17))       # red at 0, amber at 50, green at 100


def chip_colours(score: float | None) -> tuple[str, str]:
    """(background, text) hex colours of a score chip; grey when there is no score."""
    if score is None or not np.isfinite(score):
        return "#8a8f98", "#ffffff"
    t = min(100.0, max(0.0, float(score))) / 50.0
    a, b, f = (_STOPS[0], _STOPS[1], t) if t < 1.0 else (_STOPS[1], _STOPS[2], t - 1.0)
    rgb = [int(round(x + (y - x) * f)) for x, y in zip(a, b)]
    light = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2] > 150
    return "#{:02x}{:02x}{:02x}".format(*rgb), "#412402" if light else "#ffffff"


# ---- result ------------------------------------------------------------------------------------
@dataclass
class ScopeScore:
    key: str                         # "field" or "hot"
    label: str
    stress_difference_pct: float     # measured: smoothed nodal stress against the solver's raw element stress
    stress_error_pct: float          # the estimate: STRESS_ERROR_FACTOR x the measured difference
    poor_mesh_pct: float
    combined_error_pct: float
    raw_score: float                 # 100 - SLOPE * combined error, before gates and caps
    score: int
    volume_mm3: float
    mean_von_mises_mpa: float
    threshold_mpa: float | None = None      # hot spots: the lowest von Mises in the scope


@dataclass
class TrustResult:
    status: str                              # "ok" | "gated" | "unavailable"
    frame_index: int
    frame_label: str
    reason: str = ""                         # why there is no score (status "unavailable")
    scopes: dict[str, ScopeScore] = field(default_factory=dict)
    solve: dict = field(default_factory=dict)
    gates: list[str] = field(default_factory=list)       # failed hard gates: every score is 0
    caps: list[dict] = field(default_factory=list)       # {"limit", "reason", "binding"}
    bodies: list[dict] = field(default_factory=list)
    coverage: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    element_error_pct: np.ndarray | None = None          # per FRD element row; NaN where not evaluated
    map_floor_mpa: float | None = None                   # error map: the smallest stress the percentage is taken of
    elapsed_s: float = 0.0
    cached: bool = False
    version: int = VERSION

    def score(self, key: str) -> int | None:
        if self.status == "gated":
            return 0
        scope = self.scopes.get(key)
        return scope.score if scope is not None else None

    def to_dict(self) -> dict:
        return {"status": self.status, "reason": self.reason, "frame_index": self.frame_index, "frame": self.frame_label,
                "scores": {key: self.score(key) for key in ("field", "hot")},
                "scopes": {key: dict(vars(scope)) for key, scope in self.scopes.items()},
                "solve": self.solve, "gates": list(self.gates), "caps": list(self.caps), "bodies": list(self.bodies),
                "coverage": self.coverage, "notes": list(self.notes), "map_floor_mpa": self.map_floor_mpa,
                "elapsed_s": self.elapsed_s, "cached": self.cached,
                "slope_points_per_percent": SLOPE, "stress_error_factor": STRESS_ERROR_FACTOR, "version": self.version,
                "basis": BASIS}

    def chip_texts(self) -> list[tuple[str, int | None]]:
        """(label, score) of the chips to show: two scores, or one entry without a score."""
        if self.status == "unavailable":
            return [("n/a", None)]
        return [("Field", self.score("field")), ("Hot spots", self.score("hot"))]

    def summary_lines(self) -> list[str]:
        """The breakdown in plain text (tooltip, Trust tab, command line)."""
        lines = [f"Sim Trust Score · {self.frame_label}"]
        if self.status == "unavailable":
            return lines + [f"No score: {self.reason}"] + [f"Note: {note}" for note in self.notes]
        if self.status == "gated":
            lines.append("Field 0 %   Hot spots 0 %")
            lines += [f"Zero because {gate}." for gate in self.gates]
        field_scope, hot_scope = self.scopes.get("field"), self.scopes.get("hot")
        solve = self.solve
        if field_scope is not None and hot_scope is not None:
            if self.status == "ok":
                lines.append(f"Field {field_scope.score} %   Hot spots {hot_scope.score} %")
                held = min(self.caps, key=lambda cap: cap["limit"]) if any(cap.get("binding") for cap in self.caps) else None
                for scope in (field_scope, hot_scope):
                    if held is not None and scope.raw_score > held["limit"]:      # the limit, not the mesh, sets this number
                        lines.append(f"{scope.label}: held at {held['limit']} % (see the limit below); the error estimate alone reads {scope.raw_score:.0f}.")
                    else:
                        lines.append(f"{scope.label}: {band_text(scope.score)}.")
            lines.append("")
            lines.append(f"{'':34s}{'Field':>10s}{'Hot spots':>12s}")
            lines.append(f"{'Stress steps between elements':34s}{field_scope.stress_difference_pct:9.1f}%{hot_scope.stress_difference_pct:11.1f}%")
            lines.append(f"{f'Mesh error (steps x {STRESS_ERROR_FACTOR:g})':34s}{field_scope.stress_error_pct:9.1f}%{hot_scope.stress_error_pct:11.1f}%")
            lines.append(f"{'Solver error':34s}{_small(solve.get('error_pct')):>10s}{_small(solve.get('error_pct')):>12s}")
            lines.append(f"{'Shape error':34s}{field_scope.poor_mesh_pct:9.1f}%{hot_scope.poor_mesh_pct:11.1f}%")
            lines.append(f"{'Combined error':34s}{field_scope.combined_error_pct:9.1f}%{hot_scope.combined_error_pct:11.1f}%")
            lines.append(f"{f'100 - {SLOPE:g} x combined error':34s}{field_scope.raw_score:10.0f}{hot_scope.raw_score:12.0f}")
            lines.append("")
            lines.append(f"Hot spots = the most stressed {100 * HOT_FRACTION:g} % of the volume: von Mises above "
                         f"{hot_scope.threshold_mpa:.0f} MPa, {hot_scope.volume_mm3:.0f} mm3.")
        if solve.get("text"):
            lines.append(f"Solver: {solve['text']}")
        for cap in self.caps:
            lines.append(f"Capped at {cap['limit']} %{'' if cap.get('binding') else ' (not reached)'}: {cap['reason']}.")
        if self.coverage.get("text"):
            lines.append(self.coverage["text"])
        lines += [f"Note: {note}" for note in self.notes]
        lines.append(BASIS)
        return lines


def _small(value) -> str:
    """A percentage for the breakdown: one decimal, and anything under 0.01 % as just that."""
    if value is None:
        return "unknown"
    if value >= 0.05:
        return f"{value:.1f}%"
    return f"{value:.2g}%" if value >= 0.01 else ("<0.01%" if value > 0 else "0%")


# ---- stress error (the expensive, cacheable part) ------------------------------------------------
def stress_error(points: np.ndarray, conn: np.ndarray, nodal_stress: np.ndarray, point_stress: np.ndarray, *,
                 bodies: dict[str, np.ndarray] | None = None) -> dict:
    """Measured stress difference of C3D10 elements: the smoothed nodal stress against the raw element stress.

    ``conn`` (e, 10) node rows, ``nodal_stress`` (nodes, 6), ``point_stress`` (e, 4, 6) raw stress at the
    four integration points in DAT order. ``bodies`` maps a name to element indices into ``conn``.
    Returns the two scopes, the per-body table and the per-element difference percent. These are the
    measurements; ``assemble`` turns them into the error estimate (``STRESS_ERROR_FACTOR``).
    """
    weights, star = interpolate_to_points(points, conn, nodal_stress)
    inverted = int(np.count_nonzero((weights <= 0).any(axis=1)))
    w = weights.ravel()
    difference2 = frob2(star - point_stress).ravel()
    star2 = frob2(star).ravel()
    vm = von_mises(star).ravel()
    total_volume = float(w.sum())
    energy = float(np.sum(w * star2))
    if not total_volume > 0 or not energy > 0:
        raise Unavailable("the stress field of this frame is zero everywhere")
    scaled = tet_scaled_jacobian(points, conn[:, :4])
    poor = np.nan_to_num(scaled, nan=1.0) < POOR_SCALED_JACOBIAN
    poor_points = np.repeat(poor, 4)

    def scope(indices) -> dict:
        ww = w[indices]
        volume = float(ww.sum())
        norm = float(np.sum(ww * star2[indices]))
        return {"stress_difference_pct": 100.0 * float(np.sqrt(np.sum(ww * difference2[indices]) / norm)) if norm > 0 else 0.0,
                "poor_mesh_pct": 100.0 * float(ww[poor_points[indices]].sum()) / volume if volume > 0 else 0.0,
                "volume_mm3": volume, "mean_von_mises_mpa": float(np.sum(ww * vm[indices]) / volume) if volume > 0 else 0.0}

    everything = np.arange(len(w))
    hot = hot_points(vm, w)
    out = {"field": scope(everything), "hot": scope(hot)}
    out["hot"]["threshold_mpa"] = float(vm[hot].min())
    model_mean = out["field"]["mean_von_mises_mpa"]
    table = []
    for name, rows in (bodies or {}).items():
        rows = np.asarray(rows, dtype=np.int64)
        if not rows.size:
            continue
        indices = (rows[:, None] * 4 + np.arange(4)).ravel()
        entry = scope(indices)
        local_hot = indices[hot_points(vm[indices], w[indices])]
        hot_entry = scope(local_hot)
        table.append({"body": name, "elements": int(rows.size), "volume_mm3": entry["volume_mm3"],
                      "mean_von_mises_mpa": entry["mean_von_mises_mpa"], "stress_difference_pct": entry["stress_difference_pct"],
                      "hot_stress_difference_pct": hot_entry["stress_difference_pct"], "hot_threshold_mpa": float(vm[local_hot].min()),
                      "poor_mesh_pct": entry["poor_mesh_pct"],
                      "lightly_loaded": bool(entry["mean_von_mises_mpa"] < LIGHTLY_LOADED * model_mean)})
    # Map: each element's stress difference as a percent of its own stress. In lightly stressed
    # elements that ratio is a large percentage of nearly nothing, so the divisor never drops below a
    # floor (a share of the hot-spot threshold) and such elements read small instead of alarming.
    element_volume = weights.sum(axis=1)
    floor = MAP_STRESS_FLOOR * out["hot"]["threshold_mpa"]
    with np.errstate(divide="ignore", invalid="ignore"):
        element_stress = np.sqrt((weights * star2.reshape(-1, 4)).sum(axis=1) / element_volume)
        element_difference = np.sqrt((weights * difference2.reshape(-1, 4)).sum(axis=1) / element_volume)
        element_map = 100.0 * element_difference / np.maximum(element_stress, floor)
    element_map[~np.isfinite(element_map)] = np.nan
    out.update(bodies=table, element_difference_pct=element_map.astype(np.float32), inverted_elements=inverted,
               map_floor_mpa=float(floor), min_scaled_jacobian=float(np.nanmin(scaled)) if np.isfinite(scaled).any() else None)
    return out


def _frame_stress_part(bundle, frame, log) -> dict:
    """Gather one frame's inputs from the run and call ``stress_error``. Raises ``Unavailable``."""
    mesh = bundle.mesh
    if frame.derived.get("section_forces"):
        raise Unavailable("this is a beam run; the score is defined for solid elements")
    if "STRESS" not in frame.fields:
        raise Unavailable("this frame has no stress result")
    bodies = bundle.bodies()
    excluded = set(bundle.nonphysical_stress_bodies())
    included = np.isin(mesh.element_types, list(SOLID_TYPES))
    for name in excluded:
        if name in bodies:
            included[bodies[name]] = False
    if not included.any():
        raise Unavailable("the model has no solid elements that carry a physical stress")
    tets = included & (mesh.element_types == TET10)
    if tets.sum() < MIN_COVERAGE * included.sum():
        others = sorted({FRD_TYPE_NAMES.get(int(code), f"type {int(code)}") for code in np.unique(mesh.element_types[included & ~tets])})
        raise Unavailable(f"the mesh error is measured for quadratic tetrahedra (C3D10) only; this model {'also ' if tets.any() else ''}"
                          f"uses {', '.join(others)}")
    if not bundle.files.dat:
        raise Unavailable("the run has no .dat file, so the solver's raw element stresses are missing")
    reader = DatReader(bundle.files.dat, use_cache=bundle.use_cache)       # own reader: this may run in a worker thread
    started = time.perf_counter()
    record = reader.integration_point_stress(frame.time)
    if record is None:
        raise Unavailable("the .dat holds no integration-point stresses at this time (the deck needs *EL PRINT with S for the elements)")
    log(f"trust: read {len(record['element_ids'])} integration-point stress rows in {time.perf_counter() - started:.1f} s")
    rows = mesh.element_index(record["element_ids"])
    numbers = record["points"]
    ok = (rows >= 0) & (numbers >= 1) & (numbers <= 4)
    ok[ok] &= tets[rows[ok]]
    point_stress = np.full((mesh.n_elements, 4, 6), np.nan)
    point_stress[rows[ok], numbers[ok] - 1] = record["stress"][ok]
    nodal = stress6(frame)
    conn_all = mesh.connectivity[:, :10]
    covered = tets & np.isfinite(point_stress).all(axis=(1, 2))
    covered[covered] &= np.isfinite(nodal[conn_all[covered]]).all(axis=(1, 2))
    used = np.flatnonzero(covered)
    share = used.size / float(included.sum())
    if share < MIN_COVERAGE:
        raise Unavailable(f"the .dat holds integration-point stresses for only {100 * share:.0f} % of the stress-carrying elements "
                          "(print S for every element set to score the run)")
    local = np.full(mesh.n_elements, -1, dtype=np.int64)
    local[used] = np.arange(used.size)
    body_rows = {}
    for name, body in bodies.items():
        if name in excluded:
            continue
        index = local[body]
        body_rows[name] = index[index >= 0]
    part = stress_error(mesh.points, conn_all[used], nodal, point_stress[used], bodies=body_rows)
    element_map = np.full(mesh.n_elements, np.nan, dtype=np.float32)
    element_map[used] = part.pop("element_difference_pct")
    part["element_difference_pct"] = element_map
    part["coverage"] = {"elements_used": int(used.size), "elements_included": int(included.sum()), "share": share,
                        "excluded_bodies": sorted(excluded)}
    part["coverage"]["text"] = _coverage_text(part["coverage"])
    return part


def _coverage_text(coverage: dict) -> str:
    """One line on what the mesh error was measured on. Built from the counts, so a cached result follows the wording."""
    text = f"Mesh error measured on {coverage['elements_used']:,} of {coverage['elements_included']:,} stress-carrying solid elements"
    excluded = coverage.get("excluded_bodies") or []
    if excluded:
        text += f" ({', '.join(excluded)} excluded: its stress is not a physical result)"
    return text + "."


def force_imbalance(bundle, frame, conn: np.ndarray) -> dict:
    """Force imbalance at interior nodes from the FRD nodal forces, as evidence beside the solver's own residual.

    At a node that is inside a body and carries no restraint and no load, the nodal force CalculiX
    writes (RF) is the out-of-balance force. Skipped, with the reason, whenever that reading is not safe.
    """
    def skipped(reason):
        return {"imbalance_pct": None, "text": f"interior-node force balance not evaluated ({reason})"}

    if "FORC" not in frame.fields:
        return skipped("the results hold no nodal forces")
    deck = bundle.deck
    if deck is None:
        return skipped("no input deck beside the results")
    procedures = {str(step.procedure or "STATIC").upper() for step in deck.steps}
    if procedures - {"STATIC"}:
        return skipped("the run is not purely static")
    if any(not str(load.label).upper().startswith("P") for load in deck.dloads):
        return skipped("the deck applies body loads")
    mesh = bundle.mesh
    surface = exterior_nodes(conn, mesh.n_nodes)
    if surface is None:
        return skipped("mesh too large for the surface search")
    candidate = np.zeros(mesh.n_nodes, dtype=bool)
    candidate[np.unique(conn)] = True
    candidate &= ~surface
    ids: list[int] = []
    for load in deck.cloads:
        target = str(load.target)
        ids.extend([int(target)] if target.isdigit() else deck.resolve_nodes(target).tolist())
    for boundary in deck.boundaries:
        target = str(boundary.target)
        ids.extend([int(target)] if target.isdigit() else deck.resolve_nodes(target).tolist())
    for section in deck.pretension_sections:
        if section.surface:
            ids.extend(deck.surface_nodes(section.surface).tolist())
    if ids:
        rows = mesh.node_index(np.unique(np.asarray(ids, dtype=np.int64)))
        candidate[rows[rows >= 0]] = False
    force = np.linalg.norm(np.nan_to_num(frame.fields["FORC"][:, :3]), axis=1)
    values = force[candidate]
    if values.size < 100:
        return skipped("too few interior nodes")
    conv = bundle.convergence
    final = _final_iteration(conv, frame, bundle.frames) or {}
    reference, reference_text = final.get("average_force"), "the solver's average force"
    if not reference or reference <= 0:
        loaded = force[force > 1e-9 * max(float(force.max()), 1e-300)]
        reference, reference_text = (float(loaded.mean()) if loaded.size else 0.0), "the mean nodal force of loaded nodes"
    if not reference > 0:
        return skipped("the model carries no force")
    high = float(np.percentile(values, 99.9))
    return {"imbalance_pct": 100.0 * high / reference, "nodes": int(values.size), "p999_N": high, "max_N": float(values.max()),
            "reference_N": float(reference),
            "text": f"interior-node force imbalance {_small(100.0 * high / reference)} of {reference_text} "
                    f"(99.9th percentile over {values.size:,} nodes)"}


# ---- solve assessment (cheap, never cached) ------------------------------------------------------
def _frame_increment(conv: dict, frame) -> dict | None:
    """The converged increment of the solver's status file that produced ``frame`` (matched by total time)."""
    rows = [row for row in conv.get("increments") or [] if row.get("converged") and row.get("total_time") is not None
            and abs(row["total_time"] - frame.time) <= 1e-6 * max(1.0, abs(frame.time))]
    return rows[-1] if rows else None


def _final_iteration(conv: dict, frame, frames) -> dict | None:
    """The last Newton iteration of the increment that produced ``frame``."""
    iterations = conv.get("iterations") or []
    row = _frame_increment(conv, frame)
    if row is not None:
        match = [it for it in iterations if (it.get("step"), it.get("increment"), it.get("attempt"))
                 == (row.get("step"), row.get("increment"), row.get("attempt"))]
        if match:
            return match[-1]
    if frames and frame.index == frames[-1].index:
        return conv.get("final_iteration")
    return None


def solve_assessment(bundle, frame, imbalance: dict | None = None, acceptance: dict | None = None) -> dict:
    """Hard gates, caps and the solve error of one frame from the solver's own records."""
    run = bundle.json("run_json") or {}
    conv = bundle.convergence
    gates: list[str] = []
    caps = [{"limit": SINGLE_MESH_CAP, "reason": "no mesh-refinement partner; one mesh cannot show that the answer has stopped changing"}]
    status = str(run.get("status") or "unknown")
    if status not in ("completed", "unknown"):
        gates.append(f"the solver status is {status}")
    completed, expected = run.get("completed_steps"), run.get("expected_steps")
    try:
        if expected is not None and completed is not None and len(completed) < int(expected):
            gates.append(f"only {len(completed)} of {expected} load steps completed")
    except TypeError:
        pass
    if conv.get("converged") is False:
        gates.append("the solve did not converge" + (f" ({conv['reasons'][0]})" if conv.get("reasons") else ""))
    final = _final_iteration(conv, frame, bundle.frames)
    residual = final.get("residual_force_pct") if final else None
    correction = final.get("disp_correction_pct") if final else None
    # A linear step is one direct solution: the status file lists its increment, and there is no iteration to report.
    linear = residual is None and not (conv.get("iterations") or []) and _frame_increment(conv, frame) is not None
    if residual is None and not linear:
        caps.append({"limit": NO_SOLVER_RECORD_CAP, "reason": "no solver convergence record for this frame beside the results"})
    acceptance = acceptance if acceptance is not None else (bundle.acceptance() if "kurtsfem_results_json" in bundle.files.sidecars else None)
    failed = [g for g in (acceptance or {}).get("gates") or [] if str(g.get("status")) == "failed"]
    if failed:
        names = ", ".join(f"{g.get('name')} {g.get('measured'):.3g} against {g.get('limit'):.3g}"
                          if isinstance(g.get("measured"), (int, float)) and isinstance(g.get("limit"), (int, float))
                          and not isinstance(g.get("measured"), bool) else str(g.get("name")) for g in failed)
        caps.append({"limit": FAILED_ACCEPTANCE_CAP, "reason": f"the run's own acceptance report failed: {names}"})
    imbalance_pct = (imbalance or {}).get("imbalance_pct")
    error = (residual or 0.0) + (imbalance_pct or 0.0)
    parts = []
    if linear:
        parts.append("linear step, solved directly (no iterations to converge)")
    if residual is not None:
        parts.append(f"final force residual {_small(residual)} of the average force")
    if correction is not None:
        parts.append(f"last displacement correction {_small(correction)} (reported, not counted)")
    if imbalance and imbalance.get("text"):
        parts.append(imbalance["text"])
    totals = conv.get("totals") or {}
    if totals.get("iterations"):
        count = totals.get("increments", 0)
        parts.append(f"{count} increment{'' if count == 1 else 's'}, {totals['iterations']} iterations"
                     + (f", {totals['cutbacks']} cutbacks" if totals.get("cutbacks") else ""))
    return {"gates": gates, "caps": caps, "residual_force_pct": residual, "disp_correction_pct": correction, "linear": linear,
            "imbalance_pct": imbalance_pct, "error_pct": error if residual is not None or imbalance_pct is not None or linear else None,
            "text": "; ".join(parts) if parts else "no solver record found"}


# ---- cache -----------------------------------------------------------------------------------------
def _cache_file(bundle, frame) -> Path | None:
    try:
        frd = str(bundle.frd_provenance.get("sha256") or "")
        dat = bundle.dat.digest if bundle.files.dat else ""      # already hashed when the run was opened
    except OSError:
        return None
    if not frd or not dat:
        return None
    # Body membership affects both the included stress field and the per-body summaries.
    bodies = [(name, hashlib.sha256(np.asarray(rows, dtype="<i8").tobytes()).hexdigest())
              for name, rows in sorted(bundle.bodies().items())]
    names = json.dumps([bodies, sorted(bundle.nonphysical_stress_bodies())])
    key = hashlib.sha256(f"{frd}|{dat}|{frame.index}|{frame.time!r}|{names}".encode()).hexdigest()[:32]
    return CACHE_DIR / f"{key}.trust-v{VERSION}.npz"


def _load_cache(path: Path) -> dict | None:
    try:
        with np.load(path, allow_pickle=False) as data:
            part = json.loads(str(data["summary"]))
            part["element_difference_pct"] = data["element_difference_pct"]
        return part if part.get("version") == VERSION else None
    except Exception:
        return None


def _save_cache(path: Path, part: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        summary = {k: v for k, v in part.items() if k != "element_difference_pct"}
        summary["version"] = VERSION
        temporary = path.with_name(path.name + ".tmp")
        with temporary.open("wb") as stream:
            np.savez_compressed(stream, summary=np.array(json.dumps(summary)), element_difference_pct=part["element_difference_pct"])
        temporary.replace(path)
    except OSError:
        pass


# ---- entry point -----------------------------------------------------------------------------------
def evaluate(bundle, frame_index: int = -1, *, use_cache: bool = True, log=None, acceptance: dict | None = None) -> TrustResult:
    """Sim Trust Score of one frame of a run. Safe to call from a worker thread once the run is open."""
    log = log or (lambda message: None)
    started = time.perf_counter()
    frames = bundle.frames
    frame = frames[frame_index]
    part, reason, cached = None, "", False
    path = _cache_file(bundle, frame) if use_cache and bundle.use_cache else None
    if path is not None and path.exists():
        part = _load_cache(path)
        cached = part is not None
    if part is None:
        try:
            part = _frame_stress_part(bundle, frame, log)
            if path is not None:
                _save_cache(path, part)
        except Unavailable as exc:
            reason = str(exc)
    # Only stress recovery is cached. Loads/restraints and solver records can change
    # independently of the FRD/DAT, so assess their force balance from current evidence.
    imbalance = None
    if part is not None:
        mesh = bundle.mesh
        imbalance = force_imbalance(bundle, frame, mesh.connectivity[mesh.element_types == TET10, :10])
    solve = solve_assessment(bundle, frame, imbalance, acceptance)
    result = assemble(part, solve, frame.index, frame.label, reason)
    result.elapsed_s = time.perf_counter() - started
    result.cached = cached
    log(f"trust: {' / '.join(f'{label} {score} %' if score is not None else label for label, score in result.chip_texts())} "
        f"in {result.elapsed_s:.1f} s{' (cached)' if cached else ''}")
    return result


def assemble(part: dict | None, solve: dict, frame_index: int, frame_label: str, reason: str = "") -> TrustResult:
    """Scores from the stress part (``None`` when unavailable) and the solve assessment."""
    gates = list(solve.get("gates") or [])
    caps = [dict(cap) for cap in solve.get("caps") or []]
    if part is not None and part.get("inverted_elements"):
        gates.append(f"{part['inverted_elements']} elements are inverted (negative Jacobian at an integration point)")
    result = TrustResult(status="ok", frame_index=frame_index, frame_label=frame_label, solve=solve, gates=gates, caps=caps)
    if part is None:
        result.status = "gated" if gates else "unavailable"
        result.reason = reason
        return result
    solve_error = solve.get("error_pct") or 0.0
    limit = min(cap["limit"] for cap in caps) if caps else 100
    for key, label in (("field", "Field"), ("hot", "Hot spots")):
        scope = part[key]
        difference = float(scope["stress_difference_pct"])
        estimate = STRESS_ERROR_FACTOR * difference
        combined = float(np.sqrt(solve_error ** 2 + estimate ** 2 + scope["poor_mesh_pct"] ** 2))
        raw = score_from_error(combined)
        result.scopes[key] = ScopeScore(key=key, label=label, stress_difference_pct=difference, stress_error_pct=estimate,
                                        poor_mesh_pct=scope["poor_mesh_pct"], combined_error_pct=combined, raw_score=raw,
                                        score=0 if gates else int(round(min(raw, limit))), volume_mm3=scope["volume_mm3"],
                                        mean_von_mises_mpa=scope["mean_von_mises_mpa"], threshold_mpa=scope.get("threshold_mpa"))
    best = max(scope.raw_score for scope in result.scopes.values())
    for cap in caps:
        cap["binding"] = bool(best > cap["limit"] and cap["limit"] == limit)
    result.status = "gated" if gates else "ok"
    # Everything shown per body and per element is the estimate, like the two scores; the measurement stays beside it.
    result.bodies = [{**body, "stress_error_pct": STRESS_ERROR_FACTOR * body["stress_difference_pct"],
                      "hot_stress_error_pct": STRESS_ERROR_FACTOR * body["hot_stress_difference_pct"]}
                     for body in part.get("bodies") or []]
    result.coverage = dict(part.get("coverage") or {})
    if result.coverage.get("elements_used") is not None and result.coverage.get("elements_included") is not None:
        result.coverage["text"] = _coverage_text(result.coverage)
    measured = part.get("element_difference_pct")
    result.element_error_pct = None if measured is None else (STRESS_ERROR_FACTOR * np.asarray(measured, dtype=np.float32)).astype(np.float32)
    result.map_floor_mpa = part.get("map_floor_mpa")
    if any(body.get("lightly_loaded") for body in result.bodies):
        result.notes.append("lightly loaded bodies show a large percentage of a small stress; the two scores weight every "
                            "body by its stress, so they are not driven by these")
    return result
