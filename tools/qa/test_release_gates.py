"""Reproduce the pre-signing failures without building or signing an installer."""
import unittest

from package_verified_build import require_native_editors


def browser_sweep():
    import math
    samples = []
    for up in ([*range(3, 73, 3), *range(69, -1, -3)] * 2):
        angle = math.radians(270 * (.05 + up / 200))
        samples.append(dict(up=up, label=f"{55 + (up + 1) // 2}%", captured=True,
                            x=round(28 + 11 * math.sin(angle), 1),
                            y=round(28 - 11 * math.cos(angle), 1)))
    return dict(pressureSweep=samples,
                pressureReleased=dict(label="55%", captured=False, x=30.6, y=17.3))


class NativeEditorGateTests(unittest.TestCase):
    def test_native_clap_receipt_must_match_for_every_probed_family(self):
        for name in ("BowedString", "Trumpet", "Woodwind"):
            with self.subTest(name=name):
                manifest = {"Contents/MacOS/" + name: ["file", "checked"]}
                plugins = [{"instrument": name, "format": "CLAP", "bundle_manifest": manifest}]
                key = "native-clap-editor-" + name
                gate = {"status": "pass", "exit_code": 0, "bundle_manifest": manifest}
                require_native_editors({key: gate}, plugins, ())
                for bad in ({}, {"wind-clap-editor-" + name: gate},
                            {key: dict(gate, exit_code=1)}, {key: dict(gate, status="fail")}, {key: dict(gate, bundle_manifest={})}):
                    with self.assertRaisesRegex(ValueError, "native CLAP editor"):
                        require_native_editors(bad, plugins, ())

    def test_au_cannot_stand_in_for_hosted_clap(self):
        manifest = {"Contents/MacOS/BowedString": ["file", "checked"]}
        plugins = [{"instrument": "BowedString", "format": kind, "bundle_manifest": manifest}
                   for kind in ("AU", "CLAP")]
        gates = {"bowed-string-au-editor": {"status": "pass", "exit_code": 0, "bundle_manifest": manifest}}
        with self.assertRaisesRegex(ValueError, "native CLAP editor"):
            require_native_editors(gates, plugins, ())


