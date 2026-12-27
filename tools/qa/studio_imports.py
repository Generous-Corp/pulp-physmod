"""Capture every Physical Studio profile, verify the strict imports and stage CMake inputs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
import subprocess
import shutil
import sys

import capture_imported_editor as capture


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def catalog(plates):
    """Use the importer's own profile tables and gesture plans."""
    def variant(name, plans, *flags, source="Instrument"):
        return name, (f"{source}.dc.html", plans, flags)
    yield variant("cello", capture.PLANS)
    for plate, (name, *_) in capture.SOLO_PLATES.items():
        yield variant(name, capture.PLANS, "--solo-plate", plates / f"{plate}.svg")
    yield variant("trumpet", capture.TRUMPET_PLANS, "--trumpet")
    for plate, (name, *_) in capture.TRUMPET_PLATES.items():
        yield variant(name, capture.TRUMPET_PLANS, "--trumpet-plate", plates / f"{plate}.svg")
    for plate in capture.WOODWIND_PLATES:
        yield variant(plate, capture.WOODWIND_PLANS, "--woodwind-plate", plates / f"{plate}.svg")
    yield variant("gong", capture.GONG_PLANS, "--gong", source="Percussion")
    yield variant("va-drum", capture.VA_DRUM_PLANS, "--va-drum", source="Percussion")
    yield variant("prepared-piano", capture.PIANO_PLANS, "--prepared-piano", source="PreparedPiano")
    yield variant("kit", capture.KIT_PLANS, "--kit", source="KitPMS")
    yield variant("modal", capture.MODAL_PLANS, "--modal", source="Modal")


def verify_states(root, entry, plans):
    states = {}
    annotated = root / "strict/annotated"
    for lane, steps in plans.items():
        directory = root / "strict" / lane
        result = json.loads((directory / "import.json").read_text())
        interaction = json.loads((directory / "interaction-plan.json").read_text())
        if result.get("ok") is not True or result.get("status") != "imported" or interaction["steps"] != steps:
            raise ValueError(f"{directory}: missing or out-of-date interaction plan")
        project = directory / "project"
        report = json.loads((project / "design/reports/main.import-report.json").read_text())
        buttons = report["materializedButtonCoverage"]
        if buttons["missing"] or buttons["bound"] != buttons["visible"]:
            raise ValueError(f"{directory}: unbound buttons")
        # The raw browser import reports the loss of event handlers before
        # Vellum applies the authored bindings. Retain the diagnostic and
        # require both the materialized coverage above and the runtime audit.
        unexpected = [item for item in report["diagnostics"]
                      if item["code"] != "browser-button-behavior-unmaterialized"]
        if unexpected or report["lossReport"]["bySeverity"]["error"]:
            raise ValueError(f"{directory}: unexpected import losses {unexpected!r}")
        provenance, = project.glob("sources/imported/main/*/provenance.json")
        artifact = json.loads(provenance.read_text())["sourceArtifact"]
        if (artifact["name"] != entry or artifact["sha256"] != "sha256:" + sha(annotated / entry)
                or artifact["captureId"] != report["revision"]):
            raise ValueError(f"{directory}: source snapshot differs from staged input")
        for dep in artifact["dependencies"]:
            path = (annotated / dep["path"]).resolve()
            if not path.is_relative_to(annotated) or dep["sha256"] != "sha256:" + sha(path):
                raise ValueError(f"{directory}: changed source dependency {dep['path']}")
        states[lane] = dict(revision=report["revision"], buttons=buttons["bound"],
                            input=artifact["sha256"], provenance=sha(provenance),
                            plan=sha(directory / "interaction-plan.json"),
                            diagnostics=[d["code"] for d in report["diagnostics"]])
    return states


def verify_bundle(root, name, entry, plans):
    audit = json.loads((root / f"{name}.js.interaction-audit.json").read_text())
    overlays = json.loads((root / f"{name}.js.binding-overlays.json").read_text())
    expected_states = 3 if name == "va-drum" else 5 if name == "gong" else 6
    if (len(audit) != expected_states or audit.keys() != overlays.keys()
            or any(row["status"] != "bound" or row["missing"] or row["required"] < 1
                   for row in audit.values())):
        raise ValueError(f"{name}: incomplete runtime gesture coverage")
    inputs = [root / (name + suffix) for suffix in (".js", ".js.snapshot.json", ".js.images.json")]
    if any(not path.is_file() or path.is_symlink() or not path.stat().st_size for path in inputs):
        raise ValueError(f"{name}: incomplete compiled editor inputs")
    return dict(states=verify_states(root, entry, plans), audit=audit,
                resources={path.name: sha(path) for path in inputs})


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, *args], text=True).strip()


