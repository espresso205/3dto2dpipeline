"""Reconstruct drawing Q01 in mm. Run with Python 3.12 and cadquery==2.6.1."""
from math import hypot, isfinite
from pathlib import Path

import cadquery as cq


LENGTH, WIDTH, HEIGHT = 50.0, 50.0, 50.0
PLATE, WEB = 3.0, 3.0
HEEL_OUT, HEEL_IN = 3.0, 0.5
WALL_X = LENGTH - PLATE


def bent_plate():
    # Sketch the centre section. Negative extrusion on XZ points along +Y.
    return (cq.Workplane("XZ").moveTo(0, 0)
            .lineTo(LENGTH - HEEL_OUT, 0)
            .tangentArcPoint((LENGTH, HEEL_OUT), relative=False)
            .lineTo(LENGTH, HEIGHT).lineTo(WALL_X, HEIGHT)
            .lineTo(WALL_X, PLATE + HEEL_IN)
            .tangentArcPoint((WALL_X - HEEL_IN, PLATE), relative=False)
            .lineTo(0, PLATE).close().extrude(-WIDTH))


def side_web():
    x0, z0 = 34.0, 4.0
    x1, z1 = x0 + 12.0, 20.0
    radius = 1.0
    # Equal-radius circles share a tangent parallel to their centre line.
    span = hypot(x1 - x0, z1 - z0)
    nx, nz = -(z1 - z0) / span, (x1 - x0) / span
    return (cq.Workplane("XZ").moveTo(WALL_X, PLATE)
            .lineTo(x0, z0 - radius)
            .threePointArc((x0 - radius, z0), (x0 + radius*nx, z0 + radius*nz))
            .lineTo(x1 + radius*nx, z1 + radius*nz)
            .threePointArc((x1, z1 + radius), (x1 + radius, z1))
            .close().extrude(-WEB))


def corner_envelope(depth, extrusion):
    # Two 4 x 45 degree diagonals on the free end. Round all four junctions.
    setback = 4.0
    outline = [(0, setback), (setback, 0), (depth, 0), (depth, WIDTH),
               (setback, WIDTH), (0, WIDTH - setback)]
    prism = cq.Workplane("XY").polyline(outline).close().extrude(extrusion)
    return prism.edges("|Z").filter(lambda e: e.Center().x <= setback).fillet(1)


def bracket():
    web = side_web()
    body = bent_plate().union(web).union(web.translate((0, WIDTH - WEB, 0)))
    toe = corner_envelope(LENGTH, HEIGHT)
    top = (corner_envelope(HEIGHT, LENGTH)
           .rotate((0, 0, 0), (0, 1, 0), 90).translate((0, 0, HEIGHT)))
    body = body.intersect(toe).intersect(top)

    # Slot length in CadQuery includes both semicircular ends.
    pitch, diameter = 30.0, 4.0
    slots = (cq.Workplane("XY").pushPoints([(10 + pitch/2, y) for y in (10, 40)])
             .slot2D(pitch + diameter, diameter).extrude(PLATE))
    small_centres = [(y, z) for y in (9.5, 40.5) for z in (13.35, 44.35)]
    face = cq.Workplane("YZ", origin=(WALL_X, 0, 0))
    small = face.pushPoints(small_centres).circle(2).extrude(PLATE)
    central = face.center(25, 28.75).circle(22.5/2).extrude(PLATE)
    return body.cut(slots).cut(small).cut(central).clean()


if __name__ == "__main__":
    path = Path(__file__).with_name("candidate.step")
    cq.exporters.export(bracket(), str(path))
    solids = cq.importers.importStep(str(path)).solids().vals()
    assert len(solids) == 1
    solid = solids[0]
    assert solid.isValid() and len(solid.Shells()) == 1 and solid.Shells()[0].Closed()
    volume = solid.Volume()
    assert isfinite(volume) and volume > 0
    box = solid.BoundingBox()
    bounds = (box.xmin, box.ymin, box.zmin, box.xmax, box.ymax, box.zmax)
    assert all(abs(a-b) < 1e-5 for a, b in zip(bounds, (0, 0, 0, LENGTH, WIDTH, HEIGHT)))
    print(f"One valid closed solid. Bounds {bounds} mm. Volume {volume:.6f} mm^3.")

