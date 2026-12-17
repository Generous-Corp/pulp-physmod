"""Regression checks for authored string geometry and packaged motion evidence."""
import tempfile
import unittest
from pathlib import Path

from capture_imported_editor import stage_cello_strings
from physical_studio_qa import STRING_PLATES, STRING_PROFILES, string_evidence


class CelloStringGeometryTests(unittest.TestCase):
    def test_staging_preserves_authored_horizontal_spans(self):
        heights = (179, 193, 207, 221)
        shadows = "".join(f'<line x1="152" y1="{y}" x2="590" y2="{y}" stroke-width="2"></line>'
                          for y in heights)
        tails = "".join(f'<line x1="590" y1="{y}" x2="652" y2="{y}"></line>' for y in heights)
        waveform = "vib(150, 588, y, A, i, now)"
        source = (f'<g filter="url(#blur1)" opacity=".5" stroke="#000">{shadows}</g>\n'
                  f'{tails}\n<polyline id="string-{{{{s.i}}}}"></polyline>\n'
                  f'const CELLO = {{ ys: {list(heights)}, notes: [57, 50, 43, 36] }};\n'
                  f'{waveform}')

        staged, geometry = stage_cello_strings(source)

        self.assertIn(waveform, staged)
        self.assertNotIn(shadows, staged)
        self.assertIn("filter:drop-shadow(", staged)
        self.assertEqual([(s["nutY"], s["bridgeY"]) for s in geometry["strings"]],
                         [(y, y) for y in heights])
        for y in heights:
            self.assertIn(f'<line x1="588" y1="{y}" x2="652" y2="{y}">', staged)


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
