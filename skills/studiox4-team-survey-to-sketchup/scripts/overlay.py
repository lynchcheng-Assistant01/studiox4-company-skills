"""Check a planar rotation and translation between two measured drawing frames, without fitting scale."""
import argparse,json,math,sys
from pathlib import Path

MM={'mm':1.,'cm':10.,'m':1000.,'in':25.4,'ft':304.8}


def label(x):
    if not isinstance(x,str)or not x.strip() or x!=x.strip():raise ValueError("Expected a plain identifier")
    return x


def num(x):
    if type(x)not in (int,float)or not math.isfinite(x):raise ValueError("Expected a finite coordinate")
    return float(x)


def point(row,u):
    if not isinstance(row,list)or len(row)!=2:raise ValueError("Plan XY only")
    return tuple(num(num(t)*u) for t in row)


def sub(a,b):return a[0]-b[0],a[1]-b[1]
def add(a,b):return a[0]+b[0],a[1]+b[1]
def mul(a,b):return a[0]*b[0]-a[1]*b[1],a[1]*b[0]+a[0]*b[1]
def unit(a):
    length=math.hypot(*a)
    if not length:raise ValueError("Coincident anchors")
    return a[0]/length,a[1]/length


def check(d):
    if not isinstance(d,dict)or set(d)-{'source_unit','target_unit','tol_mm','points','probe'}:raise ValueError('Check schema')
    u,v=MM[d['source_unit']],MM[d['target_unit']]
    t=num(d['tol_mm'])
    if t<0 or not isinstance(d['points'],list)or len(d['points'])<2:raise ValueError("Choose two anchors and a tolerance")
    keys=set();points=[]
    for r in d['points']:
        if set(r)!={'id','source','target'}:raise ValueError("Check point fields")
        name=label(r['id'])
        if name in keys:raise ValueError("Duplicate point name")
        keys.add(name)
        points.append((name,point(r['source'],u),point(r['target'],v)))
    (_,a,b),(_,c,e)=points[:2]
    src,dst=sub(c,a),sub(e,b)
    x,y=unit(src),unit(dst)
    rotation=unit(mul(y,(x[0],-x[1])))
    def mapped(p):return add(b,mul(rotation,sub(p,a)))
    def offset(p,o,axis):return mul(sub(p,o),(axis[0],-axis[1]))[1]
    err=max(math.ulp(num(z))for _,p,q in points for z in p+q)*16
    flags=[];results=[];off=False
    if min(math.hypot(*src),math.hypot(*dst))<=2*t+err:flags.append('short control baseline')
    for i,(name,p,q) in enumerate(points):
        forecast=mapped(p)
        dev=math.dist(forecast,q)
        role='anchor' if i<2 else 'check'
        l=offset(p,a,x);r=offset(q,b,y)
        if i>=2 and min(abs(l),abs(r))>2*t+err:
            off=True
            if (l>0)!=(r>0):flags.append('opposite side: '+name)
        if dev>t+err:flags.append('out of tolerance: '+name)
        results.append(dict(id=name,role=role,delta_mm=sub(forecast,q),error_mm=dev))
    if not off:flags.append('missing off-axis check')
    if t<err and err>1e-7:flags.append('coordinate precision too low')
    result=dict(ok=not flags,review=flags,points=results,angle_deg=math.degrees(math.atan2(rotation[1],rotation[0])),
                translation_mm=sub(b,mul(rotation,a)),target_source_baseline_ratio=math.hypot(*dst)/math.hypot(*src),
                limit='Declared units converted to mm. Origin at the first target anchor. No reflection, scale fit, level, field or source independence check.')
    if 'probe'in d:
        if not isinstance(d['probe'],dict)or not d['probe']:raise ValueError("Use named XY probes")
        probes={label(k):mapped(point(p,u))for k,p in d['probe'].items()}
        if not flags:result['target_mm']=probes
    return result


def unique(rows):
    if len(dict(rows))!=len(rows):raise ValueError("Duplicate JSON key")
    return dict(rows)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('control',type=Path)
    try:
        d=json.loads(cli.parse_args().control.read_text(encoding='utf-8-sig'),object_pairs_hook=unique)
        r=check(d)
        print(json.dumps(r,ensure_ascii=False,allow_nan=False,indent=1))
        sys.exit(int(not r['ok']))
    except (LookupError,TypeError,ValueError,ArithmeticError,OSError)as exc:
        print('Overlay incomplete:',exc,file=sys.stderr);sys.exit(2)
