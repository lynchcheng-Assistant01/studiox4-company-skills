"""Compare projected hinge direction to independent, two-stroke dashed elevation symbols in a PDF."""
import argparse,json,math,sys
from pathlib import Path


def vec(a,n):
    if len(a)!=n or not all(type(i)in (int,float) and math.isfinite(i)for i in a):
        raise ValueError("Check vector size and coordinates")
    return list(a)


def hand(hinge,free,right):
    h,f,v=[vec(p,3)for p in [hinge,free,right]]
    denom=math.hypot(*v)
    if denom==0:raise ValueError("Undefined view direction")
    d=sum((a-b)*c/denom for a,b,c in zip(h,f,v))
    if abs(d)<=1e-8:raise ValueError("Hinge and free edge project together")
    return "left"if d<0 else "right"


def marks(page,tol):
    # PyMuPDF reports unrotated coordinates. Reject rotations here instead of guessing paper orientation.
    if page.rotation:raise ValueError("Use unrotated page coordinates in an unrotated PDF")
    for g in page.get_drawings():
        items=g["items"]
        pat=(g.get("dashes") or "").replace(" ","")
        if not pat.startswith("[")or pat.startswith("[]")or len(items)!=2 or any(s[0]!="l"for s in items):continue
        if not g.get('color') or g.get("stroke_opacity",1)==0:continue
        a,b,c,d=[[p.x*25.4/72,p.y*25.4/72]for line in items for p in line[1:]]
        if math.dist(b,c)>tol:continue
        top,bottom=sorted([a,d],key=lambda p:p[1])
        if abs(top[0]-bottom[0])>tol or not top[1]<b[1]<bottom[1] or abs(b[0]-a[0])<=2*tol:continue
        lo,hi=sorted([a[0],b[0]])
        yield dict(path=g['seqno'],rect=[lo,top[1],hi,bottom[1]],points=[top,b,bottom],tip='left'if b[0]<a[0] else 'right',
                   mid_error=abs((top[1]+bottom[1])/2-b[1]))


def audit(book,config):
    if set(config)!={'tol_mm','views'}:raise ValueError("Use tol_mm and views")
    tol=vec([config['tol_mm']],1)[0]
    if tol<=0:raise ValueError("Need a positive tolerance on paper")
    pages={};rows=[];seen=set();used=set();leaves=set()
    for v in config["views"]:
        if set(v)!={"leaf","page","view","rect","hinge","free","right"}:
            raise ValueError("Check view fields")
        page=v["page"];leaf=v["leaf"];name=v["view"]
        if type(page)is not int or not 1<=page<=len(book):raise ValueError("Bad page number")
        if not all(isinstance(i,str)and i.strip()for i in (name,leaf)):raise ValueError("Need view and leaf IDs")
        loc=(page,name,leaf)
        if loc in seen:raise ValueError("Duplicate view and leaf")
        seen.add(loc);leaves.add(leaf)
        rect=vec(v["rect"],4)
        if rect[0]+2*tol>=rect[2]or rect[1]+2*tol>=rect[3]:raise ValueError("Degenerate paper rectangle")
        expected=hand(v["hinge"],v["free"],v["right"])
        if page not in pages:pages[page]=list(marks(book[page-1],tol))
        def aligned(m):
            left,top,right,bottom=rect
            end,tip=(right,left)if m["tip"]=="left"else(left,right)
            expected=[(end,top),(tip,(top+bottom)/2),(end,bottom)]
            return all(max(abs(a-b)for a,b in zip(x,y))<=tol for x,y in zip(m["points"],expected))
        candidates=[m for m in pages[page]if aligned(m)]
        unique=len(candidates)==1
        ok=False
        if unique:
            c=candidates[0];ref=(page,c['path'])
            ok=ref not in used and c['tip']==expected and c['mid_error']<=tol
            used.add(ref)
        rows.append(dict(page=page,view=name,leaf=leaf,expected=expected,candidates=candidates,ok=ok))
    if not rows:raise ValueError("No independent references")
    extra=[(page,m['path'])for page,items in pages.items()for m in items if (page,m['path'])not in used]
    return dict(leaves=len(leaves),views=len(rows),checks=rows,other_candidates=extra,
                review=bool(extra)or not all(r["ok"]for r in rows),
                scope="Selected pages only. Two connected vector strokes in one dashed path, tip at hinge, y down. Confirm clipping, masking, legend and visibility visually.")


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("pdf",type=Path);cli.add_argument("expected",type=Path)
    try:
        try:import pymupdf as pdf
        except ImportError:import fitz as pdf
        args=cli.parse_args()
        with pdf.open(args.pdf)as book:
            result=audit(book,json.loads(args.expected.read_text(encoding="utf-8-sig")))
        print(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2))
        sys.exit(int(result["review"]))
    except (OSError,KeyError,ValueError,ArithmeticError,AttributeError,RuntimeError,TypeError,ImportError)as exc:
        print("Incomplete paper check:",exc,file=sys.stderr);sys.exit(2)
