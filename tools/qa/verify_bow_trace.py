#!/usr/bin/env python3
"""Measure a verified bundle silently. Only --live-bow opens a window."""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import subprocess

from physical_studio_qa import verified_bowedstring
from studio_imports import git

SQL = """
WITH ordered AS (
 SELECT name,track_id,ts,dur,
        max(ts+dur) OVER (PARTITION BY track_id ORDER BY ts, id
                          ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS prior_end
 FROM slice
)
SELECT name,track_id,ts,dur,ifnull(prior_end>ts,0) AS overlaps
FROM ordered ORDER BY ts,track_id;
"""


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def group_slices(rows):
    groups = {}
    for row in rows:
        if int(row["overlaps"]) or int(row["dur"]) < 0:
            raise ValueError("Overlapping or unfinished trace slices")
        groups.setdefault(row["name"], []).append(row)
    return groups


def measure(rows, held):
    groups = group_slices(rows)
    counts = {"mouseDown": 1, "mouseUp": 1, "mouseDragged": 1 if held else 96}
    if held:
        counts.update(sustainedBow=1, sustainedBowCapture=15,
                      bowInputToAudibleBlock=1, bowInputToChangedPng=1)
    else:
        counts["drag"] = 1
    if {name: len(group) for name, group in groups.items()} != counts:
        raise ValueError("Unexpected input, audio or frame slices")
    if held:
        audio, frame = [groups[name][0] for name in ("bowInputToAudibleBlock", "bowInputToChangedPng")]
        if (audio["track_id"] == frame["track_id"] or audio["ts"] != frame["ts"]
                or min(int(audio["dur"]), int(frame["dur"])) <= 0):
            raise ValueError("Audio and frame completions must be timed from the same input")
        return {"first_non_silent_block_ms": int(audio["dur"]) / 1e6,
                "first_changed_offscreen_png_ms": int(frame["dur"]) / 1e6}
    drag = sorted(int(item["dur"]) / 1e6 for item in groups["mouseDragged"])
    return {"drag_count": len(drag), "median_dispatch_ms": statistics.median(drag),
            "p95_dispatch_ms": drag[math.ceil(0.95 * len(drag)) - 1], "max_dispatch_ms": max(drag)}


