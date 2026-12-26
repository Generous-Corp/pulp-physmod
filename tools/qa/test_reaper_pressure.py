"""Regression tests for the first pressure edit in a private REAPER desktop."""
import base64
import hashlib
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
        self.record()

    def record(self, first=0.54600002288818, endpoint=0.54600002288818, **options):
        self.status.write_text(
            "fx_ident=com.pulp.bowed-string\ngestures=1\nfloating_at_open=true\n"
            "floating_at_check=true\npressure_before=0.2\n"
            f"first_drag={first}\npressure_after={endpoint}\n"
        )
        _write_project(self.saved, (1000, 625), 54.6, **options)

    def verify(self):
        return verify_pressure(self.directory, upward_pixels=108, backing_scale=2, project_sha256=self.sha)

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

    def test_visible_change_and_width_are_independent_checks(self):
        from PIL import Image

        image = Image.new("RGB", (2048, 1536), "white")
        image.paste("black", (0, 0, 2000, 1390))
        image.save(self.directory / "first.png")
        image.save(self.directory / "first-after.png")
        with self.assertRaisesRegex(ValueError, "no visible"):
            self.verify()
        image.paste("orange", (120, 1050, 140, 1070))
        image.save(self.directory / "first-after.png")
        self.assertEqual(self.verify()["changed_pixels"], 400)
        image.paste("black", (2000, 0, 2006, 1390))
        image.save(self.directory / "first-after.png")
        with self.assertRaisesRegex(ValueError, "width"):
            self.verify()


if __name__ == "__main__":
    unittest.main()
