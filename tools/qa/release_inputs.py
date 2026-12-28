"""Reject mixed source trees, SDK header overlays and stale native editors before signing."""
import json
import math
import os
import re
from pathlib import Path
import shlex

from studio_imports import capture, catalog, git, require_clean_source, sha


def check_flags(cache):
    if (cache.get("CMAKE_BUILD_TYPE") != "Release"
            or cache.get("PULP_SDK_DISTRIBUTION_ELIGIBLE") != "TRUE"
            or cache.get("PULP_SDK_PROVENANCE_KIND") != "release"):
        raise ValueError("A release SDK and Release build are required")
    for key, flags in cache.items():
        if not re.fullmatch(r"CMAKE_(?:OBJCXX|CXX|C|OBJC)_FLAGS(?:_RELEASE)?", key):
            continue
        if any(word.startswith(("-I", "-isystem", "-iquote", "-include", "-idirafter",
                                "-ivfsoverlay", "-imacros", "@")) for word in shlex.split(flags)):
            raise ValueError(f"Header overlay in {key}")


def check_commands(commands, roots):
    count = 0
    for row in commands:
        words = row.get("arguments") or shlex.split(row["command"])
        # The top-level project defines the version for every translation
        # unit, including the generated format adapters and Catch2 targets.
        if not any(word.startswith("-DPULP_PHYSMOD_VERSION=") for word in words):
            raise ValueError(f"Missing Physical Studio version for {row['file']}")
        directory = Path(row["directory"]).resolve()
        for path in (directory, (directory / row["file"]).resolve()):
            if not any(path.is_relative_to(root) for root in roots):
                raise ValueError(f"External compile input: {path}")
        count += 1
        optimization = [w for w in words if re.fullmatch(r"-O[0123sgz]|-Ofast", w)]
        if not optimization or optimization[-1] != "-O3" or "-DNDEBUG" not in words or "-UNDEBUG" in words:
            raise ValueError(f"Expected an optimized Release compile of {row['file']}")
        for i, word in enumerate(words):
            if word.startswith(("-ivfsoverlay", "-imacros", "-include", "-Wp,", "-Xpreprocessor",
                                "-Xclang", "-iprefix", "-iwithprefix", "-iframework", "@")):
                raise ValueError(f"Unexpected compiler override {word}")
            for flag in ("-I", "-isystem", "-iquote", "-idirafter"):
                if not word.startswith(flag):
                    continue
                value = word[len(flag):] or (words[i + 1] if i + 1 < len(words) else "")
                # GCC and Clang can interpret a leading '=' relative to the
                # compiler sysroot. A path relative to the build is different.
                if not value or value.startswith(("=", "$SYSROOT", "-", "@")):
                    raise ValueError(f"Ambiguous include path after {flag}: {value!r}")
                path = (directory / value).resolve()
                if not any(path.is_relative_to(root) for root in roots):
                    raise ValueError(f"External include overlay: {path}")
                break
    if not count:
        raise ValueError("Missing Physical Studio compile commands")
    return count


def resource_names():
    names = {"BowedString": {"cello": "physical-studio"},
             "Gong": {"gong": "gong-studio"}, "ModalInstrument": {"modal": "modal-studio"},
             "PreparedPiano": {"prepared-piano": "prepared-studio"}, "PulpKit": {"kit": "kit-studio"},
             "VaDrum": {"va-drum": "va-drum-studio"}, "Trumpet": {"trumpet": "trumpet-studio"},
             "Woodwind": {name: name for name in capture.WOODWIND_PLATES}}
    for name, *_ in capture.SOLO_PLATES.values():
        names["BowedString"][name] = "physical-studio-" + name
    for name, *_ in capture.TRUMPET_PLATES.values():
        names["Trumpet"][name] = name
    return names


