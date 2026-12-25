#!/usr/bin/env python3
"""唯讀列出已存 SKP 的水電動態元件、實體面板和圖符。只輸出 JSON。"""

import argparse
from collections import Counter, namedtuple
import ctypes as C
import json
import math
from itertools import product
from pathlib import Path
import re
import sys
from urllib.parse import unquote

from skp_inspect import API, Ref, Ptr, Int, Size, Text, Box, by, framework


class Matrix(C.Structure):
    _fields_ = [("data", C.c_double * 16)]


class Point(C.Structure):
    _fields_ = [("data", C.c_double * 3)]


IDENTITY = tuple(1.0 if k % 5 == 0 else 0.0 for k in range(16))
NO_DATA = 9
FIELDS = ("height", "vorh", "panelstyle", "htype", "purpose", "voltage", "icount",
          "ydistant", "zdistant", "ydistance", "zdistance")
OPTIONS = ("_purpose_options", "_voltage_options", "_vorh_options", "_panelstyle_options", "_htype_options")
FAMILY = re.compile(r"^(插座|開關|弱電)(?:#\d+)?$")
HINT = re.compile(r"插座|開關|遙控|弱電|配電|電源|網路|PDU|控制面板", re.I)
Part = namedtuple("Part", "pid name label tag layer draw hidden transform definition dc category")


def compose(a, b):
    return tuple(sum(a[k * 4 + i] * b[j * 4 + k] for k in range(4))
                 for j in range(4) for i in range(4))


def transform(m, p=(0, 0, 0)):
    x, y, z = p
    q = [m[i] * x + m[i + 4] * y + m[i + 8] * z + m[i + 12] for i in range(4)]
    if not all(math.isfinite(f) for f in q) or q[3] == 0:
        raise ValueError("座標無效")
    return tuple(f / q[3] for f in q[:3])


def mm(p):
    return [round(f * 25.4, 3) for f in p]


def bounds(points):
    if not points:
        return {}
    low, high = (tuple(op(axis) for axis in zip(*points)) for op in (min, max))
    return dict(center_mm=mm([(x + y) / 2 for x, y in zip(low, high)]),
                min_mm=mm(low), max_mm=mm(high),
                world_span_mm=mm([y - x for x, y in zip(low, high)]))


