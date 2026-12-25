"""Check declared links, anchors and media roles in an isolated local HTML handoff. Does not execute scripts."""
import argparse,html.parser,json,math,re,sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit,unquote
from unicodedata import normalize


class Page(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids=Counter();self.links=[];self.issues=[];self.embedded=0;self.review=[]
    def handle_starttag(self,tag,pairs):
        data=dict(pairs);line=self.getpos()[0]
        if 'id'in data and data['id']:self.ids[data['id']]+=1
        if tag=='base':self.review.append([line,"custom base: verify effective paths"])
        if 'srcset'in data:self.review.append([line,"check responsive image selection"])
        if tag=='iframe':self.review.append([line,"check frame and origin"])
        for k in ('src','poster','href','xlink:href','data' if tag=='object'else ''):
            if k and k in data:
                value=data[k]or ""
                if value.lstrip().lower().startswith('data:'):self.embedded+=1;continue
                self.links.append((line,tag,k,value.strip()))


def safe_target(root,base,path):
    if not path:return base
    folder=root if path.startswith('/')else base.parent
    for component in path.lstrip('/').split('/'):
        if component in ('','.'):continue
        if component=='..':
            folder=folder.parent
            if not folder.is_relative_to(root):return None
            continue
        if not folder.is_dir():return None
        # A case-insensitive local disk can mask a broken link on a different host.
        found=[p for p in folder.iterdir()if normalize('NFC',p.name)==normalize('NFC',component)]
        if len(found)!=1 or found[0].is_symlink():return None
        folder=found[0]
    if folder.is_dir():folder=folder/'index.html'
    if folder.is_symlink()or not folder.is_file()or not folder.resolve().is_relative_to(root):return None
    return folder


def read(page):
    q=Page()
    q.feed(page.read_text(encoding="utf-8-sig"));q.close()
    return q


def seconds(value):
    fields=value.split(':')
    if len(fields)>3 or any(not re.fullmatch(r'\d+(?:[.]\d+)?',t) for t in fields):
        raise ValueError("Check media fragment")
    r=0
    for i,n in enumerate(fields):
        num=float(n)
        if not math.isfinite(num) or (i>0 and num>=60) or (i<len(fields)-1 and '.'in n):raise ValueError("Invalid time")
        r=r*60+num
    return r


def media_ok(path):
    ext=path.suffix.lower()
    if ext not in ('.pdf','.mp4','.m4v','.mov','.webp','.png','.jpg','.jpeg','.m3u8'):return True
    with path.open('rb')as f:head=f.read(64)
    if ext=='.pdf':return head.startswith(b'%PDF-')
    if ext in ('.mp4','.m4v','.mov'):return head[4:8] in (b'ftyp',b'moov',b'mdat',b'wide',b'free')
    if ext=='.webp':return head[:4]==b'RIFF'and head[8:12]==b'WEBP'
    if ext=='.png':return head.startswith(b'\x89PNG\r\n\x1a\n')
    if ext=='.m3u8':return head.lstrip().startswith(b'#EXTM3U')
    return head.startswith(b'\xff\xd8')


def inspect(page,single=False,duration=None,root=None):
    if page.is_symlink()or not page.is_file():raise ValueError("Supply the delivered HTML file")
    path=page.resolve(strict=True)
    root=root.resolve(strict=True)if root else path.parent
    if not path.is_relative_to(root)or not root.is_dir():raise ValueError("Entry not in package")
    data=read(path);pages={path:data};issues=data.issues;review=data.review
    local=set();external=0;times=[]
    if duration is not None and (not math.isfinite(duration)or duration<=0):raise ValueError('Invalid timeline length')
    for id0,n in data.ids.items():
        if n>1:issues.append(["duplicate anchor",id0])
    for line,tag,field,href in data.links:
        u=urlsplit(href)
        if u.scheme or u.netloc:
            external+=1
            if tag!='a':(issues if single else review).append([line,tag,'remote or special dependency'])
            else:review.append([line,tag,"check external destination"])
            continue
        target=unquote(u.path);frag=unquote(u.fragment)
        if not href or href=='#':
            review.append([line,tag,'empty destination or dynamic control']);continue
        if single and target:
            issues.append([line,tag,'requires sibling file']);continue
        if target.startswith('/')and not single:review.append([line,tag,'root-relative URL'])
        dest=safe_target(root,path,target)
        if not dest:
            issues.append([line,tag,"missing, ambiguous, linked or outside package",target]);continue
        if dest!=path:
            local.add(dest.relative_to(root).as_posix())
            if not media_ok(dest):issues.append([line,'unexpected media type',target])
        if frag and dest.suffix.lower()in ('.html','.htm'):
            if dest not in pages:pages[dest]=read(dest)
            if pages[dest].ids.get(frag)!=1:issues.append([line,tag,'ambiguous or missing anchor',frag])
        elif frag.startswith('t=') and dest.suffix.lower()in ('.mp4','.m4v','.mov'):
            parts=frag[2:].split(',')
            if len(parts)>2:raise ValueError('Bad media interval')
            start=seconds(parts[0]);end=seconds(parts[1])if len(parts)==2 else None
            times.append(dict(file=target,start=start,end=end))
            if end is not None and end<=start:issues.append([line,'non-positive interval'])
            if duration is not None and (start>=duration or (end is not None and end>duration)):
                issues.append([line,'outside supplied timeline'])
    return dict(unique_local=sorted(local),embedded=data.embedded,external=external,
                timeline=times,issues=issues,review=review,
                limit="Declared HTML references only. No CSS, script state, embedded payload, permissions or destination semantics. Exercise the actual copy and actual interactions.")


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('page',type=Path);p.add_argument('--single',action='store_true')
    p.add_argument('--seconds',type=float);p.add_argument('--root',type=Path)
    try:
        a=p.parse_args();r=inspect(a.page,a.single,a.seconds,a.root)
        print(json.dumps(r,ensure_ascii=False,indent=1,allow_nan=False));sys.exit(int(bool(r['issues']or r['review'])))
    except (OSError,TypeError,ValueError,ArithmeticError)as exc:
        print("Incomplete viewer audit:",exc,file=sys.stderr);sys.exit(2)
