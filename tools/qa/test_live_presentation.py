"""Exercise the live presentation gate without showing an editor."""
import csv
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import verify_bow_trace as verifier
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
            for held, command in ((True, "--trace-bow"), (False, "--trace-drag")):
                with self.assertRaises(TimeoutError):
                    replay(folder, receipt, None, folder / command, held, live=True)
                self.assertEqual(invoke.call_args.args[0][1], command)
                env = invoke.call_args.kwargs["env"]
                self.assertEqual(env["PULP_AUDIO_DEVICE"], "null")
                self.assertNotIn("PULP_HEADLESS", env)
                self.assertNotIn("PULP_TEST_OFFSCREEN", env)


class LiveDragTests(unittest.TestCase):
    def setUp(self):
        self.args = {"live": True, "continuouslyVisible": True, "presentations": 6}
        self.run = {"name": "drag", "ts": 0, "dur": 1610000, "args": self.args}
        self.pointer = [event("mouseDown", 1, 100, 60)]
        self.pointer.extend(event("mouseDragged", 1, 1000 + i * 16667, 1000) for i in range(96))
        self.pointer.append(event("mouseUp", 1, 1601000, 2000))
        self.events = [dict(name=r["name"], tid=1, ts=r["ts"] // 1000, dur=r["dur"] // 1000)
                       for r in self.pointer] + [self.run]
        self.pressure = "step,expected,actual\n"
        for i in range(1, 97):
            value = .55 + .015 * (24 - abs(i % 48 - 24))
            self.pressure += f"{i},{value:.3f},{value:.3f}\n"
        self.frames([400, 12000, 400000, 800000, 1200000, 1590000])

    def frames(self, times):
        self.args["presentations"] = len(times)
        self.clocks = [drawable(t - 100, t, t + 300) for t in reversed(times)]
        self.clocks.append(drawable(20000, 0, 22000))
        self.intervals = [event("presentationInterval", 3, a, b - a)
                          for a, b in zip(times, times[1:])]

    def rows(self):
        return [event("drag", 4, 0, self.run["dur"]), *self.pointer, *self.intervals]

    def measure(self):
        return measure_presentations(self.events, self.clocks, self.rows(), held=False)

    def test_press_move_and_display_are_different_clocks(self):
        timing = self.measure()
        self.assertEqual(timing["drag_count"], 96)
        self.assertEqual(timing["drag_count_by_third"], [32, 32, 32])
        self.assertEqual(timing["p95_dispatch_ms"], 1)
        self.assertEqual(timing["first_post_input_drawable_ms"], .3)
        self.assertEqual(timing["first_post_drag_drawable_ms"], 11)
        self.assertEqual(timing["held_presentations_by_third"], [3, 1, 2])
        self.assertEqual(timing["max_held_gap_ms"], 400)
        self.assertNotIn("first_non_silent_block_ms", timing)

    def test_rejects_wrong_input_track_timing_order_count_or_visibility(self):
        for item, field, value in [
            (self.pointer[1], "track_id", 3), (self.pointer[2], "ts", self.pointer[1]["ts"]),
            (self.pointer[-2], "ts", self.pointer[-1]["ts"] + 1), (self.pointer[5], "dur", 0),
            (self.events[2], "ts", self.events[2]["ts"] + 1), (self.intervals[-1], "dur", 4),
            (self.args, "continuouslyVisible", False), (self.args, "live", False),
            (self.args, "presentations", 1), (self.run, "name", "sustainedBow")
        ]:
            with self.subTest(field=field, value=value), patch.dict(item, {field: value}), self.assertRaises(ValueError):
                self.measure()
        self.pointer.pop(30)
        with self.assertRaisesRegex(ValueError, "Incomplete live"):
            self.measure()

    def test_early_display_bursts_or_stalls_do_not_pass(self):
        for times in ([400, 12000], [400, 1000000, 1200000, 1590000]):
            self.frames(times)
            with self.subTest(times=times), self.assertRaisesRegex(ValueError, "held drag"):
                self.measure()

    def test_an_input_burst_with_continuing_redraws_is_not_a_live_sweep(self):
        for i in range(1, 97):
            self.events[i]["ts"] = i * 2000
            self.pointer[i]["ts"] = i * 2000000
        with self.assertRaisesRegex(ValueError, "Missing pressure motion"):
            self.measure()

    def test_matching_raw_and_perfetto_cannot_hide_an_overlap_or_a_reordered_move(self):
        for i, timestamp in ((1, 120), (2, 900), (96, 1601100)):
            with self.subTest(step=i), patch.dict(self.events[i], ts=timestamp), \
                    patch.dict(self.pointer[i], ts=1000 * timestamp), self.assertRaisesRegex(ValueError, "order"):
                self.measure()

    def test_missing_display_times_are_distinct_from_inconsistent_records(self):
        for times in ([], [12000]):
            self.frames(times)
            with self.assertRaises(verifier.MissingMetalTimestamps):
                self.measure()
            self.args["presentations"] = len(times) + 1
            with self.assertRaises(ValueError) as ctx:
                self.measure()
            self.assertNotIsInstance(ctx.exception, verifier.MissingMetalTimestamps)

    def replay_drag(self, code):
        def csv_text(rows):
            stream = io.StringIO()
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
            return stream.getvalue()

        def invoke(command, **options):
            if command[1] == "query":
                options["stdout"].write(csv_text(self.rows()).encode())
                return subprocess.CompletedProcess(command, 0)
            self.assertEqual(command[1], "--trace-drag")
            self.assertEqual(options["env"]["PULP_AUDIO_DEVICE"], "null")
            output = command[2]
            (output / "drag.json").write_text(json.dumps(self.events))
            (output / "drawables.csv").write_text(csv_text(self.clocks))
            (output / "pressure.csv").write_text(self.pressure)
            return subprocess.CompletedProcess(command, code)

        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            receipt = folder / "qa.json"
            receipt.write_text("{}")
            with patch.object(verifier, "verified_bowedstring", return_value=(folder, {})), \
                    patch.object(verifier.subprocess, "run", side_effect=invoke):
                return replay(folder, receipt, "processor", folder / "live", False, live=True)

    def test_native_failure_never_passes_or_masks_missing_timestamp_reason(self):
        result = self.replay_drag(0)
        self.assertEqual(result["timing"]["drag_count"], 96)
        self.assertIn("pressure.csv", result["sha256"])
        with self.assertRaises(subprocess.CalledProcessError):
            self.replay_drag(1)
        self.frames([])
        with self.assertRaisesRegex(verifier.MissingMetalTimestamps, "drag"):
            self.replay_drag(1)
        with self.assertRaises(subprocess.CalledProcessError):
            self.replay_drag(-9)
        self.args["continuouslyVisible"] = False
        with self.assertRaisesRegex(ValueError, "continuously visible"):
            self.replay_drag(1)

    def test_invalid_pressure_takes_precedence_over_missing_timestamps(self):
        self.frames([])
        for row in ("", "2,0.565,0.565\n", "1,0.600,0.565\n", "1,0.565,nan\n"):
            with self.subTest(row=row), patch.object(self, "pressure", self.pressure.replace("1,0.565,0.565\n", row, 1)):
                with self.assertRaisesRegex(ValueError, "pressure|Pressure"):
                    self.replay_drag(1)


class LiveOptionsTests(unittest.TestCase):
    def run_cli(self, root, *flags, missing=(), mismatch=False):
        # Only the CLI joins the verified build, Vellum tracker and live cases.
        # All native execution, Git and Node processes are replaced here.
        app = root / "Contents"
        (app / "Resources").mkdir(parents=True)
        (app / "MacOS").mkdir()
        (app / "MacOS/BowedString").write_bytes(b"app")
        (app / "Resources/pulp-build-info.json").write_text(json.dumps({
            "product": {"source_git_sha": "product"}, "pulp_sdk": {"source_git_sha": "sdk"}}))
        (root / "qa.json").write_text(json.dumps({"build": str(root)}))
        (root / "CMakeCache.txt").write_text(f"Vellum_DIR:PATH={root}/sdk/lib/cmake/Vellum\n")
        (root / "metadata.json").write_text('{"source_commit":"vellum"}')
        (root / "web/session").mkdir(parents=True)
        (root / "web/session/gesture_tracker.js").write_bytes(b"tracker")
        (root / "processor").write_bytes(b"processor")
        calls = []

        def replay_fixture(app, receipt, processor, output, held, *, live=False):
            output.mkdir()
            calls.append((output.name, held, live))
            if output.name in missing:
                raise verifier.MissingMetalTimestamps("No display timestamps for " + output.name)
            digest = "different" if live and mismatch else "verified"
            return {"timing": {}, "sha256": {"pressure.csv": digest}}

        args = ["verify", str(root), str(root / "qa.json"), str(root / "processor"), str(root), str(root), *flags]
        with patch.object(verifier.sys, "argv", args), patch.object(verifier.sys, "stderr", io.StringIO()) as err, \
                patch.object(verifier.sys, "stdout", io.StringIO()), \
                patch.object(verifier, "verified_bowedstring", return_value=(root, {})), \
                patch.object(verifier, "git", side_effect=["vellum", ""]), \
                patch.object(verifier.subprocess, "check_output", return_value="{}"), \
                patch.object(verifier, "replay", side_effect=replay_fixture):
            status = verifier.main()
        return status, calls, err.getvalue()

    def test_explicit_live_drag_adds_only_the_requested_case(self):
        with tempfile.TemporaryDirectory() as root:
            status, calls, _ = self.run_cli(Path(root), "--live-drag")
            self.assertIsNone(status)
            self.assertEqual(calls, [("bow", True, False), ("knob", False, False), ("live-drag", False, True)])
            receipt = json.loads((Path(root) / "receipt.json").read_text())
            self.assertEqual(receipt["presentation"], "offscreen+live")
            self.assertIn("live_drag", receipt)
            self.assertNotIn("live_bow", receipt)

    def test_missing_times_collect_both_requested_cases_without_issuing_receipt(self):
        with tempfile.TemporaryDirectory() as root:
            status, calls, error = self.run_cli(Path(root), "--live-bow", "--live-drag",
                                                missing=("live-bow", "live-drag"))
            self.assertEqual(status, 3)
            self.assertEqual(calls[-2:], [("live-bow", True, True), ("live-drag", False, True)])
            self.assertIn("live-bow", error)
            self.assertIn("live-drag", error)
            self.assertFalse((Path(root) / "receipt.json").exists())

    def test_mismatched_pressure_sweep_never_gets_a_receipt(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(ValueError, "Live pressure"):
                self.run_cli(Path(root), "--live-drag", mismatch=True)
            self.assertFalse((Path(root) / "receipt.json").exists())


if __name__ == "__main__":
    unittest.main()
