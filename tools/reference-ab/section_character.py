"""Compare section attacks, harmonic balance, motion, and releases against repeat takes."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from quality_lab import dsp

from listen_character_matrix import read_aligned_take, sweep_key


HARMONIC_COUNT = 12
SUSTAIN_BANDS = ((20, 150), (150, 400), (400, 1000), (1000, 2500),
                 (2500, 5000), (5000, 12000), (12000, 24000))
METRICS = [
    *(f'Harmonic {i} share' for i in range(1, 7)),
    'Stereo width', 'Spectral flux', 'Attack dB', 'Early release dB', 'Late release dB',
    'Even harmonic share', 'Odd harmonic share', 'Attack 0–25 ms dB',
    'Attack 25–50 ms dB', 'Attack 50–100 ms dB', 'Attack 100–200 ms dB',
    'Sustain level span dB', 'Sustain level dBFS', 'Sustain centroid Hz',
    *(f'Sustain {low}–{high} Hz dB rel.' for low, high in SUSTAIN_BANDS),
    'Sustain centroid span Hz',
]


def db(audio):
    return 10 * np.log10(max(np.mean(audio * audio), 1e-20))


def measure(path, note, latency):
    audio = read_aligned_take(path, latency)
    rate = 48000
    f0 = 440 * 2**((note - 69) / 12)
    held = audio[24000:67200]
    mono = held.mean(axis=1)
    hz, magnitude = dsp.ltas(mono, rate, n_fft=16384)
    power = magnitude**2
    power[hz < 20] = 0
    total_power = power.sum()
    if total_power <= 0:
        raise ValueError(f'Silent take {path}')
    # Cap each band so it cannot overlap its neighbors on low notes.
    partials = [
        power[abs(hz - f0 * k) < min(0.45 * f0, max(6, f0 * k * .016))].sum() / total_power
        for k in range(1, HARMONIC_COUNT + 1)
    ]
    if sum(partials) < 0.15:
        raise ValueError(f'Expected audible harmonics at MIDI {note} in {path}')

    level = db(held)
    attack_edges = (0, 1200, 2400, 4800, 9600)
    attack = [db(audio[start:end]) - level for start, end in zip(attack_edges, attack_edges[1:])]
    sustain_levels = [db(frame) for frame in np.split(held, 18)]
    # Overlapping 100 ms windows resolve low fundamentals while tracking changes
    # in spectral balance independently of the amplitude envelope.
    windows = np.lib.stride_tricks.sliding_window_view(mono, 4800)[::1200]
    frame_power = np.abs(np.fft.rfft(windows * np.hanning(4800), axis=1))**2
    frame_hz = np.fft.rfftfreq(4800, 1 / rate)
    frame_power[:, frame_hz < 20] = 0
    frame_totals = frame_power.sum(axis=1)
    voiced = frame_totals > frame_totals.max() * 1e-4
    centroids = (frame_power[voiced] @ frame_hz) / frame_totals[voiced]
    centroid_span = np.diff(np.percentile(centroids, [10, 90]))[0]
    band_levels = [
        10 * np.log10(max(power[(hz >= low) & (hz < high)].sum() / total_power, 1e-10))
        for low, high in SUSTAIN_BANDS
    ]
    return np.array([
        *partials[:6], dsp.stereo_width_ratio(held), dsp.mean_spectral_flux(mono, rate),
        db(audio[:4800]) - level, db(audio[72000:76800]) - level,
        db(audio[96000:120000]) - level, sum(partials[1::2]), sum(partials[::2]),
        *attack, np.percentile(sustain_levels, 90) - np.percentile(sustain_levels, 10),
        level, np.average(hz, weights=power), *band_levels, centroid_span,
    ])


def octave_dominant(metrics):
    even = metrics[METRICS.index('Even harmonic share')]
    odd = metrics[METRICS.index('Odd harmonic share')]
    # This is a screening flag for a weak played pitch, including genuine
    # octave oscillation. Confirm the pitch and playing mode by listening.
    return bool(even >= 0.5 and odd <= 0.02)


def compare_to_baseline(rows, baseline):
    """Summarize paired changes per metric in the original measurement units."""
    comparisons = {}
    for row in rows:
        references = np.asarray(row['reference_takes'])
        low = references.min(axis=0)
        high = references.max(axis=0)

        def distance(values):
            return np.maximum(np.maximum(low - values, values - high), 0)

        baseline_distance = distance(row['candidates'][baseline])
        for label, values in row['candidates'].items():
            if label != baseline:
                comparisons.setdefault(label, []).append(distance(values) - baseline_distance)

    return summarize_distances(comparisons)


def summarize_distances(comparisons):
    summary = {}
    for label, changes in comparisons.items():
        changes = np.stack(changes)
        summary[label] = {
            metric: {
                'closer': int(np.sum(changes[:, i] < -1e-9)),
                'farther': int(np.sum(changes[:, i] > 1e-9)),
                'unchanged': int(np.sum(np.abs(changes[:, i]) <= 1e-9)),
                'median_change': float(np.median(changes[:, i])),
            }
            for i, metric in enumerate(METRICS)
        }
    return summary


def compare_sweeps(rows):
    """Measure signed changes between adjacent steps at the same note and velocity."""
    groups = {}
    for row in rows:
        if 'sweep' not in row:
            continue
        key = sweep_key(row, row['sounding_midi'])
        groups.setdefault(key, []).append(row)

    results = []
    for (control, note, velocity), group in groups.items():
        ordered = sorted(group, key=lambda row: row['sweep']['step'])
        if len(ordered) < 2:
            raise ValueError(f'Sweep {control} at MIDI {note} needs at least two steps')
        steps = []
        for first, second in zip(ordered, ordered[1:]):
            low_step, high_step = first['sweep']['step'], second['sweep']['step']
            if low_step == high_step or first['candidates'].keys() != second['candidates'].keys():
                raise ValueError(f'Sweep {control} at MIDI {note} needs unique steps and matching candidates')
            before = np.asarray(first['reference_takes'])
            after = np.asarray(second['reference_takes'])
            low = after.min(axis=0) - before.max(axis=0)
            high = after.max(axis=0) - before.min(axis=0)
            change = np.median(after, axis=0) - np.median(before, axis=0)
            candidates = {}
            for label, end in second['candidates'].items():
                delta = np.asarray(end) - first['candidates'][label]
                distance = np.maximum(np.maximum(low - delta, delta - high), 0)
                opposite = ((low > 0) & (delta < 0)) | ((high < 0) & (delta > 0))
                candidates[label] = {
                    'delta': delta.tolist(),
                    'distance_to_reference_range': distance.tolist(),
                    'opposite_direction': opposite.tolist(),
                }
            steps.append({
                'from': low_step, 'to': high_step,
                'reference_median_delta': change.tolist(),
                'reference_delta_min': low.tolist(), 'reference_delta_max': high.tolist(),
                'candidates': candidates,
            })
        results.append(dict(control=control, sounding_midi=note, velocity=velocity,
                            metrics=METRICS, steps=steps))
    return results


def compare_sweeps_to_baseline(sweeps, baseline):
    """Compare control response changes across matched intervals and pitches."""
    controls = {}
    for sweep in sweeps:
        control = controls.setdefault(sweep['control'], {})
        for step in sweep['steps']:
            measurements = step['candidates']
            baseline_distance = np.asarray(measurements[baseline]['distance_to_reference_range'])
            for label, result in measurements.items():
                if label != baseline:
                    delta = np.asarray(result['distance_to_reference_range']) - baseline_distance
                    control.setdefault(label, []).append(delta)
    return {control: summarize_distances(measurements) for control, measurements in controls.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('matrix', type=Path, help='JSON rows with name, sounding MIDI note, '
                        'reference WAVs, candidate WAVs and optional reference latency in samples')
    parser.add_argument('--visqol', action='store_true')
    parser.add_argument('--report', type=Path, help='Write a JSON report with every reference take and candidate')
    parser.add_argument('--baseline', help='Candidate label to compare against in every row')
    args = parser.parse_args()
    base = args.matrix.resolve().parent
    rows = json.loads(args.matrix.read_text())
    if not rows:
        parser.error('The comparison matrix is empty')
    if args.baseline and any(len(row['candidates']) < 2 or args.baseline not in row['candidates']
                             for row in rows):
        parser.error('--baseline requires that label and another candidate in every row')
    if args.visqol:
        from visqol import VisqolApi
        api = VisqolApi()
        api.create(mode='audio')

        def normalized(path, latency):
            signal = read_aligned_take(path, latency).mean(axis=1)
            rms = np.sqrt(np.mean(signal[24000:67200]**2))
            if rms <= 1e-6:
                raise ValueError(f'No sustained mono audio in {path}')
            return signal * (0.04 / rms)

        def similarity(a, b):
            return api.measure_from_arrays(a, b, 48000).moslqo
    report = []
    for row in rows:
        note = row['note']
        references = [base / path for path in row['reference']]
        candidates = {label: base / path for label, path in row['candidates'].items()}
        latency = row.get('reference_latency', 0)
        if len(references) < 3 or len(set(references)) != len(references) or not candidates:
            raise ValueError('Use at least three distinct reference files and one candidate')
        refs = np.stack([measure(path, note, latency) for path in references])
        target = np.median(refs, axis=0)
        spread = np.ptp(refs, axis=0)
        print(row['name'], note, flush=True)
        print('Reference median, reference span,', ', '.join(candidates))
        candidate_latencies = row.get('candidate_latency', {})
        values = [measure(path, note, candidate_latencies.get(label, 0))
                  for label, path in candidates.items()]
        scores = None
        if args.visqol:
            ref_audio = [normalized(path, latency) for path in references]
            candidate_audio = [normalized(path, candidate_latencies.get(label, 0))
                               for label, path in candidates.items()]
            scores = [[similarity(ref, candidate) for candidate in
                       (ref_audio[(i + 1) % len(ref_audio)], *candidate_audio)]
                      for i, ref in enumerate(ref_audio)]
            print('Median ViSQOL, reference repeat then candidates',
                  np.median(scores, axis=0).round(3), flush=True)
        candidate_hashes = {label: sha256(path.read_bytes()).hexdigest()
                            for label, path in candidates.items()}
        identical_candidates = {}
        for label, digest in candidate_hashes.items():
            identical_candidates.setdefault(digest, []).append(label)
        duplicate_groups = [labels for labels in identical_candidates.values() if len(labels) > 1]
        for labels in duplicate_groups:
            print('Byte-identical candidate files:', ', '.join(labels))
        result = {
            'name': row['name'], 'sounding_midi': note, 'metrics': METRICS,
            'reference_takes': refs.tolist(),
            'candidate_wav_sha256': candidate_hashes,
            'byte_identical_candidates': duplicate_groups,
            'candidates': {label: value.tolist() for label, value in zip(candidates, values)},
            'octave_dominance': {
                'reference_takes': [octave_dominant(value) for value in refs],
                'candidates': {label: octave_dominant(value)
                               for label, value in zip(candidates, values)},
            },
        }
        for key in ('sweep', 'velocity'):
            if key in row:
                result[key] = row[key]
        if any(result['octave_dominance']['reference_takes']):
            print('Octave dominance in reference repeats')
        flagged = [label for label, value in zip(candidates, values) if octave_dominant(value)]
        if flagged:
            print('Octave dominance in candidates', ', '.join(flagged))
        if scores is not None:
            result['visqol_columns'] = ['Reference repeat', *candidates]
            result['visqol_scores'] = scores
        report.append(result)
        for i, key in enumerate(METRICS):
            print(f'{key:20} {target[i]:7.3f} {spread[i]:7.3f} '
                  + ' '.join(f'{value[i]:7.3f}' for value in values))
    result = {'rows': report}
    sweeps = compare_sweeps(report)
    if sweeps:
        result['sweeps'] = sweeps
        for sweep in sweeps:
            print(f"\n{sweep['control']} at MIDI {sweep['sounding_midi']}")
            for step in sweep['steps']:
                print(f"  {step['from']} → {step['to']}")
                for label, measurement in step['candidates'].items():
                    opposite = [metric for metric, differs in zip(METRICS, measurement['opposite_direction'])
                                if differs]
                    print(f"    {label} opposite direction: {', '.join(opposite) or 'none'}")
    if args.baseline:
        summary = compare_to_baseline(report, args.baseline)
        rows_by_note = {}
        for row in report:
            rows_by_note.setdefault(row['sounding_midi'], []).append(row)
        result.update(
            baseline=args.baseline,
            paired_changes=summary,
            paired_changes_by_note={
                note: compare_to_baseline(rows, args.baseline)
                for note, rows in sorted(rows_by_note.items())
            },
        )
        if sweeps:
            result['paired_sweep_changes'] = compare_sweeps_to_baseline(sweeps, args.baseline)
        for label, metrics in summary.items():
            print(f'\n{label} vs {args.baseline}: distance to the reference repeat range')
            for metric, counts in metrics.items():
                print(f"{metric:24} {counts['closer']} closer, {counts['farther']} farther, "
                      f"{counts['unchanged']} unchanged, median change {counts['median_change']:+.4g}")
    if args.report:
        args.report.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')


if __name__ == '__main__':
    main()
