"""Compare promised picture holds from two saved cuts. Read-only, no retiming, scaling or adjustment."""
import argparse,json,sys
from pathlib import Path
from fractions import Fraction
from cut_audit import sha


def frames(movie):
    if len(movie.streams.video)!=1:raise ValueError('Select a single picture stream')
    previous=None
    for number,f in enumerate(movie.decode(video=0)):
        if f.pts is None or f.time_base is None:raise ValueError('Missing presentation timestamp')
        t=Fraction(f.pts)*f.time_base
        if previous is not None and t<=previous:raise ValueError('Picture timestamps are not increasing')
        previous=t
        yield number,t,f


def at(it,index):
    for i,t,f in it:
        if i==index:return t,f
        if i>index:break
    raise ValueError('Requested run is out of range')


def compare(original,revision,spans):
    import av,numpy as np
    if not spans:raise ValueError('No holds provided')
    old_end=new_end=0
    checks=[]
    with av.open(str(original)) as a,av.open(str(revision)) as b:
        old,new=frames(a),frames(b)
        for source,target,count in spans:
            if any(type(q)is not int for q in (source,target,count))or source<old_end or target<new_end or count<=0:
                raise ValueError('Use ordered non-overlapping runs of positive length')
            old_end=source+count;new_end=target+count
            runs=[];top=[];timing=[];n=0;durations=0
            for offset in range(count):
                i,j=source+offset,target+offset
                t,x=at(old,i);u,y=at(new,j)
                if not offset:t0,u0=t,u
                if x.width!=y.width or x.height!=y.height:raise ValueError("Different frame sizes. Inspect the framing manually.")
                different=t-t0!=u-u0
                dx=getattr(x,'duration',None);dy=getattr(y,'duration',None)
                if dx and dy and dx>0 and dy>0:
                    durations+=1
                    different|=dx*x.time_base!=dy*y.time_base
                if different:timing.append(j)
                p=x.to_ndarray(format="rgb24");q=y.to_ndarray(format="rgb24")
                if np.array_equal(p,q):continue
                n+=1
                if runs and runs[-1][1]==j:runs[-1][1]+=1
                else:runs.append([j,j+1])
                d=np.abs(p.astype(np.int16)-q)
                row,col,_=np.unravel_index(d.argmax(),d.shape)
                top.append(dict(old=i,new=j,seconds=float(u),mean=float(d.mean()),peak=int(d.max()),xy=[int(col),int(row)]))
                top=sorted(top,key=lambda e:(-e['mean'],-e['peak'],e['new']))[:8]
            checks.append(dict(old=source,new=target,count=count,changed=n,changed_runs=runs,largest=top,
                               relative_timing_changes=timing,known_duration_pairs=durations,
                               source_start=float(t0),target_start=float(u0)))
    return dict(old_hash=sha(Path(original)),new_hash=sha(Path(revision)),holds=checks,
                identical=all(not r['changed'] and not r['relative_timing_changes'] for r in checks),
                scope='Zero-based frame runs, end excluded. Only decoded RGB8 and relative picture times within supplied runs. Recompression can change pixels. Check orientation, color, missing durations, sound, subtitles and intent independently.')


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("before",type=Path);cli.add_argument("after",type=Path)
    cli.add_argument("--hold",nargs=3,type=int,metavar=('OLD','NEW','COUNT'),action='append',required=True)
    try:
        args=cli.parse_args()
        report=compare(args.before,args.after,args.hold)
        print(json.dumps(report,ensure_ascii=False,allow_nan=False,indent=1))
        sys.exit(int(not report["identical"]))
    except (ImportError,LookupError,ValueError,TypeError,RuntimeError,OSError,ArithmeticError)as exc:
        print("Picture check incomplete:",exc,file=sys.stderr)
        sys.exit(2)
