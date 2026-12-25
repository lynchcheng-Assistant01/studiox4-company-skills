"""Continuous angular contact of one rigid rectangular leaf against fixed AABBs (vertical pivot)."""
import argparse,json,math,sys
from pathlib import Path
from decimal import Decimal


def vector(seq,n):
    if not isinstance(seq,(tuple,list)) or len(seq)!=n or not all(type(x)in (int,float) and math.isfinite(x) for x in seq):
        raise ValueError("Use finite coordinates")
    return tuple(float(v)for v in seq)


def box(seq):
    a,b,c,d,e,f=vector(seq,6)
    if not (a<d and b<e and c<f):raise ValueError("Expected strictly positive box size")
    return (a,b,c,d,e,f)


def corners(obj):
    x,y,z,u,v,t=obj
    return [(x,y),(u,y),(u,v),(x,v)]


def rotate(pts,t):
    c,s=math.cos(t),math.sin(t)
    return [(x*c-y*s,x*s+y*c)for x,y in pts]


def roots(a,b,value,start,end):
    r=math.hypot(a,b)
    if r==0 or abs(value)>r+8*math.ulp(r):return
    base=math.atan2(b,a)
    delta=math.acos(max(-1,min(1,value/r)))
    for angle in (base-delta,base+delta):
        k=math.ceil((start-angle)/math.tau)
        t=angle+k*math.tau
        while t<=end:
            if t>=start:yield t
            t+=math.tau


def sweep(pivot,angles,leaf,block):
    px,py=vector(pivot,2)
    f,t=vector(angles,2)
    if not all(-720<=x<=720 for x in (f,t))or abs(t-f)>360:raise ValueError("Supply one turn or less")
    a=box(leaf);x,y,z,u,v,w=box(block)
    def relative(coord,base):
        return float(Decimal(str(coord))-Decimal(str(base)))
    b=(relative(x,px),relative(y,py),z,relative(u,px),relative(v,py),w)
    vertical=min(a[5],b[5])-max(a[2],b[2])
    if vertical<0:return dict(first=None,intervals=[],events=[],status="clear")
    L,O=corners(a),corners(b)
    lo,hi=map(math.radians,sorted([f,t]))
    times={lo,hi}
    # Contact must change at a corner crossing a supporting line of the other rectangle.
    for pts,target,sign in ((L,b,1),(O,a,-1)):
        for x,y in pts:
            for z in (0,3):
                times.update(roots(x,-sign*y,target[z],lo,hi))
                times.update(roots(y,sign*x,target[z+1],lo,hi))
    eps=64*math.ulp(max(1.,*map(abs,a[:2]+a[3:5]+b[:2]+b[3:5])))
    def state(angle):
        separation=[]
        for pts,target in ((rotate(L,angle),b),(rotate(O,-angle),a)):
            for d in range(2):
                val=[p[d]for p in pts]
                separation.append(min(max(val)-target[d],target[d+3]-min(val)))
        depth=min(separation+[vertical])
        return "clear" if depth< -eps else "touch" if depth<=eps else "overlap"
    ordered=sorted(times,reverse=t<f)
    raw=[];events=[];first=None
    for j,angle in enumerate(ordered):
        s=state(angle);degree=math.degrees(angle)
        if s!="clear":
            if first is None:first=degree
            if s=="touch" and (not events or abs(events[-1]-degree)>1e-9):events.append(degree)
        if j==len(ordered)-1:break
        dest=ordered[j+1];mid=state((angle+dest)/2)
        if mid=="clear":continue
        if first is None:first=degree
        if raw and raw[-1][0]==mid and raw[-1][2]==degree:
            raw[-1][2]=math.degrees(dest)
        else:raw.append([mid,degree,math.degrees(dest)])
    hit=any(k=="overlap"for k,a0,b0 in raw)or state(ordered[0])=="overlap"or state(ordered[-1])=="overlap"
    return dict(first=first,intervals=raw,events=events,status="overlap" if hit else "touch" if first is not None else "clear")


def audit(data):
    if set(data)!={"units","pivot","degrees","leaf","fixed"}or data["units"]!="mm":
        raise ValueError("Use units, pivot, degrees, leaf, fixed")
    fixed=data["fixed"]
    if not isinstance(fixed,list)or not fixed:raise ValueError("Missing obstacles")
    out={}
    for q in fixed:
        if set(q)!={"id","box"}or not isinstance(q["id"],str)or not q["id"].strip()or q["id"]in out:
            raise ValueError("Supply a unique non-empty obstacle ID and box")
        out[q["id"]]=sweep(data["pivot"],data["degrees"],data["leaf"],q["box"])
    return dict(results=out,review=any(r["first"]is not None for r in out.values()),
                limit="Vertical pivot, rigid rectangular boxes. Intervals are bounded by contact angles. Verify hardware, intended contact and working clearances separately.")


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument('file',type=Path)
    try:
        data=audit(json.loads(cli.parse_args().file.read_text(encoding='utf-8-sig')))
        print(json.dumps(data,indent=2,allow_nan=False,ensure_ascii=False))
        sys.exit(int(data['review']))
    except (OSError,TypeError,KeyError,ValueError,ArithmeticError)as exc:
        print("Cannot check sweep:",exc,file=sys.stderr);sys.exit(2)