def require_clean_source(checkout):
    """Include untracked headers and capture scripts in the clean-checkout gate."""
    if git(checkout, "status", "--porcelain", "--untracked-files=all"):
        raise ValueError(f"Uncommitted source inputs in {checkout}")


def rebuild(args, name, flags, inputs):
    # The compiled program must be reproducible from the reviewed JSX and
    # materialized projects. An interaction audit alone cannot prove that.
    variant = flags[0].lstrip("-").replace("-", "_") if flags else ""
    options = argparse.Namespace(vellum_checkout=args.vellum, **{
        key: key == variant for key in ("trumpet", "trumpet_plate", "woodwind_plate",
                                        "prepared_piano", "modal", "kit", "va_drum", "percussion", "gong")
    })
    # Keep the rebuild bundle's parent at the same depth as the verified
    # capture's editor-import staging. Vellum source maps encode the relative
    # path to external project files, so a temporary directory nested below
    # the profile would produce a different (yet functionally equivalent)
    # bundle and defeat the reproducibility check.
    profile_dir = args.captures / name
    backup_dir = Path(tempfile.mkdtemp(prefix=f".{name}-rebuild-backup-", dir=profile_dir))
    for existing in profile_dir.glob(f"{name}.js*"):
        existing.rename(backup_dir / existing.name)
    temporary = profile_dir / f"{name}.js"
    try:
        capture.materialize(options, profile_dir / "strict", temporary)
        for filename, digest in inputs.items():
            source = profile_dir / filename
            if sha(source) != digest:
                raise ValueError(f"{name}: strict rebuild differs for {filename}")
            source.rename(args.output / filename)
    finally:
        for generated in profile_dir.glob(f"{name}.js*"):
            if generated.is_file() or generated.is_symlink():
                generated.unlink()
        for backup in backup_dir.iterdir():
            backup.rename(profile_dir / backup.name)
        backup_dir.rmdir()


def authoring_tools(vellum):
    """Check the tools the real builder resolves, before opening a browser."""
    ui = vellum / "packages/vellum-ui"
    lock = json.loads((ui / "package-lock.json").read_text())
    expected = lock["packages"]["node_modules/esbuild"]["version"]
    probe = """import {transformSync, version} from 'esbuild';
    transformSync('const control = <button />', {loader: 'jsx'});
    console.log(JSON.stringify({node: process.version, esbuild: version}));"""
    try:
        result = subprocess.run(["node", "--input-type=module", "-e", probe],
                                cwd=ui, capture_output=True, text=True, timeout=30, check=True)
        tools = json.loads(result.stdout)
        if tools["esbuild"] != expected:
            raise ValueError("esbuild version mismatch")
        node = shutil.which("node")
        node_path = Path(node).resolve() if node else Path()
        if not node or not node_path.is_file():
            raise ValueError("node executable is unavailable")
        tools["node_sha256"] = sha(node_path)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
        raise ValueError(f"Vellum needs Node and esbuild {expected}. Run npm ci in {ui}") from exc
    # Resolve the same pinned Chrome or headless shell as the Vellum authoring CLI.
    selected = subprocess.check_output(
        [sys.executable, "-B", "-c", "from vellum_web_backend import chrome_path; print(chrome_path())"],
        cwd=vellum / "cli", text=True, timeout=30).strip()
    tools["browser_sha256"] = sha(Path(selected))
    return tools


def write_receipt(path, data):
    # A restart between writing the bytes and renaming the file never records a pass.
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as out:
        json.dump(data, out, indent=2, sort_keys=True)
        out.write("\n")
    Path(out.name).replace(path)


