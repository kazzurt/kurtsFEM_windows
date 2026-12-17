"""Mechanical overlay conventions shared by the viewer and report renderer."""
from __future__ import annotations

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

FORCE = "#b54813"        # applied force / pressure
MOMENT = "#913f78"       # right-hand couple
RESTRAINT = "#17669b"    # zero DOF
PRESCRIBED = "#70439a"   # imposed value
REACTION = "#00776d"     # recovered force
TIE = "#586476"
CONTACT = {"tied": TIE, "frictionless": "#468483", "frictional": "#786444", "unspecified": "#737780"}
SAMPLE_LIMIT = {"summary": 8, "detail": 32}


def spatial_sample(points, limit, weight=None):
    """Pick a central site first, then maximize separation on the actual footprint."""
    points = np.asarray(points)
    if len(points) <= limit:
        return np.arange(len(points))
    # Resolve duplicate sites and distance ties independently of deck ordering.
    order = np.lexsort((points[:, 2], points[:, 1], points[:, 0]))
    xyz = points[order]
    center = np.average(xyz, axis=0, weights=None if weight is None else weight[order])
    chosen = [int(np.argmin(np.sum((xyz - center) ** 2, axis=1)))]
    distance = np.full(len(xyz), np.inf)
    for _ in range(1, limit):
        distance = np.minimum(distance, np.sum((xyz - xyz[chosen[-1]]) ** 2, axis=1))
        if distance.max() <= 0:
            break
        chosen.append(int(distance.argmax()))
    return order[chosen]


def patch_ids(mesh, rows):
    """Partition the selected FRD rows by shared elements. Deck-only nodes are separate."""
    rows = np.asarray(rows, dtype=int)
    labels = np.arange(len(rows))
    if len(rows) < 2:
        return labels
    index = np.full(mesh.n_nodes + 1, -1, dtype=int)  # last slot handles padded -1 connectivity
    present = rows >= 0
    index[rows[present]] = np.flatnonzero(present)
    local = index[mesh.connectivity]
    local = local[(local >= 0).sum(axis=1) >= 2]
    if not len(local):
        return labels
    i, j = np.nonzero(local >= 0)
    graph = coo_matrix((np.ones(len(i), dtype=bool), (local.max(axis=1)[i], local[i, j])),
                       shape=(len(rows), len(rows))).tocsr()
    return connected_components(graph, directed=False)[1]


def split_indices(labels):
    order = np.argsort(labels, kind="stable")
    return np.split(order, np.flatnonzero(np.diff(labels[order])) + 1) if len(order) else []


def patch_wrench(reference, displayed, vectors, parts, applied_moments=None):
    """Sum every nodal force and moment. Only use named stations that reproduce both."""
    magnitudes = np.linalg.norm(vectors, axis=1)
    total = magnitudes.sum()
    direct_moment = np.zeros(3) if applied_moments is None else applied_moments.sum(axis=0)
    weights = magnitudes if total else np.linalg.norm(applied_moments, axis=1)
    center = np.average(reference, axis=0, weights=weights)
    visual_center = np.average(displayed, axis=0, weights=weights)
    force = vectors.sum(0)
    moment = direct_moment + np.cross(reference - center, vectors).sum(0)
    label = "Nodal load"
    basis = "force-magnitude weighted node center" if total else "moment-magnitude weighted node center"
    for part in parts:
        station = part.get("station_mm", part.get("centroid_target_mm"))
        target = part.get("force_N")
        if station is None or target is None or not np.allclose(force, target, rtol=1e-5, atol=1e-4):
            continue
        about_station = moment + np.cross(center - station, force)
        target_moment = part.get("moment_at_cut_Nmm", [0, 0, 0])
        # FRD coordinates are printed at lower precision than the input deck.
        if not np.allclose(about_station, target_moment, rtol=1e-4, atol=max(.1, 1e-3 * total)):
            continue
        visual_center += np.asarray(station) - center
        center, moment = np.asarray(station), about_station
        basis = "model station verified against deck wrench"
        label = str(part.get("kind") or label).capitalize()
        break
    return dict(name=label, center_mm=center.tolist(), display_center_mm=visual_center.tolist(),
                center_basis=basis, force_N=force.tolist(), moment_Nmm=moment.tolist(), sum_norm_N=float(total))


