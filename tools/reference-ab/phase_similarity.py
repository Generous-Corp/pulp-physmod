"""Compare synchronous attack, sustain and release using ViSQOL's NSIM kernel."""
import argparse
from hashlib import sha256
from importlib.metadata import version
import json
from math import isfinite
from pathlib import Path

import numpy as np
from visqol.analysis_window import AnalysisWindow
from visqol.audio_utils import AudioSignal
from visqol.gammatone import GammatoneSpectrogramBuilder, prepare_spectrograms_for_comparison
from visqol.nsim import measure_patch_similarity

from listen_character_matrix import read_aligned_take, sustain_rms

RATE = 48000
# Only frames entirely inside a phase are included. End before any latency padding.
PHASES = {'attack': (0, .28), 'sustain': (.50, 1.40), 'release': (1.50, 2.40)}


def features(path, latency, builder, window, hold_frames=72000):
    x = read_aligned_take(path, latency, hold_frames).mean(axis=1)
    level = sustain_rms(x, path)
    spec = builder.build(AudioSignal(x * (.04 / level), RATE), window)
    return spec, sha256(path.read_bytes()).hexdigest()


def phase_frames(spec, window, phases=None):
    starts = np.arange(spec.data.shape[1]) * int(window.size * window.overlap)
    return {name: (starts >= round(start * RATE)) & (starts + window.size <= round(end * RATE))
            for name, (start, end) in (PHASES if phases is None else phases).items()}


def compare(left, right, frames):
    a, b = prepare_spectrograms_for_comparison(left, right)
    result = {}
    for phase, mask in frames.items():
        patch = measure_patch_similarity(a[:, mask].copy(), b[:, mask].copy())
        # Keep direction separate from similarity. Compare mean band power
        # after matching the held level, before application of the noise floor.
        levels = [10 * np.log10(np.maximum(1e-14, np.mean(spec.data[:, mask] ** 2, axis=1)))
                  for spec in (left, right)]
        result[phase] = dict(similarity=float(patch.similarity),
                             bands=patch.freq_band_means.tolist(),
                             delta_db=(levels[1] - levels[0]).tolist())
    return result


def summarize(matches, repeat, centers):
    summary = {}
    for phase in matches[0]:
        def values(group, key):
            return np.asarray([match[phase][key] for match in group])

        candidate_bands = values(matches, 'bands').mean(axis=0)
        gaps = values(repeat, 'bands').mean(axis=0) - candidate_bands if repeat else None
        directions = np.median(values(matches, 'delta_db'), axis=0)
        summary[phase] = {
            'reference_repeat_mean': float(values(repeat, 'similarity').mean()) if repeat else None,
            'candidate_mean': float(values(matches, 'similarity').mean()),
            'largest_gaps': None if gaps is None else [
                dict(center_hz=float(centers[i]), gap=float(gaps[i]), median_delta_db=float(directions[i]))
                for i in np.argsort(-gaps)[:3] if gaps[i] > 0
            ],
        }
    return summary


def analyze(row, base, hold_frames=72000, phases=None):
    window = AnalysisWindow(RATE, .25)
    builder = GammatoneSpectrogramBuilder(32, 50.)
    paths = [(base / p).resolve() for p in row['reference']]
    if not paths or len(set(paths)) != len(paths) or not row['candidates']:
        raise ValueError('Expected distinct reference paths and at least one candidate')
    references = {}
    hashes = []
    for path in paths:
        reference, digest = features(path, row.get('reference_latency', 0), builder, window, hold_frames)
        hashes.append(digest)
        references.setdefault(digest, reference)
    refs = list(references.values())
    frames = phase_frames(refs[0], window, phases)
    repeat = [compare(a, b, frames) for i, a in enumerate(refs) for b in refs[i+1:]]
    results = {}
    for label, path in row['candidates'].items():
        take, digest = features(base / path, row.get('candidate_latency', {}).get(label, 0), builder, window, hold_frames)
        matches = [compare(ref, take, frames) for ref in refs]
        results[label] = dict(sha256=digest, comparisons=matches,
                              summary=summarize(matches, repeat, refs[0].center_freq_bands))
    return dict(name=row['name'], reference_sha256=hashes, distinct_reference_count=len(refs),
                repeat=repeat, candidates=results,
                centers_hz=refs[0].center_freq_bands.tolist())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('matrix', type=Path)
    parser.add_argument('report', type=Path)
    parser.add_argument('--hold-seconds', type=float, default=1.5,
                        help='Seconds held before an equally long release (default: 1.5)')
    args = parser.parse_args()
    requested_frames = args.hold_seconds * RATE
    if not isfinite(requested_frames) or args.hold_seconds < 1:
        parser.error('Phase analysis needs a finite hold of at least one second')
    hold_frames = round(requested_frames)
    hold = hold_frames / RATE
    phases = dict(attack=PHASES['attack'], sustain=(.50, hold - .10),
                  release=(hold, min(hold + .90, 2 * hold - .50)))
    rows = json.loads(args.matrix.read_text())
    if not rows:
        parser.error('Empty comparison matrix')
    report = dict(visqol_python=version('visqol-python'), phases_seconds=phases, hold_frames=hold_frames,
                  rows=[analyze(row, args.matrix.resolve().parent, hold_frames, phases) for row in rows])
    encoded = json.dumps(report, allow_nan=False)
    with args.report.open('x') as output:
        output.write(encoded + '\n')


if __name__ == '__main__':
    main()
