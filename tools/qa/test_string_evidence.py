"""Regression checks for missing picker resources and stale string frames."""
import tempfile
import unittest
from pathlib import Path

from physical_studio_qa import STRING_PLATES, STRING_PROFILES, string_evidence


class StringEvidenceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for plate in STRING_PLATES:
            stem = "physical-studio" + ("" if plate == "cello" else "-" + plate)
            for suffix in (".js", ".snapshot.json", ".js.images.json"):
                (self.root / (stem + suffix)).write_text("{}")
        for name in STRING_PROFILES:
            for state in ("rest", "vibrating", "released"):
                (self.root / f"switch-{name}-bow-{state}.png").write_bytes(
                    b"\x89PNG\r\n\x1a\n" + state.encode())

    def evidence(self):
        return string_evidence(self.root, self.root)

    def test_complete_run_binds_all_three_frames_for_eight_profiles(self):
        original = self.evidence()
        self.assertEqual(len(original), 24)
        with (self.root / "switch-cello-bow-rest.png").open("ab") as frame:
            frame.write(b"changed")
        self.assertNotEqual(self.evidence(), original)

    def test_missing_picker_sidecar(self):
        (self.root / "physical-studio-double-bass.snapshot.json").unlink()
        with self.assertRaisesRegex(ValueError, "Missing string resource"):
            self.evidence()

    def test_missing_or_repeated_motion(self):
        motion = self.root / "switch-viola-section-bow-vibrating.png"
        motion.unlink()
        with self.assertRaisesRegex(ValueError, "Missing string evidence"):
            self.evidence()
        for state in ("rest", "released"):
            motion.write_bytes((self.root / f"switch-viola-section-bow-{state}.png").read_bytes())
            with self.assertRaisesRegex(ValueError, "No distinct vibration"):
                self.evidence()


if __name__ == "__main__":
    unittest.main()
