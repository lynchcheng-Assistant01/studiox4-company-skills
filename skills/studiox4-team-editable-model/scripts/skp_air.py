#!/usr/bin/env python3
"""Check stored SketchUp appliance proxies and grille lines, or trial an opening.
Use the matching equipment drawing for inputs. No writing, resizing, or DC evaluation.
"""

import argparse
import ctypes as C
from collections import Counter
from itertools import product
import json
import math
from pathlib import Path
import re
import sys

from skp_inspect import Box, Ref, framework
from skp_panels import PanelReader, IDENTITY, Point, bounds, compose, decode, mm, transform


def opening(w, d):
    """Shop convention only. Dimensions refer to the woodwork, before deductions."""
    if not all(math.isfinite(v) and v > 0 for v in (w, d)):
        raise ValueError("請給正式型錄的機身寬度及深度，兩者均須大於零")
    x, y = w + 100, d + 100
    long, short = max(x, y), min(x, y)
    leaves = math.ceil(long / 900)
    return dict(body_wd_mm=[w, d], wood_opening_wd_mm=[x, y],
                trial_axis="寬" if x >= y else "深",
                trial_leaf_count=leaves, equal_module_mm=round(long / leaves, 3),
                cross_span_mm=short, cross_span_needs_review=short > 900,
                note="沿長邊先以等分試排。未扣框、縫、五金、橫料。實扇尺寸、承重、淨開口和拆機路徑另核。")


def dimensions(pts, mat):
    """Report projected spans along the actual insertion axes, not a guessed W/D/H."""
    if not pts:
        return None
    axes = []
    for i in (0, 4, 8):
        v = mat[i:i + 3]
        length = math.hypot(*v)
        if length == 0:
            return None
        a = [r / length for r in v]
        if any(abs(sum(p*q for p, q in zip(a, v))) > 0.0001 for v in axes):
            return None
        axes.append(a)
    vals = []
    for axis in axes:
        p = [sum(q*r for q, r in zip(pt, axis)) for pt in pts]
        vals.append(max(p) - min(p))
    return mm(vals)


def normalized(code):
    text = str(code).strip()
    return re.sub(r"\.0+$", "", text) if re.fullmatch(r"[+-]?\d+(?:\.0+)?", text) else text


def menu_text(value, options):
    if value is None or not isinstance(options, str):
        return []
    labels = []
    for term in options.split("&"):
        key, sep, num = term.rpartition("=")
        if sep and normalized(num) == normalized(value):
            labels.append(decode(key))
    return labels


def family(part):
    name = part.name.split("#")[0]
    for value in (name, str(part.dc.get("_name", ""))):
        if value in ("空調_內機", "空調內機", "空調室內機"):
            return "unit"
        if value in ("出風口", "回風口", "線型風口", "出回風口"):
            return "grille"
        if value in ("空調-外機", "空調_外機", "空調外機"):
            return "outdoor"
    return None


