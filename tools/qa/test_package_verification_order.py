"""Unit coverage for the signed-installer ordering and Apple acceptance gates."""
import inspect
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import package_verified_build as verifier


class SignedInstallerOrderTests(unittest.TestCase):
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
