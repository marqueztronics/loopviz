"""Run with KiCad's bundled Python: dumps pads/vias/tracks of a board as JSON (test oracle)."""
import json
import sys

import pcbnew

b = pcbnew.LoadBoard(sys.argv[1])
mm = pcbnew.ToMM
out = {"pads": [], "vias": [], "layers": []}
for i in range(pcbnew.PCB_LAYER_ID_COUNT):
    if pcbnew.IsCopperLayer(i) and b.IsLayerEnabled(i):
        out["layers"].append(b.GetStandardLayerName(i))
for fp in b.GetFootprints():
    for p in fp.Pads():
        pos = p.GetPosition()
        poly = pcbnew.SHAPE_POLY_SET()
        lay = pcbnew.F_Cu if p.IsOnLayer(pcbnew.F_Cu) else pcbnew.B_Cu
        p.TransformShapeToPolygon(poly, lay, 0, pcbnew.FromMM(0.001), pcbnew.ERROR_INSIDE)
        out["pads"].append({
            "ref": fp.GetReference(), "num": p.GetNumber(), "net": p.GetNetname(),
            "x": mm(pos.x), "y": mm(pos.y), "angle": p.GetOrientation().AsDegrees(),
            "area": poly.Area() / 1e12 if poly.OutlineCount() else 0.0,
        })
for t in b.GetTracks():
    if t.GetClass() == "PCB_VIA":
        pos = t.GetPosition()
        out["vias"].append({"x": mm(pos.x), "y": mm(pos.y), "net": t.GetNetname()})
json.dump(out, sys.stdout)
