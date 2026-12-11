"""STEPCAF occurrence traversal. Part coordinates on paper start at the local envelope minimum."""

import numpy as np
from simplecadapi._cpp._native import _occt as occ
from simplecadapi.inspect.brep.render import _load_step_xcaf_document

from case_tools.compare_step import describe
from case_tools.model import indexed
from .step_score import frame, match_shape


def components(path, root_facts):
    doc, _, _ = _load_step_xcaf_document(path)
    explorer = occ.XCAFPrs_DocumentExplorer(doc, occ.XCAFPrs_DocumentExplorerFlags_OnlyLeafNodes)
    definitions, occurrences, partners, frames = [], [], [], []
    while explorer.More():
        node = explorer.Current()
        shape = occ.XCAFDoc_ShapeTool.GetShape_s(node.RefLabel)
        for ordinal, solid in enumerate(indexed(shape, occ.TopAbs_SOLID), 1):
            local = solid.Located(occ.TopLoc_Location())
            index = next((i for i, old in enumerate(partners) if local.IsSame(old)), None)
            relation = np.eye(4)
            if index is None:
                measured = frame(local)
                for i, old in enumerate(frames):
                    if not np.isclose(old["volume"], measured["volume"], rtol=1e-7, atol=1e-9):
                        continue
                    overlap, rot, shift = match_shape(measured, old)
                    if overlap >= 0.999999:
                        index = i
                        relation[:3, :3], relation[:3, 3] = rot, shift
                        break
                if index is None:
                    index = len(partners)
                    partners.append(local)
                    frames.append(measured)
                    definitions.append(dict(number=f"P{index + 1:03}", facts=describe(local, "component")))
            definition = definitions[index]
            transform = node.Location.Multiplied(solid.Location()).Transformation()
            matrix = np.eye(4)
            matrix[:3, :] = [[transform.Value(i, j) for j in (1, 2, 3, 4)] for i in (1, 2, 3)]
            matrix = matrix @ relation
            rotation = matrix[:3, :3]
            # The transform maps the detail's drawing datum into assembly drawing coordinates.
            offset = (
                rotation @ definition["facts"]["bounds_mm"][:3]
                + matrix[:3, 3]
                - np.array(root_facts["bounds_mm"][:3])
            )
            occurrences.append(
                dict(
                    item=len(occurrences) + 1,
                    number=definition["number"],
                    path=node.Id.ToCString(),
                    solid=ordinal,
                    origin=offset.round(7).tolist(),
                    rotation=rotation.round(9).tolist(),
                )
            )
        explorer.Next()
    if len(occurrences) != root_facts["solids"]:
        raise ValueError("XCAF occurrence count differs from independently transferred solids")
    for d in definitions:
        d["quantity"] = sum(o["number"] == d["number"] for o in occurrences)
    return definitions, occurrences, partners
