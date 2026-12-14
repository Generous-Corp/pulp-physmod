#!/usr/bin/env python3
"""Run the repeatable Physical Studio build and interaction QA gates.

This runner intentionally reports each gate with its command, duration, and
exit code. A missing build or artifact is a failure, while optional profiling
is skipped unless explicitly requested. It never treats a skipped optional
trace as a product pass.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any


INSTRUMENTS = ("VaDrum", "PulpKit", "ModalInstrument", "PreparedPiano", "BowedString", "Gong")
FORMATS = (("AU", "component"), ("CLAP", "clap"), ("VST3", "vst3"))
APP_DIRS = {
    "VaDrum": "va-drum", "PulpKit": "pulp-kit", "ModalInstrument": "modal-instrument",
    "PreparedPiano": "prepared-piano", "BowedString": "bowed-string", "Gong": "gong",
}


def run_gate(name: str, command: list[str], cwd: pathlib.Path) -> dict[str, Any]:
    started = time.monotonic()
    try:
        proc = subprocess.run(command, cwd=cwd, text=True, capture_output=True, check=False)
        result: dict[str, Any] = {
            "name": name,
            "command": command,
            "exit_code": proc.returncode,
            "duration_seconds": round(time.monotonic() - started, 3),
            "stdout": proc.stdout[-4000:],
            "stderr": proc.stderr[-4000:],
            "status": "pass" if proc.returncode == 0 else "fail",
        }
    except OSError as exc:
        result = {
            "name": name,
            "command": command,
            "exit_code": None,
            "duration_seconds": round(time.monotonic() - started, 3),
            "stdout": "",
            "stderr": str(exc),
            "status": "fail",
        }
    return result


def artifact_gate(root: pathlib.Path, build: pathlib.Path) -> dict[str, Any]:
    missing: list[str] = []
    present: list[dict[str, Any]] = []
    for fmt, suffix in FORMATS:
        for instrument in INSTRUMENTS:
            bundle = build / fmt / f"{instrument}.{suffix}"
            executable = bundle / "Contents" / "MacOS" / instrument
            if not bundle.is_dir() or not executable.is_file():
                missing.append(str(bundle))
                continue
            stat = executable.stat()
            present.append({"format": fmt, "instrument": instrument,
                            "bundle": str(bundle), "executable_bytes": stat.st_size,
                            "executable_inode": stat.st_ino})
    for instrument, directory in APP_DIRS.items():
        bundle = build / directory / f"{instrument}.app"
        executable = bundle / "Contents" / "MacOS" / instrument
        if not bundle.is_dir() or not executable.is_file():
            missing.append(str(bundle))
            continue
        stat = executable.stat()
        present.append({"format": "standalone", "instrument": instrument,
                        "bundle": str(bundle), "executable_bytes": stat.st_size,
                        "executable_inode": stat.st_ino})
    return {
        "name": "plugin-artifacts",
        "status": "pass" if not missing else "fail",
        "missing": missing,
        "present": present,
    }


def run_trace(args: argparse.Namespace, root: pathlib.Path) -> dict[str, Any]:
    output = pathlib.Path(args.trace_output).expanduser()
    perfetto = shutil.which(args.perfetto_binary)
    if not perfetto:
        result = {"name": "perfetto", "status": "fail" if args.require_perfetto else "skipped",
                  "reason": f"{args.perfetto_binary!r} was not found"}
        return result
    if not args.trace_config:
        result = {"name": "perfetto", "status": "fail" if args.require_perfetto else "skipped",
                  "reason": "--trace-config is required when profiling is requested"}
        return result
    config = pathlib.Path(args.trace_config).expanduser()
    if not config.is_file():
        return {"name": "perfetto", "status": "fail", "reason": f"trace config missing: {config}"}
    output.parent.mkdir(parents=True, exist_ok=True)
    return run_gate("perfetto", [perfetto, "-c", str(config), "-o", str(output), "--txt"], root) | {
        "output": str(output), "config": str(config)
    }


def run_design_import(args: argparse.Namespace, root: pathlib.Path, build: pathlib.Path) -> dict[str, Any]:
    source = pathlib.Path(args.design_file).expanduser()
    if not source.is_file():
        return {"name": "design-import", "status": "fail",
                "reason": f"design file missing: {source}"}
    importer = shutil.which(args.importer) or (pathlib.Path(args.importer).expanduser()
                                               if pathlib.Path(args.importer).expanduser().is_file() else None)
    if importer is None:
        return {"name": "design-import", "status": "fail",
                "reason": f"importer not found: {args.importer}"}
    stem = source.stem
    import_root = build / "design-import"
    import_root.mkdir(parents=True, exist_ok=True)
    destination = pathlib.Path(tempfile.mkdtemp(prefix=f"{stem}-", dir=import_root))
    command = [str(importer), "--file", str(source), "--emit", "ir-json",
               "--output", str(destination / f"{stem}.ir.json"), "--validate",
               "--screenshot-backend", "skia", "--dump-layout",
               str(destination / f"{stem}.layout.json"), "--import-report",
               str(destination / f"{stem}.report.json"), "--strict-fidelity",
               "--fail-on-unresolved", "--fail-on-unvalidated"]
    if args.allow_browser_network:
        command.append("--allow-browser-network")
    result = run_gate("design-import", command, root)
    result["source"] = str(source)
    result["artifacts"] = {
        "ir": str(destination / f"{stem}.ir.json"),
        "layout": str(destination / f"{stem}.layout.json"),
        "report": str(destination / f"{stem}.report.json"),
    }
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=pathlib.Path, default=pathlib.Path(__file__).resolve().parents[2])
    parser.add_argument("--build-dir", type=pathlib.Path, default=None)
    parser.add_argument("--profiles", type=pathlib.Path, default=None)
    parser.add_argument("--design-file", type=str, default=None,
                        help="run strict Chromium/Skia DesignIR import for this authoring file")
    parser.add_argument("--importer", default="pulp-import-design",
                        help="DesignIR importer executable (default: pulp-import-design)")
    parser.add_argument("--allow-browser-network", action="store_true",
                        help="allow source-declared public HTTPS resources during browser import")
    parser.add_argument("--report", type=pathlib.Path, default=None)
    parser.add_argument("--skip-tests", action="store_true")
    parser.add_argument("--trace-config", type=str)
    parser.add_argument("--trace-output", type=str, default="build/qa/physical-studio.pftrace")
    parser.add_argument("--perfetto-binary", default="perfetto")
    parser.add_argument("--require-perfetto", action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    build = (args.build_dir or root / "build").resolve()
    profiles = (args.profiles or root / "profiles").resolve()
    report_path = (args.report or build / "qa" / "physical-studio-qa.json").resolve()
    gates: list[dict[str, Any]] = []

    validator = root / "tools" / "validate_profiles.py"
    gates.append(run_gate("profile-schema", [sys.executable, str(validator), str(profiles)], root))
    if not args.skip_tests:
        if not (build / "CTestTestfile.cmake").is_file():
            gates.append({"name": "instrument-tests", "status": "fail",
                          "reason": f"configured build missing: {build}"})
        else:
            gates.append(run_gate("instrument-tests", ["ctest", "--test-dir", str(build), "--output-on-failure"], root))
    gates.append(artifact_gate(root, build))
    if args.design_file:
        gates.append(run_design_import(args, root, build))
    if args.trace_config or args.require_perfetto:
        gates.append(run_trace(args, root))

    failed = [g["name"] for g in gates if g.get("status") == "fail"]
    report = {"schema_version": 1, "root": str(root), "build": str(build),
              "gates": gates, "status": "fail" if failed else "pass", "failed_gates": failed}
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"status": report["status"], "report": str(report_path), "failed_gates": failed}, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
