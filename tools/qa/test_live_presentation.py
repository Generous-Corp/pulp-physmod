"""Exercise the live presentation gate without showing an editor."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from verify_bow_trace import measure_presentations, replay


def drawable(acquired, shown, callback):
    return {"acquired_us": acquired, "presented_us": shown, "callback_us": callback,
            "has_presented_time": int(shown != 0)}


def event(name, track, start, duration):
    return {"name": name, "track_id": track, "ts": 1000 * start,
            "dur": 1000 * duration, "overlaps": 0}


class PresentationTests(unittest.TestCase):
    def setUp(self):
        self.run_args = {"live": True, "continuouslyVisible": True, "presentations": 3}
        self.events = [{"name": "sustainedBow", "ts": 0, "dur": 70000, "args": self.run_args}]
        # Notifications can arrive out of order. Startup, drain and untimed
        # callbacks must never inflate the number of delivered frames.
        self.clocks = [drawable(-3000, -1000, 50), drawable(10, 0, 11000),
                       drawable(30000, 45000, 46000), drawable(5000, 11000, 12000),
                       drawable(18000, 27000, 63000), drawable(66000, 72000, 73000)]
        self.rows = [event("sustainedBow", 4, 0, 70000),
                     event("mouseDown", 1, 1001, 2000), event("mouseDragged", 1, 3002, 2000),
                     event("mouseUp", 1, 62000, 2000), event("bowInputToAudibleBlock", 2, 1000, 12345),
                     event("presentationInterval", 3, 11000, 16000),
                     event("presentationInterval", 3, 27000, 18000)]

    def test_intervals_come_from_the_display_clock(self):
        timing = measure_presentations(self.events, self.clocks, self.rows)
        self.assertEqual(timing["presentations"], 3)
        self.assertEqual(timing["first_non_silent_block_ms"], 12.345)
        self.assertEqual(timing["first_post_input_drawable_ms"], 10)
        self.assertEqual(timing["median_interval_ms"], 17)
        self.assertEqual(timing["p95_interval_ms"], 18)

    def test_callbacks_without_display_timestamps_are_not_frames(self):
        self.run_args["presentations"] = 0
        with self.assertRaisesRegex(ValueError, "Metal presentation"):
            measure_presentations(self.events, [drawable(863611, 0, 921262)] * 35, self.rows[:-2])

    def test_rejects_occlusion_inconsistent_counts_and_offscreen_runs(self):
        for key, value in (("live", False), ("continuouslyVisible", False), ("presentations", 2)):
            with self.subTest(key=key), patch.dict(self.run_args, {key: value}), self.assertRaises(ValueError):
                measure_presentations(self.events, self.clocks, self.rows)

    def test_rejects_invalid_clocks_or_mismatched_perfetto_evidence(self):
        for item, field, value in [
            (self.clocks[2], "callback_us", 42000), (self.clocks[2], "presented_us", 29000),
            (self.clocks[2], "has_presented_time", 0), (self.rows[-1], "dur", 17000000),
            (self.rows[-1], "ts", 27000001), (self.rows[3], "overlaps", 1),
            (self.rows[4], "track_id", 1), (self.rows[4], "dur", 0),
            (self.rows[4], "dur", 70000000), (self.rows[4], "ts", 1100000),
        ]:
            with self.subTest(field=field, value=value), patch.dict(item, {field: value}), self.assertRaises(ValueError):
                measure_presentations(self.events, self.clocks, self.rows)
        with self.assertRaisesRegex(ValueError, "Incomplete live"):
            measure_presentations(self.events, self.clocks, self.rows[:4] + self.rows[5:])

    @patch("verify_bow_trace.verified_bowedstring")
    @patch("verify_bow_trace.subprocess.run", side_effect=TimeoutError)
    def test_default_cannot_open_a_window_or_audio_device(self, invoke, verify):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            verify.return_value = (folder / "BowedString.app", {})
            receipt = folder / "verified.json"
            receipt.write_text("{}")
            for held, command in ((True, "--verify-sustained-bow"), (False, "--trace-drag-offscreen")):
                with self.assertRaises(TimeoutError):
                    replay(folder, receipt, None, folder / command, held)
                self.assertEqual(invoke.call_args.args[0][1], command)
                env = invoke.call_args.kwargs["env"]
                self.assertEqual(env["PULP_AUDIO_DEVICE"], "null")
                self.assertEqual(env["PULP_HEADLESS"], "1")
                self.assertEqual(env["PULP_TEST_OFFSCREEN"], "1")
            with self.assertRaises(TimeoutError):
                replay(folder, receipt, None, folder / "visible", True, live=True)
            self.assertEqual(invoke.call_args.args[0][1], "--trace-bow")
            self.assertEqual(invoke.call_args.kwargs["env"]["PULP_AUDIO_DEVICE"], "null")


if __name__ == "__main__":
    unittest.main()
