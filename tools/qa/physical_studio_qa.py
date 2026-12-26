#!/usr/bin/env python3
"""Run the repeatable Physical Studio build and interaction QA gates.

This runner intentionally reports each gate with its command, duration, and
exit code. A missing build or artifact is a failure, while optional profiling
is skipped unless explicitly requested. It never treats a skipped optional
trace as a product pass.
"""
from __future__ import annotations

import argparse
import hashlib
import tempfile
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import wave
from typing import Any


INSTRUMENTS = ("VaDrum", "PulpKit", "ModalInstrument", "PreparedPiano", "BowedString", "Gong")
FORMATS = (("AU", "component"), ("CLAP", "clap"), ("VST3", "vst3"))
APP_DIRS = {
    "VaDrum": "va-drum", "PulpKit": "pulp-kit", "ModalInstrument": "modal-instrument",
    "PreparedPiano": "prepared-piano", "BowedString": "bowed-string", "Gong": "gong",
}


def run_gate(name: str, command: list[str], cwd: pathlib.Path, *,
             timeout: int | None = None, env: dict[str, str] | None = None) -> dict[str, Any]:
    started = time.monotonic()
    try:
        proc = subprocess.run(command, cwd=cwd, text=True, capture_output=True, check=False,
                              timeout=timeout, env=env)
        result: dict[str, Any] = {
            "name": name,
            "command": command,
            "exit_code": proc.returncode,
            "duration_seconds": round(time.monotonic() - started, 3),
            "stdout": proc.stdout[-4000:],
            "stderr": proc.stderr[-4000:],
            "status": "pass" if proc.returncode == 0 else "fail",
        }
    except (OSError, subprocess.TimeoutExpired) as exc:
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


PERCUSSION_AU_EDITOR_MODES = {
    "PreparedPiano": "--prepared-piano",
    "ModalInstrument": "--modal",
    "PulpKit": "--kit",
    "Gong": "--gong",
    "VaDrum": "--va-drum",
}


def hidden_editor_environment() -> dict[str, str]:
    """Use an invisible Cocoa parent and in-memory audio in the probe process.

    Pulp intentionally suppresses editor negotiation under HEADLESS, TEST_MODE
    and CI. Only the explicitly requested, non-activating native editor probes
    use this environment. Standalone and audio-only checks stay headless.
    """
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("DYLD_", "PULP_")) and key != "CI"}
    env.update(PULP_AUDIO_DEVICE="null", PULP_TEST_OFFSCREEN="1")
    return env


def bowed_au_editor_gate(component: pathlib.Path) -> dict[str, Any]:
    mode = "--catalog" if (component / "Contents/Resources/physical-studio-violin.js").is_file() else None
    return au_editor_gate("bowed-string-au-editor", component, mode)


def au_editor_gate(name: str, component: pathlib.Path, mode: str | None) -> dict[str, Any]:
    source = pathlib.Path(__file__).resolve().with_name("verify_bowed_au_editor.mm")
    component = component.resolve()
    if not component.is_dir():
        return {"name": name, "status": "fail", "stdout": "",
                "stderr": f"Missing AU bundle: {component}"}
    with tempfile.TemporaryDirectory(prefix="physmod-au-editor.") as directory:
        probe = pathlib.Path(directory) / "probe"
        compiled = run_gate(name, ["xcrun", "clang++", "-std=c++20", "-fobjc-arc", str(source),
                                   "-framework", "Cocoa", "-framework", "AudioUnit",
                                   "-framework", "AudioToolbox", "-o", str(probe)],
                            pathlib.Path(directory), timeout=30)
        if compiled["status"] != "pass":
            return compiled
        env = hidden_editor_environment()
        command = [str(probe), str(component)]
        if mode:
            command.append(mode)
        before = payload_manifest(component, omit_finder_metadata=True)
        result = run_gate(name, command, pathlib.Path("/"), timeout=180 if mode == "--wind-catalog" else 60, env=env)
        if before != payload_manifest(component, omit_finder_metadata=True):
            result.update(status="fail", reason="AU bundle changed during verification")
        result["bundle_manifest"] = before
        return result


def wind_au_names(build: pathlib.Path) -> tuple[str, ...]:
    cache = build / "CMakeCache.txt"
    if not cache.is_file():
        return ()
    values = {line.partition(":")[0]: line.partition("=")[2] for line in cache.read_text().splitlines()
              if ":" in line and "=" in line and not line.startswith(("#", "//"))}
    if not values.get("PHYSMOD_PMS_SOURCE"):
        return ()
    return tuple(name for name, option in (("Trumpet", "PHYSMOD_TRUMPET_VELLUM_BUNDLE"),
                                          ("Woodwind", "PHYSMOD_WOODWIND_VELLUM_BUNDLES"))
                 if values.get(option))