class ReleaseInputTests(unittest.TestCase):
    def test_overlay_and_unoptimized_commands_are_rejected(self):
        from pathlib import Path
        from release_inputs import check_flags, check_commands
        release = {"CMAKE_BUILD_TYPE": "Release", "PULP_SDK_DISTRIBUTION_ELIGIBLE": "TRUE",
                   "PULP_SDK_PROVENANCE_KIND": "release", "CMAKE_CXX_FLAGS_RELEASE": "-O3 -DNDEBUG"}
        check_flags(release)
        for key in ("CMAKE_CXX_FLAGS", "CMAKE_CXX_FLAGS_RELEASE", "CMAKE_OBJCXX_FLAGS"):
            with self.assertRaisesRegex(ValueError, "overlay"):
                check_flags({**release, key: "-I/another/source/core/signal/include"})
        row = {"directory": "/project", "file": "main.cpp",
               "command": "c++ -DPULP_PHYSMOD_VERSION=1 -O3 -DNDEBUG -I. -isystem /sdk/include"}
        roots = (Path("/project"), Path("/sdk"))
        self.assertEqual(check_commands([row], roots), 1)
        for extra in (" -I/other/core", " -iquote /project-shadow/inc", " -O0", " -O1", " -UNDEBUG", " -include /other.h"):
            with self.assertRaises(ValueError):
                check_commands([{**row, "command": row["command"] + extra}], roots)

    def test_compiler_relative_sysroot_and_incomplete_include_options(self):
        from pathlib import Path
        from release_inputs import check_commands
        base = ["c++", "-DPULP_PHYSMOD_VERSION=1", "-O3", "-DNDEBUG"]
        roots = (Path("/project"), Path("/sdk"))
        for flag in ("-I", "-isystem", "-iquote", "-idirafter"):
            row = {"directory": "/project", "file": "main.cpp"}
            for suffix in ([flag + "=/outside"], [flag, "=/outside"], [flag, "$SYSROOT/other"],
                           [flag], [flag, ""], [flag, "-O3"]):
                with self.subTest(suffix=suffix), self.assertRaisesRegex(ValueError, "include"):
                    check_commands([dict(row, arguments=base + suffix)], roots)
            for valid in ([flag + "/sdk/some path"], [flag, "relative"]):
                self.assertEqual(check_commands([dict(row, arguments=base + valid)], roots), 1)

    def test_missing_version_cannot_hide_a_foreign_compile(self):
        from pathlib import Path
        from release_inputs import check_commands
        good = {"directory": "/project/build", "file": "main.cpp",
                "command": "c++ -DPULP_PHYSMOD_VERSION=1 -O3 -DNDEBUG -I/sdk/include"}
        roots = (Path("/project"), Path("/sdk"))
        for row in (dict(good, file="/outside/other.cpp"), dict(good, directory="/outside"),
                    dict(good, command="c++ -O0 -I/other"), dict(good, command=good["command"] + " -Wp,-I,/other")):
            with self.subTest(row=row), self.assertRaises(ValueError):
                check_commands([good, row], roots)

    def test_untracked_source_is_not_part_of_the_commit(self):
        from pathlib import Path
        import subprocess
        import tempfile
        import studio_imports
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            subprocess.run(["git", "init", "-q", repo], check=True)
            studio_imports.require_clean_source(repo)
            (repo / "new_header.hpp").write_text("// Missing from source revision")
            with self.assertRaisesRegex(ValueError, "Uncommitted"):
                studio_imports.require_clean_source(repo)

    def test_package_eligibility_uses_cache_values_and_rejects_conflicts(self):
        from pathlib import Path
        import tempfile
        from package_verified_build import check_flags, build_cache
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            file = root / "CMakeCache.txt"
            fields = "CMAKE_BUILD_TYPE:STRING=Release\nPULP_SDK_PROVENANCE_KIND:STRING=release\n"
            for kind in ("INTERNAL", "BOOL", "STRING"):
                key = "PULP_SDK_DISTRIBUTION_ELIGIBLE:" + kind + "="
                file.write_text(fields + key + "TRUE\n")
                check_flags(build_cache(root))
                for value in ("FALSE", "FALSE\n" + key + "TRUE", "TRUE\n" + key + "FALSE"):
                    file.write_text(fields + key + value + "\n")
                    with self.subTest(kind=kind, value=value), self.assertRaises(ValueError):
                        check_flags(build_cache(root))

    def test_replaced_editor_or_browser_runtime_is_refused(self):
        from pathlib import Path
        import tempfile
        from release_inputs import sha, verify_editor_resources
        with tempfile.TemporaryDirectory() as directory:
            resources = Path(directory) / "Resources"
            resources.mkdir()
            profile = {"gong": {"resources": {}}}
            for old, new in ((".js", ".js"), (".js.snapshot.json", ".snapshot.json"),
                             (".js.images.json", ".js.images.json")):
                file = resources / ("gong-studio" + new)
                file.write_text(old)
                profile["gong"]["resources"]["gong" + old] = sha(file)
            verify_editor_resources(resources, "Gong", profile)
            (resources / "gong-studio.js").write_text("replacement")
            with self.assertRaisesRegex(ValueError, "strict import"):
                verify_editor_resources(resources, "Gong", profile)
            (resources / "gong-studio.js").write_text(".js")
            (resources / "Instrument.dc.html").touch()
            with self.assertRaisesRegex(ValueError, "Browser source"):
                verify_editor_resources(resources, "Gong", profile)
            resources.joinpath("Instrument.dc.html").unlink()
            outside = resources.parent / "editor.js"
            outside.write_text(".js")
            resources.joinpath("gong-studio.js").unlink()
            resources.joinpath("gong-studio.js").symlink_to(outside)
            with self.assertRaisesRegex(ValueError, "symlinked editor resource"):
                verify_editor_resources(resources, "Gong", profile)
            resources.joinpath("gong-studio.js").unlink()
            linked_root = resources.parent / "linked-resources"
            linked_root.symlink_to(resources, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "resources root is a symlink"):
                verify_editor_resources(linked_root, "Gong", profile)


