"""Offline readback for editorial review. No media changes, transcription or uploads."""
import argparse,hashlib,json,math,re,sys,unicodedata
from fractions import Fraction
from pathlib import Path


def sha(path):
    h=hashlib.sha256()
    with path.open('rb')as f:
        for block in iter(lambda:f.read(1048576),b""):h.update(block)
    return h.hexdigest()


def srt(text):
    def time(v):
        m=re.fullmatch(r'(\d+):([0-5]\d):([0-5]\d)[,.](\d{3})',v)
        if not m:raise ValueError("Bad SRT timestamp")
        h,m,s,ms=map(int,m.groups())
        return ((h*60+m)*60+s)*1000+ms
    cues=[]
    for raw in re.split(r'\n[ \t]*\n',text.lstrip('\ufeff').replace('\r\n','\n').strip()):
        if not raw.strip():continue
        lines=raw.strip().splitlines()
        if len(lines)<3 or not re.fullmatch(r'\d+',lines[0].strip()):raise ValueError("Malformed SRT cue")
        a,b=[time(f.strip()) for f in lines[1].split('-->')]
        body='\n'.join(lines[2:]).strip()
        if b<=a or not body:raise ValueError("Empty cue or non-positive duration")
        cues.append((a,b,body))
    if not cues:raise ValueError("Empty SRT")
    return cues


def caption_review(cues,seconds):
    if not math.isfinite(seconds)or seconds<=0:raise ValueError('Invalid runtime')
    flags=[];last=0
    for i,(a,b,body)in enumerate(cues,1):
        if a<last:flags.append([i,"overlap or out of order"])
        if b>round(seconds*1000):flags.append([i,"past picture end"])
        last=max(b,last)
    return flags


def recheck(before,after,kept,source_rate,output_rate):
    """kept[new_frame] = source_frame. For simple CFR trims without rewritten cues."""
    r,s=Fraction(str(source_rate)),Fraction(str(output_rate))
    if r<=0 or s<=0 or not kept or any(type(i)is not int or i<0 for i in kept):
        raise ValueError("Use positive rates and integer source indices")
    if any(b<a for a,b in zip(kept,kept[1:])):raise ValueError("Reordered material needs a scene map")
    def edges(cue,fps):return round(cue[0]*fps/1000),round(cue[1]*fps/1000)
    findings=[]
    if len(before)!=len(after):findings.append("different cue count")
    for i,(old,new)in enumerate(zip(before,after),1):
        a,b=edges(old,r);x,y=edges(new,s)
        if old[2]!=new[2]:findings.append([i,"text changed"])
        if not (0<=x<y<=len(kept))or not (a<b):
            findings.append([i,"outside map or shorter than one frame"]);continue
        if (kept[x],kept[y-1])!=(a,b-1):findings.append([i,"edge shifted"])
        if r==s and any(v!=a+j for j,v in enumerate(kept[x:y])):
            findings.append([i,"inside cue trimmed or repeated"])
    return findings


def normalize(t):
    return ''.join(c.casefold() for c in unicodedata.normalize("NFKC",t)
                   if unicodedata.category(c)[0]not in 'PZC')


def text_flags(fields,terms):
    # Return term numbers only. Do not copy confidential text to the report.
    if not terms or not all(isinstance(x,str)and normalize(x)for x in terms):raise ValueError("Empty review terms")
    return [[name,j]for name,src in fields.items()for j,t in enumerate(terms,1)if normalize(t)in normalize(src)]


