"""Cross-check native SKP inventories and optional LayOut references without modifying files."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import xml.etree.ElementTree as ET
from zipfile import ZipFile


def digest(stream):
    h = sha256()
    for chunk in iter(lambda: stream.read(1048576), b''):
        h.update(chunk)
    return h.hexdigest()


def index(report):
    if report['load_status'] != 0:
        raise ValueError('Native load failed')
    rows = report['top_level']
    by_id = {r['pid']: r for r in rows}
    if len(rows) != len(by_id) or any(not k for k in by_id):
        raise ValueError('Missing or duplicate root IDs')
    return by_id


def layout(path, source):
    groups = defaultdict(list)
    pages = []
    embedded = []
    with ZipFile(path) as z:
        if len(set(z.namelist())) != len(z.namelist()):
            raise ValueError('Duplicate archive members')
        for entry in z.infolist():
            if entry.filename.lower().endswith('.skp'):
                with z.open(entry) as f:
                    embedded.append(digest(f))
        doc = ET.fromstring(z.read('document.xml'))
        for page in doc.iter():
            if page.tag.split('}')[-1] != 'pageRef':
                continue
            key = next(v for k, v in page.items() if k.endswith('}id'))
            if not key.startswith('id') or not key[2:].isdigit():
                raise ValueError('Unrecognized page reference')
            tree = ET.fromstring(z.read('pages/page' + key[2:] + '.xml'))
            views = []
            for v in tree.iter():
                if v.tag.split('}')[-1] != 'skpModelRef':
                    continue
                scene = v.get('defaultPageName')
                pid = v.get('defaultPagePID')
                views.append(dict(scene=scene, pid=pid, overrides=[
                    k for k, val in v.items() if k.endswith('Modified') and val not in ('0', 'false')]))
                if pid or scene:
                    groups[(pid, scene)].append(len(pages) + 1)
            pages.append(dict(page=len(pages)+1, name=page.get('name'), views=views))
    if not pages:
        raise ValueError('No recognized pages')
    return dict(embedded_count=len(embedded), all_match=bool(embedded) and all(
        h == source['sha256'] for h in embedded), pages=pages,
        shared_views=[dict(pid=k[0], scene=k[1], pages=sorted(set(a)))
                      for k, a in groups.items() if len(set(a)) > 1],
        no_local_view=[p['page'] for p in pages if not p['views']])


def review(source, result=None, document=None):
    before = index(source)
    out = dict(unit=source['length_unit'], roots=len(before),
               root_tags=Counter(r['tag'] for r in before.values()),
               hidden_roots=sum(bool(r['hidden']) for r in before.values()),
               exclusions='Root inventory only. Verify nested geometry, views, usage and printed sheets separately.')
    if document:
        out['layout'] = layout(document, source)
    if result:
        after = index(result)
        common = before.keys() & after.keys()
        out['delta'] = dict(unit_changed=source['length_unit'] != result['length_unit'],
            missing=sorted(before.keys() - after.keys()), added=sorted(after.keys() - before.keys()),
            changed={i: sorted(k for k in before[i].keys() | after[i].keys()
                               if before[i].get(k) != after[i].get(k))
                     for i in sorted(common) if before[i] != after[i]},
            lost_scenes=list((Counter(source['scenes']) - Counter(result['scenes'])).elements()),
            lost_tags=list((Counter(source['tags']) - Counter(result['tags'])).elements()))
    return out


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--result', type=Path)
    parser.add_argument('--layout', type=Path)
    args = parser.parse_args()
    def load(p):
        return json.loads(p.read_bytes()) if p else None
    print(json.dumps(review(load(args.source), load(args.result), args.layout),
                     ensure_ascii=False, indent=2))
