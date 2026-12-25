"""Cross a triangulated panel at explicit interior levels. Report XY rings, not fabrication approval."""
import argparse,json,math,sys
from collections import Counter,defaultdict
from pathlib import Path


def number(x):
    if type(x)not in (float,int) or not math.isfinite(x):raise ValueError("Expected finite number")
    return x


def cut(vertices,triangles,z):
    if not vertices or not triangles:raise ValueError("Empty triangle surface")
    z=number(z)
    coords=[]
    for p in vertices:
        if len(p)!=3:raise ValueError("Expected XYZ triples")
        coords.append(tuple(number(x)for x in p))
    if any(p[2]==z for p in coords):raise ValueError("Cut intersects a vertex. Choose a nearby interior level.")
    nodes={};links=defaultdict(set)
    for tri in triangles:
        if len(tri)!=3 or any(type(i)is not int or not 0<=i<len(coords)for i in tri) or len(set(tri))<3:
            raise ValueError("Expected triangle indices")
        hits=[]
        for i,j in zip(tri,tri[1:]+tri[:1]):
            i,j=sorted((i,j))
            a,b=coords[i],coords[j]
            if (a[2]<z)==(b[2]<z):continue
            key=(i,j)
            if key not in nodes:
                f=(z-a[2])/(b[2]-a[2])
                nodes[key]=tuple(a[k]+f*(b[k]-a[k])for k in (0,1))
            hits.append(key)
        if hits:
            u,v=hits
            if v in links[u] or nodes[u]==nodes[v]:raise ValueError("Duplicate or collapsed section edge")
            links[u].add(v);links[v].add(u)
    if not links or any(len(n)!=2 for n in links.values()):
        raise ValueError("No complete section. Check surface, depth, common indices and seams.")
    remaining=set(links)
    loops=[]
    while remaining:
        start=min(remaining);prev=None;here=start;ring=[]
        while here in remaining:
            remaining.remove(here);ring.append(nodes[here])
            prev,here=here,min(links[here]-{prev})
        if here!=start or len(ring)<3:raise ValueError("Open section")
        loops.append(ring)
    return loops


def profiles(vertices,triangles,z):
    from shapely.geometry import Polygon
    polys=[Polygon(r)for r in cut(vertices,triangles,z)]
    if any(not p.is_valid or p.area<=0 for p in polys):raise ValueError("Invalid section polygon")
    out=[]
    for i,p in enumerate(polys):
        others=[u for j,u in enumerate(polys)if j!=i]
        if any(p.boundary.intersects(u.boundary)for u in others):
            raise ValueError("Crossing or touching rings")
        depth=sum(u.contains(p)for u in others)
        a,b,c,d=p.bounds
        out.append(dict(depth=depth,void=bool(depth%2),center=[(a+c)/2,(b+d)/2],width=c-a,height=d-b,
                        area=p.area,circularity=4*math.pi*p.area/(p.length*p.length)))
    return sorted(out,key=lambda p:(p["depth"],p["center"]))


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('mesh',type=Path)
    ap.add_argument('--z',nargs='+',type=float,required=True)
    args=ap.parse_args()
    data=json.loads(args.mesh.read_text(encoding='utf-8-sig'))
    if data.get("units")!="mm":raise ValueError("Provide a common frame in mm")
    if len(set(args.z))!=len(args.z):raise ValueError("Duplicate cut levels")
    edge_counts=Counter(tuple(sorted(e)) for tri in data['f'] for e in zip(tri,tri[1:]+tri[:1]))
    if not edge_counts or any(n!=2 for n in edge_counts.values()):
        raise ValueError("Expected a closed mesh with two faces at every indexed edge")
    result=[dict(z=z,rings=profiles(data['v'],data['f'],z))for z in args.z]
    print(json.dumps(dict(sections=result,limit="Bounds and roundness on the requested slices only. Trace inner walls, depth and function separately."),allow_nan=False,ensure_ascii=False))


if __name__=='__main__':
    try:main()
    except (ArithmeticError,OSError,KeyError,TypeError,ValueError,AttributeError,ImportError)as exc:
        print("Check incomplete:",exc,file=sys.stderr);sys.exit(2)