NATIVE_CLAP_PROFILES = {"Trumpet": 15, "Woodwind": 14, "BowedString": 8}


def native_clap_editor_gates(build: pathlib.Path, editors: dict, *,
                             extracted_claps: dict[str, pathlib.Path] | None = None) -> list[dict[str, Any]]:
    targets = [(name, count) for name, count in NATIVE_CLAP_PROFILES.items()
               if name in editors]
    if not targets:
        return []
    cache = build / "CMakeCache.txt"
    pulp_config = next((line.partition("=")[2] for line in cache.read_text().splitlines()
                        if line.startswith("Pulp_DIR:")), "") if cache.is_file() else ""
    includes = pathlib.Path(pulp_config) / "../../../external/clap/include"
    if not pulp_config or not (includes / "clap/clap.h").is_file():
        return [{"name": "wind-clap-editor-probe", "status": "fail",
                 "reason": "The configured Pulp SDK is missing its CLAP headers"}]
    source = pathlib.Path(__file__).resolve().with_name("verify_wind_clap_editor.mm")
    results = []
    with tempfile.TemporaryDirectory(prefix="physmod-wind-clap.") as directory:
        probe = pathlib.Path(directory) / "probe"
        compiled = run_gate("wind-clap-editor-probe", [
            "xcrun", "clang++", "-std=c++20", "-fobjc-arc", "-I", str(includes.resolve()),
            "-framework", "Cocoa", str(source), "-o", str(probe),
        ], pathlib.Path(directory), timeout=45)
        if compiled["status"] != "pass":
            return [compiled]
        env = hidden_editor_environment()
        for name, count in targets:
            gate = f"native-clap-editor-{name}"
            bundle = (build / "CLAP" / f"{name}.clap" if extracted_claps is None
                      else extracted_claps.get(name))
            if bundle is None or not bundle.is_dir():
                results.append({"name": gate, "status": "fail",
                                "reason": "Missing native CLAP bundle"})
                continue
            before = payload_manifest(bundle, omit_finder_metadata=True)
            result = run_gate(gate, [
                str(probe), str(bundle), "--bowed" if name == "BowedString" else "--all", str(count),
            ], pathlib.Path("/"), timeout=180, env=env)
            if before != payload_manifest(bundle, omit_finder_metadata=True):
                result.update(status="fail", reason="CLAP bundle changed during verification")
            result["bundle_manifest"] = before
            results.append(result)
    return results


