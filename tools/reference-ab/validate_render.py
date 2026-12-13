#!/usr/bin/env python3
"""Fail-closed validation for a rendered private comparison pair."""
from __future__ import annotations
import math, pathlib, struct, sys, wave

def metrics(path: pathlib.Path):
    with wave.open(str(path), 'rb') as wav:
        channels, width, rate, frames = wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes()
        raw = wav.readframes(frames)
    if width != 2:
        raise ValueError(f"{path}: expected int16 WAV, got {width * 8}-bit")
    values = struct.unpack('<' + 'h' * (len(raw) // 2), raw)
    peak = max((abs(v) for v in values), default=0) / 32768.0
    rms = math.sqrt(sum(v * v for v in values) / max(len(values), 1)) / 32768.0
    return channels, rate, frames, peak, rms

def main() -> int:
    if len(sys.argv) != 3:
        print('usage: validate_render.py CANDIDATE.wav REFERENCE.wav', file=sys.stderr)
        return 2
    try:
        candidate = metrics(pathlib.Path(sys.argv[1]))
        reference = metrics(pathlib.Path(sys.argv[2]))
    except (OSError, EOFError, ValueError, wave.Error, struct.error) as exc:
        print(f'comparison render invalid: {exc}', file=sys.stderr)
        return 2
    if candidate[:3] != reference[:3]:
        print('comparison render shape mismatch', file=sys.stderr)
        return 1
    if not all(math.isfinite(x) for x in candidate[3:] + reference[3:]):
        print('comparison render contains non-finite metrics', file=sys.stderr)
        return 1
    if reference[4] <= 1.0e-7 or reference[3] <= 1.0e-7:
        print('reference render is silent: comparison remains unverified', file=sys.stderr)
        return 1
    if candidate[4] <= 1.0e-7 or candidate[3] <= 1.0e-7:
        print('candidate render is silent: comparison remains unverified', file=sys.stderr)
        return 1
    print(f'validated render pair: candidate_peak={candidate[3]:.6f} reference_peak={reference[3]:.6f}')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
