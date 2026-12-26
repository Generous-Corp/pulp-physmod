"""Reject mixed source trees, SDK header overlays and stale native editors before signing."""
import json
from pathlib import Path
import re
import shlex

from studio_imports import capture, catalog, git, sha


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
        if not any(word.startswith("-DPULP_PHYSMOD_VERSION=") for word in words):
            continue
        count += 1
        optimization = [w for w in words if re.fullmatch(r"-O[0123sgz]|-Ofast", w)]
        if not optimization or optimization[-1] in ("-O0", "-Og") or "-DNDEBUG" not in words:
            raise ValueError(f"Expected an optimized Release compile of {row['file']}")
        for i, word in enumerate(words):
            if word.startswith(("-ivfsoverlay", "-imacros", "-include", "@")):
                raise ValueError(f"Unexpected compiler override {word}")
            for flag in ("-I", "-isystem", "-iquote", "-idirafter"):
                if not word.startswith(flag):
                    continue
                path = (Path(row["directory"]) / (word[len(flag):] or words[i + 1])).resolve()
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
    for path in resources.rglob("*"):
        if path.suffix in (".html", ".mjs", ".map") or "_runtime" in path.parts:
            raise ValueError(f"Browser source in shipped editor: {path}")
        if path.name.endswith((".js", ".js.images.json", ".snapshot.json")):
            actual[str(path.relative_to(resources))] = sha(path)
    if actual != expected:
        mismatch = [k for k in actual.keys() | expected.keys() if actual.get(k) != expected.get(k)]
        raise ValueError(f"{instrument} differs from the strict import: {sorted(mismatch)}")


def verify_release_inputs(build, bundles):
    cache = {line.partition(":")[0]: line.partition("=")[2]
             for line in (build / "CMakeCache.txt").read_text().splitlines()
             if ":" in line and "=" in line and not line.startswith(("#", "//"))}
    check_flags(cache)
    root = Path(__file__).resolve().parents[2]
    if (Path(cache["CMAKE_HOME_DIRECTORY"]).resolve() != root
            or git(root, "status", "--porcelain", "--untracked-files=no")):
        raise ValueError("Expected the clean source checkout used for this build")
    head = git(root, "rev-parse", "HEAD")
    version = (root / "release-version.txt").read_text().strip()
    sdk = Path(cache["Pulp_DIR"]).resolve().parents[2]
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
    if (imports["pulp"] != provenance["source_git_sha"] or imports["cli"] != sha(sdk / "bin/pulp")
            or imports["pms"] != git(pms, "rev-parse", "HEAD")
            or git(pms, "status", "--porcelain", "--untracked-files=no")
            or "Upstream revision: " + imports["pms"] not in (root / "notices/PMS-NOTICE.txt").read_text()):
        raise ValueError("Mismatched SDK, PMS source or notice")
    profiles = imports["profiles"]
    if profiles.keys() != dict(catalog(pms / "docs/pms-studio/svg_plates")).keys():
        raise ValueError("Incomplete import receipt")
    for bundle in bundles:
        resources = bundle / "Contents/Resources"
        info = json.loads((resources / "pulp-build-info.json").read_text())
        product, built_sdk = info["product"], info["pulp_sdk"]
        if (product["source_git_sha"] != head or product["source_git_dirty"] is not False
                or product["version"] != version or product["name"] != bundle.stem
                or info["build"]["type"] != "Release" or built_sdk["provenance_kind"] != "release"
                or built_sdk["source_git_sha"] != imports["pulp"]
                or built_sdk["version"] != provenance["sdk_version"]):
            raise ValueError(f"Stale or non-release bundle: {bundle}")
        verify_editor_resources(resources, bundle.stem, profiles)
    return {"source": head, "sdk": imports["pulp"], "sdk_version": provenance["sdk_version"],
            "pms": imports["pms"], "vellum": imports["vellum"], "editors_sha256": sha(inputs),
            "compile_commands": count, "compile_commands_sha256": sha(build / "compile_commands.json")}
