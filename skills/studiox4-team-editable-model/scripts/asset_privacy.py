"""Locate metadata in picture files and embedded images, without printing source values or rewriting files."""
from collections import Counter
import argparse,hashlib,io,json,sys,zipfile
from pathlib import Path

IMAGE={'.jpg','.jpeg','.png','.webp','.tif','.tiff'}
MAX=64*1024*1024


def fields(raw):
    from PIL import Image
    if len(raw)>MAX:raise ValueError('Large input')
    found=Counter()
    with Image.open(io.BytesIO(raw))as im:
        if im.width*im.height>64000000:raise ValueError('Large image')
        # A file can contain multiple JPEG comments. The convenience dictionary may retain only one.
        for marker,b in getattr(im,'applist',()):
            if marker=='COM':found['comment']+=1
            elif marker=='APP13':found['editor_block']+=1
            elif marker=='APP1' and b.startswith(b'Exif'):found['exif_block']+=1
            elif marker=='APP1' and b'XMP'in b.upper():found['xmp_block']+=1
        if im.format=='PNG':found['text_chunks']+=len(im.text)
        if im.info.get('exif') and not found['exif_block']:found['exif_block']+=1
        if im.info.get('xmp') and not found['xmp_block']:found['xmp_block']+=1
        if im.info.get('comment') and not found['comment']:found['comment']+=1
    return {k:v for k,v in found.items() if v}


def scan(path):
    flags=[];review=[];seen=[]
    def read(tag,raw):
        seen.append(tag)
        try:marked=fields(raw)
        except ImportError:raise
        except Exception:
            review.append([tag,'unreadable or unsupported image']);return
        if marked:flags.append([tag,marked])
    kind=path.suffix.lower()
    if kind=='.pdf':
        import fitz
        with fitz.open(path)as doc:
            if doc.needs_pass or not doc.is_pdf:raise ValueError('Expected an accessible PDF')
            if doc.embfile_count():review.append(['document','embedded file'])
            if doc.get_xml_metadata():review.append(['document','XML metadata'])
            # Include unreferenced image objects. PDF forms can be nested.
            for i in range(1,doc.xref_length()):
                if not doc.xref_is_image(i):continue
                filt=doc.xref_object(i)
                if 'DCTDecode'in filt:
                    b=doc.xref_stream_raw(i)
                    if b and b.startswith(b'\xff\xd8'):read(i,b)
                    else:review.append([i,'filtered JPEG needs manual inspection'])
                elif 'JPXDecode'in filt:review.append([i,'JPEG2000 needs manual inspection'])
                if '/Metadata'in filt:review.append([i,'image metadata object'])
    elif kind=='.pptx':
        with zipfile.ZipFile(path)as book:
            if not any(part.filename=='ppt/presentation.xml'for part in book.infolist()):raise ValueError('Expected presentation')
            budget=4*MAX
            for i,part in enumerate(book.infolist(),1):
                if part.is_dir():continue
                member=part.filename.casefold()
                if member.startswith('ppt/embeddings/'):review.append([i,'embedded file'])
                if Path(member).suffix in IMAGE:
                    budget-=part.file_size
                    if part.file_size>MAX or budget<0:review.append([i,'media limit']);continue
                    read(i,book.read(part))
                elif member.startswith('ppt/media/'):review.append([i,'other media'])
    elif kind in IMAGE:
        if path.stat().st_size>MAX:raise ValueError('Large image')
        read(1,path.read_bytes())
    else:raise ValueError('Unsupported input')
    sha=hashlib.sha256()
    with path.open('rb')as source:
        for block in iter(lambda:source.read(1024*1024),b''):sha.update(block)
    return dict(sha256=sha.hexdigest(),scanned=len(seen),metadata=flags,review=review,
                scope='Image field categories only. PDF inspects JPEG streams and metadata references by object number. PPTX uses one-based package positions. Check text, paths, properties, GPS, hidden content and all other media separately. No clearance or automatic removal.')


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument('file',type=Path)
    try:
        r=scan(cli.parse_args().file)
        print(json.dumps(r,ensure_ascii=False,indent=1))
        sys.exit(int(bool(r['metadata']or r['review'])))
    except Exception as exc:
        print('Incomplete check:',type(exc).__name__,file=sys.stderr)
        sys.exit(2)
