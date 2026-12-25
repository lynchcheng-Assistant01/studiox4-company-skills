"""Audit slide order, slide-local image relationships and necessary qualifications across PPTX and PDF."""
from pathlib import Path
import argparse,hashlib,json,posixpath,re,sys,unicodedata,zipfile
import xml.etree.ElementTree as ET
from urllib.parse import unquote


def clean(s):
    if not isinstance(s,str):raise ValueError('Text must be a string')
    return ''.join(unicodedata.normalize('NFC',s).split())


def contains(s,w):
    # The supplied label must not be a suffix of another dimension or the prefix of another unit.
    left=r"(?<![0-9.+−-])" if w[:1].isdigit() else ""
    right=r"(?![a-zA-Z0-9])" if re.search("[a-zA-Z]$",w) else (r"(?![0-9]|[.][0-9])" if w[-1:].isdigit() else "")
    return bool(w and re.search(left+re.escape(w)+right,s))


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def xml(book,name):
    info=book.getinfo(name)
    if info.file_size>32*1024**2:raise ValueError('Check oversized XML separately')
    raw=book.read(info)
    if b'<!DOCTYPE'in raw.upper():raise ValueError('Unsupported XML document type')
    return ET.fromstring(raw)


def links(book,name,review):
    d,b=posixpath.split(name)
    rel=posixpath.join(d,'_rels',b+'.rels')
    found={}
    if rel not in book.namelist():return found
    for r in xml(book,rel):
        ref=r.attrib['Id'];kind=r.attrib['Type'].split('/')[-1]
        if ref in found:raise ValueError('Duplicate relationship')
        if r.get('TargetMode','').lower()=='external':
            review.append([name,'external',kind])
            continue
        target=posixpath.normpath(posixpath.join(d,unquote(r.attrib['Target']))).lstrip('/')
        if target.startswith('../')or target not in book.namelist():
            review.append([name,'missing embedded part',kind])
            continue
        found[ref]=(kind,target)
    return found


def attr(node,key):
    return next((v for k,v in node.attrib.items()if k.endswith('}'+key)),None)


def paragraphs(tree):
    return [s for p in tree.findall('.//{*}p')
            if (s:=clean(''.join(x.text or ''for x in p.findall('.//{*}t'))))]


def audit(deck,pdf,requirements=None):
    try:import pymupdf as engine
    except ImportError:import fitz as engine
    checks={};issues=[];review=[];reports=[];used=set()
    if requirements is not None:
        if not isinstance(requirements,list)or not requirements:raise ValueError('Empty brief')
        for r in requirements:
            i=r['page']
            if type(i)is not int or i<1 or i in checks or set(r)-{'page','visible','images'}:raise ValueError('Bad page requirement')
            words=r.get('visible',[]);images=r.get('images',[])
            if not(isinstance(words,list)and isinstance(images,list)and (words or images)):raise ValueError('Missing checks')
            if not all(clean(w)for w in words)or not all(re.fullmatch('[0-9A-Fa-f]{64}',d)for d in images):raise ValueError('Invalid text or image hash')
            checks[i]=r
    with zipfile.ZipFile(deck)as z,engine.open(pdf)as doc:
        if not doc.is_pdf or doc.needs_pass:raise ValueError('Need readable PDF')
        if len(z.namelist())!=len(set(z.namelist())):raise ValueError('Duplicate package member')
        master='ppt/presentation.xml'
        slide_refs=links(z,master,review)
        ids=xml(z,master).findall('./{*}sldIdLst/{*}sldId')
        if not ids:raise ValueError('No slide order')
        if len(doc)!=len(ids):issues.append(['page count',len(ids),len(doc)])
        for n in sorted(set(checks)-set(range(1,len(ids)+1))):issues.append([n,'requested page absent'])
        seen=set()
        for n,row in enumerate(ids,1):
            kind,path=slide_refs[attr(row,'id')]
            if kind!='slide' or path in seen:raise ValueError('Conflicting slide order')
            seen.add(path)
            tree=xml(z,path);rel=links(z,path,review)
            if tree.get('show','1').lower()in ('false','off','0'):review.append([n,'hidden slide'])
            if any(x.get("hidden","0").casefold()in ("true","on","1")for x in tree.findall(".//{*}cNvPr")):
                review.append([n,"hidden object: verify visibility in handout"])
            notes=[];pics=[]
            for fmt,part in rel.values():
                if fmt=='notesSlide':notes.extend(paragraphs(xml(z,part)))
            for obj in tree.findall('.//{*}blip'):
                key=attr(obj,'embed')
                if key is None or key not in rel or rel[key][0]!='image':
                    issues.append([n,'image not embedded']);continue
                member=rel[key][1]
                used.add(member)
                h=hashlib.sha256()
                with z.open(member)as source:
                    for chunk in iter(lambda:source.read(262144),b''):h.update(chunk)
                pics.append(h.hexdigest())
            body=paragraphs(tree);words=' '.join(body)
            paper=clean(doc[n-1].get_text('text'))if n<=len(doc)else ''
            if not body:review.append([n,'no slide text'])
            if not paper:review.append([n,'no PDF text'])
            if '\ufffd' in paper:review.append([n,'substitution character'])
            lost=[j for j,s in enumerate(body,1)if not contains(paper,s)]
            if lost:review.append([n,'check PDF text rendering or extraction order',lost])
            required=checks.get(n,{})
            for j,w in enumerate(required.get('visible',[]),1):
                word=clean(w)
                match=dict(slide=any(contains(p,word)for p in body),notes=any(contains(p,word)for p in notes),pdf=contains(paper,word))
                if not (match['slide']and match['pdf']):
                    issues.append([n,'check qualifier',j,match])
            for k,h in enumerate(required.get('images',[]),1):
                if h.lower()not in pics:review.append([n,'check replaced, re-encoded or moved image',k])
            reports.append(dict(page=n,texts=len(body),notes=len(notes),images=pics,body_hash=digest(words.encode())))
        attachments=[v for v in z.namelist()if v.startswith('ppt/media/')and v not in used and not v.endswith('/')]
        if attachments:review.append(['check unused or inherited assets',len(attachments)])
    return dict(pages=reports,issues=issues,review=review,scope="Visible slide text and PDF text extraction are proxies. Check page images, content, states, clipping, fonts and order visually. A matching hash does not prove placement.")


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('pptx',type=Path);ap.add_argument('pdf',type=Path)
    ap.add_argument('--require',type=Path)
    try:
        args=ap.parse_args()
        cfg=json.loads(args.require.read_text(encoding='utf-8-sig'))if args.require else None
        r=audit(args.pptx,args.pdf,cfg)
        print(json.dumps(r,indent=1,ensure_ascii=False,allow_nan=False))
        sys.exit(int(bool(r['issues']or r['review'])))
    except (ET.ParseError,zipfile.BadZipFile,OSError,RuntimeError,ValueError,TypeError,KeyError,ImportError,AttributeError)as exc:
        print("Cannot audit deliverables:",exc,file=sys.stderr);sys.exit(2)
