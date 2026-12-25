"""Read DXF sheet regions and potential external dependencies. No access to referenced files."""
import argparse
from collections import Counter
import json,math,sys
from pathlib import Path

DEPENDENCIES={'IMAGE','DWFUNDERLAY','DGNUNDERLAY','PDFUNDERLAY','OLE2FRAME','OLEFRAME','ACAD_PROXY_ENTITY'}


def inspect(doc,regions=None):
    issues=[];warnings=[];regions=regions or []
    types=Counter();counts=Counter();changed=[];marks=[]
    named=set();views={}
    for v in doc.views:
        views[v.dxf.name]=v
    if not isinstance(regions,list):raise ValueError('Expected a list of sheets')
    for spec in regions:
        if set(spec)-{'id','rect','need','view'}:raise ValueError('Unknown sheet requirement')
        name=spec["id"];box=spec["rect"];need=spec.get('need',[name])
        if not isinstance(name,str)or not name.strip()or name in named:raise ValueError('Invalid sheet ID')
        named.add(name)
        if len(box)!=4 or not all(type(q)in (float,int)and math.isfinite(q)for q in box)or box[0]>=box[2]or box[1]>=box[3]:
            raise ValueError('Give each rectangle as X min, Y min, X max, Y max')
        if not need or not isinstance(need,list)or not all(isinstance(v,str)and v.strip()for v in need):
            raise ValueError('Expected a list of paper labels')
        for prior in marks:
            q=prior['rect']
            if min(q[2],box[2])>max(q[0],box[0])and min(q[3],box[3])>max(q[1],box[1]):
                issues.append(['overlapping sheet extents',prior['id'],name])
        if 'view'in spec:
            v=views.get(spec['view'])
            if v is None:issues.append(['missing named view',name])
            else:
                x,y=tuple(v.dxf.center)[:2];a=v.dxf.width/2;b=v.dxf.height/2
                if x-a>box[0]or y-b>box[1]or x+a<box[2]or y+b<box[3]:
                    issues.append(['check named view coverage',name])
        marks.append(dict(id=name,rect=box,need=need,text_items=0,found=set(),locked=0))
    for block in doc.blocks:
        if block.block.is_xref or block.block.is_xref_overlay:issues.append(['external block',block.name])
        for obj in block:
            kind=obj.dxftype()
            if kind in DEPENDENCIES:issues.append(['review linked or opaque object',block.name,kind,obj.dxf.handle])
            if kind=='INSERT'and obj.dxf.name not in doc.blocks:
                issues.append(['missing definition',block.name,obj.dxf.name])
    ms=doc.modelspace()
    for e in ms:
        kind=e.dxftype();types[kind]+=1
        if kind=='DIMENSION':
            val=e.dxf.get('text','')
            if val not in ('','<>')and '<>'not in val:changed.append(e.dxf.handle)
        if kind not in ('TEXT','MTEXT'):continue
        x,y=tuple(e.dxf.insert)[:2]
        text=e.plain_text().strip()
        if not text:continue
        layer=doc.layers.get(e.dxf.layer)
        off=layer.is_off() or layer.is_frozen() or e.dxf.get('invisible',0)!=0
        counts['hidden' if off else 'visible']+=1
        for row in marks:
            a,b,c,d=row['rect']
            if a<=x<c and b<=y<d and not off:
                row['text_items']+=1
                if layer.is_locked():row['locked']+=1
                row['found'].update(value for value in row['need'] if value in text.splitlines())
    for row in marks:
        row['found']=sorted(row['found'])
        missing=sorted(set(row['need'])-set(row['found']))
        if missing:issues.append(['missing direct text',row['id'],missing])
        if row['locked']:warnings.append(['locked text in sheet',row['id'],row['locked']])
    if changed:warnings.append(['manual dimension strings or suppressed values',len(changed)])
    if not types or not doc.units:issues.append(['empty model space or missing units'])
    return dict(issues=issues,review=warnings,views=len(views),model_types=types,text=counts,
                manual_dimension_handles=changed,sheets=marks,units=doc.units,
                scope="Static references and model-space text anchors. No font, clipping, attribute, nested text, layout appearance or dimension association check. Use independent regions and compare native output.")


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("file",type=Path)
    cli.add_argument("--sheets",type=Path)
    try:
        import ezdxf
        arg=cli.parse_args()
        regions=None
        if arg.sheets:
            regions=json.loads(arg.sheets.read_text(encoding='utf-8-sig'))
            if not regions or not isinstance(regions,list):raise ValueError("No sheet requirements")
        result=inspect(ezdxf.readfile(arg.file),regions)
        print(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=1))
        sys.exit(int(bool(result['issues'] or result['review'])))
    except (OSError,TypeError,ValueError,LookupError,AttributeError,ArithmeticError,ImportError)as exc:
        print("Cannot check DXF:",exc,file=sys.stderr);sys.exit(2)
