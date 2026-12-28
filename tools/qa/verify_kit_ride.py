"""Exercise the on-disk PulpKit CLAP through the zero-input Pulp host."""
import argparse
from array import array
from math import isfinite
from pathlib import Path
import subprocess
import tempfile


def render(plugin, directory, note, velocity=100):
    wav = directory / f'{note}-{velocity}.wav'
    subprocess.run(['pulp', 'audio', 'render', '--plugin', str(plugin),
                    '--in-channels', '0', '--out-channels', '2',
                    '--sample-rate', '48000', '--duration-ms', '3000',
                    '--midi', f'note:{note},{velocity},117,4800',
                    '--wav-format', 'float32', '--out', str(wav)],
                   check=True, stdout=subprocess.DEVNULL, timeout=30)
    raw = wav.read_bytes()
    audio = array('f', raw[raw.index(b'data') + 8:])
    if len(audio) != 288000 or not all(isfinite(x) and abs(x) < 1 for x in audio):
        raise ValueError(f'Invalid audio for note {note}')
    return audio[::2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plugin', type=Path)
    args = parser.parse_args()
    plugin = args.plugin.resolve(strict=True)
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        samples = {n: render(plugin, directory, n) for n in (49, 51, 53, 56, 59)}
        if samples[51] != samples[56] or not any(samples[51]):
            raise ValueError('Cowbell aliases changed')
        for note in (53, 59):
            x = samples[note]
            if any(x[:117]) or max(map(abs, x[117:125])) < 0.001:
                raise ValueError(f'Incorrect attack timing on {note}')
            quiet = render(plugin, directory, note, 40)
            if not 0 < max(map(abs, quiet)) < max(map(abs, x)):
                raise ValueError(f'No velocity response on {note}')
            for other in (49, 51, 53, 59):
                if note == other:
                    continue
                y = samples[other]
                dot = sum(a*b for a, b in zip(x, y))
                if dot**2 >= 0.99 * sum(a*a for a in x) * sum(b*b for b in y):
                    raise ValueError(f'Duplicate timbres on {note} and {other}')
    print('Ride bell and bow passed timing, velocity and timbre checks')


if __name__ == '__main__':
    main()
