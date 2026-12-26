"""Reproduce the pre-signing failures without building or signing an installer."""
import unittest

from package_verified_build import require_native_editors


class NativeEditorGateTests(unittest.TestCase):
    def test_native_clap_receipt_must_match_for_every_probed_family(self):
        for name in ("BowedString", "Trumpet", "Woodwind"):
            with self.subTest(name=name):
                manifest = {"Contents/MacOS/" + name: ["file", "checked"]}
                plugins = [{"instrument": name, "format": "CLAP", "bundle_manifest": manifest}]
                key = "native-clap-editor-" + name
                gate = {"status": "pass", "bundle_manifest": manifest}
                require_native_editors({key: gate}, plugins, ())
                for bad in ({}, {"wind-clap-editor-" + name: gate},
                            {key: dict(gate, status="fail")}, {key: dict(gate, bundle_manifest={})}):
                    with self.assertRaisesRegex(ValueError, "native CLAP editor"):
                        require_native_editors(bad, plugins, ())

    def test_au_cannot_stand_in_for_hosted_clap(self):
        manifest = {"Contents/MacOS/BowedString": ["file", "checked"]}
        plugins = [{"instrument": "BowedString", "format": kind, "bundle_manifest": manifest}
                   for kind in ("AU", "CLAP")]
        gates = {"bowed-string-au-editor": {"status": "pass", "bundle_manifest": manifest}}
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
        for extra in (" -I/other/core", " -iquote /project-shadow/inc", " -O0", " -include /other.h"):
            with self.assertRaises(ValueError):
                check_commands([{**row, "command": row["command"] + extra}], roots)

    def test_replaced_editor_or_browser_runtime_is_refused(self):
        from pathlib import Path
        import tempfile
        from release_inputs import sha, verify_editor_resources
        with tempfile.TemporaryDirectory() as directory:
            resources = Path(directory)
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
