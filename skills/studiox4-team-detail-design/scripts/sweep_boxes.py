#!/usr/bin/env python3
"""Analytic broad phase for translating axis-aligned boxes over t=0..1. No rotation or deformation."""
import argparse
import itertools
import json
import math
import sys
from pathlib import Path


def number(x):
    if type(x) not in (int, float) or not math.isfinite(x):
        raise ValueError("Expected finite coordinates")
    return float(x)


def point(x):
    if not isinstance(x, list) or len(x) != 3:
        raise ValueError("Supply three values per XYZ vector in mm")
    return [number(v) for v in x]


def interval(a, b, gap):
    enter, leave = 0.0, 1.0
    for i in range(3):
        # a.min + d*t <= b.max + gap and a.max + d*t >= b.min - gap
        low = number(b[0][i] - a[1][i] - gap)
        high = number(b[1][i] - a[0][i] + gap)
        v = number(a[2][i] - b[2][i])
        if v == 0:
            if low > 0 or high < 0:
                return None
        else:
            t1, t2 = sorted((low/v, high/v))
            enter, leave = max(enter, t1), min(leave, t2)
            if enter > leave:
                return None
    return [enter, leave]


def check(obj):
    if not isinstance(obj, dict) or set(obj) - {"boxes", "gap_mm", "pairs"}:
        raise ValueError("Use only boxes, gap_mm, pairs. No rotation or scale")
    gap = number(obj.get("gap_mm", 0))
    if gap < 0:
        raise ValueError("gap_mm must be nonnegative")
    raw, boxes = obj["boxes"], {}
    if not isinstance(raw, list) or len(raw) < 2:
        raise ValueError("Supply at least two boxes")
    for b in raw:
        if not isinstance(b, dict) or set(b) != {"id", "min", "max", "move"}:
            raise ValueError("Every box needs id, min, max, move (use [0,0,0] if fixed)")
        key = b["id"]
        if not isinstance(key, str) or not key.strip() or key.strip() != key or key in boxes:
            raise ValueError("Invalid or repeated ID")
        lo, hi, move = (point(b[f]) for f in ("min", "max", "move"))
        if not all(x < y for x, y in zip(lo, hi)):
            raise ValueError("Expected min < max on every axis for " + key)
        boxes[key] = (lo, hi, move)
    if "pairs" in obj:
        pairs = obj["pairs"]
        if not isinstance(pairs, list) or not pairs:
            raise ValueError("Supply a non-empty list of pairs or omit it to check all pairs")
        seen = set()
        for pair in pairs:
            if (not isinstance(pair, list) or len(pair) != 2 or pair[0] == pair[1]
                    or not all(k in boxes for k in pair) or frozenset(pair) in seen):
                raise ValueError("Unknown, duplicate or invalid pair")
            seen.add(frozenset(pair))
    else:
        pairs = itertools.combinations(boxes, 2)
    total, flags = 0, []
    for left, right in pairs:
        total += 1
        a, b = boxes[left], boxes[right]
        window = interval(a, b, gap)
        if window is not None:
            flags.append({"pair": [left, right], "review_t": window,
                          "touch_or_overlap_t": interval(a, b, 0)})
    return {"checked_pairs": total, "scope": "selected" if "pairs" in obj else "all",
            "gap_per_axis_mm": gap, "candidates": flags,
            "limit": "AABB candidates only. Check actual shapes, contacts, installation and other poses."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    try:
        output = check(json.loads(args.file.read_text(encoding="utf-8-sig")))
        print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))
    except (KeyError, TypeError, ValueError, OSError, OverflowError) as exc:
        print("Invalid motion data:", exc, file=sys.stderr)
        sys.exit(2)
    sys.exit(1 if output["candidates"] else 0)