def inspect(path,captions=None,max_seconds=None,window=None,terms=None):
    import av
    issues=[];review=[];raw={"file":path.name};result=dict(sha256=sha(path))
    with av.open(str(path))as media:
        if len(media.streams.video)!=1:raise ValueError("Select a file with one video stream")
        v=media.streams.video[0];v.thread_type='AUTO';v.thread_count=4
        raw['container']=' '.join(str(p)for p in media.metadata.values())
        for n,t in enumerate(media.streams):
            raw['track-'+str(n)]=' '.join(str(p)for p in t.metadata.values())
        audios=[]
        for a in media.streams.audio:
            audios.append(dict(start=float(a.time_base*a.start_time)if a.start_time is not None else None,
                               seconds=float(a.time_base*a.duration) if a.duration is not None else None))
        times=[];frames=[];indices=[];last=None
        if window and not(0<=window[0]<window[1] and all(map(math.isfinite,window))):raise ValueError("Bad sample window")
        for j,f in enumerate(media.decode(video=0)):
            if f.pts is None:raise ValueError("Missing presentation timestamp")
            ts=f.pts*f.time_base
            if not times:first=ts
            t=ts-first
            if times and t<=times[-1]:issues.append([j,"non-increasing timestamp"])
            times.append(t)
            if window and window[0]<=float(t)<window[1]:
                # Sample a coarse luminance field. Never assume distinct images imply real camera motion.
                small=f.reformat(width=96,height=64,format='gray')
                line=small.planes[0].line_size;data=bytes(small.planes[0])
                frame=b''.join(data[i*line:i*line+96]for i in range(64))
                if last is not None:frames.append(sum(abs(x-y)for x,y in zip(last,frame))/len(frame))
                last=frame;indices.append(j)
            frame_duration=getattr(f,"duration",None)
        if not times:raise ValueError("No decoded frames")
        nominal=float(v.duration*v.time_base) if v.duration is not None else None
        interval=frame_duration*f.time_base if frame_duration else None
        if interval is None or interval<=0:
            if nominal is None or nominal<=float(times[-1]):raise ValueError("Cannot establish final frame duration")
            end=nominal;review.append("last frame span taken from stream")
        else:end=float(times[-1]+interval)
        if nominal is not None and abs(end-nominal)>.002:review.append("duration differs from stream metadata")
        steps=[float(y-x)for x,y in zip(times,times[1:])]
        start=float(first)
        for i,q in enumerate(audios):
            if q['start']is None or q['seconds']is None:review.append([i,"unknown audio interval"]);continue
            q["tail_delta"]=q['start']+q['seconds']-start-end
            if abs(q["tail_delta"])>.05 or abs(q['start']-start)>.05:review.append([i,'check audio edges'])
        if max_seconds is not None:
            if not math.isfinite(max_seconds)or max_seconds<=0:raise ValueError('Invalid duration limit')
            if end>max_seconds+1e-8:issues.append("picture exceeds brief")
            if any(q.get('tail_delta',0)+end>max_seconds+1e-8 for q in audios):issues.append("audio exceeds brief")
        if window:
            if len(indices)<2:raise ValueError('Need a window containing at least two frames')
            result['window']=dict(count=len(indices),first=indices[0],last=indices[-1],
                                 exact_repeats=sum(x==0 for x in frames),
                                 minimum_mean_change=min(frames),maximum_mean_change=max(frames))
        result.update(decoded=len(times),pixels=[v.width,v.height],seconds=end,start=start,
                      min_interval=min(steps)if steps else None,max_interval=max(steps)if steps else None,audio=audios)
    if captions:
        cues=srt(captions.read_text(encoding='utf-8-sig'))
        raw['caption-file']=captions.name;raw['captions']=''.join(z[2]for z in cues)
        result['captions']=len(cues);issues+=caption_review(cues,end)
    if terms:issues.extend(text_flags(raw,terms))
    result.update(issues=issues,review=review,
        limit="Check real sound, pixels, burned captions, clip identity and audience independently. Only supplied terms in file names, container and stream tags and supplied SRT are scanned. No speech, OCR, chapter, thumbnail or destination checks.")
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('movie',type=Path);parser.add_argument('--srt',type=Path)
    parser.add_argument('--limit',type=float);parser.add_argument('--window',nargs=2,type=float)
    parser.add_argument('--terms',type=Path,help="Local JSON array, never copied into output")
    try:
        args=parser.parse_args()
        terms=json.loads(args.terms.read_text(encoding='utf-8-sig'))if args.terms else None
        if args.terms and(not isinstance(terms,list) or not terms):raise ValueError("Expected an array of terms")
        result=inspect(args.movie,args.srt,args.limit,args.window,terms)
        print(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=1))
        sys.exit(int(bool(result['issues']or result['review'])))
    except (OSError,RuntimeError,KeyError,TypeError,ValueError,AttributeError,ImportError,ArithmeticError)as exc:
        print("Incomplete readback:",exc,file=sys.stderr);sys.exit(2)
