"""Verify that a BowedString replay is bound to the approved bundle bytes."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from physical_studio_qa import payload_manifest, preview_verified_bowedstring, replay_verified_bowedstring


class VerifiedBowedStringTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.app = self.root / "current" / "BowedString.app"
        self.binary = self.app / "Contents/MacOS/BowedString"
        self.binary.parent.mkdir(parents=True)
        self.binary.write_bytes(b"verified executable")
        self.expected = payload_manifest(self.app, omit_finder_metadata=True)
        self.receipt = self.root / "receipt.json"
        self.receipt.write_text(json.dumps({
            "schema_version": 1, "status": "pass", "gates": [{
                "name": "native-imported-editor-BowedString", "status": "pass",
                "bundle_manifest": self.expected,
            }],
        }))
        self.evidence = self.root / "evidence"

    @patch("physical_studio_qa.imported_editor_gates")
    def test_explicit_matching_bundle_reaches_verifier(self, verify):
        verify.return_value = [{"status": "pass"}]
        result = replay_verified_bowedstring(self.app, self.receipt, self.evidence)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(verify.call_args.kwargs["extracted_apps"], {"BowedString": self.app.resolve()})
        self.assertEqual(verify.call_args.kwargs["expected_manifests"], {"BowedString": self.expected})

    @patch("physical_studio_qa.imported_editor_gates")
    def test_same_named_old_bundle_is_refused_before_verifier(self, verify):
        old = self.root / "old" / "BowedString.app"
        binary = old / "Contents/MacOS/BowedString"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"older executable")
        with self.assertRaisesRegex(ValueError, "bundle differs"):
            replay_verified_bowedstring(old, self.receipt, self.evidence)
        verify.assert_not_called()

    @patch("physical_studio_qa.imported_editor_gates")
    def test_changed_resource_is_refused_before_verifier(self, verify):
        resources = self.app / "Contents/Resources"
        resources.mkdir()
        (resources / "physical-studio.js").write_text("changed")
        with self.assertRaisesRegex(ValueError, "bundle differs"):
            replay_verified_bowedstring(self.app, self.receipt, self.evidence)
        verify.assert_not_called()


    @patch("physical_studio_qa.subprocess.Popen")
    def test_preview_launches_resolved_binary_and_records_identity(self, launch):
        launch.return_value.pid = 42
        with patch.dict("os.environ", {"PULP_HEADLESS": "1", "PULP_TEST_OFFSCREEN": "1"}):
            result = preview_verified_bowedstring(self.app, self.receipt)
        self.assertEqual(launch.call_args.args, ([str(self.binary.resolve())],))
        self.assertNotIn("PULP_HEADLESS", launch.call_args.kwargs["env"])
        self.assertNotIn("PULP_TEST_OFFSCREEN", launch.call_args.kwargs["env"])
        self.assertEqual(result["pid"], 42)
        self.assertEqual(result["sha256"], self.expected["Contents/MacOS/BowedString"][1])

    @patch("physical_studio_qa.subprocess.Popen")
    def test_preview_refuses_changed_bundle_before_launch(self, launch):
        self.binary.write_bytes(b"older executable")
        with self.assertRaisesRegex(ValueError, "bundle differs"):
            preview_verified_bowedstring(self.app, self.receipt)
        launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