def hosted_plugin_gates(build: pathlib.Path, plugins: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drag an imported control, render MIDI and remount each actual CLAP/VST3 editor."""
    helper = build / "physical-studio-host-probe"
    if not helper.is_file():
        return [{"name": "hosted-editor-probe", "status": "fail",
                 "reason": f"Missing Pulp host verifier: {helper}"}]
    probe_hash = hashlib.sha256(helper.read_bytes()).hexdigest()
    results = []
    for item in plugins:
        kind, name = item["format"], item["instrument"]
        if kind not in ("CLAP", "VST3"):
            continue
        path = pathlib.Path(item["bundle"]).resolve()
        gate = f"hosted-{kind}-{name}"
        if not path.is_dir():
            results.append({"name": gate, "status": "fail", "reason": f"Missing bundle {path}"})
            continue
        before = payload_manifest(path, omit_finder_metadata=True)
        result = run_gate(gate, [str(helper), str(path)], pathlib.Path("/"),
                          timeout=60, env=hidden_editor_environment())
        result.update(bundle_manifest=before, probe_sha256=probe_hash)
        if (before != payload_manifest(path, omit_finder_metadata=True)
                or hashlib.sha256(helper.read_bytes()).hexdigest() != probe_hash):
            result.update(status="fail", reason="Hosted plug-in or probe changed during verification")
        results.append(result)
    return results


def au_audio_gates(components: dict[str, pathlib.Path]) -> list[dict[str, Any]]:
    source = pathlib.Path(__file__).resolve().with_name("verify_bowed_au.swift")
    with tempfile.TemporaryDirectory(prefix="physmod-au-audio.") as directory:
        probe = pathlib.Path(directory) / "probe"
        compiled = run_gate("au-audio-probe", ["xcrun", "swiftc", str(source), "-o", str(probe)],
                            pathlib.Path(directory), timeout=60)
        if compiled["status"] != "pass":
            return [compiled]
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("DYLD_", "PULP_", "PHYSMOD_AU_"))}
        env.update(PULP_AUDIO_DEVICE="null", PULP_HEADLESS="1", PULP_TEST_OFFSCREEN="1")
        notes = {"BowedString": "48", "PulpKit": "36", "VaDrum": "36"}
        results = []
        for name, bundle in sorted(components.items()):
            before = payload_manifest(bundle, omit_finder_metadata=True)
            result = run_gate(f"au-audio-{name}", [str(probe), "--component", str(bundle.resolve())],
                              pathlib.Path("/"), timeout=35,
                              env={**env, "PHYSMOD_AU_NOTE": notes.get(name, "60")})
            if before != payload_manifest(bundle, omit_finder_metadata=True):
                result.update(status="fail", reason="AU bundle changed during verification")
            result["bundle_manifest"] = before
            results.append(result)
        return results


def artifact_gate(build: pathlib.Path) -> dict[str, Any]:
    missing: list[str] = []
    present: list[dict[str, Any]] = []
    cache = build / "CMakeCache.txt"
    has_trumpet = cache.is_file() and any(
        line.startswith("PHYSMOD_PMS_SOURCE:PATH=") and bool(line.partition("=")[2])
        for line in cache.read_text().splitlines()
    )
    wind = {**({"Trumpet": "trumpet"} if has_trumpet else {}),
            **({"Woodwind": "woodwind"} if woodwind_configured(build) else {})}
    for fmt, suffix in FORMATS:
        instruments = (*INSTRUMENTS, *wind) if fmt == "CLAP" else (
            (*INSTRUMENTS, *wind_au_names(build)) if fmt == "AU" else INSTRUMENTS)
        for instrument in instruments:
            bundle = build / fmt / f"{instrument}.{suffix}"
            executable = bundle / "Contents" / "MacOS" / instrument
            if not bundle.is_dir() or not executable.is_file():
                missing.append(str(bundle))
                continue
            stat = executable.stat()
            present.append({"format": fmt, "instrument": instrument,
                            "bundle": str(bundle), "executable_bytes": stat.st_size,
                            "executable_inode": stat.st_ino,
                            "bundle_manifest": payload_manifest(bundle, omit_finder_metadata=True)})
    app_dirs = {**APP_DIRS, **wind}
    for instrument, directory in app_dirs.items():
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


# Editors required in every Physical Studio design build.
IMPORTED_EDITORS = {
    "BowedString": ("bowed-string", "physical-studio.js"),
    "Gong": ("gong", "gong-studio.js"),
    "ModalInstrument": ("modal-instrument", "modal-studio.js"),
    "PreparedPiano": ("prepared-piano", "prepared-studio.js"),
    "PulpKit": ("pulp-kit", "kit-studio.js"),
    "Trumpet": ("trumpet", "trumpet-studio.js"),
}


STRING_PLATES = ("cello", "violin", "viola", "double-bass")
STRING_PROFILES = tuple(plate + suffix for plate in STRING_PLATES for suffix in ("", "-section"))


def string_evidence(resources: pathlib.Path, frames: pathlib.Path) -> dict[str, str]:
    """Bind each profile to the frames checked by the native string-span verifier."""
    for plate in STRING_PLATES:
        stem = "physical-studio" + ("" if plate == "cello" else "-" + plate)
        for suffix in (".js", ".snapshot.json", ".js.images.json"):
            file = resources / (stem + suffix)
            if not file.is_file() or not file.stat().st_size:
                raise ValueError(f"Missing string resource: {file.name}")
    hashes = {}
    for profile in STRING_PROFILES:
        for state in ("rest", "vibrating", "released"):
            file = frames / f"switch-{profile}-bow-{state}.png"
            if not file.is_file():
                raise ValueError(f"Missing string evidence: {file.name}")
            data = file.read_bytes()
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError(f"Invalid string evidence: {file.name}")
            hashes[file.name] = hashlib.sha256(data).hexdigest()
        if hashes[f"switch-{profile}-bow-vibrating.png"] in (
                hashes[f"switch-{profile}-bow-rest.png"], hashes[f"switch-{profile}-bow-released.png"]):
            raise ValueError(f"No distinct vibration frame for {profile}")
    return hashes


def standalone_keyboard_evidence(directory: pathlib.Path) -> dict[str, str]:
    hashes = {}
    for name in ("idle", "playing"):
        path = directory / f"{name}.wav"
        try:
            with wave.open(str(path), "rb") as recording:
                if (recording.getnchannels(), recording.getsampwidth(), recording.getframerate()) != (2, 3, 48000):
                    raise ValueError(f"Unexpected standalone keyboard capture format: {name}")
                pcm = recording.readframes(16384)
        except (wave.Error, EOFError) as error:
            raise ValueError(f"Invalid standalone keyboard capture: {name}") from error
        if len(pcm) != 16384 * 2 * 3:
            raise ValueError(f"Incomplete standalone keyboard capture: {name}")
        peak = max(abs(int.from_bytes(pcm[i:i + 3], "little", signed=True))
                   for i in range(0, len(pcm), 3))
        if name == "idle" and peak != 0:
            raise ValueError("Standalone rendered audio without keyboard input")
        if name == "playing" and peak < 0.001 * (1 << 23):
            raise ValueError("Standalone QWERTY sequence did not produce audio")
        hashes[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


def verify_standalone_keyboard(binary: pathlib.Path, directory: pathlib.Path, *,
                               cwd: str | None, env: dict[str, str] | None) -> dict[str, str]:
    directory.mkdir()
    launch_env = {key: value for key, value in (env if env is not None else os.environ).items()
                  if not key.startswith("PULP_")}
    launch_env.update(PULP_HEADLESS="1", PULP_AUDIO_DEVICE="null",
                      PULP_TEST_KEY_FRAMES="3", PULP_FRAMES="36")
    # Enter through the standalone host so the test exercises its initial
    # responder selection and audio callback as well as the imported editor.
    for name, keys in (("idle", ""), ("playing", "x,a,s,d,f,a,s,d,f")):
        launch_env.update(PULP_TEST_KEY_SEQUENCE=keys,
                          PULP_SCREENSHOT=str(directory / f"{name}.png"),
                          PHYSMOD_KEYBOARD_TEST_WAV=str(directory / f"{name}.wav"))
        with (directory / f"{name}.log").open("w") as log:
            proc = subprocess.run([str(binary)], stdout=log, stderr=subprocess.STDOUT,
                                  cwd=cwd, env=launch_env, timeout=30)
        if proc.returncode:
            raise ValueError(f"Standalone keyboard capture failed: {name} ({proc.returncode})")
    return standalone_keyboard_evidence(directory)


def bow_control_evidence(takes: pathlib.Path) -> dict[str, str]:
    """Bind the 22 native low-high-low audio sweeps to the QA receipt."""
    controls = sorted(takes.glob("*-0.wav"))
    if len(controls) != 22:
        raise ValueError("Expected 22 Pro Studio control sweeps")
    hashes = {}
    for low in controls:
        for take in range(3):
            path = low.with_name(f"{low.stem[:-1]}{take}.wav")
            if not path.is_file():
                raise ValueError(f"Missing Pro Studio audio evidence: {path.name}")
            data = path.read_bytes()
            if len(data) <= 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
                raise ValueError(f"Invalid Pro Studio audio evidence: {path.name}")
            hashes[path.name] = hashlib.sha256(data).hexdigest()
    return hashes


BRASS_VARIANT_EDITORS = ("c-trumpet", "piccolo-trumpet", "bb-flugelhorn", "eb-flugelhorn", "french-horn-f", "french-horn-bb",
                         "euphonium", "eb-tuba", "bass-tuba", "alto-trombone", "tenor-trombone",
                         "tenor-bass-trombone", "bass-trombone", "double-bass-trombone")
WOODWIND_EDITORS = (
    "flute", "piccolo", "alto_flute", "bass_flute", "bb_clarinet", "bass_clarinet",
    "soprano_sax", "alto_sax", "tenor_sax", "baritone_sax", "oboe", "english_horn",
    "bassoon", "contrabassoon",
)


def woodwind_configured(build):
    cache = build / "CMakeCache.txt"
    return cache.is_file() and any(
        line.startswith("PHYSMOD_WOODWIND_VELLUM_BUNDLES:") and bool(line.partition("=")[2])
        for line in cache.read_text().splitlines()
    )


def imported_editors(build):
    editors = dict(IMPORTED_EDITORS)
    if woodwind_configured(build):
        editors["Woodwind"] = ("woodwind", "flute.js")
    cache = build / "CMakeCache.txt"
    if cache.is_file() and any(
        line.startswith("PHYSMOD_VA_DRUM_VELLUM_BUNDLE:") and bool(line.partition("=")[2])
        for line in cache.read_text().splitlines()
    ):
        editors["VaDrum"] = ("va-drum", "va-drum-studio.js")
    return editors


def payload_manifest(root, *, omit_finder_metadata=False):
    files = {}
    for path in sorted(root.rglob('*')):
        if omit_finder_metadata and (path.name == '.DS_Store' or path.name.startswith('._')):
            continue
        if path.is_symlink():
            content = ['link', os.readlink(path)]
        elif path.is_file():
            content = ['file', hashlib.sha256(path.read_bytes()).hexdigest()]
        else:
            continue
        files[str(path.relative_to(root))] = content
    return files


def expected_vellum_libraries(contents: pathlib.Path, manifest: dict[str, list[str]]) -> set[str]:
    frameworks = pathlib.PurePosixPath("Contents/Frameworks")
    providers = [
        pathlib.PurePosixPath(path).name for path, entry in manifest.items()
        if entry[0] == "file" and pathlib.PurePosixPath(path).parent == frameworks
        and re.fullmatch(r"libvellum-skia-dawn-provider(?:-[0-9a-f]{12})?\.dylib",
                         pathlib.PurePosixPath(path).name)
    ]
    if len(providers) != 1:
        raise ValueError("Expected one packaged Vellum Skia/Dawn provider")
    return {str(contents / "Frameworks" / name)
            for name in ("libvellum-authoring.dylib", "libvellum-gpu.dylib", providers[0])}


def invalid_editor_frame(directory: pathlib.Path) -> str | None:
    for frame in sorted(directory.glob("*.png")):
        with frame.open("rb") as stream:
            header = stream.read(24)
        if len(header) != 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
            return f"Packaged verifier produced an invalid PNG: {frame.name}"
        width = int.from_bytes(header[16:20], "big")
        height = int.from_bytes(header[20:24], "big")
        if (width, height) != (1280, 800):
            return f"Packaged viewport for {frame.name} was {width}×{height}, expected 1280×800"
    return None


def verify_bowed_test_dispatch(binary: pathlib.Path, log_path: pathlib.Path, *,
                               cwd: str | None, env: dict[str, str]) -> None:
    cases = ("--verify-imported-ui", "--verify-unknown", "--trace-drag-offscreen",
             "--render-section-ab")
    with log_path.open("w") as log:
        for flag in cases:
            proc = subprocess.run([str(binary), flag], cwd=cwd, env=env,
                                  capture_output=True, text=True, timeout=5)
            log.write(f"{flag}: exit {proc.returncode}\n{proc.stdout}{proc.stderr}")
            if proc.returncode != 2 or "Invalid BowedString test command" not in proc.stderr:
                raise ValueError(f"BowedString did not reject malformed test command {flag}")


def imported_editor_gates(build: pathlib.Path, evidence: pathlib.Path, *,
                          extracted_apps: dict[str, pathlib.Path] | None = None,
                          require_library_trace: bool = False,
                          instruments: tuple[str, ...] | None = None,
                          expected_manifests: dict[str, dict] | None = None) -> list[dict[str, Any]]:
    gates = []
    evidence.mkdir(parents=True, exist_ok=True)
    editors = imported_editors(build)
    selected = editors if instruments is None else instruments
    for name in selected:
        directory, script = editors[name]
        app = (extracted_apps[name] if extracted_apps is not None
               else build / directory / f"{name}.app")
        contents = app / "Contents"
        binary = contents / "MacOS" / name
        bundle = contents / "Resources" / script
        result = {"name": f"native-imported-editor-{name}", "status": "fail"}
        gates.append(result)
        if not binary.is_file() or not bundle.is_file() or bundle.stat().st_size == 0:
            result["reason"] = f"Missing packaged executable or imported editor in {contents}"
            continue
        variants = {"Trumpet": BRASS_VARIANT_EDITORS, "Woodwind": WOODWIND_EDITORS}.get(name, ())
        if variants:
            missing = [f"{profile}{suffix}" for profile in variants
                       for suffix in (".js", ".js.images.json")
                       if not (bundle.parent / f"{profile}{suffix}").is_file()]
            if missing:
                result["reason"] = f"Missing {name} editor resources: " + ", ".join(missing)
                continue
        run_path = pathlib.Path(tempfile.mkdtemp(prefix=f"{name}-", dir=evidence))
        command = [str(binary), "--verify-imported-ui", str(run_path)]
        result.update(command=command, evidence=str(run_path))
        cwd = "/" if extracted_apps is not None else None
        env = dict(os.environ, PULP_AUDIO_DEVICE="null", PULP_HEADLESS="1")
        if cwd:
            result["working_directory"] = cwd
            env = {key: value for key, value in env.items() if not key.startswith("DYLD_")}
            env["DYLD_PRINT_LIBRARIES"] = "1"
        try:
            result["bundle_manifest"] = payload_manifest(app, omit_finder_metadata=True)
            if expected_manifests is not None and result["bundle_manifest"] != expected_manifests[name]:
                result["reason"] = "Standalone bundle differs from the passing QA receipt"
                continue
            if name == "BowedString":
                verify_bowed_test_dispatch(binary, run_path / "test-dispatch.log", cwd=cwd, env=env)
            with (run_path / "verify.log").open("w") as log:
                proc = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, cwd=cwd, env=env,
                                      timeout=180 if variants else 120)
            result["exit_code"] = proc.returncode
            if not proc.returncode and name == "BowedString":
                try:
                    result["string_frames"] = string_evidence(bundle.parent, run_path)
                    result["standalone_keyboard_audio"] = verify_standalone_keyboard(
                        binary, run_path / "standalone-keyboard", cwd=cwd, env=env)
                    takes = run_path / "pro-studio"
                    takes.mkdir()
                    control_command = [str(binary), "--verify-bow-controls", str(takes)]
                    result["bow_control_command"] = control_command
                    with (takes / "verify.log").open("w") as log:
                        verified = subprocess.run(control_command, stdout=log, stderr=subprocess.STDOUT,
                                                  cwd=cwd, env=env, timeout=120)
                    result["bow_control_exit_code"] = verified.returncode
                    if verified.returncode:
                        raise ValueError("Pro Studio audio and pin verification failed")
                    result["bow_control_audio"] = bow_control_evidence(takes)
                except ValueError as exc:
                    result["reason"] = str(exc)
                    continue
            if reason := invalid_editor_frame(run_path):
                result["reason"] = reason
            elif proc.returncode:
                result["reason"] = "Packaged verifier failed"
            elif payload_manifest(app, omit_finder_metadata=True) != result["bundle_manifest"]:
                result["reason"] = "Standalone bundle changed during verification"
            elif any(not (run_path / (f"{profile}-easy.png" if name == "Woodwind" else f"{profile}.png")).is_file()
                     for profile in variants):
                result["reason"] = f"Packaged verifier omitted one or more {name} profiles"
            elif not any(run_path.glob("*.png")):
                result["reason"] = "Packaged verifier produced no frame evidence"
            elif extracted_apps is not None:
                loaded = {line.rpartition("> ")[2] for line in
                          (run_path / "verify.log").read_text(errors="replace").splitlines()
                          if line.startswith("dyld[") and "/libvellum-" in line and line.endswith(".dylib")}
                expected = expected_vellum_libraries(contents, result["bundle_manifest"])
                result["loaded_vellum_libraries"] = sorted(loaded)
                if (loaded or require_library_trace) and loaded != expected:
                    result["reason"] = "Expected package-local Vellum library loads"
                else:
                    result["status"] = "pass"
            else:
                result["status"] = "pass"
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            result["reason"] = str(error)
    return gates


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
    destination = build / "design-import"
    destination.mkdir(parents=True, exist_ok=True)
    stem = source.stem
    command = [str(importer), "--file", str(source), "--emit", "ir-json",
               "--output", str(destination / f"{stem}.ir.json"), "--validate",
               "--screenshot-backend", "skia", "--dump-layout",
               str(destination / f"{stem}.layout.json"), "--import-report",
               str(destination / f"{stem}.report.json"), "--strict-fidelity",
               "--fail-on-unresolved", "--fail-on-unvalidated"]
    result = run_gate("design-import", command, root)
    result["source"] = str(source)
    result["artifacts"] = {
        "ir": str(destination / f"{stem}.ir.json"),
        "layout": str(destination / f"{stem}.layout.json"),
        "report": str(destination / f"{stem}.report.json"),
    }
    return result


def cello_browser_gate(root: pathlib.Path, design: pathlib.Path, chrome: pathlib.Path,
                       evidence: pathlib.Path, entry: str = "Instrument.dc.html") -> dict[str, Any]:
    from release_inputs import check_pressure_sweep

    evidence.mkdir(parents=True, exist_ok=True)
    run_path = pathlib.Path(tempfile.mkdtemp(prefix="cello-browser-", dir=evidence))
    output = run_path / "replay"
    script = root / "tools" / "qa" / "verify_cello_browser.mjs"
    label = "Cello" if entry == "Instrument.dc.html" else "CelloPMS"
    node = shutil.which("node")
    try:
        node_path = pathlib.Path(node).resolve() if node else pathlib.Path()
        chrome_path = chrome.resolve()
        node_version = subprocess.check_output([str(node_path), "--version"], text=True,
                                               timeout=10).strip()
        node_sha_before = hashlib.sha256(node_path.read_bytes()).hexdigest()
        chrome_sha_before = hashlib.sha256(chrome_path.read_bytes()).hexdigest()
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        return {"name": f"browser-imported-editor-{label}", "status": "fail",
                "exit_code": 1, "reason": f"Authoring runtime identity unavailable: {error}",
                "evidence": str(run_path)}
    result = run_gate(f"browser-imported-editor-{label}", [
        str(node_path), str(script), str(design), str(output), str(chrome_path), entry,
    ], root, timeout=40)
    result["evidence"] = str(run_path)
    result["node_version"] = node_version
    result["node_sha256"] = node_sha_before
    result["chrome_sha256"] = chrome_sha_before
    try:
        node_sha_after = hashlib.sha256(node_path.read_bytes()).hexdigest()
        chrome_sha_after = hashlib.sha256(chrome_path.read_bytes()).hexdigest()
        if node_sha_after != node_sha_before or chrome_sha_after != chrome_sha_before:
            result.update(status="fail", reason="Authoring runtime changed during browser replay")
    except OSError as error:
        result.update(status="fail", reason=f"Authoring runtime identity unavailable after replay: {error}")
    if result["status"] != "pass":
        return result
    try:
        receipt = (output / "browser-scenarios.json").read_bytes()
        result["scenarios"] = json.loads(receipt)
        check_pressure_sweep(result["scenarios"])
        result["receipt_sha256"] = hashlib.sha256(receipt).hexdigest()
        result["source_sha256"] = {
            name: hashlib.sha256((design / name).read_bytes()).hexdigest()
            for name in result["scenarios"]["servedSha256"]
        }
        if (result["scenarios"]["entry"] != entry or entry not in result["source_sha256"]
                or result["source_sha256"] != result["scenarios"]["servedSha256"]):
            raise ValueError("Browser replay source changed")
    except (OSError, ValueError) as error:
        result.update(status="fail", reason=str(error))
    return result


def verified_bowedstring(app: pathlib.Path, receipt_path: pathlib.Path):
    """Resolve an explicit BowedString bundle only after its QA receipt matches."""
    receipt = json.loads(receipt_path.read_text())
    if receipt.get("schema_version") != 1 or receipt.get("status") != "pass":
        raise ValueError("A passing Physical Studio QA receipt is required")
    name = "native-imported-editor-BowedString"
    gates = [gate for gate in receipt.get("gates", []) if gate.get("name") == name]
    if len(gates) != 1 or gates[0].get("status") != "pass":
        raise ValueError("The receipt must contain one passing BowedString editor gate")
    expected = gates[0].get("bundle_manifest")
    binary = "Contents/MacOS/BowedString"
    if not expected or expected.get(binary, [None])[0] != "file":
        raise ValueError("The receipt is missing the BowedString bundle manifest")
    if app.suffix != ".app" or not app.is_dir():
        raise ValueError("An explicit BowedString .app directory is required")
    app = app.resolve(strict=True)
    if payload_manifest(app, omit_finder_metadata=True) != expected:
        raise ValueError(f"BowedString bundle differs from the passing QA receipt: {app}")

    return app, expected


def replay_verified_bowedstring(app: pathlib.Path, receipt_path: pathlib.Path,
                                 evidence: pathlib.Path) -> dict[str, Any]:
    app, expected = verified_bowedstring(app, receipt_path)
    result, = imported_editor_gates(
        app.parent, evidence, extracted_apps={"BowedString": app}, instruments=("BowedString",),
        expected_manifests={"BowedString": expected})
    return result


def preview_verified_bowedstring(app: pathlib.Path, receipt_path: pathlib.Path) -> dict[str, Any]:
    app, expected = verified_bowedstring(app, receipt_path)
    binary = "Contents/MacOS/BowedString"
    executable = app / binary
    environment = os.environ.copy()
    environment.pop("PULP_HEADLESS", None)
    environment.pop("PULP_TEST_OFFSCREEN", None)
    process = subprocess.Popen([str(executable)], cwd=app.parent, env=environment,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, start_new_session=True)
    return {"status": "launched", "pid": process.pid, "bundle": str(app),
            "executable": str(executable), "sha256": expected[binary][1]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=pathlib.Path, default=pathlib.Path(__file__).resolve().parents[2])
    parser.add_argument("--build-dir", type=pathlib.Path, default=None)
    parser.add_argument("--profiles", type=pathlib.Path, default=None)
    parser.add_argument("--design-file", type=str, default=None,
                        help="run strict Chromium/Skia DesignIR import for this authoring file")
    parser.add_argument("--importer", default="pulp-import-design",
                        help="DesignIR importer executable (default: pulp-import-design)")
    parser.add_argument("--report", type=pathlib.Path, default=None)
    verified = parser.add_mutually_exclusive_group()
    verified.add_argument("--replay-verified-bowedstring", type=pathlib.Path, metavar="APP",
                        help="replay an exact receipt-verified BowedString bundle silently off-screen")
    verified.add_argument("--preview-verified-bowedstring", type=pathlib.Path, metavar="APP",
                          help="open the exact receipt-verified BowedString bundle visibly")
    parser.add_argument("--verified-receipt", type=pathlib.Path,
                        help="passing QA receipt for the verified replay or preview")
    parser.add_argument("--verify-standalone", action="store_true",
                        help="run native interaction and audio verifiers on imported standalone apps")
    parser.add_argument("--standalone-only", action="store_true",
                        help="write a receipt scoped to imported standalone app checks")
    parser.add_argument("--cello-design-directory", type=pathlib.Path,
                        help="replay the original Cello under Chrome alongside packaged native checks")
    parser.add_argument("--chrome", type=pathlib.Path, help="Chrome executable for the Cello replay")
    parser.add_argument("--skip-tests", action="store_true")
    parser.add_argument("--trace-config", type=str)
    parser.add_argument("--trace-output", type=str, default="build/qa/physical-studio.pftrace")
    parser.add_argument("--perfetto-binary", default="perfetto")
    parser.add_argument("--require-perfetto", action="store_true")
    args = parser.parse_args()
    if bool(args.replay_verified_bowedstring or args.preview_verified_bowedstring) != bool(args.verified_receipt):
        parser.error("Verified replay or preview requires --verified-receipt")
    if args.preview_verified_bowedstring:
        try:
            result = preview_verified_bowedstring(args.preview_verified_bowedstring, args.verified_receipt)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        print(json.dumps(result))
        return 0
    if args.replay_verified_bowedstring:
        if not args.report or args.report.resolve() == args.verified_receipt.resolve():
            parser.error("Verified replay requires a separate --report destination")
        report_path = args.report.resolve()
        try:
            gate = replay_verified_bowedstring(
                args.replay_verified_bowedstring, args.verified_receipt,
                report_path.parent / "standalone-evidence")
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(gate, indent=2, sort_keys=True) + "\n")
        print(json.dumps({"status": gate["status"], "report": str(report_path)}))
        return 0 if gate["status"] == "pass" else 1
    if bool(args.cello_design_directory) != bool(args.chrome):
        parser.error("--cello-design-directory and --chrome must be supplied together")
    root = args.root.resolve()
    build = (args.build_dir or root / "build").resolve()
    profiles = (args.profiles or root / "profiles").resolve()
    report_path = (args.report or build / "qa" / "physical-studio-qa.json").resolve()
    gates: list[dict[str, Any]] = []

    validator = root / "tools" / "validate_profiles.py"
    gates.append(run_gate("profile-schema", [sys.executable, str(validator), str(profiles)], root))
    if not args.skip_tests and not args.standalone_only:
        if not (build / "CTestTestfile.cmake").is_file():
            gates.append({"name": "instrument-tests", "status": "fail",
                          "reason": f"configured build missing: {build}"})
        else:
            gates.append(run_gate("instrument-tests", [
                "ctest", "--test-dir", str(build), "--output-on-failure", "--no-tests=error",
            ], root))
    if not args.standalone_only:
        artifacts = artifact_gate(build)
        gates.append(artifacts)
    cello_only = args.standalone_only and args.cello_design_directory is not None
    standalone_requested = args.verify_standalone or args.standalone_only
    if standalone_requested or args.cello_design_directory:
        instruments = ("BowedString",) if cello_only or not standalone_requested else None
        gates.extend(imported_editor_gates(build, report_path.parent / "standalone-evidence",
                                          instruments=instruments))
    if args.cello_design_directory:
        for entry in ("Instrument.dc.html", "CelloPMS.dc.html"):
            gates.append(cello_browser_gate(root, args.cello_design_directory.resolve(),
                                            args.chrome.resolve(), report_path.parent / "browser-evidence", entry))
    if args.verify_standalone and not args.standalone_only:
        gates.append(bowed_au_editor_gate(build / "AU/BowedString.component"))
        for name, mode in PERCUSSION_AU_EDITOR_MODES.items():
            gates.append(au_editor_gate(f"au-editor-{name}", build / "AU" / f"{name}.component", mode))
        for name in wind_au_names(build):
            gates.append(au_editor_gate(f"wind-au-editor-{name}", build / "AU" / f"{name}.component",
                                        "--wind-catalog"))
        gates.extend(native_clap_editor_gates(build, imported_editors(build)))
        gates.extend(hosted_plugin_gates(build, artifacts["present"]))
        gates.extend(au_audio_gates({item["instrument"]: pathlib.Path(item["bundle"])
                                     for item in artifacts["present"] if item["format"] == "AU"}))
    if args.design_file:
        gates.append(run_design_import(args, root, build))
    if args.trace_config or args.require_perfetto:
        gates.append(run_trace(args, root))

    failed = [g["name"] for g in gates if g.get("status") == "fail"]
    scope = "imported-standalone" if args.standalone_only else "full"
    if cello_only:
        scope = "cello-browser-native"
    report = {"schema_version": 1, "root": str(root), "build": str(build),
              "scope": scope,
              "gates": gates, "status": "fail" if failed else "pass", "failed_gates": failed}
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"status": report["status"], "report": str(report_path), "failed_gates": failed}, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
