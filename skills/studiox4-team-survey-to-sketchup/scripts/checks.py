#!/usr/bin/env python3
"""Validate survey prisms and independently remeasure SketchUp world geometry."""
import argparse
from collections import Counter
import itertools
import json
import math
from pathlib import Path
import re


def require(value, message):
    if not value:
        raise ValueError(message)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write(path, data):
    with Path(path).open("x", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def vec(v, n):
    return isinstance(v, list) and len(v) == n and all(number(c) for c in v)


def text(s):
    return isinstance(s, str) and bool(s.strip())


def project(point, axis):
    return tuple(v for i, v in enumerate(point) if i != axis)


def polygon(loops):
    from shapely.geometry import Polygon
    p = Polygon(loops[0], loops[1:])
    require(p.is_valid and p.area > 0, "Invalid polygon, crossing, zero area or invalid hole")
    return p


def prepare(data):
    require(data.get("units") == "mm", "Explicit input units mm required")
    require(data.setdefault("style","review") in ("review","template"), "Expected review or template style")
    require(text(data.get("title")), "Missing title")
    require(isinstance(data.get("items"), list) and data["items"], "Missing items")
    require(data.get("unit", "cm") in ("mm", "cm", "m"), "Unknown display unit")
    for name in ("tags", "folders", "materials"):
        require(isinstance(data.setdefault(name, {}), dict), f"{name}: expected mapping")
    for key in ("materials", "tags"):
        for name, color in data[key].items():
            require(text(name), "Empty tag or material name")
            if key == "tags" and color is None:
                continue
            require(text(name) and text(color) and re.fullmatch(r"[a-fA-F0-9]{6}([a-fA-F0-9]{2})?", color)
                    and (key != "tags" or len(color) == 6), f"Invalid color: {name}")
    used = set()
    for name, tags in data["folders"].items():
        require(text(name) and isinstance(tags, list) and all(text(t) for t in tags), "Invalid folder")
        require(not used.intersection(tags), "A tag can only have one parent folder")
        used.update(tags)
    ids, shapes, actions = {}, {}, {}
    for r in data["items"]:
        require(all(text(r.get(f)) for f in ("id", "code", "name", "tag", "source")), "Missing part fields")
        key = r["id"]
        require(key not in ids, f"Duplicate id: {key}")
        require(r["tag"] not in ("Layer0", "Untagged"), f"Give {key} a part tag")
        if "mat" in r:
            require(r["mat"] in data["materials"], f"Undeclared material on {key}")
        if "action" in r:
            require(text(r["action"]), f"Invalid action on {key}")
        code = r["code"]
        require(actions.setdefault(code, r.get("action")) == r.get("action"), f"Split mixed action code {code}")
        if "box" in r:
            require(not set(r).intersection({"axis","pos","loops","thick"}), "Conflicting box and prism")
            require(vec(r["box"], 6), "box needs 6 finite coordinates")
            x,y,z,X,Y,Z = r.pop("box")
            require(X>x and Y>y and Z>z, f"Empty or reversed box: {key}")
            r.update(pos=[x,y,z], axis=2, thick=Z-z, loops=[[[0,0],[X-x,0],[X-x,Y-y],[0,Y-y]]])
        ax = r["axis"]
        require(type(ax) is int and 0 <= ax <= 2 and vec(r["pos"], 3), f"Bad axis or position {key}")
        require(number(r["thick"]) and r["thick"] > 0, f"Bad thickness {key}")
        loops = r["loops"]
        require(loops and all(len(a)>=3 and all(vec(v,2) for v in a) for a in loops), f"Bad loops {key}")
        for ring in loops:
            if ring[-1] == ring[0]:
                ring.pop()
            require(len(set(map(tuple,ring)))==len(ring) and len(ring)>=3, f"Repeated vertex: {key}")
        poly = polygon(loops)
        r["vol"] = poly.area * r["thick"]
        definition = r.get("definition")
        if definition is not None:
            require(text(definition), "Definition must be a name")
        d = ("part", key) if not definition else ("linked", definition)
        geo = (r["axis"],r["thick"],r["loops"])
        signature, idx = shapes.setdefault(d,(geo,len(shapes)+1))
        require(signature == geo, f"Different geometry in linked definition: {definition}")
        r["geo"] = idx
        ids[key] = r
    pages = data.setdefault("scenes", [{"name":"全部"}])
    require(pages and all(text(p.get("name")) for p in pages), "Missing scene name")
    require(len({p["name"] for p in pages}) == len(pages), "Duplicate scene name")
    for s in pages:
        extra=set(s)-{"name","description","ids","codes","actions","eye","target","up","height","fov"}
        require(not extra, f"Unknown scene fields {sorted(extra)}")
        keys = set(s).intersection({"ids","codes","actions"})
        require(len(keys)<=1, "Use one visibility selector")
        wanted = set(ids)
        if keys:
            how = next(iter(keys))
            selector = s[how]
            require(isinstance(selector,list) and selector and all(text(v) for v in selector), "Bad selector")
            actual = {i:row.get(how[:-1]) for i,row in ids.items()}
            require(not set(selector).difference(actual.values()), f"Unknown selector in {s['name']}")
            wanted = {i for i,val in actual.items() if val in selector}
        s["ids"] = sorted(wanted)
        if set(s).intersection({"eye","target","up","height","fov"}):
            require(all(vec(s[k],3) for k in ("eye","target","up")), "Invalid camera")
            require(("height" in s) != ("fov" in s), "Specify orthographic height or perspective fov")
            if "height" in s:
                require(number(s["height"]) and s["height"]>0, "Bad view height")
            else:
                require(number(s["fov"]) and 1<=s["fov"]<=120, "Bad camera FOV")
            d = [a-b for a,b in zip(s["target"],s["eye"])]
            u = s["up"]
            require(any(abs(d[i]*u[j]-d[j]*u[i])>1e-8 for i,j in itertools.combinations(range(3),2)),
                    "Zero view direction or collinear up vector")
    require(isinstance(data.setdefault("checks",[]),list), "Expected check list")
    return data


def limits(row):
    v = row["vertices"]
    return tuple((min(x),max(x)) for x in zip(*v))


def prism(row):
    """Identify a true axis extrusion from two translated caps, not just its bounding box."""
    v, fs = row["vertices"], row["faces"]
    if not v or not row.get("solid"):
        return None
    for a in ([row["axis"]] if row.get("axis") is not None else (2,0,1)):
        lo, hi = limits(row)[a]
        if hi <= lo or any(min(abs(pt[a]-lo),abs(pt[a]-hi))>1e-5 for pt in v):
            continue
        caps = [f for f in fs if max(v[i][a] for i in f[0])-min(v[i][a] for i in f[0]) < 1e-5]
        if len(caps)!=2:
            continue
        planes = [polygon([[project(v[i],a) for i in ring] for ring in f]) for f in caps]
        if planes[0].symmetric_difference(planes[1]).area>0.001:
            continue
        if abs(planes[0].area*(hi-lo)-row["volume"]) > max(.1, row["volume"]*1e-6):
            continue
        # The two caps alone do not rule out a twisted or concave side.
        if any(max(abs(v[i][a]-v[j][a]) for i,j in zip(f[0],f[0][1:]+f[0][:1]))>1e-5 and
               any(abs(v[i][a]-v[j][a])>1e-5 and math.dist(project(v[i],a),project(v[j],a))>1e-5
                   for i,j in zip(f[0],f[0][1:]+f[0][:1])) for f in fs):
            continue
        return a,lo,hi,planes[0]
    return None


def section(p, axis, value):
    from shapely.geometry import LineString
    bounds = p.bounds
    u,v = bounds[1-axis]-1,bounds[3-axis]+1
    cut = [(value,u),(value,v)] if axis==0 else [(u,value),(v,value)]
    return p.intersection(LineString(cut))


def overlap(one,two):
    """Exact for parallel prisms. For orthogonal extrusions integrate slice widths piecewise."""
    from shapely.geometry import box
    from shapely import get_coordinates
    a,lo,hi,p = one
    b,low,high,q = two
    if a==b:
        return max(0,min(hi,high)-max(lo,low))*p.intersection(q).area
    shared = 3-a-b
    def trim(poly, normal, s, t):
        # Retain only the region within the other prism's extrusion range.
        index = [j for j in range(3) if j!=normal].index(shared)
        x,y = poly.bounds[index]-1,poly.bounds[index+2]+1
        clip = box(x,s,y,t) if index==0 else box(s,x,t,y)
        return poly.intersection(clip),index
    r,i = trim(p,a,low,high)
    s,j = trim(q,b,lo,hi)
    if r.area==0 or s.area==0:
        return 0
    knots = sorted(set(get_coordinates(r)[:,i])|set(get_coordinates(s)[:,j]))
    total=0
    for x,y in zip(knots,knots[1:]):
        # Between vertex stations each width is linear. Two-point Gauss integrates their product.
        h=(y-x)/2
        for t in ((x+y)/2-h/math.sqrt(3),(x+y)/2+h/math.sqrt(3)):
            total+=h*section(r,i,t).length*section(s,j,t).length
    return total


def contacts(profiles, boxes):
    ids = sorted(profiles,key=lambda k:boxes[k][1][0])
    active=[]
    for i in ids:
        box1=boxes[i]
        active=[j for j in active if boxes[j][1][1]>box1[1][0]+1e-6]
        for j in active:
            if all(min(x[1],y[1])-max(x[0],y[0])>1e-6 for x,y in zip(box1,boxes[j])):
                v=overlap(profiles[i],profiles[j])
                if v>1.0:
                    yield [j,i,round(v,4)]
        active.append(i)


def edge(endpoint, profiles, boxes):
    from shapely.geometry import Polygon
    if number(endpoint):
        return float(endpoint)
    k, name = endpoint["id"],endpoint["edge"]
    require(name in ('xmin','xmax','ymin','ymax','zmin','zmax'), f"Invalid edge {name}")
    a,side = 'xyz'.index(name[0]),int(name.endswith("max"))
    if "hole" not in endpoint and "at" not in endpoint:
        return boxes[k][a][side]
    axis,_,_,p = profiles[k]
    dims=[i for i in range(3) if i!=axis]
    i=dims.index(a)
    if "hole" in endpoint:
        h=endpoint['hole']
        require(type(h) is int and 1<=h<=len(p.interiors), "Missing opening")
        p=Polygon(p.interiors[h-1])
    if "at" in endpoint:
        dim,v=endpoint["at"]
        require(dim=='xyz'[dims[1-i]] and number(v), "Invalid slice dimension")
        p=section(p,1-i,v)
        require(not p.is_empty, "Slice misses geometry")
    return p.bounds[i+2*side]


def verify(data, checks, spec=None, build=None):
    from shapely.affinity import translate
    errors=list(data["errors"])
    parts={p['id']:p for p in data['parts']}
    require(len(parts)==len(data["parts"]) and parts, "Missing or duplicate part IDs")
    orphan=[k for k,p in parts.items() if not p.get("vertices") or not p.get("solid")]
    if orphan:
        errors.append(f"Invalid solids: {orphan}")
    boxes={k:limits(row) for k,row in parts.items() if row['vertices']}
    profiles={k:g for k,row in parts.items() if (g:=prism(row)) is not None}
    unsupported=sorted(set(parts)-set(profiles))
    conflicts=list(contacts(profiles,boxes))
    if conflicts:
        errors.append(f"Intersecting parts: {len(conflicts)} pairs")
    scenes={s['name']:s for s in data['scenes']}
    if len(scenes)!=len(data['scenes']):
        errors.append("Duplicate scene names")
    if spec is not None:
        require(build and build["saved_sha256"]==data["sha256"],"Unverified saved file")
        expected={r["id"]:r for r in spec["items"]}
        if set(parts)!=set(expected):
            errors.append("Part IDs differ")
        tags={t['name']:t for t in data["tags"]}
        for tag in build['template_tags']:
            if tags.get(tag['name'],{}).get('color')!=tag['color']:
                errors.append("Missing template tag or changed color: "+tag['name'])
        requested={tag:folder for folder,names in spec["folders"].items() for tag in names}
        for name,parent in requested.items():
            if tags.get(name,{}).get("folders")!=[parent]:
                errors.append(f"{name}: expected folder {parent}")
        original={t["name"] for t in build["template_tags"]}
        for name,color in spec["tags"].items():
            if name not in tags or (name not in original and color and
                     tags[name]["color"][:3]!=list(bytes.fromhex(color))):
                errors.append(f"Missing or wrong new tag: {name}")
        if data["units"]!=build["units"] or data["tags"]!=build["tags"]:
            errors.append("Units, tags or folders changed on disk")
        if spec.get("unit") and data['units']['LengthUnit']!={'mm':2,'cm':3,'m':4}[spec['unit']]:
            errors.append("Display unit mismatch")
        if unsupported:
            errors.append("Expected axis extrusions")
        for k in set(parts)&set(expected):
            p,r=parts[k],expected[k]
            if any(p.get(field)!=r.get(field) for field in ("code","tag","source","action","evidence","mat")):
                errors.append(f"{k}: metadata changed")
            if k not in profiles:
                continue
            axis,lo,hi,shape=profiles[k]
            u,v=project(r['pos'],axis)
            ref=translate(polygon(r['loops']),xoff=u,yoff=v)
            if (axis!=r["axis"] or abs(lo-r['pos'][axis])>.001 or abs((hi-lo)-r["thick"])>.001
                    or ref.symmetric_difference(shape).area>max(.02,ref.area*1e-6)):
                errors.append(f"{k}: shape, placement or opening changed")
        if list(scenes)!=[s['name'] for s in spec["scenes"]] or data["startup"]!=spec["scenes"][0]["name"]:
            errors.append("Scene order or startup differs")
        for scene in spec['scenes']:
            view=scenes.get(scene["name"],{})
            if "eye" in scene and view:
                bad=math.dist(view["eye"],scene["eye"])>.01 or view["perspective"]!=("fov" in scene)
                prop="fov" if "fov" in scene else "height"
                if bad or view.get(prop) is None or abs(view[prop]-scene[prop])>.01:
                    errors.append("Camera changed: "+scene["name"])
            if sorted(view.get("ids",[]))!=scene["ids"]:
                errors.append(f"Scene selection changed: {scene['name']}")
    require(isinstance(checks,list), 'Expected array of checks')
    tests=[]
    for c in checks:
        if "scene" in c:
            require("codes" in c or "ids" in c, "Specify scene codes, members, or both")
            ids=scenes[c["scene"]]["ids"]
            require(isinstance(ids,list) and all(text(i) for i in ids), "Invalid scene member list")
            actual=sorted({parts[i]["code"] for i in ids if i in parts})
            missing_keys=sorted(set(ids)-set(parts))
            duplicate=sorted(i for i,k in Counter(ids).items() if k>1)
            ok=not missing_keys and not duplicate
            result=dict(name=c["scene"],codes=actual,unknown_ids=missing_keys,duplicate_ids=duplicate)
            for field in ("codes","ids"):
                if field not in c:continue
                seq=c[field]
                require(isinstance(seq,list) and all(text(i) for i in seq), "Invalid scene expectation")
                if field=="codes":
                    result["expected"]=sorted(set(seq))
                    ok=ok and actual==result["expected"]
                else:
                    require(len(seq)==len(set(seq)), "Repeated expected IDs")
                    gone=sorted(set(seq)-set(ids))
                    extra=sorted(set(ids)-set(seq))
                    result.update(missing_ids=gone,extra_ids=extra)
                    ok=ok and not gone and not extra
            result["ok"]=ok
            tests.append(result)
        else:
            endpoints=(c["from"],c["to"])
            refs=[v for v in endpoints if isinstance(v,dict)]
            require(refs and len({v["edge"][0] for v in refs})==1, "Use at least one object and one axis per measurement")
            require(all(not set(v)-{"id","edge","at","hole"} for v in refs), "Unknown endpoint key")
            x,y=(edge(v,profiles,boxes) for v in endpoints)
            tol=c.get("tol",.01)
            require(number(tol) and tol>=0 and number(c["mm"]), "Invalid control")
            delta=y-x-c['mm']
            ok=abs(delta)<=tol+1e-8
            tests.append(dict(name=c["name"],mm=y-x,expected=c["mm"],residual=delta,tol=tol,ok=ok))
        if not ok:
            errors.append(f"Check failed: {tests[-1]['name']}")
    return dict(sha256=data["sha256"],parts=len(parts),solid=sum(p["solid"] for p in parts.values()),
                scene_count=len(scenes),actions=dict(Counter(p.get("action") or "unassigned" for p in parts.values())),
                checked_prisms=len(profiles),unverified_collisions=unsupported,overlaps_mm3=conflicts,
                checks=tests,errors=errors,complete=not errors and not unsupported)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("audit", type=Path)
    p.add_argument("checks",type=Path)
    p.add_argument("--out",type=Path,required=True)
    args=p.parse_args()
    result=verify(read(args.audit),read(args.checks))
    write(args.out,result)
    print(f"{result['parts']} parts, {len(result['checks'])} checks, {len(result['errors'])} errors")
    if not result['complete']:
        raise SystemExit(1)
