"""Small shaded isometric previews of the actual STEP faces for catalogue cards."""

import numpy as np
from PIL import Image, ImageDraw
from simplecadapi._cpp._native import _occt as occ
from case_tools.model import indexed


def thumbnail(shape, path):
    from cad_pipeline.workbench.inspection import tessellate_face

    direction = np.array([1.0, -1.6, 1.1])
    direction /= np.linalg.norm(direction)
    right = np.cross([0, 0, 1.0], direction)
    right /= np.linalg.norm(right)
    up = np.cross(direction, right)
    camera = np.stack([right, -up, direction], axis=1)
    faces = []
    for face in indexed(shape, occ.TopAbs_FACE):
        vertices, indices = tessellate_face(occ.TopoDS.Face_s(face), 0.16, 0.24)
        if len(indices):
            faces.extend((np.asarray(vertices) @ camera)[np.asarray(indices)])
    if not faces:
        raise ValueError("STEP 预览缺少三角面")
    triangles = np.asarray(faces)
    points = triangles[:, :, :2]
    lo, hi = points.min(axis=(0, 1)), points.max(axis=(0, 1))
    points = (points - (lo + hi) / 2) * min(
        552 / max(hi[0] - lo[0], 0.01), 330 / max(hi[1] - lo[1], 0.01)
    ) + [320, 196]
    im = Image.new("RGB", (640, 392), (234, 241, 240))
    paint = ImageDraw.Draw(im)
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    normals *= np.where(normals[:, 2:3] < 0, -1, 1)
    light = np.maximum(normals @ np.array([-0.35, -0.58, 0.72]), 0)
    for i in np.argsort(triangles[:, :, 2].mean(axis=1)):
        color = tuple((np.array([86, 112, 118]) + light[i] * np.array([94, 88, 81])).astype(int))
        paint.polygon([tuple(p) for p in points[i]], fill=color)
    im.resize((320, 196), Image.Resampling.LANCZOS).save(path)
