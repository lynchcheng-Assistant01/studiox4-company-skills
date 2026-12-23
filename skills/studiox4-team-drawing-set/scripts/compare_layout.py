#!/usr/bin/env python3
"""List embedded SKP byte hashes in a readable LayOut ZIP without extracting or relinking."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import sys
import zipfile


def hash_stream(f):
    digest = hashlib.sha256()
    for chunk in iter(lambda: f.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def file_hash(path):
    with path.open("rb") as stream:
        return hash_stream(stream)


def inspect(layout, skp):
    result = dict(layout=layout.name, layout_sha256=file_hash(layout), embedded=[],
                  scope="SKP bytes only. Verify active viewport references, scene state and exported PDF separately.")
    ref = file_hash(skp) if skp else None
    if ref:
        result.update(external=skp.name, external_sha256=ref)
    with zipfile.ZipFile(layout, "r") as book:
        if "document.xml" not in book.namelist():
            raise ValueError("Not a recognized LayOut container. Inspect in native LayOut.")
        for index, member in enumerate(book.infolist()):
            if member.is_dir() or not member.filename.lower().endswith(".skp"):
                continue
            with book.open(member, "r") as f:
                digest = hash_stream(f)
            result["embedded"].append(dict(entry=index, file=PurePosixPath(member.filename).name,
                                           sha256=digest, size=member.file_size))
    if ref:
        result["matching_entries"] = [e["entry"] for e in result["embedded"] if e["sha256"] == ref]
    if not result["embedded"]:
        result["review"] = "No embedded .skp found. Check template and external references in LayOut."
    elif ref and not result["matching_entries"]:
        result["review"] = "No byte-identical embedded model. Establish the intended source before relinking."
    elif len(result["embedded"]) > 1:
        result["review"] = "Multiple models. Confirm each viewport in LayOut."
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("layout", type=Path)
    parser.add_argument("--skp", type=Path)
    args = parser.parse_args()
    try:
        data = inspect(args.layout, args.skp)
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
        print("Cannot check container:", exc, file=sys.stderr)
        sys.exit(2)
    print(json.dumps(data, ensure_ascii=False, indent=2))
    sys.exit(int("review" in data))
