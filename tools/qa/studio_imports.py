"""Capture every Physical Studio profile, verify the strict imports and stage CMake inputs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
import subprocess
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
    yield variant("gong", capture.PERCUSSION_PLANS, "--percussion", source="Percussion")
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
    if (len(audit) != (3 if name == "va-drum" else 6) or audit.keys() != overlays.keys()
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


def rebuild(args, name, flags, inputs):
    # The compiled program must be reproducible from the reviewed JSX and
    # materialized projects. An interaction audit alone cannot prove that.
    variant = flags[0].lstrip("-").replace("-", "_") if flags else ""
    options = argparse.Namespace(vellum_checkout=args.vellum, **{
        key: key == variant for key in ("trumpet", "trumpet_plate", "woodwind_plate",
                                        "prepared_piano", "modal", "kit", "va_drum", "percussion")
    })
    with tempfile.TemporaryDirectory(dir=args.output.parent) as work:
        staging = Path(work)
        capture.materialize(options, args.captures / name / "strict", staging / f"{name}.js")
        for filename, digest in inputs.items():
            source = staging / filename
            if sha(source) != digest:
                raise ValueError(f"{name}: strict rebuild differs for {filename}")
            source.rename(args.output / filename)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("export", "pms", "vellum", "sdk", "captures", "output"):
        parser.add_argument("--" + arg, type=lambda s: Path(s).resolve(), required=True)
    parser.add_argument("--stage-only", action="store_true",
                        help="reuse strict captures from this run, verifying their inputs and reports")
    args = parser.parse_args()
    plates = args.pms / "docs/pms-studio/svg_plates"
    projects = dict(catalog(plates))
    sdk = json.loads((args.sdk / "sdk-provenance.json").read_text())
    if not sdk["distribution_eligible"] or sdk["source_git_dirty"] or sdk["kind"] != "release":
        raise ValueError("A published Pulp release SDK is required")
    info = {"schema": 1, "profiles": {}, "pulp": sdk["source_git_sha"],
            "cli": sha(args.sdk / "bin/pulp"), "pms": git(args.pms, "rev-parse", "HEAD"),
            "vellum": git(args.vellum, "rev-parse", "HEAD"), "plates": sha(plates / "manifest.json"),
            "export": {str(f.relative_to(args.export)): sha(f) for f in sorted(args.export.rglob("*"))
                       if f.is_file() and not f.name.startswith(".")}}
    for checkout in (args.pms, args.vellum):
        if git(checkout, "status", "--porcelain", "--untracked-files=no"):
            raise ValueError(f"Modified tracked inputs in {checkout}")
    if args.output.exists():
        raise FileExistsError(args.output)
    for name, (entry, plans, flags) in projects.items():
        root = args.captures / name
        if not args.stage_only:
            subprocess.run([sys.executable, capture.__file__, args.vellum, args.export / entry,
                            root, *flags, "--pulp", args.sdk / "bin/pulp", "--bundle", name + ".js"],
                           check=True, env=dict(os.environ, PULP_AUDIO_DEVICE="null", PULP_HEADLESS="1"))
        info["profiles"][name] = verify_bundle(root, name, entry, plans)
        print("Verified", name, flush=True)
    # Copy only purpose-built native editor programs and their state/art data.
    # Browser sources, maps and capture projects stay outside the shipping tree.
    args.output.mkdir(parents=True)
    for name, profile in info["profiles"].items():
        rebuild(args, name, projects[name][2], profile["resources"])
    (args.output / "studio-imports.json").write_text(json.dumps(info, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
