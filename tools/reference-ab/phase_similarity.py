"""Compare synchronous attack, sustain and release using ViSQOL's NSIM kernel."""
import argparse
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path

import numpy as np
from visqol.analysis_window import AnalysisWindow
from visqol.audio_utils import AudioSignal
from visqol.gammatone import GammatoneSpectrogramBuilder, prepare_spectrograms_for_comparison
from visqol.nsim import measure_patch_similarity

from listen_character_matrix import read_aligned_take

RATE = 48000
# Only frames entirely inside a phase are included. End before any latency padding.
PHASES = {'attack': (0, .28), 'sustain': (.50, 1.40), 'release': (1.50, 2.40)}


def features(path, latency, builder, window):
    x = read_aligned_take(path, latency).mean(axis=1)
    level = np.sqrt(np.mean(x[24000:67200] ** 2))
    if level < 1e-6:
        raise ValueError(f'No sustained mono signal in {path}')
    spec = builder.build(AudioSignal(x * (.04 / level), RATE), window)
    return spec, sha256(path.read_bytes()).hexdigest()


def phase_frames(spec, window):
    starts = np.arange(spec.data.shape[1]) * int(window.size * window.overlap)
    return {name: (starts >= round(start * RATE)) & (starts + window.size <= round(end * RATE))
            for name, (start, end) in PHASES.items()}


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
    for phase in PHASES:
        def values(group, key):
            return np.asarray([match[phase][key] for match in group])

        baseline = values(repeat, 'bands').mean(axis=0)
        gaps = baseline - values(matches, 'bands').mean(axis=0)
        directions = np.median(values(matches, 'delta_db'), axis=0)
        summary[phase] = {
            'reference_repeat_mean': float(values(repeat, 'similarity').mean()),
            'candidate_mean': float(values(matches, 'similarity').mean()),
            'largest_gaps': [
                dict(center_hz=float(centers[i]), gap=float(gaps[i]), median_delta_db=float(directions[i]))
                for i in np.argsort(-gaps)[:3] if gaps[i] > 0
            ],
        }
    return summary


def analyze(row, base):
    window = AnalysisWindow(RATE, .25)
    builder = GammatoneSpectrogramBuilder(32, 50.)
    paths = [(base / p).resolve() for p in row['reference']]
    if len(set(paths)) < 3 or len(set(paths)) != len(paths) or not row['candidates']:
        raise ValueError('Expected three distinct reference paths and at least one candidate')
    refs, hashes = zip(*(features(p, row.get('reference_latency', 0), builder, window) for p in paths))
    frames = phase_frames(refs[0], window)
    repeat = [compare(a, b, frames) for i, a in enumerate(refs) for b in refs[i+1:]]
    results = {}
    for label, path in row['candidates'].items():
        take, digest = features(base / path, row.get('candidate_latency', {}).get(label, 0), builder, window)
        matches = [compare(ref, take, frames) for ref in refs]
        results[label] = dict(sha256=digest, comparisons=matches,
                              summary=summarize(matches, repeat, refs[0].center_freq_bands))
    return dict(name=row['name'], reference_sha256=hashes, repeat=repeat, candidates=results,
                centers_hz=refs[0].center_freq_bands.tolist())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('matrix', type=Path)
    parser.add_argument('report', type=Path)
    args = parser.parse_args()
    rows = json.loads(args.matrix.read_text())
    if not rows:
        parser.error('Empty comparison matrix')
    report = dict(visqol_python=version('visqol-python'), phases_seconds=PHASES,
                  rows=[analyze(row, args.matrix.resolve().parent) for row in rows])
    encoded = json.dumps(report, allow_nan=False)
    with args.report.open('x') as output:
        output.write(encoded + '\n')


if __name__ == '__main__':
    main()
