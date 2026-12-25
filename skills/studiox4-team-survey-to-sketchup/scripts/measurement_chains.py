"""Reconcile signed dimension observations between named faces. No geometry is edited."""
import argparse
from collections import defaultdict
import csv
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import json
from pathlib import Path
import sys

UNIT = {k: Fraction(v) for k, v in
        [("mm","1"), ("cm","10"), ("m","1000"), ("in","25.4"), ("ft","304.8")]}
FIELDS = {"id","frame","source","start","end","value","unit","tol","use","replaces"}


def ident(x):
    if not isinstance(x,str) or not x.strip() or x.strip()!=x:
        raise ValueError("Empty or ambiguous label")
    return x


def number(x):
    if isinstance(x,bool) or len(str(x))>64:
        raise ValueError("Invalid decimal")
    v=Decimal(str(x))
    if not v.is_finite() or abs(v.adjusted())>30:
        raise ValueError("Not a finite working dimension")
    return Fraction(v)


def read(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        if path.suffix.lower()==".csv":
            reader=csv.DictReader(f)
            if not reader.fieldnames or len(set(reader.fieldnames))!=len(reader.fieldnames):
                raise ValueError("Check CSV headers")
            return list(reader)
        def unique(pairs):
            data=dict(pairs)
            if len(data)!=len(pairs):
                raise ValueError("Repeated field name")
            return data
        return json.load(f,parse_float=Decimal,object_pairs_hook=unique)


def prepare(rows):
    if not isinstance(rows,list) or not rows:
        raise ValueError("Supply a non-empty list or CSV")
    records={}; replaced={}
    for row in rows:
        if not isinstance(row,dict) or set(row)-FIELDS:
            raise ValueError("Check fields")
        key=ident(row["id"])
        a,b=ident(row["start"]),ident(row["end"])
        unit=UNIT[ident(row["unit"])]
        distance=number(row["value"])*unit
        radius=number(0 if row.get("tol","")=="" else row["tol"])*unit
        if a==b or radius<0 or key in records:
            raise ValueError("Check endpoints, tolerance and unique IDs")
        kind=ident(row["use"])
        if kind not in {"measured","check","estimate","design"}:
            raise ValueError("Unknown observation use")
        records[key]=(ident(row["frame"]),a,b,distance-radius,distance+radius,
                      ident(row["source"]),kind)
        prior=row.get("replaces","")
        if prior!="":
            prior=ident(prior)
            if prior in replaced:
                raise ValueError("Competing replacements")
            replaced[prior]=key
    for k,v in replaced.items():
        x,y=records[k],records[v]
        if x[0]!=y[0] or set(x[1:3])!=set(y[1:3]) or y[6]!=x[6]:
            raise ValueError("Replacement changes frame, endpoints or use")
        seen=set()
        while k in replaced:
            if k in seen:raise ValueError("Replacement cycle")
            seen.add(k);k=replaced[k]
    return {k:v for k,v in records.items() if k not in replaced},replaced


def shortest(edges,origin):
    # x_end <= x_start + bound. Only cycles reachable from this endpoint matter.
    nodes={p for x,y,w,k in edges for p in (x,y)} | {origin}
    dist={origin:Fraction()};back={}
    for step in range(len(nodes)):
        updated=None
        for x,y,w,k in edges:
            if x in dist and (y not in dist or dist[x]+w<dist[y]):
                dist[y]=dist[x]+w
                back[y]=(x,k)
                updated=y
        if updated is None:return dist,back,[]
    p=updated
    for _ in nodes:p=back[p][0]
    trail=[];root=p
    while True:
        p,k=back[p]
        trail.append(k)
        if p==root:return dist,back,trail


def chain(back,start,end):
    path=[]
    while end!=start:
        end,k=back[end]
        path.append(k)
    return path[::-1]


def cycles_for(groups,kinds):
    cycles=[]
    for frame,group in groups.items():
        links=[e for k,(_,x,y,l,u,s,t) in group if t in kinds
               for e in [(x,y,u,k),(y,x,-l,k)]]
        pending={a for a,b,w,k in links}
        while pending:
            dist,_,cycle=shortest(links,min(pending))
            if cycle:cycles.append(dict(frame=frame,ids=cycle))
            pending.difference_update(dist)
    return cycles


def audit(rows):
    records,replaced=prepare(rows)
    groups=defaultdict(list)
    for key,row in records.items():
        groups[row[0]].append((key,row))
    reports=[]
    for frame,group in groups.items():
        links=[(key,r) for key,r in group if r[6]=="measured"]
        for key,row in group:
            _,a,b,lo,hi,origin,use=row
            report=dict(id=key,frame=frame,start=a,end=b,use=use,
                        given_mm=[float(lo),float(hi)])
            reports.append(report)
            edges=[]
            for label,(_,x,y,l,u,src,_) in links:
                if src!=origin:
                    edges.extend([(x,y,u,label),(y,x,-l,label)])
            ua,pa,ca=shortest(edges,a)
            ub,pb,cb=shortest(edges,b)
            if ca or cb:
                report.update(status="conflicting_controls",cycle=ca or cb)
            elif b not in ua or a not in ub:
                report.update(status="not_independent")
            else:
                lower,upper=-ub[a],ua[b]
                gap=max(Fraction(),lo-upper,lower-hi)
                status=("conflict" if gap else "consistent")
                if use in ("estimate","design"):
                    status="different" if gap else "compatible"
                report.update(status=status,control_mm=[float(lower),float(upper)],
                              min_separation_mm=float(gap),
                              upper_path=chain(pa,a,b),lower_path=chain(pb,b,a))
    cycles=cycles_for(groups,{"measured"})
    # Cross-check all claimed dimensions together, without adding check rows to independent evidence.
    joint=cycles_for(groups,{"measured","check"})
    attention=bool(cycles or joint) or any(r["status"]in ("conflict","conflicting_controls")
            or (r["status"]=="not_independent" and r["use"]=="check") for r in reports)
    return dict(rows=reports,retired=replaced,cycles=cycles,joint_cycles=joint,needs_review=attention,
                limit="No inferred level, surface, direction, unit, site tolerance or approval. Same-source chains are excluded from independent checks.")


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("measurements",type=Path)
    try:
        data=audit(read(cli.parse_args().measurements))
        print(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False))
        sys.exit(int(data["needs_review"]))
    except (KeyError,TypeError,ValueError,ArithmeticError,OSError,csv.Error,InvalidOperation) as exc:
        print("Incomplete dimension check:",exc,file=sys.stderr)
        sys.exit(2)
