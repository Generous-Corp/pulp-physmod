"""Render a held-note matrix of local plug-ins through the Pulp offline host.

The JSON input names a reference plug-in, labeled candidate plug-ins and rows
with MIDI note, velocity and optional initial or timed plain-domain parameters per label.
The output matrix feeds section_character.py. Each render holds the note for
1.5 seconds by default and captures an equally long release after note-off.
"""
import argparse
import hashlib
import json
from math import isfinite
from pathlib import Path
import subprocess

import numpy as np
import soundfile as sf

from listen_character_matrix import sustain_rms


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pulp', type=Path)
    parser.add_argument('matrix', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--hold-seconds', type=float, default=1.5,
                        help='Seconds held before an equally long release (default: 1.5)')
    args = parser.parse_args()
    requested_frames = args.hold_seconds * 48000
    if not isfinite(requested_frames) or requested_frames < 3:
        parser.error('Hold duration must be finite and cover at least three samples')
    hold_frames = round(requested_frames)
    config = json.loads(args.matrix.read_text())
    labels = ['reference', *config['candidates']]
    if len(labels) < 2 or len(set(labels)) != len(labels) or not config['rows']:
        parser.error('Specify a reference, candidate and at least one row')
    plugins = [config['reference'], *config['candidates'].values()]
    base = args.matrix.resolve().parent
    for plugin in plugins:
        path = (base / plugin['path']).resolve()
        fmt = plugin['format']
        # AU registration can resolve a different binary with the same component
        # ID. Require a path-based format until the host can prove AU identity.
        if fmt not in ('clap', 'vst3') or path.suffix != f'.{fmt}':
            parser.error(f'Expected a CLAP or VST3 bundle: {path}')
        if not path.is_dir():
            parser.error(f'Bundle does not exist: {path}')
        if plugin.get('id'):
            command = [str(args.pulp.resolve()), 'audio', 'plugin-inspect', '--plugin', str(path),
                       '--format', fmt, '--id', plugin['id']]
            inspection = subprocess.run(command, capture_output=True, text=True, timeout=45)
            if inspection.returncode:
                parser.error(f'Could not inspect {path}: {inspection.stderr.strip()}')
            selected_id = json.loads(inspection.stdout)['plugin']['unique_id']
            if selected_id != plugin['id']:
                parser.error(f'{path} selected {selected_id!r}; requested {plugin["id"]!r}')
    args.output.mkdir(parents=True, exist_ok=False)
    output = args.output.resolve()
    rows = []
    evidence = []
    for index, row in enumerate(config['rows']):
        note = row['note']
        velocity = row.get('velocity', 100)
        params = row.get('parameters', {})
        automation = row.get('automation', {})
        if type(note) is not int or not 0 <= note <= 127:
            raise ValueError('Expected a MIDI note from 0 through 127')
        if type(velocity) is not int or not 1 <= velocity <= 127:
            raise ValueError('Expected a MIDI velocity from 1 through 127')
        if (set(params) | set(automation)) - set(labels):
            raise ValueError(f'Unknown parameter labels in row {index + 1}')
        comparison = {'name': row['name'], 'note': note, 'velocity': velocity,
                      'reference': [], 'candidates': {}}
        if 'label' in config['reference']:
            comparison['reference_label'] = config['reference']['label']
        if 'sweep' in row:
            comparison['sweep'] = row['sweep']
        for lane, (label, plugin) in enumerate(zip(labels, plugins)):
            bundle = (base / plugin['path']).resolve()
            for repeat in range(3 if label == 'reference' else 1):
                path = output / f'row-{index+1}-lane-{lane}-take-{repeat+1}.wav'
                command = [str(args.pulp.resolve()), 'audio', 'render', '--plugin', str(bundle),
                           '--format', plugin['format'], '--out', str(path), '--in-channels', '0',
                           '--sample-rate', '48000', '--duration-frames', str(2 * hold_frames),
                           '--wav-format', 'float32', '--midi', f'note:{note},{velocity},0,{hold_frames}']
                if plugin.get('id'):
                    command += ['--id', plugin['id']]
                for param, value in params.get(label, {}).items():
                    if not np.isfinite(float(value)):
                        raise ValueError(f'Non-finite value for {label} parameter {param}')
                    command += ['--initial-param', f'{param}={value}']
                for event in automation.get(label, []):
                    param, value, frame = event['id'], event['value'], event['frame']
                    if not np.isfinite(float(value)):
                        raise ValueError(f'Non-finite automation for {label} parameter {param}')
                    if type(frame) is not int or not 0 <= frame < 2 * hold_frames:
                        raise ValueError(f'Automation frame outside the render for {label} parameter {param}')
                    command += ['--param', f'{param}={value}@{frame}']
                with path.with_suffix('.log').open('w') as log:
                    subprocess.run(command, check=True, stdout=log, stderr=subprocess.STDOUT,
                                   timeout=45)
                signal, rate = sf.read(path)
                if rate != 48000 or signal.shape != (2 * hold_frames, 2) or not np.isfinite(signal).all():
                    raise ValueError(f'Malformed render: {path}')
                sustain_rms(signal, path)
                evidence.append({'label': label, 'command': command, 'file': path.name,
                                 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
                if label == 'reference':
                    comparison['reference'].append(path.name)
                else:
                    comparison['candidates'][label] = path.name
        rows.append(comparison)
    (output/'render-receipt.json').write_text(json.dumps(evidence, indent=2) + '\n')
    (output/'character-matrix.json').write_text(json.dumps(rows, indent=2) + '\n')
    print(output/'character-matrix.json')


if __name__ == '__main__':
    main()