def verify_editor_resources(resources, instrument, profiles):
    expected = {}
    for profile, stem in resource_names()[instrument].items():
        for suffix in (".js", ".js.images.json", ".js.snapshot.json"):
            target = ".snapshot.json" if (suffix == ".js.snapshot.json"
                                           and instrument not in ("Trumpet", "Woodwind")) else suffix
            expected[stem + target] = profiles[profile]["resources"][profile + suffix]
    actual = {}
    if resources.is_symlink():
        raise ValueError(f"{instrument} resources root is a symlink: {resources}")
    for path in resources.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"{instrument} contains a symlinked editor resource: {path}")
        if path.suffix in (".html", ".mjs", ".map") or "_runtime" in path.parts:
            raise ValueError(f"Browser source in shipped editor: {path}")
        if path.name.endswith((".js", ".js.images.json", ".snapshot.json")):
            actual[str(path.relative_to(resources))] = sha(path)
    if actual != expected:
        mismatch = [k for k in actual.keys() | expected.keys() if actual.get(k) != expected.get(k)]
        raise ValueError(f"{instrument} differs from the strict import: {sorted(mismatch)}")


def build_cache(build):
    cache = {}
    for line in (build / "CMakeCache.txt").read_text().splitlines():
        field, _, value = line.partition("=")
        if ":" not in field or "=" not in line or line.startswith(("#", "//")):
            continue
        key = field.rpartition(":")[0]
        if key in cache and cache[key] != value:
            raise ValueError(f"Conflicting CMake cache entries for {key}")
        cache[key] = value
    return cache


def authoring_identity(imports):
    """Require the same complete capture identity at staging and replay."""
    identity = imports.get("authoring")
    patterns = {"node": r"v[0-9]+\.[0-9]+\.[0-9]+", "esbuild": r"[0-9]+\.[0-9]+\.[0-9]+",
                "node_sha256": r"[0-9a-f]{64}", "browser_sha256": r"[0-9a-f]{64}"}
    if not isinstance(identity, dict) or any(
            not isinstance(identity.get(key), str) or not re.fullmatch(pattern, identity[key])
            for key, pattern in patterns.items()):
        raise ValueError("Editor captures must include a valid authoring-tool identity")
    return identity


def check_pressure_sweep(data):
    """Reject incomplete browser evidence, including a dial with a static pointer."""
    samples = data.get("pressureSweep")
    if not isinstance(samples, list) or len(samples) != 96:
        raise ValueError("Missing or incomplete browser pressure sweep")
    points = {}
    for index, row in enumerate(samples, 1):
        up = 3 * (24 - abs(index % 48 - 24))
        if (not isinstance(row, dict) or row.get("captured") is not True
                or row.get("up") != up or row.get("label") != f"{55 + (up + 1) // 2}%"):
            raise ValueError(f"Unexpected pressure gesture at step {index}")
        point = row.get("x"), row.get("y")
        if (not all(type(v) in (int, float) and 0 <= v <= 56 for v in point)
                or not math.isclose(math.dist(point, (28, 28)), 11, abs_tol=.071)
                or points.setdefault(up, point) != point):
            raise ValueError(f"Unstable pressure needle at step {index}")
    # Two complete trips past the knob's hit area must visit the same 25
    # positions. The trace check separately compares each angle to Vellum.
    if len(set(points.values())) != 25:
        raise ValueError("The browser pressure needle stopped moving")
    x, y = points[0]
    released = data.get("pressureReleased")
    if (not isinstance(released, dict) or released.get("captured") is not False
            or released != dict(label="55%", captured=False, x=x, y=y)):
        raise ValueError("Browser pressure did not settle after release")


