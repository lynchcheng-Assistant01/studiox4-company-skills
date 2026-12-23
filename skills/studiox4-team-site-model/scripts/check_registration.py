#!/usr/bin/env python3
"""Check fixed projected-world/local control pairs. Does not fit, geocode or reproject."""
import argparse
from decimal import Decimal
import json
import math
import sys
from pathlib import Path

SCALES = {"m": 1.0, "cm": 0.01, "mm": 0.001, "in": 0.0254, "ft": 0.3048}


def number(x):
    if type(x) not in (float, int) or not math.isfinite(x):
        raise ValueError("Expected a finite number")
    return float(x)


def vec(x, n):
    if not isinstance(x, list) or len(x) != n:
        raise ValueError(f"Expected {n} coordinates")
    return [number(v) for v in x]


def check(cfg):
    if not isinstance(cfg, dict):
        raise ValueError("Expected one object")
    n = len(cfg["origin_m"])
    if n not in (2, 3):
        raise ValueError("Use 2D or 3D coordinates consistently")
    origin = vec(cfg["origin_m"], n)
    xy = number(cfg["xy_tol_m"])
    z = number(cfg["z_tol_m"]) if n == 3 else None
    if n == 2 and "z_tol_m" in cfg:
        raise ValueError("2D has no Z tolerance")
    if xy < 0 or (z is not None and z < 0):
        raise ValueError("Tolerances cannot be negative")
    unit = SCALES[cfg["unit"]]
    angle = math.radians(number(cfg["rotation_deg"]))
    c, s = math.cos(angle), math.sin(angle)
    rows, pts, ids = [], [], set()
    worst_roundoff = 0.0
    if not isinstance(cfg["points"], list):
        raise ValueError("points must be a list")
    for p in cfg["points"]:
        key = p["id"]
        if not isinstance(key, str) or not key.strip() or key.strip() in ids:
            raise ValueError("Need distinct non-empty point IDs")
        ids.add(key.strip())
        w = vec(p["world_m"], n)
        pts.append(w[:2])
        local = [number(x * unit) for x in vec(p["local"], n)]
        x, y = local[:2]
        delta = [c*x-s*y, s*x+c*y] + local[2:]
        # Subtract printed projected coordinates before binary rotation, avoiding cancellation.
        target = [number(float(Decimal(str(a)) - Decimal(str(o)))) for a, o in zip(w, origin)]
        err = [number(d - t) for d, t in zip(delta, target)]
        radial = number(math.hypot(*err[:2]))
        # Only absorb arithmetic noise. Never silently expand the survey tolerance.
        eps_xy = 8 * math.ulp(max(map(abs, local[:2]+target[:2]+[xy])))
        eps_z = 8 * math.ulp(max(abs(local[2]),abs(target[2]),z)) if n == 3 else 0
        worst_roundoff = max(worst_roundoff, eps_xy, eps_z)
        ok = radial <= xy + eps_xy and (z is None or abs(err[2]) <= z + eps_z)
        rows.append(dict(id=key, residual_m=err, xy_m=radial, within_tolerance=ok))
    if len(pts) < 3:
        raise ValueError("Need at least three non-collinear controls")
    x, y = pts[0]
    dx, dy = max(((x2-x, y2-y) for x2, y2 in pts), key=lambda v: math.hypot(*v))
    span = number(math.hypot(dx, dy))
    if not span or max(abs(number((a-x)*(dy/span)-(b-y)*(dx/span))) for a, b in pts) <= 1e-10 * span:
        raise ValueError("World controls are collinear in XY")
    result = {"within_tolerance": all(r["within_tolerance"] for r in rows),
              "count": len(rows), "dimensions": n, "max_roundoff_m": worst_roundoff,
              "max_xy_m": max(r["xy_m"] for r in rows),
              "worst_xy": max(rows, key=lambda r:r["xy_m"])["id"],
              "xy_tol_m": xy, "points": rows}
    if n == 3:
        worst = max(rows, key=lambda r:abs(r["residual_m"][2]))
        result.update(z_tol_m=z, max_abs_z_m=abs(worst["residual_m"][2]), worst_z=worst["id"])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="UTF-8 JSON, see references/registration.md")
    args = parser.parse_args()
    try:
        out = check(json.loads(args.file.read_text(encoding="utf-8-sig")))
        print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, TypeError, KeyError, ValueError, OverflowError) as exc:
        print("Invalid control data:", exc, file=sys.stderr)
        sys.exit(2)
    sys.exit(0 if out["within_tolerance"] else 1)
