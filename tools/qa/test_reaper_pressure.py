"""Regression tests for the first pressure edit in a private REAPER desktop."""
import base64
import hashlib
import math
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

from verify_reaper_pressure import _project, expected_pressure, verify_pressure


def _checked(tag, payload, corrupt=False):
    data = tag + struct.pack("<I", 1) + payload
    return data + struct.pack("<I", zlib.crc32(data) ^ int(corrupt))


def _write_project(path, size, pressure, *, neighbor=44, ui=b"Cello", bad_crc=None):
    data = struct.pack("<IIfIf", 2, 4, pressure, 5, neighbor)
    params = _checked(b"PULP", data, bad_crc == "params")
    state = struct.pack("<II", len(params), len(ui)) + params + ui
    envelope = _checked(b"PLST", state, bad_crc == "state")
    path.write_text(
        '<CLAP "CLAPi: Cello (Pulp)" com.pulp.bowed-string ""\n'
        f'  CFG 4 {size[0]} {size[1]} ""\n  <STATE\n'
        f'    {base64.b64encode(envelope).decode()}\n  >\n>\n', encoding="utf-8"
    )


class PressureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.frozen = self.directory / "guest-bowed-a3.rpp"
        self.saved = self.directory / "post-gesture.rpp"
        _write_project(self.frozen, (0, 0), 20)
        self.sha = hashlib.sha256(self.frozen.read_bytes()).hexdigest()
        self.status = self.directory / "guest-editor-status.txt"
        (self.directory / "drag-release.txt").write_text("released\n")
        self.reference = self.directory / "reference.png"
        self.desktop(.2).save(self.reference)
        self.reference_hash = hashlib.sha256(self.reference.read_bytes()).hexdigest()
        self.record()

    def record(self, first=0.54600002288818, endpoint=0.54600002288818, **options):
        self.status.write_text(
            "fx_ident=com.pulp.bowed-string\ngestures=1\nfloating_at_open=true\n"
            "floating_at_check=true\npressure_before=0.2\n"
            f"first_drag={first}\npressure_after={endpoint}\n"
        )
        _write_project(self.saved, (1000, 625), 54.6, **options)

    def verify(self):
        return verify_pressure(self.directory, upward_pixels=108, backing_scale=2, project_sha256=self.sha,
                               reference_path=self.reference, reference_sha256=self.reference_hash)

    def test_rounding_depends_on_actual_fitted_viewport(self):
        self.assertEqual(expected_pressure((1003, 627), 108, 2), 0.545)
        self.assertEqual(expected_pressure((1000, 625), 108, 2), 0.546)
        self.assertEqual(expected_pressure((1003, 625), 108, 2), 0.546)
        for args in (((0, 0), 108, 2), ((1000, 625), 0, 2), ((1000, 625), 300, 2)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                expected_pressure(*args)

    def test_old_literal_lost_press_and_one_step_errors_fail(self):
        for first, endpoint in [(0.545, 0.545), (0.2, 0.546), (0.546, 0.547)]:
            self.record(first, endpoint)
            with self.subTest(first=first, endpoint=endpoint), self.assertRaisesRegex(ValueError, "expected"):
                self.verify()
        self.record()
        _write_project(self.saved, (1000, 625), 54.5)
        with self.assertRaisesRegex(ValueError, "saved endpoint"):
            self.verify()

    def test_both_checksums_are_required(self):
        for which in ("params", "state"):
            self.record(bad_crc=which)
            with self.subTest(which=which), self.assertRaisesRegex(ValueError, "checksum"):
                _project(self.saved)

    def test_project_profile_and_neighbor_are_bound(self):
        for changed in ({"neighbor": 44.1}, {"ui": b"Violin"}):
            self.record(**changed)
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, "unrelated"):
                self.verify()
        _write_project(self.frozen, (0, 0), 20, neighbor=43)
        with self.assertRaisesRegex(ValueError, "frozen reference"):
            self.verify()

    def test_repeated_gesture_or_duplicate_status_fails(self):
        replay = self.directory / "second-release.txt"
        replay.touch()
        with self.assertRaisesRegex(ValueError, "extra gesture"):
            self.verify()
        replay.unlink()
        self.status.write_text(self.status.read_text() + "first_drag=0.546\n")
        with self.assertRaisesRegex(ValueError, "duplicate status"):
            self.verify()

    def desktop(self, pressure=None):
        from PIL import Image, ImageDraw
        image = Image.new("RGB", (2048, 1536), "white")
        image.paste("black", (0, 0, 2000, 1390))
        if pressure is not None:
            angle = math.radians((pressure - .5) * 270)
            line = [(round(139 + r * math.sin(angle)), round(1055 - r * math.cos(angle)))
                    for r in (6, 19)]
            ImageDraw.Draw(image).line(line, "white", width=4)
        return image

    def test_waits_for_two_ready_frames_without_sending_an_edit(self):
        from verify_reaper_pressure import wait_for_pressure_canvas
        blank = self.desktop()
        painted = self.desktop(.2)
        white = self.desktop()
        white.paste("white", (0, 0, 2048, 1536))
        frames = iter([white, painted, blank, self.desktop(.55), painted, painted])
        self.assertIs(wait_for_pressure_canvas(lambda: next(frames), width_px=2000,
                                              reference=painted, interval=0), painted)
        self.assertIsNone(next(frames, None))
        with self.assertRaises(TimeoutError):
            wait_for_pressure_canvas(lambda: blank, width_px=2000, reference=painted, timeout=.01, interval=.002)

    def test_host_sheet_can_hide_the_art_but_leave_needle_and_right_edge_intact(self):
        from verify_reaper_pressure import wait_for_pressure_canvas
        clear = self.desktop(.2)
        dialog = clear.copy()
        dialog.paste("#e5e5e5", (100, 202, 1125, 1016))
        frames = iter([clear, dialog, dialog, clear, clear])
        self.assertIs(wait_for_pressure_canvas(lambda: next(frames), width_px=2000,
                                              reference=clear, interval=0), clear)
        self.assertIsNone(next(frames, None))
        dialog.save(self.directory / "first.png")
        self.desktop(.546).save(self.directory / "first-after.png")
        with self.assertRaisesRegex(ValueError, "obscured"):
            self.verify()

    def test_covering_other_controls_or_keys_after_drag_fails(self):
        self.desktop(.2).save(self.directory / "first.png")
        for area in [(525, 1010, 620, 1120), (1250, 1215, 1500, 1355), (70, 185, 240, 235)]:
            image = self.desktop(.546)
            image.paste("gray", area)
            image.save(self.directory / "first-after.png")
            with self.subTest(area=area), self.assertRaisesRegex(ValueError, "obscured"):
                self.verify()

    def test_reference_must_match_its_independent_digest(self):
        self.reference.write_bytes(b"different")
        with self.assertRaisesRegex(ValueError, "reference"):
            self.verify()

    def test_readout_or_background_change_cannot_substitute_for_a_turn(self):
        self.desktop(.2).save(self.directory / "first.png")
        for value in (.2, .36, None):
            image = self.desktop(value)
            image.paste("orange", (120, 1120, 150, 1140))
            image.save(self.directory / "first-after.png")
            with self.subTest(pressure=value), self.assertRaisesRegex(ValueError, "needle"):
                self.verify()

    def test_visible_change_and_width_are_independent_checks(self):
        image = self.desktop(.2)
        image.save(self.directory / "first.png")
        image.save(self.directory / "first-after.png")
        with self.assertRaisesRegex(ValueError, "no visible"):
            self.verify()
        image = self.desktop(.546)
        image.paste("orange", (120, 1120, 140, 1140))
        image.save(self.directory / "first-after.png")
        self.assertGreater(self.verify()["changed_pixels"], 100)
        image.paste("black", (2000, 0, 2006, 1390))
        image.save(self.directory / "first-after.png")
        with self.assertRaisesRegex(ValueError, "width"):
            self.verify()


if __name__ == "__main__":
    unittest.main()
