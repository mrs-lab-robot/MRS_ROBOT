#!/usr/bin/env python3
"""Extract ONLY moving L7R parts from the supplied STEP, in finger-link mm."""
import argparse
import hashlib
import json
from pathlib import Path
import cadquery as cq
import numpy as np
import trimesh

STEP_SHA = '89128f832ad20570e76910a66084ca765733fc4e3b51ec8e569ac1d5c4565cb5'
# STEP solid order for the exact input above: slide, mounting plate, seat, finger.
PARTS = {'left': (22, 24, 34, 35), 'right': (23, 25, 30, 28)}


def extract(source, output):
    if hashlib.sha256(source.read_bytes()).hexdigest() != STEP_SHA:
        raise ValueError('Unexpected STEP revision: re-identify the solids and mounting reference')
    solids = cq.importers.importStep(str(source)).solids().vals()
    if len(solids) != 59:
        raise ValueError('Expected 59 solids in L7R.STEP')
    rail = solids[7].BoundingBox()
    if not np.allclose([rail.xlen, rail.ylen, rail.zlen], [155, 9, 5.5], atol=.01):
        raise ValueError('Rail dimensions differ from verified reference')
    # Existing hand DAE rail z=667.5006 mm; hand visual offset z=-658.5 mm.
    # Existing finger joint z=15 mm; original slider center at q=44 mm is
    # +/-62.5 mm in hand coordinates (local finger center +/-12.5 mm).
    # Align rail transverse center and sliding block, NOT the fingertip/TCP.
    rail_y = (rail.ymin + rail.ymax) / 2
    output.mkdir(parents=True, exist_ok=True)
    report = {'step_sha256': STEP_SHA, 'units': 'mm', 'mesh_frame': 'finger_link', 'parts': {}, 'notes': 'Provisional CAD rail registration; verify physical mounting before use. No robot control or collision planning change.'}
    for side, ids in PARTS.items():
        sign = 1 if side == 'left' else -1
        slide = solids[ids[0]].BoundingBox()
        slide_x = (slide.xmin + slide.xmax) / 2
        if not np.allclose([slide.xlen, slide.ylen, slide.zlen], [30,20,7.8], atol=.01):
            raise ValueError('Slider geometry mismatch')
        parts = []
        for i in ids:
            points, triangles = solids[i].tessellate(.15, .15)
            vertices = np.asarray([p.toTuple() for p in points])
            x, y, z = vertices.T
            local = np.column_stack((rail_y - y + .001, x - slide_x + sign*12.5, z - rail.zmin + 9.0006 - 15.0))
            mesh = trimesh.Trimesh(vertices=local, faces=np.asarray(triangles), process=True)
            mesh.update_faces(mesh.nondegenerate_faces())
            mesh.remove_unreferenced_vertices()
            parts.append(mesh)
        mesh = trimesh.util.concatenate(parts)
        path = output / (side + '_finger.stl')
        mesh.export(path)
        report['parts'][side] = {'solid_indices': list(ids), 'triangles': len(mesh.faces), 'bounds_mm': mesh.bounds.tolist(), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
    left_inner = solids[35].BoundingBox().xmin - (solids[22].BoundingBox().xmin + solids[22].BoundingBox().xmax)/2 + 12.5 + 6
    right_inner = solids[28].BoundingBox().xmax - (solids[23].BoundingBox().xmin + solids[23].BoundingBox().xmax)/2 - 12.5 - 6
    report['nominal_finger_inner_gap_mm'] = {'q0': left_inner-right_inner, 'q44': left_inner-right_inner+88}
    (output/'manifest.json').write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('step', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    extract(args.step, args.output)