def capture_profiles(args, projects, inputs):
    record = args.captures / "inputs.json"
    if args.resume or args.stage_only:
        if not record.is_file() or record.is_symlink() or json.loads(record.read_text()) != inputs:
            raise ValueError("Capture inputs changed or missing. Use a fresh captures directory")
    else:
        args.captures.mkdir(parents=True, exist_ok=True)
        if any(args.captures.iterdir()):
            raise FileExistsError(f"Use --resume or start in a fresh directory: {args.captures}")
        write_receipt(record, inputs)
    inputs_sha = sha(record)
    profiles = {}
    for name, (entry, plans, flags) in projects.items():
        root = args.captures / name
        marker = root / "verified.json"
        if root.is_symlink() or marker.is_symlink():
            raise ValueError(f"{name}: linked capture or receipt")
        if marker.is_file():
            actual = verify_bundle(root, name, entry, plans)
            if json.loads(marker.read_text()) != {"inputs": inputs_sha, "profile": actual}:
                raise ValueError(f"{name}: capture differs from its verification receipt")
        else:
            if args.stage_only:
                raise ValueError(f"{name}: incomplete capture")
            if root.exists():
                # Keep the interrupted project for diagnosis. Never merge two attempts.
                interrupted = tempfile.mkdtemp(dir=args.captures, prefix=".interrupted-")
                root.rename(Path(interrupted) / name)
            env = dict(os.environ, PULP_AUDIO_DEVICE="null", PULP_HEADLESS="1")
            env.pop("PULP_RS_CPP_BINARY", None)  # Keep the installed CLI and its companion together.
            subprocess.run([sys.executable, capture.__file__, args.vellum, args.export / entry,
                            root, *flags, "--pulp", args.sdk / "bin/pulp", "--bundle", name + ".js"],
                           check=True, env=env)
            actual = verify_bundle(root, name, entry, plans)
            write_receipt(marker, {"inputs": inputs_sha, "profile": actual})
        profiles[name] = actual
        print("Verified", name, flush=True)
    return profiles


def capture_inputs(args):
    plates = args.pms / "docs/pms-studio/svg_plates"
    studio = Path(__file__).resolve().parents[2]
    for checkout in (studio, args.pms, args.vellum):
        require_clean_source(checkout)
    sdk = json.loads((args.sdk / "sdk-provenance.json").read_text())
    if not sdk["distribution_eligible"] or sdk["source_git_dirty"] or sdk["kind"] != "release":
        raise ValueError("A published Pulp release SDK is required")
    return {"schema": 2, "studio": git(studio, "rev-parse", "HEAD"),
            "pulp": sdk["source_git_sha"], "cli": sha(args.sdk / "bin/pulp"),
            "cpp_cli": sha(args.sdk / "bin/pulp-cpp"),
            "pms": git(args.pms, "rev-parse", "HEAD"), "plates": sha(plates / "manifest.json"),
            "vellum": git(args.vellum, "rev-parse", "HEAD"), "authoring": authoring_tools(args.vellum),
            "export": {str(f.relative_to(args.export)): sha(f) for f in sorted(args.export.rglob("*"))
                       if f.is_file() and not f.name.startswith(".")}}


def import_studio(args):
    if args.output.exists():
        raise FileExistsError(args.output)
    projects = dict(catalog(args.pms / "docs/pms-studio/svg_plates"))
    inputs = capture_inputs(args)
    profiles = capture_profiles(args, projects, inputs)
    # Stage the entire collection atomically. Every run re-materializes all
    # profiles, including those with a checkpoint from a previous invocation.
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as work:
        staged = argparse.Namespace(**{**vars(args), "output": Path(work)})
        for name, profile in profiles.items():
            rebuild(staged, name, projects[name][2], profile["resources"])
        if inputs != capture_inputs(args):
            raise ValueError("Input changed during capture. Start in a fresh captures directory")
        write_receipt(staged.output / "studio-imports.json", {**inputs, "profiles": profiles})
        staged.output.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("export", "pms", "vellum", "sdk", "captures", "output"):
        parser.add_argument("--" + arg, type=lambda s: Path(s).resolve(), required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--stage-only", action="store_true", help="require verified captures for every profile")
    mode.add_argument("--resume", action="store_true", help="verify completed profiles and recapture interrupted ones")
    import_studio(parser.parse_args())


if __name__ == "__main__":
    main()
