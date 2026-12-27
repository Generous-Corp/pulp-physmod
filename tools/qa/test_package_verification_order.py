"""Unit coverage for the signed-installer ordering and Apple acceptance gates."""
import inspect
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import package_verified_build as verifier


class SignedInstallerOrderTests(unittest.TestCase):
    def test_temporary_probes_accept_the_recorded_command_or_its_executable(self):
        for prefix in ("physmod-au-editor.", "physmod-au-audio.", "physmod-wind-clap."):
            executable = f"/private/tmp/{prefix}abc123/probe"
            with self.subTest(prefix=prefix):
                self.assertTrue(verifier.temporary_probe(executable, prefix))
                self.assertTrue(verifier.temporary_probe([executable, "bundle", "--all"], prefix))
                for bad in (None, [], [None], [[executable]], [executable, 42],
                            ["/usr/bin/true", executable], [executable + "-old"],
                            ["/private/tmp/another-qa.abc123/probe"]):
                    self.assertFalse(verifier.temporary_probe(bad, prefix), bad)

    def test_recorded_au_and_clap_probe_commands_use_the_expected_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            helper = Path(directory) / "physical-studio-host-probe"
            helper.write_bytes(b"fixture")
            manifest = {"Contents/MacOS/BowedString": ["file", "checked"]}
            for kind, suffix, key, prefix, args in (
                ("AU", "component", "bowed-string-au-editor", "physmod-au-editor.", ["--catalog"]),
                ("CLAP", "clap", "native-clap-editor-BowedString", "physmod-wind-clap.", ["--bowed", "8"]),
            ):
                bundle = str(Path(directory) / f"BowedString.{suffix}")
                plugin = dict(format=kind, bundle=bundle, instrument="BowedString", bundle_manifest=manifest)
                command = [f"/tmp/{prefix}case/probe", bundle, *args]
                gate = dict(status="pass", exit_code=0, command=command, bundle_manifest=manifest)
                verifier.require_native_editors({key: gate}, [plugin], ())
                for broken in (["/usr/bin/true", *command[1:]], [command[0], "other", *args]):
                    with self.assertRaises(ValueError):
                        verifier.require_native_editors({key: dict(gate, command=broken)}, [plugin], ())
                if kind == "AU":
                    audio = ["/tmp/physmod-au-audio.case/probe", "--component", bundle]
                    key = "au-audio-BowedString"
                    verifier.require_runtime_probes({key: dict(gate, command=audio)}, [plugin], helper)
                    with self.assertRaises(ValueError):
                        verifier.require_runtime_probes({key: gate}, [plugin], helper)

    def test_existing_evidence_is_refused_before_signing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            report = root / "qa.json"
            report.write_text(json.dumps({"status": "pass", "build": str(root)}))
            evidence = root / "old-evidence"
            evidence.mkdir()
            argv = ["package", str(root), str(report), str(root / "out.pkg"),
                    "--sign-app", "APP", "--sign-installer", "INSTALL",
                    "--runtime-evidence", str(evidence), "--notarize"]
            with patch.object(sys, "argv", argv), patch.object(verifier, "build_signed_installer") as sign, \
                    patch.object(verifier, "notarize_and_staple_package") as submit:
                with self.assertRaises(FileExistsError) as exc:
                    verifier.main()
                self.assertIn(str(evidence), str(exc.exception))
                sign.assert_not_called()
                submit.assert_not_called()

    def test_runtime_receipt_counts_bundles_separately_from_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory)
            archive = evidence / "fixture"
            archive.write_bytes(b"fixture")
            names = (*verifier.INSTRUMENTS, "Trumpet", "Woodwind")
            apps = {name: evidence / f"{name}.app" for name in names}
            inventory = [dict(format=kind, instrument=name) for name in names
                         for kind in ("AU", "CLAP", "VST3")
                         if kind != "VST3" or name in verifier.INSTRUMENTS]
            plugins = {(row["format"], row["instrument"]): evidence / row["instrument"]
                       for row in inventory}

            def passed(name, *command):
                return dict(name=name, status="pass", exit_code=0, command=list(command))

            native = [passed(f"native-imported-editor-{name}") for name in apps]
            editors = [passed(verifier.editor_name("AU", name)) for name in names]
            audio = [passed(f"au-audio-{name}") for name in names]
            claps = [passed(verifier.editor_name("CLAP", name), "/tmp/physmod-wind-clap.abc/probe",
                            str(plugins["CLAP", name])) for name in verifier.NATIVE_CLAP_PROFILES]
            hosted = [passed(f"hosted-{kind}-{name}", str(evidence / "physical-studio-host-probe"),
                             str(path)) for (kind, name), path in plugins.items() if kind != "AU"]

            def check():
                return verifier.extracted_runtime_checks(evidence, evidence, apps, plugins,
                                                         editors, audio, apps, inventory, True)

            with patch.object(verifier.subprocess, "run"), \
                    patch.object(verifier, "imported_editor_gates", side_effect=lambda *a, **kw: native.copy()), \
                    patch.object(verifier, "native_clap_editor_gates", return_value=claps), \
                    patch.object(verifier, "hosted_plugin_gates", return_value=hosted):
                checks = check()
                with patch.dict(claps[0], command=["/usr/bin/true"]):
                    with self.assertRaisesRegex(ValueError, "CLAP editor probe"):
                        check()
            verifier.write_runtime_receipt(evidence, archive, checks, {}, {}, {},
                                           bundle_count=len(apps) + len(plugins))
            receipt = json.loads((evidence / "receipt.json").read_text())
            self.assertEqual(receipt["bundle_count"], 30)
            self.assertEqual(len(receipt["gates"]), 41)

    def test_recipe_always_defers_notarization(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "tools/scripts").mkdir(parents=True)
            (root / "tools/scripts/build_combined_installer.sh").write_text("#!/bin/sh\n")
            scratch = root / "scratch"
            scratch.mkdir()
            calls = []

            def run(command, **kwargs):
                calls.append(command)

            args = SimpleNamespace(sign_app="APP", sign_installer="INSTALL", notarize=True)
            with patch.dict("os.environ", {"PULP_REPO": str(root)}, clear=False), \
                    patch.object(verifier.subprocess, "run", side_effect=run):
                verifier.build_signed_installer(args, root, scratch, "1.0.5", [], [], {})

            recipe = calls[0]
            self.assertIn("--no-notarize", recipe)
            self.assertNotIn("--notarize", recipe)
            self.assertEqual(calls[1][:2], ["pkgutil", "--check-signature"])

    def test_notarization_helper_runs_ticket_staple_signature_and_gatekeeper(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            package = root / "PhysicalStudio.pkg"
            package.write_bytes(b"pkg")
            cli = root / "build/tools/cli/pulp-cpp"
            cli.parent.mkdir(parents=True)
            cli.write_bytes(b"#!/bin/sh\n")
            cli.chmod(0o755)
            calls = []

            def run(command, **kwargs):
                calls.append(command)

            with patch.dict("os.environ", {
                "PULP_REPO": str(root),
                "PULP_CPP": "",
            }, clear=False), patch.object(verifier.subprocess, "run", side_effect=run):
                verifier.notarize_and_staple_package(package)

            self.assertEqual([command[:3] for command in calls], [
                [str(cli.resolve()), "ship", "notarize"],
                ["xcrun", "stapler", "validate"],
                ["pkgutil", "--check-signature", str(package)],
                ["spctl", "--assess", "--type"],
            ])
            self.assertEqual(calls[0][-2:], ["--path", str(package)])

    def test_main_places_payload_gate_before_notarization_and_rechecks_after(self):
        source = inspect.getsource(verifier.main)
        first_payload = source.index("verify_extracted_package(")
        notarize = source.index("notarize_and_staple_package(package)")
        second_payload = source.index("verify_extracted_package(", notarize)
        self.assertLess(first_payload, notarize)
        self.assertLess(notarize, second_payload)

    def test_notarization_delegates_credentials_to_pulp_cli(self):
        source = inspect.getsource(verifier.notarize_and_staple_package)
        self.assertNotIn("PULP_NOTARY_KEY_ID", source)
        self.assertNotIn("PULP_NOTARY_ISSUER_ID", source)
        self.assertIn("ship', 'notarize', '--path'", source)

    def test_ambiguous_cli_failure_is_not_retried(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            package = root / "PhysicalStudio.pkg"
            package.write_bytes(b"pkg")
            cli = root / "build/tools/cli/pulp-cpp"
            cli.parent.mkdir(parents=True)
            cli.write_bytes(b"#!/bin/sh\n")
            cli.chmod(0o755)
            calls = []

            def run(command, **kwargs):
                calls.append(command)
                raise subprocess.TimeoutExpired(command, 1)

            with patch.dict("os.environ", {"PULP_REPO": str(root), "PULP_CPP": ""}, clear=False), \
                    patch.object(verifier.subprocess, "run", side_effect=run):
                with self.assertRaises(subprocess.TimeoutExpired):
                    verifier.notarize_and_staple_package(package)
            self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