def decode(value):
    if not isinstance(value, str):
        return value
    decoded = re.sub(r"%u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), unquote(value))
    return decoded.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def upright(points, mat):
    # Measure along the wall, even when its axes are rotated in plan.
    x, y, z = mat[:3], mat[4:7], mat[8:11]
    # The local frame may include a reflection or non-uniform ancestor scale.
    nx, ny, nz = (z[1]*x[2] - z[2]*x[1], z[2]*x[0] - z[0]*x[2], z[0]*x[1] - z[1]*x[0])
    size = math.hypot(nx, ny)
    side = nx*y[0] + ny*y[1] + nz*y[2]
    if not size or not side or abs(nz) > size * 0.001:
        return None
    size = math.copysign(size, side)
    nx, ny = nx / size, ny / size
    spans = []
    for a, b in ((ny, -nx), (nx, ny)):
        projections = [a * x + b * y for x, y, z in points]
        spans.append((max(projections) - min(projections)) * 25.4)
    height = (max(p[2] for p in points) - min(p[2] for p in points)) * 25.4
    if spans[1] >= min(spans[0], height):
        return None
    limits=[round(fn(projections)*25.4,3) for fn in (min,max)]
    return dict(normal_xy=[round(nx, 7), round(ny, 7)], normal_limits_mm=limits, width_mm=round(spans[0], 3),
                height_mm=round(height, 3), depth_mm=round(spans[1], 3))


def adjacent(rows, radius=200.0, offset=2.0, angle=1.0):
    # Screening tolerances in millimeters and degrees, not installation rules.
    pairs = []
    for i, a in enumerate(rows):
        p = a["panels"][0]
        if not p["upright"]:
            continue
        nx, ny = p["upright"]["normal_xy"]
        for b in rows[:i]:
            q = b["panels"][0]
            if not q["upright"]:
                continue
            dx, dy, dz = (x - y for x, y in zip(p["center_mm"], q["center_mm"]))
            if max(abs(dx), abs(dy), abs(dz)) > radius + offset:
                continue
            ux, uy = q["upright"]["normal_xy"]
            if nx * ux + ny * uy < math.cos(math.radians(angle)):
                continue
            norm = math.hypot(nx + ux, ny + uy)
            ax, ay = (nx + ux) / norm, (ny + uy) / norm
            separation=abs(ax*dx+ay*dy)
            basis="center"
            if separation>offset:
                # Unequal projections can be flush at one surface. Flag as a candidate only.
                u=p["upright"].get("normal_limits_mm")
                v=q["upright"].get("normal_limits_mm")
                if not u or not v or (nx,ny)!=(ux,uy):continue
                if min(abs(m-n) for m,n in zip(u,v))>offset:continue
                basis="surface_candidate"
            h, v = abs(ay * dx - ax * dy), abs(dz)
            distance = max(h, v)
            if min(h, v) > offset or distance > radius:
                continue
            extent = "width_mm" if h > v else "height_mm"
            gap = distance - (p["upright"][extent] + q["upright"][extent]) / 2
            pairs.append(dict(paths=[b["path"], a["path"]], pitch_mm=round(distance, 2),
                              depth_basis=basis,normal_offset_mm=round(separation,3),
                              direction="近同心" if distance <= offset else ("橫" if h > v else "直"),
                              projected_gap_mm=None if distance <= offset else round(gap, 2)))
    return pairs


def symbol_role(name, tag):
    base = name.split("#")[0].strip().lower()
    if re.fullmatch(r"(?:x+[0-9]+|[0-9]+v?|[×＊][0-9]+)", base) or "文字" in tag:
        return "annotation"
    known = {"一般", "專迴", "抽油煙機", "flooicon", "pduu", "s2", "s3", "ff",
             "oone", "onetouch", "c", "cc", "tc", "tvv", "ttt", "tv", "t"}
    return "primary" if base in known else "review"


def scene_counts(rows, name):
    def by_state(objects):
        seen = Counter(p["scene_mask"][name] for p in objects)
        return dict(shown=seen[True], hidden=seen[False], unknown=seen[None])

    result = {}
    for field in ("panels", "primary", "annotation", "review"):
        objects = [part for r in rows for part in r["panels" if field == "panels" else "symbols"]
                   if field == "panels" or part["role"] == field]
        result[field] = by_state(objects)
    return result


class PanelReader(API):
    attribute_keys = ("_name",) + FIELDS + OPTIONS

    def string(self, ref):
        out = Ref()
        self.call("StringCreate", [Ptr(Ref)], by(out))
        try:
            self.call("TypedValueGetString", [Ref, Ptr(Ref)], ref, by(out))
            n = self.get("StringGetUTF8Length", out, Size)
            buf, used = C.create_string_buffer(n + 1), Size()
            self.call("StringGetUTF8", [Ref, Size, Text, Ptr(Size)], out, n + 1, buf, by(used))
            return buf.value.decode("utf-8")
        finally:
            self.call("StringRelease", [Ptr(Ref)], by(out))

    def fields(self, entity):
        # The singular getter would create a missing dictionary. Never call it here.
        for d in self.members("Entity", entity, "AttributeDictionaries"):
            if self.name("AttributeDictionary", d) != "dynamic_attributes":
                continue
            values, value = {}, Ref()
            self.call("TypedValueCreate", [Ptr(Ref)], by(value))
            try:
                read = self.bind("AttributeDictionaryGetValue", [Ref, Text, Ptr(Ref)])
                for key in self.attribute_keys:
                    rc = read(d, key.encode(), by(value))
                    if rc == NO_DATA:
                        continue
                    if rc:
                        raise RuntimeError(f"讀取 {key} 失敗，SUResult {rc}")
                    typ = self.get("TypedValueGetType", value, Int)
                    if typ == 9:
                        values[key] = self.string(value)
                    elif typ in (1, 2, 3, 4, 5, 6):
                        label, kind = (("Byte", C.c_uint8), ("Int16", C.c_int16), ("Int32", C.c_int32),
                                       ("Float", C.c_float), ("Double", C.c_double), ("Bool", C.c_bool))[typ - 1]
                        values[key] = self.get("TypedValueGet" + label, value, kind)
                return values
            finally:
                self.call("TypedValueRelease", [Ptr(Ref)], by(value))
        return {}

    def entity(self, kind, handle):
        return self.bind(kind + "ToEntity", [Ref], Ref)(handle)

    def parts(self, container):
        if container.ptr not in self.nodes:
            items = []
            for kind, key in (("Group", "Groups"), ("ComponentInstance", "Instances")):
                for obj in self.members("Entities", container, key):
                    entity = self.entity(kind, obj)
                    d = self.get(kind + "GetDefinition", obj)
                    draw = self.bind(kind + "ToDrawingElement", [Ref], Ref)(obj)
                    layer = self.get("DrawingElementGetLayer", draw)
                    if d.ptr not in self.defs:
                        self.defs[d.ptr] = (self.name("ComponentDefinition", d),
                                            self.fields(self.entity("ComponentDefinition", d)))
                    name, base = self.defs[d.ptr]
                    own = self.fields(entity)
                    dc = dict(base, **own)
                    match = FAMILY.fullmatch(name) or FAMILY.fullmatch(str(dc.get("_name", "")))
                    category = match[1] if match and "height" in dc else None
                    pid = self.get("EntityGetPersistentID", entity, C.c_int64)
                    hidden = self.get("DrawingElementGetHidden", draw, C.c_bool)
                    tr = self.get(kind + "GetTransform", obj, Matrix)
                    items.append(Part(pid, name, self.name(kind, obj), self.name("Layer", layer),
                                      layer, draw, hidden, tuple(tr.data), d, dc, category))
            self.nodes[container.ptr] = items
        return self.nodes[container.ptr]

    def contents(self, item):
        return self.get("ComponentDefinitionGetEntities", item.definition)

    def vertices(self, item, trail=()):
        key = item.definition.ptr
        if key in trail:
            raise ValueError("定義循環，停止量測")
        if key not in self.geometry:
            container = self.contents(item)
            pts = set()
            for face in self.members("Entities", container, "Faces"):
                draw = self.bind("FaceToDrawingElement", [Ref], Ref)(face)
                if self.get("DrawingElementGetHidden", draw, C.c_bool):
                    continue
                for v in self.members("Face", face, "Vertices"):
                    pts.add(tuple(self.get("VertexGetPosition", v, Point).data))
            for child in self.parts(container):
                if not child.hidden and not child.tag.startswith(("1_符號", "6_")) and not child.category:
                    pts.update(transform(child.transform, v) for v in self.vertices(child, trail + (key,)))
            self.geometry[key] = pts
        return self.geometry[key]

    def selected_scenes(self, model):
        selected = {}
        for page in self.members("Model", model, "Scenes"):
            name = self.name("Scene", page)
            if not self.all_scenes and name not in self.scene_names:
                continue
            if name in selected:
                raise ValueError("有同名場景，請另查實檔")
            layers = {l.ptr for l in self.members("Scene", page, "Layers")}
            folders = {f.ptr for f in self.members("Scene", page, "LayerFolders")}
            selected[name] = (page, layers, folders, self.get("SceneGetUseHiddenLayers", page, C.c_bool),
                              self.get("SceneGetUseHiddenObjects", page, C.c_bool))
        missing = set(self.scene_names) - set(selected)
        if missing:
            raise ValueError("找不到場景 " + ", ".join(sorted(missing)))
        return selected

    def layer_default(self, layer):
        if layer.ptr not in self.defaults:
            current, future = Int(), Int()
            self.call("LayerGetSceneBehavior", [Ref, Ptr(Int), Ptr(Int)], layer, by(current), by(future))
            handle, kind, parents = layer, "Layer", set()
            while True:
                folder = Ref()
                rc = self.bind(kind + "GetParentLayerFolder", [Ref, Ptr(Ref)])(handle, by(folder))
                if rc == NO_DATA:
                    break
                if rc or not folder.ptr or folder.ptr in parents:
                    raise RuntimeError(f"無法解讀標籤資料夾，SUResult {rc}")
                parents.add(folder.ptr)
                handle, kind = folder, "LayerFolder"
            self.defaults[layer.ptr] = (current.value, parents)
        return self.defaults[layer.ptr]

    def scene_mask(self, chain, scene):
        page, layers, folders, uses_tags, uses_hidden = scene
        if any(t.hidden for t in chain[1:]):
            return False
        if uses_hidden:
            hidden = C.c_bool()
            self.call("SceneGetDrawingElementHidden", [Ref, Ref, Ptr(C.c_bool)], page, chain[0].draw, by(hidden))
            if hidden.value:
                return False
        if uses_tags:
            for obj in chain:
                default, parents = self.layer_default(obj.layer)
                if parents.intersection(folders) or bool(default) != (obj.layer.ptr in layers):
                    return False
        return True if uses_hidden and uses_tags else None

    def read_panel(self, chain, mat):
        item = chain[-1]
        dc = item.dc
        base = self.defs[item.definition.ptr][1]
        different = {k: base.get(k) for k in FIELDS if k in dc and base.get(k) != dc[k]}
        ref = self.entity("ComponentDefinition", item.definition)
        row = dict(path=[p.pid for p in chain], kind=item.category, name=item.label,
                   definition_id=self.get("EntityGetPersistentID", ref, C.c_int64),
                   default_before_override=different,
                   definition=item.name, tags=[p.tag for p in chain],
                   hidden=any(p.hidden for p in chain), origin_mm=mm(transform(mat)),
                   reference=any(p.tag.startswith("6_") for p in chain),
                   values={k: dc[k] for k in FIELDS if k in dc},
                   menus={k: decode(dc[k]) for k in OPTIONS if k in dc},
                   panels=[], symbols=[], other=[], warnings=[])
        up = [v - b for v, b in zip(transform(mat, (0, 0, 1)), transform(mat))]
        row["z_upright"] = up[2] > 0 and math.hypot(*up[:2]) <= up[2] * 0.001
        if not row["z_upright"]:
            row["warnings"].append("元件局部 Z 未朝正上方，另核 H 定義")
        try:
            height = float(dc["height"])
            if not math.isfinite(height):
                raise ValueError
            row["height_if_inches_mm"] = round(height * 25.4, 3)
            row["height_z_if_local_mm"] = mm(transform(mat, (0, 0, height)))[2]
        except (ValueError, TypeError):
            row["warnings"].append("元件 H 非數值")
        for child in self.parts(self.contents(item)):
            if child.hidden:
                continue
            tr = compose(mat, child.transform)
            part = dict(pid=child.pid, definition=child.name, tag=child.tag, origin_mm=mm(transform(tr)))
            if self.scenes:
                part["scene_mask"] = {k: self.scene_mask(chain + (child,), v) for k, v in self.scenes.items()}
            if child.tag in ("2_水電", "3_空調"):
                pts = [transform(tr, v) for v in self.vertices(child)]
                part.update(bounds(pts))
                part["upright"] = upright(pts, mat) if pts else None
                if not pts:
                    row["warnings"].append("面板沒有可量面")
                else:
                    if self.floor is not None:
                        part["center_above_floor_mm"] = round(part["center_mm"][2] - self.floor, 3)
                        part["bottom_above_floor_mm"] = round(part["min_mm"][2] - self.floor, 3)
                    if "height_z_if_local_mm" in row:
                        z = row["height_z_if_local_mm"]
                        part["delta_to_h_mm"] = {k: round(part[k + "_mm"][2] - z, 3)
                                                  for k in ("min", "center", "max")}
                        diff = part["delta_to_h_mm"]
                        part["h_near"] = [k for k, v in diff.items() if abs(v) <= 0.01 and row["z_upright"]]
                        if row["z_upright"] and not part["h_near"]:
                            row["warnings"].append("元件 H 未吻合面板中心或上下緣，查軸向與取高基準")
                row["panels"].append(part)
            elif child.tag.startswith("1_符號"):
                part["role"] = symbol_role(child.name, child.tag)
                row["symbols"].append(part)
            else:
                row["other"].append(part)
        if len(row["panels"]) != 1:
            row["warnings"].append("實體非一件，查元件版本和標籤")
        if not any(s["role"] == "primary" for s in row["symbols"]):
            row["warnings"].append("未辨識主圖符，另查顯隱、標字及客製符號")
        if any(s["role"] == "review" for s in row["symbols"]):
            row["warnings"].append("含待辨識的圖符子件")
        excluded = []
        if row["reference"]:
            excluded.append("參考層")
        if row["hidden"]:
            excluded.append("儲存狀態物件隱藏")
        if any(t.startswith("1_符號") for t in row["tags"]):
            excluded.append("外層屬圖符")
        if len(row["panels"]) != 1 or "center_mm" not in row["panels"][0]:
            excluded.append("待核實體")
        row["excluded"] = excluded
        return row

    def nearby(self, obj, parent):
        # SUDrawingElement bounds are in parent coordinates and may include
        # hidden contents. Only a search aid for unnamed, non-dynamic groups.
        box = self.get("DrawingElementGetBoundingBox", obj.draw, Box)
        pairs = list(zip(box.minimum, box.maximum))
        if not all(math.isfinite(a) and math.isfinite(b) and a <= b for a, b in pairs):
            return None
        result = bounds([transform(parent, xyz) for xyz in product(*pairs)])
        if any(math.dist(result["center_mm"], point[:3]) <= point[3] for point in self.near):
            return result
        return None

    def inventory(self, model):
        self.nodes, self.defs, self.geometry, self.defaults = {}, {}, {}, {}
        self.scenes = self.selected_scenes(model)
        rows, hints = [], []

        def walk(container, chain, mat, trail):
            if container.ptr in trail:
                raise ValueError("群組或元件出現循環")
            for obj in self.parts(container):
                seq = chain + (obj,)
                tr = compose(mat, obj.transform)
                if obj.category:
                    record = self.read_panel(seq, tr)
                    if any(i.category for i in chain):
                        record["excluded"].append("巢狀水電元件，另核是否獨立")
                    rows.append(record)
                hit = self.nearby(obj, mat) if self.near and not obj.category else None
                if not any(i.category for i in seq) and (hit or HINT.search(obj.name + " " + obj.label)):
                    hints.append(dict(path=[p.pid for p in seq], name=obj.label, definition=obj.name,
                                      hidden=any(p.hidden for p in seq), tags=[p.tag for p in seq],
                                      nearby_outer_box=hit))
                walk(self.contents(obj), seq, tr, trail + (container.ptr,))
        walk(self.get("ModelGetEntities", model), (), IDENTITY, ())
        pool = [r for r in rows if not r["excluded"]]
        if len({tuple(r["path"]) for r in rows}) != len(rows) or any(0 in r["path"] for r in rows):
            raise ValueError("實例路徑重複或缺少識別碼，停止統計")
        eligible = [r for r in rows if not r["excluded"] or r["excluded"] == ["儲存狀態物件隱藏"]]
        return dict(scope="候選排除儲存時物件隱藏、6_參考層、圖符父層及未辨明的實體。另核自製及改名件。"
                    "面板量直接子件的面頂點，圖符只報子件插入點。"
                    "場景另依物件與標籤設定統計子件，空值待核。心距只篩直立近鄰。元件 H 暫以英吋換算，數值接近不等於完成面已證實。未驗視口、裁切、重算、盒深及施工。",
                    floor_z_mm=self.floor, candidates=dict(Counter(r["kind"] for r in pool)),
                    flagged=sum(bool(r["warnings"]) for r in pool),
                    scene_summary={k: scene_counts(eligible, k) for k in self.scenes},
                    scene_alignment={k:adjacent([r for r in eligible if r["panels"][0]["scene_mask"][k] is True]) for k in self.scenes},
                    aligned_candidates=adjacent(pool), records=rows, manual_review=hints)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("--floor-z", type=float, help="單一已核實的當地完成面世界 Z，單位 mm")
    parser.add_argument("--all-scenes", action="store_true", help="列各場景的物件與標籤狀態")
    parser.add_argument("--scene", action="append", default=[], help="精確場景名，可重複指定")
    parser.add_argument("--near", type=float, nargs=4, action="append", default=[],
                        metavar=("X", "Y", "Z", "R"), help="另找指定世界座標半徑內的群組外框中心，均以 mm 計")
    args = parser.parse_args()
    if any(not all(math.isfinite(v) for v in p) or p[3] <= 0 for p in args.near):
        parser.error("座標須為有限值，搜尋半徑須大於零")
    if args.model.suffix.lower() != ".skp" or (args.floor_z is not None and not math.isfinite(args.floor_z)):
        parser.error("請指定 SKP，完成面標高須為有限數值")
    try:
        reader = PanelReader(framework(None))
        reader.floor, reader.scene_names = args.floor_z, args.scene
        reader.all_scenes, reader.near = args.all_scenes, args.near
        reader.bind("Initialize", [], None)()
        try:
            report = reader.reopen(args.model)
        finally:
            reader.bind("Terminate", [], None)()
        report["file"] = args.model.name
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, AttributeError, ValueError, RuntimeError, ArithmeticError) as exc:
        print(f"面板檢查未完成，{exc}。請用相容的本機 SketchUp 核實。", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
