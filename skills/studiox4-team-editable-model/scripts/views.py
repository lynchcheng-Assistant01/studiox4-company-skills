"""Flag perspective drift and changes at independently measured points. Never warp the image."""
import argparse,hashlib,json,math,sys
from pathlib import Path


def num(v):
    if type(v)not in (float,int) or not math.isfinite(v):raise ValueError('Expected finite value')
    return v


def coord(a,size):
    if len(a)!=2 or any(not 0<=num(v)<=n for v,n in zip(a,size)):
        raise ValueError('Point outside its own frame')
    return tuple(a)


def points_cover_plane(coords):
    if len(coords)<3:return False
    a=coords[0];b=max(coords,key=lambda p:math.dist(p,a))
    length=math.dist(a,b)
    return max(abs((b[0]-a[0])*(p[1]-a[1])-(b[1]-a[1])*(p[0]-a[0])) for p in coords)>1e-7*length*length


def check(size,data):
    if not isinstance(data,dict)or set(data)-{'verticals','drift_px','pairs','reference_wh','crop','error_px'}:
        raise ValueError("Unexpected fields")
    w,h=size;tol=num(data['drift_px'])
    if min(w,h)<=0 or tol<0:raise ValueError("Bad dimensions")
    verticals=[];locations=[]
    for line in data["verticals"]:
        a,b=[coord(q,size)for q in line]
        if a[1]>b[1]:a,b=b,a
        if a[1]==b[1]:raise ValueError("No vertical span")
        dx=b[0]-a[0];dy=b[1]-a[1];locations.append((a[0]+b[0])/2)
        verticals.append(dict(dx=dx,span=dy,tilt_deg=math.degrees(math.atan2(dx,dy)),ok=abs(dx)<=tol))
    if len(verticals)<2 or max(locations)-min(locations)<=tol:raise ValueError("Use distinct verticals on the image")
    result=dict(verticals=verticals,span_fraction=(max(locations)-min(locations))/w,
                ok=all(r['ok'] for r in verticals))
    if min(locations)>w/3 or max(locations)<2*w/3:
        result['review']='Vertical controls do not cover both outer thirds. Check edges before judging the view.'
    if set(data)&{'pairs','reference_wh','crop','error_px'}:
        size0=data['reference_wh'];t=num(data['error_px'])
        if len(size0)!=2 or min(num(v) for v in size0)<=0 or t<0:raise ValueError("Invalid reference or tolerance")
        rect=data.get('crop',[0,0,*size0])
        x,y=coord(rect[:2],size0);r,b=coord(rect[2:],size0)
        if r<=x or b<=y:raise ValueError("Invalid crop")
        sx=w/(r-x);sy=h/(b-y)
        # Allow the last pixel to round when writing a resized image. No free scaling of the axes.
        aspect_ok=min(abs((b-y)*sx-h),abs((r-x)*sy-w))<=1.000001
        pairs=[];source=[];final=[]
        for p,q in data['pairs']:
            u,v=coord(p,size0);new=coord(q,size)
            if not(x<=u<=r and y<=v<=b):raise ValueError("Reference point outside selected crop")
            expected=[(u-x)*sx,(v-y)*sy]
            delta=math.dist(expected,new);source.append(p);final.append(q)
            pairs.append(dict(expected=expected,actual=new,error_px=delta,ok=delta<=t+1.e-9))
        if not points_cover_plane(source)or not points_cover_plane(final):
            raise ValueError("Use non-collinear reference points on both images")
        result.update(aspect_ok=aspect_ok,points=pairs,max_error=max(p['error_px'] for p in pairs),
                      ok=result['ok']and aspect_ok and all(p['ok']for p in pairs))
    return result


def suggest(file):
    import cv2,numpy as np
    data=cv2.imdecode(np.frombuffer(file.read_bytes(),np.uint8),cv2.IMREAD_GRAYSCALE)
    if data is None:raise ValueError("Cannot decode image")
    h,w=data.shape;found=cv2.createLineSegmentDetector().detect(data)[0];lines=[]
    for segment in ([]if found is None else found):
        x,y,u,v=map(float,segment[0]);dx=u-x;dy=v-y
        if abs(dy)<.14*h or abs(dx)>.15*abs(dy):continue
        tilt=math.degrees(math.atan(dx/dy))
        lines.append(dict(ends=[[x,y],[u,v]],tilt_deg=tilt,span=abs(dy)))
    lines.sort(key=lambda q:-q['span'])
    return dict(size=[w,h],possible_lines=len(lines),longest=lines[:24],review=True,
                scope="Candidates only. Confirm which edges are vertical in the actual space.")


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("image",type=Path);cli.add_argument("--marks",type=Path)
    try:
        args=cli.parse_args()
        if args.marks:
            from PIL import Image,ImageOps
            with Image.open(args.image)as im:size=ImageOps.exif_transpose(im).size
            result=check(size,json.loads(args.marks.read_text(encoding="utf-8-sig")))
            result.update(size=list(size),scope="Only the supplied image-space points. No camera, material or lighting certification.")
        else:result=suggest(args.image)
        result["sha256"]=hashlib.sha256(args.image.read_bytes()).hexdigest()
        print(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=1))
        sys.exit(int(not result.get("ok",False)or bool(result.get("review"))))
    except (ValueError,RuntimeError,LookupError,TypeError,ImportError,AttributeError,OSError,ArithmeticError)as exc:
        print("View check incomplete:",exc,file=sys.stderr);sys.exit(2)