def measure_presentations(events, drawables, perfetto):
    """Cross-check the editor layer's drawable clocks against the imported slices."""
    runs = [event for event in events if event["name"] == "sustainedBow"]
    if len(runs) != 1:
        raise ValueError("Expected one sustained bow")
    run, = runs
    args = run["args"]
    if (args["live"] is not True or args["continuouslyVisible"] is not True
            or run["ts"] != 0 or run["dur"] <= 0):
        raise ValueError("A continuously visible live bow is required")

    frames = []
    for row in drawables:
        acquired, displayed, callback, valid = (int(row[field]) for field in
            ("acquired_us", "presented_us", "callback_us", "has_presented_time"))
        if valid not in (0, 1) or (not valid and displayed != 0) or callback < acquired:
            raise ValueError("Inconsistent drawable clock record")
        # Some virtual GPUs deliver callbacks without a display timestamp.
        # Startup and drain callbacks are outside the instrument's timed run.
        if valid and 0 <= acquired <= displayed <= min(callback, run["dur"]):
            frames.append((displayed, acquired))
    frames.sort()
    if (len(frames) < 2 or len(frames) != args["presentations"]
            or any(a[0] >= b[0] for a, b in zip(frames, frames[1:]))):
        raise ValueError("Missing or inconsistent Metal presentation timestamps")

    groups = group_slices(perfetto)
    counts = {"sustainedBow": 1, "mouseDown": 1, "mouseDragged": 1, "mouseUp": 1,
              "bowInputToAudibleBlock": 1, "presentationInterval": len(frames) - 1}
    if {name: len(rows) for name, rows in groups.items()} != counts:
        raise ValueError("Incomplete live bow, audio or presentation slices")
    # The standalone writes microseconds. Perfetto imports nanoseconds.
    def interval(row):
        return int(row["ts"]), int(row["dur"])

    expected = [(a[0] * 1000, (b[0] - a[0]) * 1000) for a, b in zip(frames, frames[1:])]
    if (interval(groups["sustainedBow"][0]) != (0, run["dur"] * 1000)
            or list(map(interval, groups["presentationInterval"])) != expected):
        raise ValueError("Perfetto disagrees with raw Metal presentation times")
    down, move, up, audio = [groups[name][0] for name in
                            ("mouseDown", "mouseDragged", "mouseUp", "bowInputToAudibleBlock")]
    start, duration = interval(audio)
    press, drag, release = (int(item["ts"]) for item in (down, move, up))
    if (not 0 <= start <= press <= drag <= release <= run["dur"] * 1000
            or not press < start + duration <= release
            or audio["track_id"] == down["track_id"]):
        raise ValueError("Expected an audible block from the held input")
    held = [shown * 1000 for shown, acquired in frames
            if acquired * 1000 >= press and shown * 1000 <= release]
    if not held:
        raise ValueError("No newly acquired drawable reached the display during the bow")
    # Require actual display timestamps throughout the press, even if callbacks
    # continue arriving after the last successful presentation. Count a frame
    # exactly at release in the final third. Keep all boundaries in nanoseconds.
    thirds = [0, 0, 0]
    for shown in held:
        thirds[min(2, 3 * (shown - press) // (release - press))] += 1
    if not all(thirds):
        raise ValueError(f"Missing presentations during the held bow (by third: {thirds})")
    # A stall spanning a boundary can leave a frame in both adjacent thirds.
    boundaries = [press, *held, release]
    max_gap = max(b - a for a, b in zip(boundaries, boundaries[1:]))
    if 3 * max_gap > release - press:
        raise ValueError(f"Display gap exceeds one third of the held bow ({max_gap / 1e6} ms)")
    intervals = sorted(dur / 1e6 for _, dur in expected)
    return {"first_non_silent_block_ms": duration / 1e6,
            "first_post_input_drawable_ms": (held[0] - start) / 1e6,
            "held_presentations_by_third": thirds, "max_held_gap_ms": max_gap / 1e6,
            "presentations": len(frames), "continuously_visible": True,
            "median_interval_ms": statistics.median(intervals),
            "p95_interval_ms": intervals[math.ceil(0.95 * len(intervals)) - 1],
            "max_interval_ms": max(intervals)}


def replay(app, receipt, processor, output, held, *, live=False):
    if live and not held:
        raise ValueError("The live run measures a sustained bow")
    receipt_hash = sha(receipt)
    app, manifest = verified_bowedstring(app, receipt)
    command = "--verify-sustained-bow" if held else "--trace-drag-offscreen"
    if live:
        command = "--trace-bow"
    output.mkdir(parents=True, exist_ok=False)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DYLD_", "PULP_"))}
    env["PULP_AUDIO_DEVICE"] = "null"
    if not live:
        env.update(PULP_HEADLESS="1", PULP_TEST_OFFSCREEN="1")
    with (output / "replay.log").open("wb") as log:
        subprocess.run([app / "Contents/MacOS/BowedString", command, output],
                       cwd="/", stdout=log, stderr=subprocess.STDOUT, env=env, timeout=150, check=True)
    if sha(receipt) != receipt_hash or verified_bowedstring(app, receipt)[1] != manifest:
        raise ValueError("Instrument changed during replay")
    trace = output / "drag.json"
    data = json.loads(trace.read_text())
    runs = [e["args"] for e in data if e["name"] in ("drag", "sustainedBow")]
    if not live and (len(runs) != 1 or runs[0]["live"] is not False or runs[0]["presentations"] != 0):
        raise ValueError("Expected an off-screen trace")
    csv_path = output / "perfetto.csv"
    with csv_path.open("wb") as stream, (output / "perfetto.log").open("wb") as log:
        # Recent Perfetto releases otherwise choose Markdown for agent shells.
        subprocess.run([processor, "query", "--format", "csv", trace, SQL], stdout=stream, stderr=log, check=True, timeout=45)
    with csv_path.open() as stream:
        if live:
            with (output / "drawables.csv").open() as clocks:
                results = measure_presentations(data, csv.DictReader(clocks), csv.DictReader(stream))
        else:
            results = measure(csv.DictReader(stream), held)
    if held and not live:
        frames = [sha(output / f"hold-{i}.png") for i in range(12)]
        if (len(set(frames)) < 6 or not any(d != sha(output / "before-bow.png") for d in frames)
                or sha(output / "released.png") != sha(output / "settled.png")):
            raise ValueError("Inactive or stuck bow animation")
        results["distinct_held_frames"] = len(set(frames))
    elif not held:
        with (output / "pressure.csv").open() as stream:
            values = list(csv.DictReader(stream))
        for i, item in enumerate(values, 1):
            expected = 0.55 + (24 - abs(i % 48 - 24)) * 0.015
            if (int(item["step"]) != i or not abs(float(item["actual"]) - expected) < 1e-4):
                raise ValueError("Pressure did not track the knob")
        if len(values) != 96:
            raise ValueError("Incomplete pressure sweep")
    return {"timing": results, "sha256": {p.name: sha(p) for p in sorted(output.iterdir()) if p.is_file()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("app", "qa_receipt", "trace_processor_shell", "vellum", "output"):
        parser.add_argument(field, type=lambda x: Path(x).resolve())
    parser.add_argument("--live-bow", action="store_true",
                        help="Also show one silent sustained bow on a dedicated unlocked display")
    args = parser.parse_args()
    if (args.output / "receipt.json").exists():
        raise ValueError("Use a fresh evidence directory")
    app, manifest = verified_bowedstring(args.app, args.qa_receipt)
    info = json.loads((app / "Contents/Resources/pulp-build-info.json").read_text())
    result = {"source": info["product"]["source_git_sha"], "sdk": info["pulp_sdk"]["source_git_sha"],
              "device": "null", "presentation": "offscreen",
              "app_sha256": sha(app / "Contents/MacOS/BowedString"), "qa_sha256": sha(args.qa_receipt),
              "perfetto_sha256": sha(args.trace_processor_shell)}
    for name in ("bow", "knob"):
        result[name] = replay(app, args.qa_receipt, args.trace_processor_shell, args.output / name, name == "bow")
    build = Path(json.loads(args.qa_receipt.read_text())["build"])
    cache = {line.partition(":")[0]: line.partition("=")[2]
             for line in (build / "CMakeCache.txt").read_text().splitlines()
             if "=" in line and not line.startswith(("#", "//"))}
    metadata = Path(cache["Vellum_DIR"]).resolve().parents[3] / "metadata.json"
    head = git(args.vellum, "rev-parse", "HEAD")
    tracker = args.vellum / "web/session/gesture_tracker.js"
    if (head != json.loads(metadata.read_text())["source_commit"]
            or git(args.vellum, "status", "--porcelain", "--", "web/session/gesture_tracker.js")):
        raise ValueError("Use the clean Vellum gesture tracker matching the runtime")
    reference = Path(__file__).with_name("verify_gesture_reference.mjs")
    checks = subprocess.check_output(["node", reference, tracker,
                                      args.output / "knob/pressure.csv", args.qa_receipt],
                                     text=True, timeout=30)
    result["gesture_reference"] = {**json.loads(checks), "vellum": head,
                                   "tracker_sha256": sha(tracker), "scenario_sha256": sha(reference)}
    if args.live_bow:
        result["live_bow"] = replay(app, args.qa_receipt, args.trace_processor_shell,
                                    args.output / "live-bow", True, live=True)
        result["presentation"] = "offscreen+live"
    if (sha(args.qa_receipt) != result["qa_sha256"]
            or verified_bowedstring(app, args.qa_receipt)[1] != manifest
            or sha(args.trace_processor_shell) != result["perfetto_sha256"]):
        raise ValueError("QA receipt, app or Perfetto changed during replay")
    (args.output / "receipt.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: result[k]["timing"] for k in ("bow", "knob", "live_bow") if k in result}, indent=2))


if __name__ == "__main__":
    main()
