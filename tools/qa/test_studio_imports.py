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
            record = dict(schema=2, studio="current", cpp_cli=studio.sha(cli), plates=studio.sha(plates))
            verify_capture_identity(record, "current", root, root)
            for key in record:
                with self.subTest(key=key), self.assertRaises(ValueError):
                    verify_capture_identity({**record, key: "other"}, "current", root, root)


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
