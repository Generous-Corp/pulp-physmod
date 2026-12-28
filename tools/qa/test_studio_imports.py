"""Exercise restart and input identity checks without launching an instrument."""
from argparse import Namespace
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import studio_imports as studio


class ImportRecoveryTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.args = Namespace(captures=root / "captures", output=root / "output", export=root,
                              vellum=root, pms=root, sdk=root, stage_only=False, resume=False)
        self.catalog = {"cello": ("Instrument.dc.html", {}, ()), "gong": ("Percussion.dc.html", {}, ())}
        self.inputs = {"studio": "candidate", "export": {"Instrument.dc.html": "original"}}
        self.captured, self.rebuilt = [], []
        self.interrupt = None
        self.change = False
        mocks = [
            patch.object(studio, "catalog", return_value=self.catalog),
            patch.object(studio, "capture_inputs", side_effect=lambda _: json.loads(json.dumps(self.inputs))),
            patch.object(studio.subprocess, "run", side_effect=self.capture),
            patch.object(studio, "verify_bundle", side_effect=self.verify),
            patch.object(studio, "rebuild", side_effect=self.rebuild),
            patch.dict(studio.os.environ, PULP_RS_CPP_BINARY="/old/build/pulp-cpp"),
        ]
        for mock in mocks:
            mock.start()
            self.addCleanup(mock.stop)

    def capture(self, argv, *, check, env):
        self.assertTrue(check)
        self.assertEqual(env["PULP_AUDIO_DEVICE"], "null")
        self.assertEqual(env["PULP_HEADLESS"], "1")
        self.assertNotIn("PULP_RS_CPP_BINARY", env)
        root = argv[4]
        self.captured.append(root.name)
        root.mkdir()
        (root / "bundle").write_text(root.name)
        if self.interrupt == root.name:
            raise subprocess.CalledProcessError(1, argv)

    def verify(self, root, name, *args):
        return {"resources": {name: studio.sha(root / "bundle")}}

    def rebuild(self, args, name, flags, resources):
        self.rebuilt.append(name)
        (args.output / name).write_text(resources[name])
        if self.change:
            self.inputs["export"]["Instrument.dc.html"] = "edited"

    def test_interrupted_profile_retries_while_completed_one_is_reverified(self):
        self.interrupt = "gong"
        with self.assertRaises(subprocess.CalledProcessError):
            studio.import_studio(self.args)
        self.assertFalse(self.args.output.exists())
        self.args.stage_only = True
        with self.assertRaisesRegex(ValueError, "incomplete capture"):
            studio.import_studio(self.args)
        self.interrupt = None
        self.args.stage_only, self.args.resume = False, True
        studio.import_studio(self.args)
        self.assertEqual(self.captured, ["cello", "gong", "gong"])
        self.assertEqual(self.rebuilt, ["cello", "gong"])
        self.assertEqual(len(list(self.args.captures.glob(".interrupted-*/gong/bundle"))), 1)
        self.assertEqual(set(json.loads((self.args.output / "studio-imports.json").read_text())["profiles"]),
                         set(self.catalog))

    def test_stage_only_rebuilds_both_and_rejects_changed_evidence(self):
        studio.import_studio(self.args)
        self.args.stage_only = True
        self.args.output = self.args.output.with_name("restaged")
        studio.import_studio(self.args)
        self.assertEqual(self.captured, ["cello", "gong"])
        self.assertEqual(self.rebuilt, self.captured * 2)
        self.args.output = self.args.output.with_name("rejected")
        (self.args.captures / "gong/bundle").write_text("unrelated")
        with self.assertRaisesRegex(ValueError, "differs from its verification receipt"):
            studio.import_studio(self.args)
        self.assertFalse(self.args.output.exists())

    def test_replaced_inputs_cannot_relabel_captures(self):
        studio.import_studio(self.args)
        self.args.output = self.args.output.with_name("rejected")
        self.args.resume = True
        self.inputs["studio"] = "successor"
        with self.assertRaisesRegex(ValueError, "inputs changed"):
            studio.import_studio(self.args)
        studio.write_receipt(self.args.captures / "inputs.json", self.inputs)
        with self.assertRaisesRegex(ValueError, "differs from its verification receipt"):
            studio.import_studio(self.args)
        self.assertFalse(self.args.output.exists())

    def test_changed_input_during_rebuild_leaves_no_stage(self):
        self.change = True
        with self.assertRaisesRegex(ValueError, "changed during capture"):
            studio.import_studio(self.args)
        self.assertFalse(self.args.output.exists())

    def test_cannot_reuse_existing_capture_directories_implicitly(self):
        self.args.captures.mkdir()
        (self.args.captures / "other").touch()
        with self.assertRaises(FileExistsError):
            studio.import_studio(self.args)
        self.assertFalse(self.captured)


