#!/usr/bin/env python3
"""Inventory a local static folder and compare to an independent path/SHA-256 manifest. No network."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import stat
import sys
from unicodedata import normalize
import zipfile

SENSITIVE = {".skp",".skb",".dwg",".layout",".bak",".pem",".key",".env",".p12",".pfx",".log",".map"}


CREATIVE_SOURCES = {".blend",".blend1",".psd",".psb",".indd",".prproj",".aep",".fcpxml",".tmp",".orig"}


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda:f.read(1024*1024), b""):
            h.update(b)
    return h.hexdigest()


def risks(name):
    parts = name.replace("\\","/").split("/")
    if any(q.startswith(".") or q == "__MACOSX" for q in parts):
        yield "hidden or local"
    if name.startswith(("/","\\")) or re.match(r"^[A-Za-z]:", name) or ".." in parts:
        yield "absolute or traversing path"
    if Path(name).suffix.lower() in CREATIVE_SOURCES:
        yield "review editable source or temporary file"
    if Path(name).suffix.lower() in SENSITIVE or Path(name).name.casefold() in {"credentials.json", "id_rsa", "thumbs.db"}:
        yield "review original / sensitive file"


def inspect(root):
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Supply a regular release folder, not a link")
    assets, notes, archives, seen = [], [], {}, set()

    def check(name, parent=""):
        label = parent + name
        token = normalize("NFC", label).casefold()
        if token in seen:
            notes.append([label, "duplicate or case/Unicode collision"])
        seen.add(token)
        notes.extend([label, why] for why in risks(name))

    for path in sorted(root.rglob("*")):
        key = path.relative_to(root).as_posix()
        if path.is_symlink():
            notes.append([key,"symlink not followed"])
            continue
        if path.is_dir():
            continue
        if not path.is_file():
            notes.append([key,"not a regular file"])
            continue
        check(key)
        size = path.stat().st_size
        if size == 0:
            notes.append([key,"empty"])
        assets.append(dict(path=key,bytes=size,sha256=digest(path)))
        if path.suffix.lower()==".zip":
            with zipfile.ZipFile(path) as z:
                rows = archives[key] = []
                for item in z.infolist():
                    check(item.filename, key+"!/")
                    if item.is_dir():
                        continue
                    rows.append(item.filename)
                    if not item.file_size:
                        notes.append([key,item.filename,"empty archived file"])
                    if stat.S_ISLNK(item.external_attr >> 16) or item.flag_bits & 1 or Path(item.filename).suffix.lower() in {".zip",".7z",".rar",".gz"}:
                        notes.append([key,item.filename,"linked, encrypted or nested, review separately"])
                if not rows:
                    notes.append([key,"empty archive"])
    if not assets:
        raise ValueError("No regular release files to check")
    return dict(assets=assets, archives=archives, review=notes,
                limit="Names and file hashes only. Not a privacy audit, transfer, remote test or release approval.")


def verify(data, manifest):
    if isinstance(manifest, dict) and "assets" not in manifest and isinstance(manifest.get("resourceFiles"), dict):
        manifest = {"assets":[{"path":k,"sha256":v} for k,v in manifest["resourceFiles"].items()]}
    if not isinstance(manifest, dict) or not isinstance(manifest.get("assets"), list) or not manifest["assets"]:
        raise ValueError("Need an object with a nonempty assets list")
    expected = {}
    for row in manifest["assets"]:
        if not isinstance(row,dict):
            raise ValueError("Each asset must be an object")
        name = row["path"]
        code = row.get("sha256",row.get("digest"))
        if (not isinstance(name,str) or not name.strip() or name in expected or not isinstance(code,str)
                or not re.fullmatch("[0-9a-fA-F]{64}",code)
                or ("digest" in row and row.get("digest") != code)):
            raise ValueError("Missing or duplicate path, invalid or conflicting SHA-256")
        expected[name] = code.lower()
    actual = {r["path"]:r["sha256"] for r in data["assets"]}
    data["difference"] = dict(missing=sorted(expected.keys()-actual.keys()),
                              extra=sorted(actual.keys()-expected.keys()),
                              changed=sorted(k for k in expected.keys() & actual.keys() if actual[k]!=expected[k]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--against",type=Path)
    args = parser.parse_args()
    try:
        data = inspect(args.folder)
        if args.against:
            verify(data,json.loads(args.against.read_text(encoding="utf-8-sig")))
        print(json.dumps(data,indent=2,ensure_ascii=False))
    except (KeyError, TypeError, ValueError, OSError, zipfile.BadZipFile, RuntimeError) as exc:
        print("Cannot inventory:",exc,file=sys.stderr)
        sys.exit(2)
    sys.exit(int(bool(data["review"]) or any(data.get("difference",{}).values())))