class AirReader(PanelReader):
    attribute_keys = ("_name", "option", "_option_options", "lenx", "leny", "lenz")

    def subtree(self, seq, mat, item, row, trail, inside=False):
        container = self.contents(item)
        if container.ptr in trail:
            raise ValueError("設備參照出現循環")
        points = []
        if inside:
            for face in self.members("Entities", container, "Faces"):
                draw = self.bind("FaceToDrawingElement", [Ref], Ref)(face)
                layer = self.name("Layer", self.get("DrawingElementGetLayer", draw))
                if self.get("DrawingElementGetHidden", draw, C.c_bool) or layer.startswith(("1_符號", "6_")):
                    continue
                for v in self.members("Face", face, "Vertices"):
                    points.append(transform(mat, self.get("VertexGetPosition", v, Point).data))
        for child in self.parts(container):
            if child.hidden or child.tag.startswith("6_"):
                continue
            if child.name.split("#")[0].lower() == "airhatch":
                row["repeated_motif_count"] += 1
                continue
            tr, chain = compose(mat, child.transform), seq + (child,)
            info = dict(path=[i.pid for i in chain], name=child.name, tag=child.tag,
                        scene_mask={k: self.scene_mask(chain, v) for k, v in self.scenes.items()})
            if child.tag.startswith("1_符號"):
                box = self.get("DrawingElementGetBoundingBox", child.draw, Box)
                ax = list(zip(box.minimum, box.maximum))
                if all(math.isfinite(a) and math.isfinite(b) and a <= b for a, b in ax):
                    info["symbol_bbox"] = bounds([transform(mat, p) for p in product(*ax)])
                row["symbols"].append(info)
                continue
            is_body = child.tag == "3_空調"
            part = self.subtree(chain, tr, child, row, trail + (container.ptr,), inside or is_body)
            if inside:
                points.extend(part)
            elif is_body:
                self.add_body(row, info, part)
        return points

    def add_body(self, row, info, pts):
        info["face_bounds"] = bounds(pts)
        info["root_spans_mm"] = dimensions(pts, row["matrix"])
        if not pts or info["root_spans_mm"] is None:
            row["check"].append("無可量面或非正交變換，請逐面複核")
        row["physical"].append(info)

    def record(self, seq, mat, role):
        item = seq[-1]
        option = item.dc.get("option")
        labels = menu_text(option, item.dc.get("_option_options"))
        kids = [c.name for c in self.parts(self.contents(item))
                if not c.hidden and not c.tag.startswith("6_") and c.tag in ("Layer0", "Untagged")]
        row = dict(path=[i.pid for i in seq], definition=item.name, label=item.label,
                   matrix=mat, role=role, origin_mm=mm(transform(mat)),
                   option=option, labels=labels, active_branches=sorted(set(kids)),
                   stored_hidden=any(p.hidden for p in seq),
                   reference=any(p.tag.startswith(("6_", "1_符號")) for p in seq),
                   physical=[], symbols=[], repeated_motif_count=0, check=[])
        is_body = item.tag == "3_空調"
        pts = self.subtree(seq, mat, item, row, (), is_body)
        if is_body:
            info = dict(path=row["path"], name=item.name, tag=item.tag,
                        scene_mask={k: self.scene_mask(seq, v) for k, v in self.scenes.items()})
            self.add_body(row, info, pts)
        if role == "unit" and len(labels) != 1:
            row["check"].append("選單代碼無法唯一辨明，核原始元件")
        if role in ("unit", "grille") and not row["symbols"]:
            row["check"].append("枝內無可辨圖符，核獨立圖符和出圖視口")
        row.pop("matrix")
        if not row["physical"]:
            row["check"].append("未辨識機電實體，另查群組、邊面與標籤")
        if role == "unit" and len(row["physical"]) != 1:
            row["check"].append("單一選項含零或多件，逐件辨明用途")
        if role == "unit" and ("日立" in "".join(labels) and "daikin" in " ".join(kids).lower()
                                or "大金" in "".join(labels) and "hitachi" in " ".join(kids).lower()):
            row["check"].append("選項與分支命名不同，查設備表及尺寸，勿直接換廠牌")
        if role == "grille":
            row["check"].append("核實際通風段、送回風別、封板及風箱")
        return row

    def inventory(self, model):
        self.nodes, self.defs, self.geometry, self.defaults = {}, {}, {}, {}
        self.scenes = self.selected_scenes(model)
        records, manual = [], []

        def visit(container, chain, matrix, trail=()):
            if container.ptr in trail:
                raise ValueError("實例路徑出現循環")
            for obj in self.parts(container):
                seq, mat = chain + (obj,), compose(matrix, obj.transform)
                role = family(obj)
                if role:
                    records.append(self.record(seq, mat, role))
                    continue
                if obj.tag == "3_空調" or obj.tag.startswith("1_符號_空調") or re.search(
                        r"全熱|冷氣|空調|檢修孔|維修孔|暖風|換氣|除[濕溼]|送風|回風|出風", obj.label + obj.name):
                    manual.append(dict(path=[p.pid for p in seq], name=obj.name, label=obj.label, tag=obj.tag,
                                       stored_hidden=any(p.hidden for p in seq),
                                       reference=any(p.tag.startswith("6_") for p in seq)))
                visit(self.contents(obj), seq, mat, trail + (container.ptr,))
        visit(self.get("ModelGetEntities", model), (), IDENTITY)
        used = [r for r in records if not r["stored_hidden"] and not r["reference"]]
        if len(set(tuple(i["path"]) for i in records)) != len(records) or any(0 in i["path"] for i in records):
            raise ValueError("實例識別碼重複或缺失")
        return dict(scope="只列常用結構的儲存狀態。候選數是元件容器數，可能含除濕、全熱或暖風機，不能當訂購數。"
                    "圖符外框不等於木作孔。面頂點投影不含未知配件。場景只核物件與標籤設定。",
                    containers=dict(Counter(r["role"] for r in used)),
                    with_geometry=dict(Counter(r["role"] for r in used if
                                               any(t["face_bounds"] for t in r["physical"]))),
                    scene_names=list(self.scenes), records=records, manual_review=manual)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model", nargs="?", type=Path)
    cli.add_argument("--scene", action="append", default=[], help="精確場景名，可重複指定")
    cli.add_argument("--opening", nargs=2, type=float, metavar=("WIDTH", "DEPTH"),
                     help="以外部核對的機身寬、深試算木作框和分片，單位 mm")
    args = cli.parse_args()
    if not args.model and (not args.opening or args.scene):
        cli.error("請提供 SKP，或只用 --opening 寬 深")
    report = {}
    try:
        if args.opening:
            report["trial"] = opening(*args.opening)
        if args.model:
            if args.model.suffix.lower() != ".skp":
                cli.error("請指定 SKP 副本")
            reader = AirReader(framework(None))
            reader.all_scenes, reader.scene_names = False, args.scene
            reader.bind("Initialize", [], None)()
            try:
                result = reader.reopen(args.model)
            finally:
                reader.bind("Terminate", [], None)()
            result["file"] = args.model.name
            report.update(result)
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    except (ValueError, RuntimeError, ArithmeticError, OSError, AttributeError) as exc:
        print(f"空調核對未完成，{exc}",file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
