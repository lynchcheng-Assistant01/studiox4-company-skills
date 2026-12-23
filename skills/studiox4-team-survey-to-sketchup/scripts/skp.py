#!/usr/bin/env python3
"""Local macOS SketchUp runner. Never target the user's open model."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
from checks import read, write, prepare, verify

HERE = Path(__file__).resolve().parent


def sha(path):
    with path.open("rb") as src:
        h = hashlib.sha256()
        for block in iter(lambda: src.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def app_path(value):
    if value:
        app = Path(value).expanduser()
    else:
        apps = sorted(Path("/Applications").glob("SketchUp 20[0-9][0-9]/SketchUp.app"))
        if not apps:
            raise RuntimeError("No SketchUp.app. Supply --app /path/to/SketchUp.app")
        app = apps[-1]
    exe = app / "Contents/MacOS/SketchUp"
    if not exe.is_file():
        raise ValueError("Invalid SketchUp.app")
    return exe.resolve()


def stock(exe):
    resources = exe.parents[1] / "Resources"
    templates = sorted(resources.glob("*/Templates/Temp01a - Simple.skp"),
                       key=lambda p: (not p.parts[-3].startswith("en"), str(p)))
    if not templates:
        raise ValueError("No stock template. Supply --template with a clean SKP")
    return templates[0]


def stop(proc):
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=4)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def session(exe, job, src, out, spec=None, images=False):
    with tempfile.TemporaryDirectory(prefix="x4survey-") as td:
        tmp = Path(td).resolve()
        fixture = tmp / "source.skp"
        shutil.copyfile(src, fixture)
        signature = sha(fixture)
        if signature != sha(src):
            raise RuntimeError("Source changed while copying")
        write(tmp / "config.json", dict(job=job, out=str(out), sha=signature,
                                         spec=spec, images=images))
        log = out / (job + ".log")
        keep = proc = None
        try:
            keep = subprocess.Popen(["/usr/bin/caffeinate", "-di", "-t", "3600"])
            time.sleep(.5)
            state = subprocess.check_output(["/usr/bin/pmset", "-g", "assertions"], text=True)
            if not any(f"pid {keep.pid}(" in s and "PreventUserIdleDisplaySleep" in s for s in state.splitlines()):
                raise RuntimeError("No matching display assertion")
            print(f"{job}: verified display assertion PID {keep.pid}", flush=True)
            with log.open("wb") as fd:
                env = dict(os.environ, X4_SURVEY_RUN=str(tmp))
                proc = subprocess.Popen([str(exe),
                                         "-RubyStartup", str(HERE / "host.rb")],
                                        env=env, stdout=fd, stderr=fd)
                print(f"{job}: isolated SketchUp PID {proc.pid}", flush=True)
                write(tmp / "pid.json", proc.pid)
                time.sleep(3)
                if proc.poll() is None and Path("/usr/bin/swift").is_file() and not (tmp / "ready").exists():
                    try:
                        subprocess.run(["/usr/bin/swift", str(HERE / "open.swift"), str(proc.pid),
                                        str(fixture)], stdout=fd, stderr=fd, timeout=12, check=False)
                    except (OSError, subprocess.TimeoutExpired):
                        pass  # The host also has a guarded Sketchup.open_file fallback.
                deadline = time.monotonic() + 300
                while not (tmp / "ok").is_file():
                    if (tmp / "error").exists():
                        raise RuntimeError((tmp / "error").read_text(encoding="utf-8"))
                    if proc.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError(f"No receipt for {job}. Inspect {log}")
                    time.sleep(.3)
                if sha(fixture) != signature or sha(src) != signature:
                    raise RuntimeError("Source changed. Do not promote this run")
                record = read(out / (job + ".json"))
                if record["pid"] != proc.pid or record["sha256"] != signature:
                    raise RuntimeError("Host or file mismatch")
                return record
        finally:
            stop(keep)
            if keep:
                print(f"{job}: released own assertion {keep.pid}", flush=True)
            if proc and proc.poll() is None:
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    stop(proc)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("probe", "build", "audit"))
    p.add_argument("source", type=Path, help="SKP for probe/audit, declarative JSON for build")
    p.add_argument("--out", required=True, type=Path, help="new local directory")
    p.add_argument("--app", help="SketchUp.app bundle, default latest local version")
    p.add_argument("--template", type=Path, help="build only, copies template tags and style")
    p.add_argument("--images", action="store_true", help="write PNGs for all saved scenes")
    p.add_argument("--checks", type=Path, help="audit only, external check list")
    args = p.parse_args()
    src = args.source.expanduser().resolve(strict=True)
    out = args.out.expanduser().resolve()
    if (args.template and args.mode != "build") or (args.checks and args.mode != "audit"):
        p.error("--template is for build, --checks is for audit")
    if args.mode != "build" and src.suffix.lower() != ".skp":
        p.error("Use a local .skp for probe or audit")
    if sys.platform != "darwin":
        p.error("This host runner requires macOS, see references/native.md for other workflows")
    exe = app_path(args.app)
    spec = prepare(read(src)) if args.mode == "build" else None
    checks = read(args.checks) if args.checks else []
    if spec is not None:
        src = args.template.expanduser().resolve(strict=True) if args.template else stock(exe)
        if src.suffix.lower() != ".skp":
            p.error("Expected a clean SKP template")
        if not args.template:
            spec.setdefault("unit", "cm")
    out.mkdir(parents=True, exist_ok=False)
    if args.mode == "probe":
        r = session(exe, "probe", src, out)
        print(f"{len(r['tags'])} tags, {len(r['pages'])} pages. See {out}/probe.json")
        return
    build = None
    if spec is not None:
        build = session(exe, "build", src, out, spec)
        src = out / "model.skp"
        if sha(src) != build["saved_sha256"]:
            raise RuntimeError("Saved SKP changed before verification")
        checks = spec["checks"]
    audit = session(exe, "audit", src, out, images=args.images)
    result = verify(audit, checks, spec, build)
    write(out / "verification.json", result)
    print(f"{len(audit['parts'])} parts, {len(audit['scenes'])} scenes, {len(result['errors'])} error(s). See {out}/verification.json")
    if not result["complete"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