class InstallerManifestTests(unittest.TestCase):
    def test_signed_payload_covers_code_but_preserves_verified_resources(self):
        import tempfile
        from pathlib import Path
        import json
        from package_verified_build import signed_manifest
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            exe = "Applications/Gong.app/Contents/MacOS/Gong"
            notice = "Applications/Gong.app/Contents/Resources/PMS-NOTICE.txt"
            seal = "Applications/Gong.app/Contents/_CodeSignature/CodeResources"
            before = {exe: ["file", "first"], notice: ["file", "original"]}
            signed = {**before, exe: ["file", "signed"], seal: ["file", "seal"]}

            def check(payload):
                path.write_text(json.dumps({"schema": "pulp.signed-payload-manifest.v1", "payload": payload}))
                return signed_manifest(path, before)

            self.assertEqual(check(signed), signed)
            for bad in ({}, {exe: signed[exe]}, {**signed, notice: ["file", "replacement"]},
                        {**signed, exe: ["link", "other"]}, {**signed, exe + "2": ["file", "new"]}):
                with self.assertRaises(ValueError):
                    check(bad)


class HiddenHostTests(unittest.TestCase):
    def test_editor_probes_do_not_disable_the_editor_or_enable_speakers(self):
        import os
        from unittest.mock import patch
        from physical_studio_qa import hidden_editor_environment
        flags = {"PULP_DISABLE_PLUGIN_EDITOR": "1", "PULP_HEADLESS": "1",
                 "CI": "true", "PULP_TEST_SHOW_WINDOWS": "1", "PULP_TEST_MODE": "1",
                 "DYLD_LIBRARY_PATH": "/other/build"}
        with patch.dict(os.environ, {**flags, "PULP_AUDIO_DEVICE": "default"}):
            env = hidden_editor_environment()
            self.assertFalse(flags.keys() & env.keys())
            self.assertEqual(env["PULP_AUDIO_DEVICE"], "null")
            self.assertEqual(env["PULP_TEST_OFFSCREEN"], "1")
            self.assertEqual(os.environ["PULP_HEADLESS"], "1")

    def test_every_format_requires_a_matching_runtime_receipt(self):
        import hashlib
        import tempfile
        from pathlib import Path
        from package_verified_build import require_runtime_probes
        with tempfile.TemporaryDirectory() as temp:
            probe = Path(temp) / "probe"
            probe.write_bytes(b"tested probe")
            for kind in ("AU", "CLAP", "VST3"):
                manifest = {"Contents/MacOS/Gong": ["file", "checked"]}
                plugin = dict(format=kind, instrument="Gong", bundle_manifest=manifest)
                key = "au-audio-Gong" if kind == "AU" else f"hosted-{kind}-Gong"
                gate = dict(status="pass", exit_code=0, bundle_manifest=manifest,
                            probe_sha256=hashlib.sha256(probe.read_bytes()).hexdigest())
                require_runtime_probes({key: gate}, [plugin], probe)
                for invalid in ({}, {key: dict(gate, status="skip")},
                                {key: dict(gate, bundle_manifest={"file": "stale"})},
                                {key: dict(gate, exit_code=1)}):
                    with self.assertRaisesRegex(ValueError, "hosted verification"):
                        require_runtime_probes(invalid, [plugin], probe)
                if kind != "AU":
                    with self.assertRaisesRegex(ValueError, "hosted verification"):
                        require_runtime_probes({key: dict(gate, probe_sha256="old")}, [plugin], probe)

    def test_pressure_evidence_requires_the_whole_motion_and_release(self):
        from release_inputs import check_pressure_sweep
        check_pressure_sweep(browser_sweep())
        for bad in (None, [], browser_sweep()["pressureSweep"][:-1]):
            with self.subTest(length=len(bad or [])), self.assertRaisesRegex(ValueError, "pressure"):
                check_pressure_sweep({**browser_sweep(), "pressureSweep": bad})
        for replacement in ({"captured": False}, {"up": 0}, {"label": "55%"},
                            {"x": float("nan")}, {"y": "32.1"}, {"x": 30.6, "y": 17.3}):
            data = browser_sweep()
            # Corrupt all four visits so comparing the cycles alone cannot pass.
            for row in data["pressureSweep"]:
                if row["up"] == 27:
                    row.update(replacement)
            with self.subTest(replacement=replacement), self.assertRaisesRegex(ValueError, "pressure"):
                check_pressure_sweep(data)
        for replacement in ({"captured": True}, {"label": "68%"}, {"x": 31.0}):
            data = browser_sweep()
            data["pressureReleased"].update(replacement)
            with self.subTest(replacement=replacement), self.assertRaisesRegex(ValueError, "pressure"):
                check_pressure_sweep(data)

    def test_browser_receipt_requires_frames_from_both_originals(self):
        import tempfile
        from pathlib import Path
        import json
        from release_inputs import verify_browser_inputs, sha
        with tempfile.TemporaryDirectory() as temp:
            build = Path(temp)
            (build / "CMakeCache.txt").write_text(f"PHYSMOD_VELLUM_BUNDLE:FILEPATH={build}/cello.js\n")
            sources = {name: name for name in ("Instrument.dc.html", "CelloPMS.dc.html",
                                                "_runtime/react.js", "_runtime/react-dom.js", "_runtime/support.js")}
            authoring = {"node": "v20.20.2", "esbuild": "1.2.3", "node_sha256": "a" * 64,
                         "browser_sha256": "b" * 64}
            (build / "studio-imports.json").write_text(json.dumps({"export": sources, "authoring": authoring}))
            gates = {}
            for name, entry in (("Cello", "Instrument.dc.html"), ("CelloPMS", "CelloPMS.dc.html")):
                root = build / name / "replay"
                root.mkdir(parents=True)
                frames = {}
                for label in ("easy", "qwerty-down", "midi-down", "pointer-down", "knob", "pro-pinned"):
                    frame = root / (label + ".png")
                    frame.write_text(label)
                    frames[label] = sha(frame)
                data = {**browser_sweep(), "entry": entry, "muted": True, "servedSha256": sources, "frames": frames,
                        "knob": ["0.62 N","Bow Pressure\n73%"], "slider": ["0.31 m/s", "75%"],
                        "pins": [0, 1, 0], "notes": ["QWERTY", "pointer", "injected MIDI"]}
                receipt = root / "browser-scenarios.json"
                receipt.write_text(json.dumps(data))
                gates["browser-imported-editor-" + name] = dict(
                    status="pass", exit_code=0, evidence=str(root.parent), receipt_sha256=sha(receipt),
                    scenarios=data, source_sha256=sources, node_version=authoring["node"],
                    node_sha256=authoring["node_sha256"], chrome_sha256=authoring["browser_sha256"])
            self.assertEqual(len(verify_browser_inputs(gates, build)), 2)
            # Re-hashing a receipt without the trajectory cannot promote it.
            key = "browser-imported-editor-CelloPMS"
            original = receipt.read_bytes()
            incomplete = dict(data)
            del incomplete["pressureSweep"]
            receipt.write_text(json.dumps(incomplete))
            changed = dict(gates[key], receipt_sha256=sha(receipt), scenarios=incomplete)
            with self.assertRaisesRegex(ValueError, "pressure"):
                verify_browser_inputs({**gates, key: changed}, build)
            receipt.write_bytes(original)
            with self.assertRaisesRegex(ValueError, "browser replay"):
                verify_browser_inputs(dict(list(gates.items())[1:]), build)
            frame.write_text("other")
            with self.assertRaisesRegex(ValueError, "browser frames"):
                verify_browser_inputs(gates, build)
            frame.write_text(label)
            sources = {**sources, "Instrument.dc.html": "mismatched"}
            (build / "studio-imports.json").write_text(json.dumps({"export": sources, "authoring": authoring}))
            with self.assertRaisesRegex(ValueError, "source bytes"):
                verify_browser_inputs(gates, build)
            sources["Instrument.dc.html"] = gates["browser-imported-editor-Cello"]["source_sha256"]["Instrument.dc.html"]
            (build / "studio-imports.json").write_text(json.dumps({"export": sources, "authoring": authoring}))
            self.assertEqual(len(verify_browser_inputs(gates, build)), 2)
            with self.assertRaisesRegex(ValueError, "source bytes"):
                verify_browser_inputs({**gates,
                                       "browser-imported-editor-Cello": {
                                           **gates["browser-imported-editor-Cello"],
                                           "chrome_sha256": "c" * 64}}, build)
            with self.assertRaisesRegex(ValueError, "source bytes"):
                verify_browser_inputs({**gates,
                                       "browser-imported-editor-Cello": {
                                           **gates["browser-imported-editor-Cello"],
                                           "node_sha256": "d" * 64}}, build)


