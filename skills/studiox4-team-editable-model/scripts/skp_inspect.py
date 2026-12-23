#!/usr/bin/env python3
"""以 SketchUp C API 唯讀重開本機 SKP。成功輸出 JSON，失敗時不產生清單。"""

import argparse
from collections import Counter
import ctypes as C
import hashlib
import json
import math
import os
from pathlib import Path
import sys


class Ref(C.Structure):
    _fields_ = [("ptr", C.c_void_p)]


class Box(C.Structure):
    _fields_ = [("minimum", C.c_double * 3), ("maximum", C.c_double * 3)]


Size, Int, Text, Ptr, by = C.c_size_t, C.c_int, C.c_char_p, C.POINTER, C.byref
UNITS = {0: "in", 1: "ft", 2: "mm", 3: "cm", 4: "m"}
FALLBACK = "可用 --api 指定相容的 SketchUpAPI.framework/SketchUpAPI，或在 SketchUp 手動重開副本核對。"


def framework(override):
    if override:
        return override.expanduser().resolve(strict=True)
    pattern = "SketchUp*/SketchUp.app/Contents/Frameworks/SketchUpAPI.framework/SketchUpAPI"
    for path in sorted(Path("/Applications").glob(pattern), reverse=True):
        if path.is_file():
            return path
    raise OSError("找不到 SketchUp C API")


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as src:
        for block in iter(lambda: src.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class API:
    def __init__(self, path):
        self.lib = C.CDLL(str(path))

    def bind(self, name, args, result=Int):
        fn = getattr(self.lib, "SU" + name)
        fn.argtypes, fn.restype = args, result
        return fn

    def call(self, name, types, *args):
        rc = self.bind(name, types)(*args)
        if rc:
            raise RuntimeError(f"SU{name} 失敗（SUResult {rc}）")

    def get(self, name, obj, kind=Ref):
        out = kind()
        self.call(name, [Ref, Ptr(kind)], obj, by(out))
        return out if isinstance(out, C.Structure) else out.value

    def members(self, host, obj, kind):
        n = self.get(host + "GetNum" + kind, obj, Size)
        if not n:
            return []
        items, got = (Ref * n)(), Size()
        self.call(host + "Get" + kind, [Ref, Size, Ptr(Ref), Ptr(Size)], obj, n, items, by(got))
        if got.value != n:
            raise RuntimeError(f"{kind} 只讀到 {got.value}/{n}")
        return items

    def name(self, cls, obj):
        string = Ref()
        self.call("StringCreate", [Ptr(Ref)], by(string))
        try:
            self.call(cls + "GetName", [Ref, Ptr(Ref)], obj, by(string))
            n = self.get("StringGetUTF8Length", string, Size)
            buf, got = C.create_string_buffer(n + 1), Size()
            self.call("StringGetUTF8", [Ref, Size, Text, Ptr(Size)], string, n + 1, buf, by(got))
            return buf.value.decode("utf-8")
        finally:
            self.call("StringRelease", [Ptr(Ref)], by(string))

    def placement(self, cls, item):
        entity = self.bind(cls + "ToEntity", [Ref], Ref)(item)
        draw = self.bind(cls + "ToDrawingElement", [Ref], Ref)(item)
        definition = self.get(cls + "GetDefinition", item)
        def_entity = self.bind("ComponentDefinitionToEntity", [Ref], Ref)(definition)
        box = self.get("DrawingElementGetBoundingBox", draw, Box)
        bounds = [[round(x * 25.4, 3) for x in point] for point in (box.minimum, box.maximum)]
        if not all(math.isfinite(a) and math.isfinite(b) and a <= b for a, b in zip(*bounds)):
            bounds = None
        return dict(kind=cls, pid=self.get("EntityGetPersistentID", entity, C.c_int64),
                    name=self.name(cls, item), definition=self.name("ComponentDefinition", definition),
                    definition_pid=self.get("EntityGetPersistentID", def_entity, C.c_int64),
                    tag=self.name("Layer", self.get("DrawingElementGetLayer", draw)),
                    hidden=self.get("DrawingElementGetHidden", draw, C.c_bool), bounds_mm=bounds)

    def inventory(self, model):
        scenes = [self.name("Scene", obj) for obj in self.members("Model", model, "Scenes")]
        tags = [self.name("Layer", obj) for obj in self.members("Model", model, "Layers")]
        root = self.get("ModelGetEntities", model)
        groups = self.members("Entities", root, "Groups")
        instances = self.members("Entities", root, "Instances")
        items = [self.placement("Group", g) for g in groups]
        items.extend(self.placement("ComponentInstance", i) for i in instances)
        edges = Size()
        self.call("EntitiesGetNumEdges", [Ref, C.c_bool, Ptr(Size)], root, False, by(edges))
        counts = dict(scenes=len(scenes), tags=len(tags), materials=self.get("ModelGetNumMaterials", model, Size),
                      root_groups=len(groups), root_instances=len(instances),
                      root_faces=self.get("EntitiesGetNumFaces", root, Size), root_edges=edges.value)
        version = [Int() for _ in range(3)]
        self.call("ModelGetVersion", [Ref] + [Ptr(Int)] * 3, model, *(by(v) for v in version))
        units = self.get("ModelGetUnits", model, Int)
        return dict(model_version=[v.value for v in version], length_unit=UNITS.get(units, f"unknown({units})"),
                    counts=counts, scenes=scenes, tags=tags, top_level=items)

    def reopen(self, path):
        if not path.is_file():
            raise ValueError(f"找不到一般檔案 {path}")
        digest = sha256(path)
        model, status = Ref(), Int(-1)
        try:
            try:
                self.call("ModelCreateFromFileWithStatus", [Ptr(Ref), Text, Ptr(Int)],
                          by(model), os.fsencode(path), by(status))
            except RuntimeError as exc:
                raise RuntimeError(f"無法重開 {path}，請確認檔案完整且版本相容。{exc}") from exc
            try:
                if status.value == 1:
                    raise RuntimeError(f"{path} 由較新版 SketchUp 儲存，請用相容版本再驗證（載入狀態 1）")
                if not model.ptr or status.value != 0:
                    raise RuntimeError(f"載入狀態 {status.value}，請確認 SDK 能完整讀取此版本")
                report = self.inventory(model)
            finally:
                if model.ptr:
                    self.call("ModelRelease", [Ptr(Ref)], by(model))
        finally:
            if digest != sha256(path):
                raise RuntimeError(f"讀取期間 SHA-256 改變，清單無效 {path}")
        return dict(file=str(path), size_bytes=path.stat().st_size, sha256=digest, load_status=status.value, **report)


def compare(old, new):
    result = dict(baseline=old["file"], baseline_sha256=old["sha256"], baseline_length_unit=old["length_unit"],
                  count_delta={k: v - old["counts"][k] for k, v in new["counts"].items()})
    for key in ("scenes", "tags"):
        a, b = Counter(old[key]), Counter(new[key])
        result[key] = dict(added=list((b - a).elements()), removed=list((a - b).elements()),
                           same_sequence=old[key] == new[key])
    a, b = ({item["pid"]: item for item in model["top_level"]} for model in (old, new))
    if len(a) != len(old["top_level"]) or len(b) != len(new["top_level"]) or 0 in a or 0 in b:
        raise ValueError("頂層 PID 缺漏或重複，無法逐項比較")
    result["top_level_pid"] = dict(added=sorted(b.keys() - a.keys()), removed=sorted(a.keys() - b.keys()),
                                   changed=sorted(pid for pid in a.keys() & b.keys() if a[pid] != b[pid]))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path, help="要重開的 SKP 檔")
    parser.add_argument("--baseline", type=Path, help="同源舊版 SKP，按名稱及頂層 PID 比較清單")
    parser.add_argument("--api", type=Path, help="SketchUpAPI 動態程式庫路徑，預設取 /Applications 最新版")
    args = parser.parse_args()
    try:
        library = framework(args.api)
        api = API(library)
    except OSError as exc:
        print(f"無法載入 SketchUp C API，{exc}。{FALLBACK}", file=sys.stderr)
        return 1
    try:
        api.bind("Initialize", [], None)()
        try:
            report = api.reopen(args.model)
            if args.baseline:
                report["diff"] = compare(api.reopen(args.baseline), report)
        finally:
            api.bind("Terminate", [], None)()
        report["api"] = str(library)
        report["scope"] = ("僅核對檔案可讀性與清單。bounds_mm 是頂層群組、元件沿模型軸的外包框 XYZ 最小、最大值，"
                           "含隱藏物件，四捨五入至 0.001 mm。PID 僅供同源版本比較，changed 僅反映清單欄位。"
                           "未驗證場景顯示、材質外觀、幾何、動作或製造。")
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, AttributeError, RuntimeError, ValueError) as exc:
        print(f"SKP 檢查未完成，{exc}。{FALLBACK}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
