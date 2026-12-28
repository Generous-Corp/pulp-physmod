#!/usr/bin/env python3
"""Compare held level and early release of float WAVs from the section renderers."""
import argparse
import array
import cmath
import hashlib
import json
import math
from pathlib import Path
import statistics
import struct
import sys


def load_stereo_float(path):
    wav = path.read_bytes()
    if wav[:4] != b"RIFF" or wav[8:12] != b"WAVE":
        raise ValueError(f"{path}: expected a RIFF/WAVE file")
    offset = 12
    sample_rate = 0
    samples = array.array("f")
    while offset + 8 <= len(wav):
        kind, size = struct.unpack_from("<4sI", wav, offset)
        offset += 8
        if offset + size > len(wav):
            raise ValueError(f"{path}: truncated WAV chunk")
        if kind == b"fmt ":
            encoding, channels, sample_rate, _, _, depth = struct.unpack_from("<HHIIHH", wav, offset)
            if (encoding, channels, depth) != (3, 2, 32) or sample_rate != 48000:
                raise ValueError(f"{path}: expected stereo float32 at 48 kHz")
        elif kind == b"data":
            samples.frombytes(wav[offset:offset + size])
            if sys.byteorder != "little":
                samples.byteswap()
        offset += size + (size % 2)
    if not sample_rate or len(samples) != 20 * sample_rate:
        raise ValueError(f"{path}: expected ten seconds of stereo audio")
    if any(not math.isfinite(sample) or abs(sample) >= 1.0 for sample in samples):
        raise ValueError(f"{path}: clipped or non-finite audio")
    return samples, sample_rate, hashlib.sha256(wav).hexdigest()


# Octave bands, from roughly the fundamental register to the upper harmonics.
BAND_EDGES_HZ = (0, 700, 1400, 2800, 5600, 11200, 24000)
FFT_SIZE = 4096


def fft(values):
    size = len(values)
    index = 0
    for i in range(1, size):
        bit = size >> 1
        while index & bit:
            index ^= bit
            bit >>= 1
        index ^= bit
        if i < index:
            values[i], values[index] = values[index], values[i]
    step = 2
    while step <= size:
        half = step // 2
        weights = [cmath.exp(-2j * math.pi * j / step) for j in range(half)]
        for base in range(0, size, step):
            for j, weight in enumerate(weights):
                left, right = base + j, base + j + half
                a, b = values[left], values[right] * weight
                values[left], values[right] = a + b, a - b
        step *= 2


def held_spectrum(samples, rate, delay):
    window = [0.5 - 0.5 * math.cos(math.tau * j / (FFT_SIZE - 1)) for j in range(FFT_SIZE)]
    power = [0.0] * (FFT_SIZE // 2 + 1)
    # Average stereo channel power to avoid cancelling opposite-phase partials.
    start = round(2.0 * rate) + delay
    end = round(4.5 * rate) + delay
    for offset in range(start, end - FFT_SIZE + 1, FFT_SIZE * 2):
        for channel in range(2):
            data = [samples[2 * (offset + j) + channel] * w for j, w in enumerate(window)]
            fft(data)
            for j in range(len(power)):
                power[j] += abs(data[j]) ** 2
    total = math.fsum(power)
    step_hz = rate / FFT_SIZE
    bands = []
    for low, high in zip(BAND_EDGES_HZ, BAND_EDGES_HZ[1:]):
        energy = math.fsum(power[math.ceil(low / step_hz):math.ceil(high / step_hz)])
        bands.append(10 * math.log10(max(energy / total, 1e-9)))
    return {"centroid_hz": step_hz * math.fsum(j * value for j, value in enumerate(power)) / total,
            "band_edges_hz": BAND_EDGES_HZ, "band_power_relative_db": bands}


def measure(path, delay, spectrum=False):
    samples, rate, digest = load_stereo_float(path)

    def window_db(start, end):
        block = samples[2 * (round(start * rate) + delay):2 * (round(end * rate) + delay)]
        power = math.fsum(sample * sample for sample in block) / len(block)
        if power <= 1e-12:
            raise ValueError(f"{path}: silent measurement window")
        return 10 * math.log10(power)

    held = window_db(2.0, 4.5)
    metrics = {"held_dbfs": held, "release_to_held_db": window_db(5.0, 5.55) - held,
               "peak": max(map(abs, samples)), "wav_sha256": digest}
    if spectrum:
        metrics["held_spectrum"] = held_spectrum(samples, rate, delay)
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-latency", required=True, type=int)
    parser.add_argument("--spectrum", action="store_true", help="include held spectral centroid and band power")
    parser.add_argument("--before", required=True, type=Path)
    parser.add_argument("--after", required=True, type=Path)
    parser.add_argument("reference", type=Path, nargs="+")
    args = parser.parse_args()
    if not 0 <= args.reference_latency < 48000:
        parser.error("--reference-latency must be between 0 and 47999 samples")
    references = [measure(path, args.reference_latency, args.spectrum) for path in args.reference]
    before = measure(args.before, 0, args.spectrum)
    after = measure(args.after, 0, args.spectrum)
    median = {key: statistics.median(reference[key] for reference in references)
              for key in ("held_dbfs", "release_to_held_db")}
    print(json.dumps({
        "held_window_seconds": [2.0, 4.5], "release_window_seconds": [5.0, 5.55],
        "reference_latency_frames": args.reference_latency, "references": references,
        "reference_median": median, "before": before, "after": after,
        "held_level_gap_before_db": abs(before["held_dbfs"] - median["held_dbfs"]),
        "held_level_gap_after_db": abs(after["held_dbfs"] - median["held_dbfs"]),
    }, indent=2))


if __name__ == "__main__":
    main()