def verify_browser_inputs(gates, build):
    inputs = Path(build_cache(build)["PHYSMOD_VELLUM_BUNDLE"]).resolve().parent / "studio-imports.json"
    imports = json.loads(inputs.read_text())
    expected = imports["export"]
    authoring = authoring_identity(imports)
    verified = {}
    for name, entry in (("Cello", "Instrument.dc.html"), ("CelloPMS", "CelloPMS.dc.html")):
        result = gates.get(f"browser-imported-editor-{name}", {})
        if result.get("status") != "pass" or result.get("exit_code") != 0:
            raise ValueError(f"Missing original browser replay for {name}")
        root = Path(result["evidence"]) / "replay"
        receipt = root / "browser-scenarios.json"
        data = json.loads(receipt.read_text())
        served = data["servedSha256"]
        required = {entry, "Instrument.dc.html", "_runtime/react.js", "_runtime/react-dom.js", "_runtime/support.js"}
        if (sha(receipt) != result["receipt_sha256"] or data != result["scenarios"]
                or result.get("node_version") != authoring["node"]
                or result.get("node_sha256") != authoring["node_sha256"]
                or result.get("chrome_sha256") != authoring["browser_sha256"]
                or data["entry"] != entry or data.get("muted") is not True or not required.issubset(served)
                or not data["knob"][1].endswith("\n73%") or data["slider"][1] != "75%"
                or data.get("pins") != [0, 1, 0] or data.get("notes") != ["QWERTY", "pointer", "injected MIDI"]
                or served != result.get("source_sha256")
                or any(expected.get(file) != digest for file, digest in served.items())):
            raise ValueError(f"Browser receipt or source bytes differ from the release import for {name}")
        check_pressure_sweep(data)
        if (set(data["frames"]) != {"easy", "qwerty-down", "midi-down", "pointer-down", "knob", "pro-pinned"}
                or any(sha(root / (frame + ".png")) != digest for frame, digest in data["frames"].items())):
            raise ValueError(f"Missing or changed browser frames for {name}")
        verified[name] = sha(receipt)
    return verified


def pinned_runtime(lib):
    providers = list(lib.glob("libvellum-skia-dawn-provider-*.dylib"))
    if len(providers) != 1:
        raise ValueError("Expected exactly one pinned Vellum renderer")
    return {name: sha(lib / name) for name in
            ("libvellum-authoring.dylib", "libvellum-gpu.dylib", providers[0].name)}


def verify_runtime(bundle, expected):
    # Default auto-UI packages stage a second renderer in MacOS. Each studio
    # editor already loads its pinned runtime from Frameworks.
    paths = sorted((bundle / "Contents").rglob("libvellum*.dylib"))
    if (any(p.is_symlink() or p.parent != bundle / "Contents/Frameworks" for p in paths)
            or {p.name: sha(p) for p in paths} != expected):
        raise ValueError(f"Missing, duplicated or changed Vellum runtime in {bundle}")


def verify_capture_identity(imports, head, sdk, pms, vellum):
    if imports.get("schema") != 2 or imports.get("studio") != head:
        raise ValueError("Editor captures must match the Physical Studio source revision")
    authoring = authoring_identity(imports)
    locks = (Path(vellum) / "ui/package-lock.json", Path(vellum) / "packages/vellum-ui/package-lock.json")
    lock_path = next((path for path in locks if path.is_file() and not path.is_symlink()), None)
    if lock_path is None:
        raise ValueError("Vellum SDK is missing the authoring package lock")
    lock = json.loads(lock_path.read_text())
    expected = lock.get("packages", {}).get("node_modules/esbuild", {}).get("version")
    if not isinstance(expected, str) or authoring["esbuild"] != expected:
        raise ValueError("Editor captures use a different esbuild than the Vellum lock")
    if imports.get("cpp_cli") != sha(sdk / "bin/pulp-cpp"):
        raise ValueError("Pulp CLI companion changed after capture")
    if imports.get("plates") != sha(pms / "docs/pms-studio/svg_plates/manifest.json"):
        raise ValueError("The PMS plate manifest changed after capture")


