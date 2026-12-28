#!/usr/bin/env python3
"""Fail-closed validation for the Physical Studio profile contract.

Profiles describe the UI/import boundary. They are intentionally separate from
DSP code. A profile may advertise only parameters that are explicitly bound to
the engine, and unavailable telemetry is represented as a status rather than a
fictional binding.
"""
from __future__ import annotations

import json
import pathlib
import sys

REQUIRED = {"schema", "meta", "params", "layout", "stage", "performance", "qualification"}
GROUPS = {"Expression", "Play Mode", "Excitation", "Timbre", "Pitch", "Resonator", "Body", "Mechanics", "Space", "Tuning", "Condition"}
STAGES = {"string.bowed", "string.plucked", "strings.piano", "modal.spectrum", "plate.circular", "membrane", "bore.wind"}


def fail(path: pathlib.Path, message: str) -> None:
    raise SystemExit(f"{path}: {message}")


def validate(path: pathlib.Path) -> None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(path, f"invalid JSON: {exc}")
    missing = REQUIRED - data.keys()
    if missing:
        fail(path, f"missing {sorted(missing)}")
    if data["schema"] != "pulp.physical.profile/1":
        fail(path, "unsupported schema")
    meta = data["meta"]
    for key in ("id", "name", "family", "engine", "license", "ui"):
        if not isinstance(meta.get(key), str) or not meta[key]:
            fail(path, f"meta.{key} must be non-empty")
    if meta["license"] != "MIT" or meta["ui"] != "physical-studio":
        fail(path, "profile must declare the Pulp UI contract and license")
    params = data["params"]
    if not isinstance(params, list) or not params:
        fail(path, "params must be a non-empty list")
    ids = [param.get("id") for param in params]
    hosts = [param.get("hostId") for param in params]
    if any(not isinstance(value, str) or not value for value in ids):
        fail(path, "every parameter needs an id")
    if len(ids) != len(set(ids)):
        fail(path, "duplicate parameter id")
    if any(not isinstance(value, int) or value < 0 for value in hosts):
        fail(path, "hostId must be a non-negative integer")
    if len(hosts) != len(set(hosts)):
        fail(path, "duplicate hostId")
    for param in params:
        if param.get("group") not in GROUPS:
            fail(path, f"invalid group on {param.get('id')!r}")
        if param.get("status") != "implemented" or not param.get("binding"):
            fail(path, f"parameter {param.get('id')!r} is not explicitly engine-bound")
        bounds = param.get("range")
        if not isinstance(bounds, dict) or not {"min", "max", "default", "unit"} <= bounds.keys():
            fail(path, f"parameter {param.get('id')!r} has incomplete range")
        if param.get("kind") not in {"continuous", "enum"}:
            fail(path, f"parameter {param.get('id')!r} has invalid kind")
    layout = data["layout"]
    controls = layout.get("controls")
    if not isinstance(controls, list) or not 1 <= len(controls) <= 5:
        fail(path, "Easy layout must expose one to five controls")
    if len(controls) != len(set(controls)) or not set(controls) <= set(ids):
        fail(path, "layout controls must be unique known parameter ids")
    style = layout.get("style")
    if style is not None and style not in ids:
        fail(path, "layout style must name a known parameter")
    stage = data["stage"]
    if stage.get("kind") not in STAGES:
        fail(path, f"invalid stage kind {stage.get('kind')!r}")
    if not isinstance(stage.get("gestures"), list):
        fail(path, "stage gestures must be a list")
    for key in ("telemetry", "bind"):
        value = stage.get(key)
        if not isinstance(value, dict) or value.get("status") not in {"unavailable", "implemented"}:
            fail(path, f"stage.{key} must declare an availability status")
    pedal = data["performance"].get("pedal")
    if not isinstance(pedal, dict) or pedal.get("status") not in {"unavailable", "implemented"}:
        fail(path, "performance.pedal must declare an availability status")
    if not isinstance(data["qualification"], list) or not data["qualification"]:
        fail(path, "qualification must be a non-empty list")


def main() -> int:
    root = pathlib.Path(sys.argv[1]) if len(sys.argv) == 2 else pathlib.Path(__file__).resolve().parent.parent / "profiles"
    paths = sorted(root.glob("*.json"))
    if not paths:
        print(f"no profile JSON files found in {root}", file=sys.stderr)
        return 2
    for path in paths:
        validate(path)
        print(f"PASS {path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
