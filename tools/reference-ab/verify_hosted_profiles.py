#!/usr/bin/env python3
"""Verify that each expected CLAP descriptor can render a distinct note."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess

from validate_render import metrics


STRING_IDS = (
    "com.pulp.bowed-string",
    "com.pulp.bowed-string.violin",
    "com.pulp.bowed-string.viola",
    "com.pulp.bowed-string.double-bass",
    "com.pulp.bowed-string.cello-section",
    "com.pulp.bowed-string.violin-section",
    "com.pulp.bowed-string.viola-section",
    "com.pulp.bowed-string.double-bass-section",
)
BRASS_IDS = tuple(f"com.pulp.physmod.{name}" for name in (
    "trumpet", "c-trumpet", "piccolo-trumpet", "bb-flugelhorn", "eb-flugelhorn",
    "french-horn-f", "french-horn-bb", "euphonium", "eb-tuba", "bass-tuba",
    "alto-trombone", "tenor-trombone", "tenor-bass-trombone", "bass-trombone", "double-bass-trombone",
))
WOODWIND_NOTES = {
    f"com.pulp.physmod.{name}": note for name, note in (
        ("flute", 74), ("piccolo", 88), ("alto-flute", 69), ("bass-flute", 62),
        ("clarinet", 67), ("bass-clarinet", 53), ("soprano-sax", 72), ("alto-sax", 65),
        ("tenor-sax", 60), ("baritone-sax", 52), ("oboe", 74), ("english-horn", 67),
        ("bassoon", 50), ("contrabassoon", 38),
    )
}


def verify(pulp: Path, bundle: Path, expected_ids: tuple[str, ...], out: Path, notes=None):
    binary = bundle / "Contents" / "MacOS" / bundle.stem
    before = hashlib.sha256(binary.read_bytes()).hexdigest()
    rendered = {}
    for index, requested_id in enumerate(expected_ids, 1):
        note = notes[requested_id] if notes else 57
        options = ["--plugin", str(bundle), "--format", "clap", "--id", requested_id]
        inspection = subprocess.run(
            [str(pulp), "audio", "plugin-inspect", *options],
            check=True, capture_output=True, text=True, timeout=45,
        )
        metadata = json.loads(inspection.stdout)["plugin"]
        if metadata["unique_id"] != requested_id:
            raise ValueError(f"Requested {requested_id}, host selected {metadata['unique_id']}")
        wave_path = out / f"{bundle.stem}-{index}.wav"
        command = [
            str(pulp), "audio", "render", *options, "--out", str(wave_path),
            "--in-channels", "0", "--sample-rate", "48000", "--duration-ms", "1500",
            "--wav-format", "int16", "--midi", f"note:{note},100,0,48000",
        ]
        with wave_path.with_suffix(".log").open("w", encoding="utf-8") as log:
            subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=45)
        channels, rate, frames, peak, rms = metrics(wave_path)
        if (channels, rate, frames) != (2, 48000, 72000) or not 0.001 < peak < 0.999 or rms < 0.0001:
            raise ValueError(f"Invalid note render for {requested_id}: peak={peak}, RMS={rms}")
        rendered[requested_id] = {
            "name": metadata["name"], "midi_note": note, "peak": peak, "rms": rms, "wave": wave_path.name,
            "sha256": hashlib.sha256(wave_path.read_bytes()).hexdigest(),
        }
    if len({result["sha256"] for result in rendered.values()}) != len(expected_ids):
        raise ValueError(f"Two descriptors rendered identical audio in {bundle.name}")
    if hashlib.sha256(binary.read_bytes()).hexdigest() != before:
        raise ValueError(f"Plug-in binary changed during verification: {binary}")
    return {"binary": str(binary), "binary_sha256": before, "profiles": rendered}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pulp", type=Path)
    parser.add_argument("build", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--woodwind", action="store_true", help="also verify the Woodwind CLAP bundle")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    rendered = {}
    targets = [("BowedString", STRING_IDS, None), ("Trumpet", BRASS_IDS, None)]
    if args.woodwind:
        targets.append(("Woodwind", tuple(WOODWIND_NOTES), WOODWIND_NOTES))
    for plugin, identifiers, notes in targets:
        rendered[plugin] = verify(
            args.pulp.resolve(), args.build.resolve() / "CLAP" / f"{plugin}.clap",
            identifiers, args.output.resolve(), notes,
        )
        print(f"{plugin}: {len(identifiers)} exact descriptors rendered", flush=True)
    report = args.output / "hosted-profiles.json"
    report.write_text(json.dumps(rendered, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