class ImportIdentityTests(unittest.TestCase):
    def test_signing_requires_the_same_source_cli_and_plates(self):
        from release_inputs import verify_capture_identity
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cli, plates = root / "bin/pulp-cpp", root / "docs/pms-studio/svg_plates/manifest.json"
            for path in (cli, plates):
                path.parent.mkdir(parents=True)
                path.write_text(path.name)
            record = dict(schema=2, studio="current", cpp_cli=studio.sha(cli), plates=studio.sha(plates),
                          authoring={"node": "v20.20.2", "esbuild": "1.2.3",
                                     "node_sha256": "1" * 64, "browser_sha256": "0" * 64})
            lock = root / "ui/package-lock.json"
            lock.parent.mkdir(parents=True)
            lock.write_text(json.dumps({"packages": {"node_modules/esbuild": {"version": "1.2.3"}}}))
            verify_capture_identity(record, "current", root, root, root)
            with self.assertRaisesRegex(ValueError, "different esbuild"):
                verify_capture_identity({**record, "authoring": {**record["authoring"], "esbuild": "1.0.0"}},
                                        "current", root, root, root)
            for key in record:
                with self.subTest(key=key), self.assertRaises(ValueError):
                    verify_capture_identity({**record, key: "other"}, "current", root, root, root)
            for field in record["authoring"]:
                bad = {**record, "authoring": {**record["authoring"], field: None}}
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, "authoring-tool identity"):
                    verify_capture_identity(bad, "current", root, root, root)
            lock.unlink()
            with self.assertRaisesRegex(ValueError, "missing the authoring package lock"):
                verify_capture_identity(record, "current", root, root, root)

    def test_release_inputs_resolves_vellum_before_capture_identity(self):
        import release_inputs as release
        with tempfile.TemporaryDirectory() as folder:
            root = Path(__file__).resolve().parents[2]
            scratch = Path(folder)
            build = scratch / "build"
            sdk = scratch / "sdk"
            vellum = sdk / "vellum"
            pms = scratch / "pms"
            studio = scratch / "studio"
            pulp_dir = sdk / "lib/cmake/Pulp"
            vellum_dir = vellum / "sdk/lib/cmake/Vellum"
            pulp_dir.mkdir(parents=True)
            vellum_dir.mkdir(parents=True)
            (sdk / "bin").mkdir(parents=True)
            (sdk / "bin/pulp").write_text("pulp")
            (sdk / "bin/pulp-cpp").write_text("pulp-cpp")
            (sdk / "sdk-provenance.json").write_text(json.dumps({
                "distribution_eligible": True, "source_git_dirty": False,
                "source_git_sha": "pulp-head", "sdk_version": "1.0.0", "integrity": {"files": {}}}))
            (vellum / "ui").mkdir(parents=True)
            (vellum / "ui/package-lock.json").write_text(json.dumps({
                "packages": {"node_modules/esbuild": {"version": "1.2.3"}}}))
            (vellum / "metadata.json").write_text(json.dumps({
                "source_tree_clean": True, "source_commit": "vellum-head", "framework_version": "1"}))
            (vellum / "pulp-vellum-provenance.json").write_text(json.dumps({
                "version": "1", "verified": True, "source": "pinned-release", "tag": "tag",
                "lock_tag": "tag", "archive_sha256": "archive", "lock_sdk_digest": "archive",
                "manifest_sha256": "manifest", "lock_sdk_manifest_digest": "manifest"}))
            (pms / "docs/pms-studio/svg_plates").mkdir(parents=True)
            (pms / "docs/pms-studio/svg_plates/manifest.json").write_text("plates")
            studio.mkdir()
            authoring = {"node": "v20.20.2", "esbuild": "1.2.3", "node_sha256": "1" * 64,
                         "browser_sha256": "0" * 64}
            (studio / "studio-imports.json").write_text(json.dumps({
                "schema": 2, "studio": "studio-head", "pulp": "pulp-head",
                "cli": release.sha(sdk / "bin/pulp"), "cpp_cli": release.sha(sdk / "bin/pulp-cpp"),
                "pms": "4a1c47ff7254b8b23a2199b4fa70e8cd893d29ce",
                "vellum": "vellum-head", "plates": release.sha(pms / "docs/pms-studio/svg_plates/manifest.json"),
                "authoring": authoring, "export": {}, "profiles": {}}))
            (build).mkdir()
            (build / "CMakeCache.txt").write_text("\n".join([
                "CMAKE_BUILD_TYPE:STRING=Release", "PULP_SDK_DISTRIBUTION_ELIGIBLE:STRING=TRUE",
                "PULP_SDK_PROVENANCE_KIND:STRING=release", "PULP_SDK_SOURCE_GIT_SHA:STRING=pulp-head",
                f"CMAKE_HOME_DIRECTORY:INTERNAL={root}",
                f"Pulp_DIR:PATH={pulp_dir}", f"Vellum_DIR:PATH={vellum_dir}",
                f"PHYSMOD_VELLUM_BUNDLE:FILEPATH={studio / 'cello.js'}",
                f"PHYSMOD_PMS_SOURCE:PATH={pms}"]))
            (build / "compile_commands.json").write_text("[]")

            def fake_git(path, *args):
                if Path(path).resolve() == root and args == ("rev-parse", "HEAD"):
                    return "studio-head"
                if Path(path).resolve() == root:
                    return ""
                if Path(path).resolve() == pms.resolve() and args == ("rev-parse", "HEAD"):
                    return "4a1c47ff7254b8b23a2199b4fa70e8cd893d29ce"
                return ""

            with patch.object(release, "require_clean_source") as clean, patch.object(release, "check_commands", return_value=1), \
                    patch.object(release, "git", side_effect=fake_git), patch.object(release, "catalog", return_value=[]), \
                    patch.object(release, "pinned_runtime", return_value={}), \
                    patch.object(release, "verify_runtime"):
                result = release.verify_release_inputs(build, [])
            self.assertEqual(result["source"], "studio-head")
            self.assertEqual([call.args[0] for call in clean.call_args_list], [root, pms.resolve()])


class ToolPreflightTests(unittest.TestCase):
    def test_missing_tool_and_wrong_version_stop_before_capture(self):
        with tempfile.TemporaryDirectory() as folder:
            ui = Path(folder) / "packages/vellum-ui"
            ui.mkdir(parents=True)
            (ui / "package-lock.json").write_text(json.dumps({
                "packages": {"node_modules/esbuild": {"version": "1.2.3"}}}))
            for result in (FileNotFoundError("node"), subprocess.CalledProcessError(1, ["node"]),
                           subprocess.CompletedProcess(["node"], 0, stdout='{"esbuild":"1.0.0"}')):
                with patch.object(studio.subprocess, "run", side_effect=[result]) as command:
                    with self.assertRaisesRegex(ValueError, "esbuild 1.2.3.*npm ci"):
                        studio.authoring_tools(Path(folder))
                    self.assertEqual(command.call_count, 1)
                    self.assertEqual(command.call_args.kwargs["cwd"], ui)


if __name__ == "__main__":
    unittest.main()
