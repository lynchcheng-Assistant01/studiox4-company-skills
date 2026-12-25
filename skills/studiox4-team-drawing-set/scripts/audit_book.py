#!/usr/bin/env python3
"""Offline structural checks for a drawing PDF. Does not certify content or legibility."""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re
import sys

try:
    import pymupdf as pdf
except ImportError:
    try:
        import fitz as pdf
    except ImportError:
        print("Missing PyMuPDF. Use a Python environment with pymupdf installed.",file=sys.stderr)
        sys.exit(2)


def digest(path):
    with path.open("rb") as f:
        result = hashlib.sha256()
        for b in iter(lambda: f.read(1048576), b""):
            result.update(b)
        return result.hexdigest()


def target(doc, link, refs):
    """Resolve page objects before relying on version-specific page numbering."""
    xref = link.get("xref", 0)
    if xref:
        for key in ("Dest", "A/D"):
            kind, val = doc.xref_get_key(xref, key)
            if kind == "array":
                ref = re.match(r"\[\s*(\d+)\s+\d+\s+R\b", val)
                if ref:
                    return refs.get(int(ref[1]))
    dest = link.get("page")
    if link["kind"] == pdf.LINK_GOTO and type(dest) is int:
        return dest + 1
    name = link.get("nameddest")
    if name and hasattr(doc, "resolve_names"):
        q = doc.resolve_names().get(name, {}).get("page")
        if type(q) is int:
            return q + 1
    return None


def numeric_labels(page):
    result = {}
    for x0, y0, x1, y1, word, *_ in page.get_text("words"):
        if re.fullmatch(r"[+±−-]?\d+(?:\.\d+)?",word):
            key = (round((x0+x1)/2,1),round((y0+y1)/2,1))
            result.setdefault(key, []).append(word)
    return result


