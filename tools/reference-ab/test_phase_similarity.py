"""Check alignment and direction using controlled signals."""
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from phase_similarity import AnalysisWindow, GammatoneSpectrogramBuilder, RATE, compare, features, phase_frames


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


if __name__ == '__main__':
    unittest.main()
