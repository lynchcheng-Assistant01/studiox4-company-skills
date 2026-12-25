#!/usr/bin/env python3
"""Inspect DXF model space by layer, without joining contours or changing toolpaths."""
import argparse
import math
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

try:
    import ezdxf
    from ezdxf import bbox
except ImportError:
    print("Use an environment with ezdxf 1.x installed. No DXF was checked.", file=sys.stderr)
    sys.exit(2)

UNITS = {"in":1, "ft":2, "mm":4, "cm":5, "m":6}


def audit(path, layers, unit, digits, closed):
    doc = ezdxf.readfile(path)
    want = {s.casefold() for s in layers}
    found, issues = defaultdict(list), []
    for entity in doc.modelspace():
        key = entity.dxf.layer
        if not want or key.casefold() in want:
            found[key].append(entity)
    for name in sorted(want - {k.casefold() for k in found}):
        issues.append(["no selected entities", name])
    if not found and not want:
        issues.append(["empty model space"])
    if unit and doc.units != UNITS[unit]:
        issues.append(["INSUNITS mismatch",doc.units,unit])
    if not doc.units and not unit:
        issues.append(["unspecified drawing units"])
    def key(p):
        return tuple(round(float(x),digits) for x in p)
    out = {}
    for layer, entities in sorted(found.items()):
        endpoints, geom, skipped = Counter(), {}, Counter()
        types = Counter(e.dxftype() for e in entities)
        counts = Counter()
        def segment(e, handle, with_ends):
            kind = e.dxftype()
            if kind in ("ARC","CIRCLE"):
                radius=e.dxf.radius
                if not math.isfinite(radius) or radius<=0:
                    issues.append(["invalid radius",layer,handle])
                    return
                if round(radius,digits)==0:
                    issues.append(["radius below coordinate resolution",layer,handle])
                if kind=="ARC" and e.dxf.start_angle==e.dxf.end_angle:
                    issues.append(["ambiguous zero angle span",layer,handle])
                    return
            if kind == "CIRCLE":
                center = e.ocs().to_wcs(e.dxf.center)
                k = (kind, key(center), round(e.dxf.radius,digits),key(e.dxf.extrusion))
            elif kind in ("LINE","ARC"):
                if kind == "ARC":
                    a,b = key(e.start_point),key(e.end_point)
                    middle = list(e.vertices(list(e.angles(3))))[1]
                    k = (kind,tuple(sorted([a,b])),key(middle))
                else:
                    a,b = key(e.dxf.start),key(e.dxf.end)
                    k = (kind,tuple(sorted([a,b])))
                    if a == b:
                        issues.append(["zero or below coordinate resolution",layer,handle])
                if with_ends:
                    endpoints.update((a,b))
            else:
                skipped[kind] += 1
                return
            if k in geom:
                issues.append(["coincident segment candidate",layer,geom[k],handle])
            else:
                geom[k] = handle
        for e in entities:
            typ, handle = e.dxftype(), e.dxf.handle
            if typ in ("LINE","ARC","CIRCLE"):
                counts["closed" if typ=="CIRCLE" else "open"] += 1
                segment(e,handle,True)
            elif typ=="LWPOLYLINE" or (typ=="POLYLINE" and (e.is_2d_polyline or e.is_3d_polyline)):
                is_closed = e.closed if typ=="LWPOLYLINE" else e.is_closed
                points = list(e.vertices_in_wcs() if typ=="LWPOLYLINE" else e.points_in_wcs())
                if len(points)<2:
                    issues.append(["incomplete polyline",layer,handle])
                    continue
                counts["closed" if is_closed else "open"] += 1
                if not is_closed:
                    endpoints.update((key(points[0]),key(points[-1])))
                for i,part in enumerate(e.virtual_entities()):
                    segment(part,f"{handle}.{i}",False)
            else:
                skipped[typ] += 1
        bounds = bbox.extents(entities)
        if closed and (counts["open"] or skipped):
            issues.append(["single closed contours required",layer,counts["open"],dict(skipped)])
        out[layer] = dict(types=types, checked_objects=counts,
                          bounds=[key(bounds.extmin),key(bounds.extmax)] if bounds.has_data else None,
                          open_curve_ends_by_multiplicity=Counter(endpoints.values()),
                          skipped_topology=skipped)
    return dict(name=path.name,insunits=doc.units,coordinate_decimals=digits,layers=out,issues=issues,
                limit="Model space only. Rounded endpoint and segment candidates within each layer. Verify nested blocks, gaps, widths, partial overlaps, crossings and cut intent independently.")


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file",type=Path)
    parser.add_argument("--layer",action="append",default=[],help="Exact model-space layer, repeat as needed")
    parser.add_argument("--unit",choices=list(UNITS),help="Check expected INSUNITS")
    parser.add_argument("--digits",type=int,choices=range(10),default=6,help="Decimal places of drawing coordinates")
    parser.add_argument("--closed",action="store_true",help="Expect each selected entity to be a closed contour")
    args=parser.parse_args()
    try:
        data=audit(args.file,args.layer,args.unit,args.digits,args.closed)
        print(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False))
    except (OSError,TypeError,ValueError,AttributeError,ezdxf.DXFError,ArithmeticError,IndexError) as exc:
        print("DXF check incomplete:",exc,file=sys.stderr)
        sys.exit(2)
    sys.exit(int(bool(data["issues"])))
