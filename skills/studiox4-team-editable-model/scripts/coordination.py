"""Independent geometric checks on measured openings, envelopes, alignment and gravity runs."""
from pathlib import Path
from decimal import Decimal
import argparse,json,math,sys


def number(x,minimum=None):
    if type(x)not in (float,int) or not math.isfinite(x) or (minimum is not None and x<minimum):
        raise ValueError("Expected a finite dimension in the permitted range")
    return float(x)


def vector(x,n):
    if not isinstance(x,(tuple,list))or len(x)!=n:raise ValueError("Check coordinate count")
    return tuple(number(i)for i in x)


def delta(a,b):
    return float(Decimal(str(a))-Decimal(str(b)))


def label(x):
    if not isinstance(x,str)or not x.strip()or x.strip()!=x:raise ValueError("Invalid name")
    return x


def keys(row,valid):
    if not isinstance(row,dict)or set(row)-set(valid.split()):raise ValueError("Unexpected data field")


def required(values):
    if not isinstance(values,list)or not values:raise ValueError("Expected a non-empty list")
    return values


def indexed(records):
    if not isinstance(records,list):raise ValueError("Expected a list")
    out={}
    for row in records:
        name=label(row["id"])
        if name in out:raise ValueError("Duplicate ID in same collection")
        out[name]=row
    return out


def openings(cfg):
    keys(cfg,"expected found center_tol size_tol")
    xy=number(cfg['center_tol'],0);dt=number(cfg['size_tol'],0)
    def prepare(records):
        result={}
        for name,q in indexed(records).items():
            keys(q,"id face purpose xy size")
            size=q['size']
            size=vector(size,2)if isinstance(size,list)else (number(size),)
            if min(size)<=0:raise ValueError("Invalid cutout")
            result[name]=(label(q['face']),label(q['purpose']),vector(q['xy'],2),size)
        return result
    need,got=prepare(cfg['expected']),prepare(cfg['found'])
    if not (need or got):raise ValueError("Both opening collections empty")
    candidates={k:[] for k in need};claims={k:[] for k in got};mismatch=[]
    for name,(host,job,pos,size) in need.items():
        for k,(h,j,p,s) in got.items():
            if h!=host or math.hypot(*(delta(a,b)for a,b in zip(p,pos)))>xy:continue
            if job!=j or len(s)!=len(size) or any(abs(delta(a,b))>dt for a,b in zip(s,size)):
                mismatch.append([name,k])
                continue
            candidates[name].append(k);claims[k].append(name)
    # Leave ambiguous connected components unresolved. No nearest-neighbor guessing.
    pairs={a:b[0]for a,b in candidates.items()if len(b)==1 and len(claims[b[0]])==1}
    return dict(matched=pairs,missing=[k for k,l in candidates.items()if not l],
                unused=[k for k,l in claims.items()if not l],
                competing={k:l for k,l in claims.items()if len(l)>1},
                alternatives={k:l for k,l in candidates.items()if len(l)>1},
                nearby_incompatible=mismatch,ok=len(pairs)==len(need)==len(got))


def rings(cfg):
    keys(cfg,"id xy cutout trim body z obstacles required")
    x,y=vector(cfg['xy'],2);cut,trim,body=[number(cfg[k])for k in ('cutout','trim','body')]
    if min(cut,trim,body)<=0:raise ValueError("Non-positive diameter")
    low,high=vector(cfg['z'],2)
    if low>=high:raise ValueError("Check vertical limits")
    limit=number(cfg['required'],0)
    checks=[]
    for code,q in indexed(required(cfg['obstacles'])).items():
        keys(q,'id box')
        a,b,c,d,e,f=vector(q['box'],6)
        if not (a<d and b<e and c<f):raise ValueError("Empty obstacle")
        r=max(cut,body)/2
        lateral=math.hypot(max(delta(a,x),delta(x,d),0),max(delta(b,y),delta(y,e),0))-r
        if abs(lateral)<=8*math.ulp(r):lateral=0.0
        vertical=max(delta(c,high),delta(low,f))
        sep=math.hypot(max(0,lateral),max(0,vertical))
        checks.append(dict(id=code,lateral=lateral,vertical=vertical,clearance=sep,
                           ok=sep>=limit and (vertical>0 or lateral>0)))
    return dict(id=label(cfg['id']),trim_overlap=(trim-cut)/2,body_gap=(cut-body)/2,
                obstacles=checks,ok=trim>cut and body<=cut and all(v['ok']for v in checks))


def level(cfg):
    keys(cfg,"id datum center height edge target tol")
    center=number(cfg["datum"])+number(cfg['center'])
    height=number(cfg["height"])
    if height<=0:raise ValueError("Bad installed height")
    edge=cfg['edge'];tol=number(cfg['tol'],0)
    elevation=center+{"top":.5,"center":0,"bottom":-.5}[edge]*height
    diff=delta(elevation,number(cfg['target']))
    if abs(diff)<=max(math.ulp(elevation),math.ulp(center))*4:diff=0
    return dict(id=label(cfg['id']),edge=edge,world=elevation,residual=diff,ok=abs(diff)<=tol)


def drain(cfg):
    keys(cfg,"id invert minimum outlet")
    points=[vector(a,3)for a in required(cfg["invert"])]
    slope=number(cfg['minimum'],0)
    if len(points)<2 or slope<=0:raise ValueError("Need a positive design fall and distinct endpoints")
    segments=[]
    for a,b in zip(points,points[1:]):
        run=math.hypot(delta(a[0],b[0]),delta(a[1],b[1]));fall=delta(a[2],b[2]);expected=run*slope
        if not run and not fall:raise ValueError("Duplicate point")
        segments.append(dict(run=run,fall=fall,required=expected,
                             ok=fall>0 and fall>=expected-max(math.ulp(fall),math.ulp(expected))*4))
    return dict(id=label(cfg["id"]),segments=segments,outlet=label(cfg["outlet"]),
                ok=all(s["ok"]for s in segments)and cfg['outlet']=="verified")


def audit(data):
    keys(data,"units openings luminaires levels drains")
    if data["units"]!="mm" or len(data)<2:raise ValueError("Explicit mm and at least one check required")
    checks={}
    if 'openings'in data:checks['openings']=openings(data['openings'])
    for kind,fn in [('luminaires',rings),('levels',level),('drains',drain)]:
        if kind in data:
            records=indexed(required(data[kind]))
            checks[kind]={name:fn(row) for name,row in records.items()}
    ok=all(res['ok'] if k=='openings' else all(v['ok']for v in res.values())for k,res in checks.items())
    return dict(ok=ok,checks=checks,scope="Specified relationships only. Measured ports, upright circular cores versus axis-aligned boxes, installed edges and gravity grades. Confirm units, fits, approved discharge, existing structure, access and performance separately.")


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument("file",type=Path)
    try:
        result=audit(json.loads(cli.parse_args().file.read_text(encoding='utf-8-sig')))
        print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
        sys.exit(int(not result['ok']))
    except (TypeError,ValueError,ArithmeticError,KeyError,OSError) as exc:
        print("Incomplete coordination check:",exc,file=sys.stderr);sys.exit(2)