class PackagedRuntimeTests(unittest.TestCase):
    def test_duplicate_renderer_and_unpinned_runtime_are_rejected(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from release_inputs import pinned_runtime, verify_runtime

        with TemporaryDirectory() as directory:
            bundle = Path(directory) / "Cello.clap"
            frameworks = bundle / "Contents/Frameworks"
            frameworks.mkdir(parents=True)
            renderer = "libvellum-skia-dawn-provider-aaa.dylib"
            for file in ("libvellum-authoring.dylib", "libvellum-gpu.dylib", renderer):
                (frameworks / file).write_text(file)
            expected = pinned_runtime(frameworks)
            verify_runtime(bundle, expected)
            duplicate = bundle / "Contents/MacOS" / renderer
            duplicate.parent.mkdir()
            duplicate.write_text(renderer)
            with self.assertRaisesRegex(ValueError, "duplicated"):
                verify_runtime(bundle, expected)
            duplicate.unlink()
            (frameworks / renderer).write_text("other renderer")
            with self.assertRaisesRegex(ValueError, "changed"):
                verify_runtime(bundle, expected)
            (frameworks / renderer).unlink()
            with self.assertRaisesRegex(ValueError, "Missing"):
                verify_runtime(bundle, expected)

    def test_perfetto_requires_both_completions_and_distinct_tracks(self):
        from verify_bow_trace import measure
        def event(name, track):
            return dict(name=name, track_id=track, ts=1, dur=10000, overlaps=0)
        rows = [event("sustainedBowCapture", 1) for _ in range(15)]
        rows.extend(event(name, 1) for name in ("mouseDown", "mouseDragged", "mouseUp"))
        rows.extend([event("sustainedBow", 3), event("bowInputToAudibleBlock", 4),
                     event("bowInputToChangedPng", 5)])
        self.assertEqual(measure(rows, True)["first_non_silent_block_ms"], 0.01)
        for invalid in (rows[:-1], rows + [rows[-1]], rows[:-1] + [dict(rows[-1], ts=2)],
                        rows[:-1] + [dict(rows[-1], track_id=4)],
                        rows[:-1] + [dict(rows[-1], overlaps=1)]):
            with self.assertRaises(ValueError):
                measure(invalid, True)
