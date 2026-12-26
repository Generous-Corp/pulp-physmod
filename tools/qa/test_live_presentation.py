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
        self.assertEqual(timing["held_presentations_by_third"], [1, 1, 1])
        self.assertEqual(timing["max_held_gap_ms"], 18)

    def test_two_early_presentations_cannot_certify_a_three_second_hold(self):
        self.run_args["presentations"] = 2
        self.events[0]["dur"] = 3000000
        self.rows[0] = event("sustainedBow", 4, 0, 3000000)
        self.rows[3] = event("mouseUp", 1, 2980000, 2000)
        early = [drawable(5000, 11000, 12000), drawable(18000, 27000, 63000)]
        untimed = [drawable(t, 0, t + 2000) for t in range(30000, 2990000, 30000)]
        for tail in ([], untimed):
            with self.subTest(callbacks=len(tail)), self.assertRaisesRegex(ValueError, "held bow"):
                measure_presentations(self.events, early + tail, self.rows[:-1])

    def test_each_third_needs_a_newly_acquired_drawable(self):
        # Keep every presentation timestamp and Perfetto interval intact.
        # A delayed pre-press drawable cannot supply the missing update.
        for shown in (11000, 27000, 45000):
            frame = next(row for row in self.clocks if row["presented_us"] == shown)
            with self.subTest(shown=shown), patch.dict(frame, acquired_us=500):
                with self.assertRaisesRegex(ValueError, "held bow"):
                    measure_presentations(self.events, self.clocks, self.rows)

    def test_coverage_uses_the_press_and_release_with_inclusive_endpoints(self):
        self.rows[1] = event("mouseDown", 1, 1000, 2000)
        self.rows[3] = event("mouseUp", 1, 61000, 2000)
        clocks = [drawable(1000, 1000, 1200), drawable(20000, 21000, 25000),
                  drawable(35000, 41000, 42000), drawable(60000, 61000, 65000)]
        self.run_args["presentations"] = 4
        rows = self.rows[:-2] + [event("presentationInterval", 3, t, 20000)
                                 for t in (1000, 21000, 41000)]
        timing = measure_presentations(self.events, clocks, rows)
        self.assertEqual(timing["held_presentations_by_third"], [1, 1, 2])
        self.assertEqual(timing["max_held_gap_ms"], 20)

    def test_max_gap_includes_both_ends_of_the_hold(self):
        self.rows[3] = event("mouseUp", 1, 65000, 2000)
        timing = measure_presentations(self.events, self.clocks, self.rows)
        self.assertEqual(timing["max_held_gap_ms"], 20)
        self.rows[3] = event("mouseUp", 1, 61000, 2000)
        self.clocks[3] = drawable(5000, 21000, 22000)
        self.rows[-2] = event("presentationInterval", 3, 21000, 6000)
        timing = measure_presentations(self.events, self.clocks, self.rows)
        self.assertEqual(timing["max_held_gap_ms"], 19.999)

    def test_coverage_cannot_hide_a_long_stall_across_two_thirds(self):
        # All three thirds have a frame, but there is a 24 ms hole in a
        # 61 ms hold. Untimed callbacks cannot fill it.
        self.clocks[4] = drawable(18000, 35000, 63000)
        self.clocks.append(drawable(23000, 0, 24000))
        self.rows[-2:] = [event("presentationInterval", 3, 11000, 24000),
                          event("presentationInterval", 3, 35000, 10000)]
        with self.assertRaisesRegex(ValueError, "gap"):
            measure_presentations(self.events, self.clocks, self.rows)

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
