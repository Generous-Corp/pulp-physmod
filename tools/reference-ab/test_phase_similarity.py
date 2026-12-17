"""Check alignment and direction using controlled signals."""
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from phase_similarity import AnalysisWindow, GammatoneSpectrogramBuilder, RATE, analyze, compare, features, phase_frames


class PhaseComparison(unittest.TestCase):
    def test_attack_difference_does_not_move_into_sustain(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'take.wav'
            t = np.arange(RATE * 3) / RATE
            tone = .1 * np.sin(2 * np.pi * 195 * t)
            window = AnalysisWindow(RATE, .25)
            builder = GammatoneSpectrogramBuilder(32, 50.)

            def signal(x):
                sf.write(path, np.column_stack([x, x]), RATE, subtype='FLOAT')
                return features(path, 0, builder, window)[0]

            ref = signal(tone)
            take = signal(np.where(t < .28, tone * .5, tone))
            frames = phase_frames(ref, window)
            self.assertTrue(frames['attack'][0])
            band = int(np.argmin(abs(ref.center_freq_bands - 195)))
            same = compare(ref, ref, frames)
            result = compare(ref, take, frames)
            self.assertAlmostEqual(same['attack']['similarity'], 1., places=5)
            self.assertAlmostEqual(result['attack']['delta_db'][band], -6.02, places=2)
            self.assertLess(result['attack']['bands'][band], .999)
            for phase in ('sustain', 'release'):
                self.assertAlmostEqual(result[phase]['delta_db'][band], 0., places=4)
                self.assertAlmostEqual(result[phase]['similarity'], 1., places=5)
            with self.assertRaises(ValueError):
                signal(np.zeros_like(tone))


    def test_byte_identical_reference_files_count_as_one_take(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            time = np.arange(RATE * 3) / RATE
            tone = .1 * np.sin(2 * np.pi * 195 * time)
            sf.write(base / 'reference.wav', np.column_stack([tone, tone]), RATE, subtype='FLOAT')
            (base / 'repeat.wav').write_bytes((base / 'reference.wav').read_bytes())
            row = {
                'name': 'Deterministic source',
                'reference': ['reference.wav', 'repeat.wav'],
                'candidates': {'same': 'reference.wav'},
            }
            report = analyze(row, base)
            self.assertEqual(report['distinct_reference_count'], 1)
            self.assertEqual(report['reference_sha256'][0], report['reference_sha256'][1])
            self.assertEqual(report['repeat'], [])
            candidate = report['candidates']['same']
            self.assertEqual(len(candidate['comparisons']), 1)
            for phase in candidate['summary'].values():
                self.assertIsNone(phase['reference_repeat_mean'])
                self.assertIsNone(phase['largest_gaps'])
                self.assertAlmostEqual(phase['candidate_mean'], 1., places=5)


if __name__ == '__main__':
    unittest.main()