def verify_release_inputs(build, bundles):
    cache = build_cache(build)
    check_flags(cache)
    root = Path(__file__).resolve().parents[2]
    require_clean_source(root)
    if Path(cache["CMAKE_HOME_DIRECTORY"]).resolve() != root:
        raise ValueError("Expected the clean source checkout used for this build")
    head = git(root, "rev-parse", "HEAD")
    version = (root / "release-version.txt").read_text().strip()
    sdk = Path(cache["Pulp_DIR"]).resolve().parents[2]
    vellum = Path(cache["Vellum_DIR"]).resolve().parents[3]
    provenance = json.loads((sdk / "sdk-provenance.json").read_text())
    if (not provenance["distribution_eligible"] or provenance["source_git_dirty"]
            or cache["PULP_SDK_SOURCE_GIT_SHA"] != provenance["source_git_sha"]
            or not Path(cache["Vellum_DIR"]).resolve().is_relative_to(sdk)):
        raise ValueError("SDK or Vellum provenance mismatch")
    for path, digest in provenance["integrity"]["files"].items():
        if sha(sdk / path) != digest:
            raise ValueError(f"SDK integrity mismatch: {path}")
    commands = json.loads((build / "compile_commands.json").read_text())
    count = check_commands(commands, (root, build, sdk))
    studio = Path(cache["PHYSMOD_VELLUM_BUNDLE"]).resolve().parent
    inputs = studio / "studio-imports.json"
    imports = json.loads(inputs.read_text())
    pms = Path(cache["PHYSMOD_PMS_SOURCE"]).resolve()
    require_clean_source(pms)
    verify_capture_identity(imports, head, sdk, pms, vellum)
    if (imports["pulp"] != provenance["source_git_sha"] or imports["cli"] != sha(sdk / "bin/pulp")
            or imports["pms"] != git(pms, "rev-parse", "HEAD")
            or "Upstream revision: " + imports["pms"] not in (root / "notices/PMS-NOTICE.txt").read_text()):
        raise ValueError("Mismatched SDK, PMS source or notice")
    metadata = json.loads((vellum / "metadata.json").read_text())
    runtime = json.loads((vellum / "pulp-vellum-provenance.json").read_text())
    if (not metadata["source_tree_clean"] or metadata["source_commit"] != imports["vellum"]
            or metadata["framework_version"] != runtime["version"] or runtime["verified"] is not True
            or runtime["source"] != "pinned-release" or runtime["tag"] != runtime["lock_tag"]
            or runtime["archive_sha256"] != runtime["lock_sdk_digest"]
            or runtime["manifest_sha256"] != runtime["lock_sdk_manifest_digest"]):
        raise ValueError("Vellum capture and runtime identities differ")
    expected_runtime = pinned_runtime(vellum / "sdk/lib")
    profiles = imports["profiles"]
    if profiles.keys() != dict(catalog(pms / "docs/pms-studio/svg_plates")).keys():
        raise ValueError("Incomplete import receipt")
    for bundle in bundles:
        verify_runtime(bundle, expected_runtime)
        resources = bundle / "Contents/Resources"
        info = json.loads((resources / "pulp-build-info.json").read_text())
        product, built_sdk = info["product"], info["pulp_sdk"]
        expected_format = {
            ".app": "Standalone", ".component": "AU", ".clap": "CLAP", ".vst3": "VST3",
        }.get(bundle.suffix)
        executable = bundle / "Contents" / "MacOS" / bundle.stem
        if (expected_format is None
                or product["source_git_sha"] != head or product["source_git_dirty"] is not False
                or product["version"] != version or product["name"] != bundle.stem
                or product.get("target") != bundle.stem or product.get("format") != expected_format
                or executable.is_symlink() or not executable.is_file() or not os.access(executable, os.X_OK)
                or info["build"]["type"] != "Release" or built_sdk["provenance_kind"] != "release"
                or built_sdk["source_git_sha"] != imports["pulp"]
                or built_sdk["version"] != provenance["sdk_version"]):
            raise ValueError(f"Stale, mislabeled or non-release bundle: {bundle}")
        for name in ("PMS-NOTICE.txt", "PMS-Apache-2.0.txt"):
            file = resources / name
            if file.is_symlink() or not file.is_file() or sha(file) != sha(root / "notices" / name):
                raise ValueError(f"Missing or altered PMS attribution: {file}")
        for name in ("ThirdPartyNotices.txt", "ThirdPartyNotices.json"):
            file = resources / name
            if file.is_symlink() or not file.is_file() or not file.stat().st_size:
                raise ValueError(f"Missing or empty third-party attribution: {file}")
        verify_editor_resources(resources, bundle.stem, profiles)
    return {"source": head, "tree": git(root, "rev-parse", "HEAD^{tree}"),
            "sdk": imports["pulp"], "sdk_version": provenance["sdk_version"],
            "sdk_provenance_sha256": sha(sdk / "sdk-provenance.json"),
            "pms": imports["pms"], "vellum": imports["vellum"], "editors_sha256": sha(inputs),
            "runtime_sha256": expected_runtime,
            "compile_commands": count, "compile_commands_sha256": sha(build / "compile_commands.json")}