def inspect(path, cfg):
    bad, notes, rows = [], [], []
    with pdf.open(path) as doc:
        if not doc.is_pdf or doc.needs_pass or len(doc) < 1:
            raise ValueError("Need an accessible PDF with pages")
        if doc.is_repaired:
            notes.append("PDF required repair during opening")
        count = len(doc)
        refs = {doc.page_xref(i): i+1 for i in range(count)}
        if cfg.index is not None and not 1 <= cfg.index <= count:
            raise ValueError("Invalid index page")
        for p in doc:
            pos = p.number + 1
            w, h = [round(q*25.4/72, 3) for q in (p.rect.width, p.rect.height)]
            if cfg.paper_mm and any(abs(a-b) > 0.5 for a,b in zip((w,h),cfg.paper_mm)):
                bad.append([pos, "paper_mm", w, h])
            content = p.get_text("text")
            if not content.strip():
                notes.append([pos, "no extractable text, inspect visually"])
            if "\ufffd" in content:
                notes.append([pos, "replacement characters, check font/encoding"])
            for item in cfg.contains:
                if item not in content:
                    bad.append([pos, "required text not found", item])
            sheet = None
            if cfg.id_regex:
                m = cfg.id_regex.search(content)
                if not m or not (m[1] or "").strip():
                    bad.append([pos, "missing sheet ID"])
                else:
                    sheet = m[1].strip()
            dests, ext, boxes = [], 0, {}
            links = p.get_links()
            link_nodes = sum(t[1] == pdf.PDF_ANNOT_LINK for t in p.annot_xrefs())
            if link_nodes > len(links):
                bad.append([pos, "unresolved link annotations", link_nodes - len(links)])
            for link in links:
                rect = link.get("from")
                if not rect or rect.is_empty or not p.rect.intersects(rect):
                    bad.append([pos, "link outside page"])
                elif (rect & p.rect).width*(rect & p.rect).height<rect.width*rect.height*.99:
                    bad.append([pos, "link clipped by page", list(rect)])
                if link["kind"] in (pdf.LINK_URI, pdf.LINK_LAUNCH, pdf.LINK_GOTOR):
                    ext += 1
                    continue
                number = target(doc, link, refs)
                if number is None or not 1 <= number <= count:
                    bad.append([pos, "unresolved internal link", link.get("xref")])
                else:
                    dests.append(number)
                    if rect and not rect.is_empty:
                        boxes.setdefault(tuple(round(x,2) for x in rect),[]).append(number)
            for area,targets in boxes.items():
                if len(set(targets))>1:
                    bad.append([pos, "same link region, different destinations", area, sorted(set(targets))])
            if ext:
                notes.append([pos, "external links not followed", ext])
            if cfg.index and pos != cfg.index and cfg.index not in dests:
                bad.append([pos, "missing link back to index"])
            spans = [s for b in p.get_text("dict", flags=pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES)["blocks"]
                     for line in b.get("lines", []) for s in line["spans"] if s["text"].strip()]
            size = min((s["size"] for s in spans), default=None)
            if cfg.min_pt and size is not None and size < cfg.min_pt-0.01:
                notes.append([pos, "small text, check print", round(size, 2)])
            rows.append(dict(page=pos, id=sheet, paper_mm=[w,h],
                             min_pt=round(size,2) if size is not None else None,
                             links_to=sorted(dests), external=ext, _regions=boxes,
                             _numbers=numeric_labels(p) if cfg.peer else {}))
        if cfg.index:
            missing = sorted(set(range(1,count+1))-{cfg.index}-set(rows[cfg.index-1]["links_to"]))
            if missing:
                bad.append([cfg.index, "missing links from index", missing])
        if cfg.id_regex:
            for code, n in Counter(r["id"] for r in rows if r["id"]).items():
                if n > 1:
                    bad.append(["duplicate sheet ID", code, n])
    return dict(name=path.name, sha256=digest(path), pages=count,
                internal_links=sum(len(r["links_to"]) for r in rows),
                issues=bad, review=notes, sheets=rows)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("pdf", type=Path)
    p.add_argument("--peer", type=Path, help="Same issue, e.g. second language")
    p.add_argument("--paper-mm", nargs=2, type=float, metavar=("WIDTH","HEIGHT"))
    p.add_argument("--id-regex", help="First match, one capturing group. Multiline enabled.")
    p.add_argument("--contains", action="append", default=[], help="Exact text required on every sheet")
    p.add_argument("--index", type=int, help="One-based index page. Require direct two-way navigation")
    p.add_argument("--min-pt", type=float, help="Review threshold, not a universal standard")
    cfg = p.parse_args()
    try:
        if cfg.id_regex is not None:
            cfg.id_regex = re.compile(cfg.id_regex,re.M)
            if cfg.id_regex.groups != 1:
                raise ValueError("Supply exactly one capturing group for ID")
        if cfg.peer and cfg.pdf.resolve() == cfg.peer.resolve():
            raise ValueError("Peer must be another file")
        if any(not math.isfinite(x) or x <= 0 for x in (cfg.paper_mm or []) + ([cfg.min_pt] if cfg.min_pt is not None else [])):
            raise ValueError("Expected positive paper size and point size")
        result = {"books":[inspect(cfg.pdf, cfg)], "cross_issues":[],
                  "limit":"Flags are not unique defects. Peers compare coincident link boxes and number centers in pt only. Independently check dimensions, meaning and print."}
        if cfg.peer:
            result["books"].append(inspect(cfg.peer, cfg))
            x, y = result["books"]
            if x["pages"] != y["pages"]:
                result["cross_issues"].append("Different page counts")
            for a,b in zip(x["sheets"], y["sheets"]):
                for key in ("id","links_to","paper_mm"):
                    if a[key] != b[key]:
                        result["cross_issues"].append([a["page"],key,a[key],b[key]])
                if a["paper_mm"] != b["paper_mm"]:
                    continue
                for kind, label in (("_regions","hotspot destinations"),("_numbers","numeric labels")):
                    left, right = a[kind], b[kind]
                    common = left.keys() & right.keys()
                    result.setdefault("aligned_comparisons",Counter())
                    result["aligned_comparisons"][label] += len(common)
                    for location in sorted(common):
                        if sorted(left[location]) != sorted(right[location]):
                            result["cross_issues"].append([a["page"],label,location,left[location],right[location]])
            if not cfg.id_regex:
                x["review"].append("Sheet IDs not checked. Supply --id-regex.")
        for book in result["books"]:
            for row in book["sheets"]:
                del row["_regions"], row["_numbers"]
        result["issue_count"] = sum(len(b["issues"]) for b in result["books"]) + len(result["cross_issues"])
        print(json.dumps(result,indent=2,ensure_ascii=False))
        return int(result["issue_count"] > 0)
    except (OSError, RuntimeError, ValueError, re.error, pdf.FileDataError) as exc:
        print("Cannot check PDF:",exc,file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
