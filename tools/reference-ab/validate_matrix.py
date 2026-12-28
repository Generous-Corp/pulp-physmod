#!/usr/bin/env python3
"""Validate a private physical-model A/B matrix without exposing reference names."""
from __future__ import annotations
import json, os, pathlib, sys

REQUIRED = {"schema_version", "stimulus", "formats", "sample_rates", "block_sizes", "pairs"}

def expand(value: str) -> pathlib.Path:
    return pathlib.Path(os.path.expandvars(value)).expanduser()

def main() -> int:
    if len(sys.argv) != 2:
        print("usage: validate_matrix.py MATRIX.json", file=sys.stderr)
        return 2
    path = pathlib.Path(sys.argv[1])
    try:
        data = json.loads(path.read_text())
    except Exception as exc:
        print(f"invalid matrix: {exc}", file=sys.stderr)
        return 2
    missing = REQUIRED - data.keys()
    if missing:
        print(f"missing keys: {', '.join(sorted(missing))}", file=sys.stderr)
        return 2
    if data["schema_version"] != 1 or not data["pairs"]:
        print("schema_version must be 1 and pairs must be non-empty", file=sys.stderr)
        return 2
    failed = False
    for pair in data["pairs"]:
        for key in ("instrument_id", "candidate_plugin", "reference_plugin"):
            if not pair.get(key):
                print(f"pair missing {key}", file=sys.stderr)
                failed = True
        for key in ("candidate_plugin", "reference_plugin"):
            raw = os.path.expandvars(pair.get(key, ""))
            if "$" in raw:
                print(f"{pair.get('instrument_id', '?')}: unresolved variable in {key}", file=sys.stderr)
                failed = True
            elif not expand(raw).exists():
                print(f"{pair.get('instrument_id', '?')}: missing {key} {raw}", file=sys.stderr)
                failed = True
    if failed:
        return 1
    print(f"validated {len(data['pairs'])} private comparison pair(s)")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