def arrow_to(tip, direction, length):
    import pyvista as pv
    direction = np.array(direction, dtype=float, copy=True)
    direction /= np.linalg.norm(direction)
    return pv.Arrow(start=np.asarray(tip) - length * direction, direction=direction, scale=length,
                    tip_length=.26, tip_radius=.092, shaft_radius=.029)


def moment_arc(center, vector, radius):
    """Positive rotation around vector by the right-hand rule."""
    import pyvista as pv
    axis = np.asarray(vector) / np.linalg.norm(vector)
    helper = np.eye(3)[np.argmin(abs(axis))]
    u = np.cross(axis, helper)
    u /= np.linalg.norm(u)
    v = np.cross(axis, u)
    a = np.linspace(0.25, 4.75, 52)
    circle = np.asarray(center) + radius * (np.cos(a)[:, None] * u + np.sin(a)[:, None] * v)
    tangent = -np.sin(a[-1]) * u + np.cos(a[-1]) * v
    shaft = pv.lines_from_points(circle).tube(radius=.045 * radius)
    head = pv.Cone(center=circle[-1] + .15 * radius * tangent, direction=tangent,
                   height=.34 * radius, radius=.18 * radius, resolution=18)
    return shaft.merge(head)


def foreground_mesh(plotter, surface, color):
    """Project a glyph onto the view so the solid cannot hide an interior application station."""
    import pyvista as pv
    from vtkmodules.vtkRenderingCore import vtkActor2D, vtkCoordinate, vtkPolyDataMapper2D
    coord = vtkCoordinate()
    coord.SetCoordinateSystemToWorld()
    mapper = vtkPolyDataMapper2D()
    mapper.SetInputData(surface)
    mapper.SetTransformCoordinate(coord)
    mapper.ScalarVisibilityOff()
    actor = vtkActor2D()
    actor.SetMapper(mapper)
    actor.GetProperty().SetColor(pv.Color(color).float_rgb)
    plotter.add_actor(actor, reset_camera=False, pickable=False, render=False)


def mark_center(plotter, point, size):
    """A white ring with dark outlines, fixed in pixels, centered at a rotating world coordinate."""
    import pyvista as pv
    from vtkmodules.vtkRenderingCore import vtkActor2D, vtkPolyDataMapper2D
    angles = np.linspace(0, 2 * np.pi, 33)
    for radius, width, color in [(size, 4, "#25313b"), (size, 2, "white")]:
        poly = pv.lines_from_points(np.c_[radius * np.cos(angles), radius * np.sin(angles), np.zeros(len(angles))])
        mapper = vtkPolyDataMapper2D()
        mapper.SetInputData(poly)
        actor = vtkActor2D()
        actor.SetMapper(mapper)
        actor.GetPositionCoordinate().SetCoordinateSystemToWorld()
        actor.GetPositionCoordinate().SetValue(*point)
        actor.GetProperty().SetLineWidth(width)
        actor.GetProperty().SetColor(pv.Color(color).float_rgb)
        plotter.add_actor(actor, reset_camera=False, pickable=False, render=False)


def equation_sites(deck, step):
    """Collect numeric-node linear MPCs by component signature, retaining the exact paired DOF relation."""
    from .inp import DOF_NAMES
    groups = {}
    for kw in deck.keywords if deck else ():
        if kw.name != "EQUATION" or kw.step > step or not kw.data:
            continue
        fields = [v.strip() for line in kw.data for v in line.split(",") if v.strip()]
        pos = 0
        while pos < len(fields):
            try:
                n = int(fields[pos])
                if n < 1 or pos + 1 + 3*n > len(fields):
                    break
                terms = fields[pos+1:pos+1+3*n]
                pos += 1 + 3*n
                if not all(i.isdigit() for i in terms[::3]):
                    continue
                nodes = tuple(int(i) for i in terms[::3])
                dofs = tuple(int(i) for i in terms[1::3])
                weights = tuple(float(i.replace("D","E")) for i in terms[2::3])
            except ValueError:
                break
            names = "+".join(DOF_NAMES.get(d,str(d)) for d in sorted(set(dofs)))
            equal = n == 2 and dofs[0] == dofs[1] and weights[0] != 0 and np.isclose(weights[0], -weights[1], rtol=1e-9, atol=0)
            key = (kw.step, names, bool(equal))
            groups.setdefault(key, []).append(np.unique(nodes))
    return groups
