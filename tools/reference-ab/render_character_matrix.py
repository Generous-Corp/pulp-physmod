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
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys

import numpy as np
import soundfile as sf

from listen_character_matrix import sustain_rms


def au_binary(bundle):
    contents = bundle / 'Contents'
    with (contents / 'Info.plist').open('rb') as plist:
        name = plistlib.load(plist).get('CFBundleExecutable')
    if not isinstance(name, str) or not name or Path(name).name != name:
        raise ValueError(f'Invalid Audio Unit executable name in {bundle}')
    directory = (contents / 'MacOS').resolve(strict=True)
    binary = (directory / name).resolve(strict=True)
    if directory.parent != contents or binary.parent != directory or not binary.is_file():
        raise ValueError(f'Audio Unit executable is outside the bundle: {binary}')
    return binary


def verify_au_load(log, pulp, binary):
    images = {}
    for line in log.splitlines():
        match = re.fullmatch(r'dyld\[(\d+)\]: <[\da-fA-F-]+> (/.+)', line)
        if match:
            pid, path = match.groups()
            images.setdefault(pid, set()).add(Path(path))
    workers = []
    host_pids = set()
    for pid, paths in images.items():
        if pulp in paths:
            host_pids.add(pid)
        components = {path.resolve() for path in paths if any(
            parent.suffix == '.component' for parent in path.parents)}
        if components:
            workers.append((pid, components))
    matching = [(pid, components) for pid, components in workers if components == {binary}]
    if len(host_pids) != 1 or len(matching) != 1:
        raise ValueError(
            f'Could not verify host and exactly one render process loaded {binary}: '
            f'host_pids={sorted(host_pids)}, workers={workers}')
    return int(matching[0][0])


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
    pulp = args.pulp.resolve()
    bundles = {}
    for label, plugin in zip(labels, plugins):
        path = (base / plugin['path']).resolve()
        fmt = plugin['format']
        suffixes = {'clap': '.clap', 'vst3': '.vst3', 'au': '.component'}
        if fmt not in suffixes or path.suffix != suffixes[fmt]:
            parser.error(f'Expected a CLAP, VST3 or Audio Unit bundle: {path}')
        if not path.is_dir():
            parser.error(f'Bundle does not exist: {path}')
        binary = None
        binary_hash = None
        latency = 0
        if fmt == 'au':
            if sys.platform != 'darwin' or not plugin.get('id'):
                parser.error(f'Audio Unit comparison needs macOS and a component ID: {path}')
            binary = au_binary(path)
            binary_hash = hashlib.sha256(binary.read_bytes()).hexdigest()
        if plugin.get('id'):
            command = [str(pulp), 'audio', 'plugin-inspect', '--plugin', str(path),
                       '--format', fmt, '--id', plugin['id']]
            inspection = subprocess.run(command, capture_output=True, text=True, timeout=45)
            if inspection.returncode:
                parser.error(f'Could not inspect {path}: {inspection.stderr.strip()}')
            inspected = json.loads(inspection.stdout)
            selected_id = inspected['plugin']['unique_id']
            if selected_id != plugin['id']:
                parser.error(f'{path} selected {selected_id!r}; requested {plugin["id"]!r}')
            if binary is not None:
                reported = inspected.get('latency', {})
                latency = reported.get('samples')
                if (reported.get('status') != 'available' or type(latency) is not int
                        or not 0 <= latency <= min(24000, hold_frames - 1)):
                    parser.error(f'Audio Unit latency unavailable or outside the analysis range: {path}')
        bundles[label] = (path, binary, binary_hash, latency)
    args.output.mkdir(parents=True, exist_ok=False)
    output = args.output.resolve()
    rows = []
    evidence = []
    for index, row in enumerate(config['rows']):
        note = row['note']
        velocity = row.get('velocity', 100)
        params = row.get('parameters', {})
        automation = row.get('automation', {})
        note_overrides = row.get('midi_notes', {})
        if type(note) is not int or not 0 <= note <= 127:
            raise ValueError('Expected a MIDI note from 0 through 127')
        if type(velocity) is not int or not 1 <= velocity <= 127:
            raise ValueError('Expected a MIDI velocity from 1 through 127')
        if (set(params) | set(automation)) - set(labels):
            raise ValueError(f'Unknown parameter labels in row {index + 1}')
        if not isinstance(note_overrides, dict) or set(note_overrides) - set(labels):
            raise ValueError(f'Unknown MIDI note labels in row {index + 1}')
        notes = {label: note_overrides.get(label, note) for label in labels}
        if any(type(value) is not int or not 0 <= value <= 127 for value in notes.values()):
            raise ValueError(f'Expected MIDI notes from 0 through 127 in row {index + 1}')
        comparison = {'name': row['name'], 'note': note, 'velocity': velocity,
                      'reference': [], 'candidates': {}}
        if note_overrides:
            comparison['midi_notes'] = notes
        if 'label' in config['reference']:
            comparison['reference_label'] = config['reference']['label']
        if 'sweep' in row:
            comparison['sweep'] = row['sweep']
        for lane, (label, plugin) in enumerate(zip(labels, plugins)):
            bundle, binary, binary_hash, latency = bundles[label]
            if binary is not None:
                if label == 'reference':
                    comparison['reference_latency'] = latency
                else:
                    comparison.setdefault('candidate_latency', {})[label] = latency
            for repeat in range(3 if label == 'reference' else 1):
                path = output / f'row-{index+1}-lane-{lane}-take-{repeat+1}.wav'
                command = [str(pulp), 'audio', 'render', '--plugin', str(bundle),
                           '--format', plugin['format'], '--out', str(path), '--in-channels', '0',
                           '--sample-rate', '48000', '--duration-frames', str(2 * hold_frames),
                           '--wav-format', 'float32', '--midi',
                           f'note:{notes[label]},{velocity},0,{hold_frames}']
                if plugin.get('id'):
                    command += ['--id', plugin['id']]
                if binary is not None:
                    command += ['--warmup-ms', '2000']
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
                                   timeout=45, env=dict(os.environ, DYLD_PRINT_LIBRARIES='1')
                                   if binary is not None else None)
                identity = {}
                if binary is not None:
                    pid = verify_au_load(path.with_suffix('.log').read_text(), pulp, binary)
                    if hashlib.sha256(binary.read_bytes()).hexdigest() != binary_hash:
                        raise ValueError(f'Audio Unit binary changed during rendering: {binary}')
                    identity = {'binary': str(binary), 'binary_sha256': binary_hash,
                                'render_pid': pid, 'latency_samples': latency}
                signal, rate = sf.read(path)
                if rate != 48000 or signal.shape != (2 * hold_frames, 2) or not np.isfinite(signal).all():
                    raise ValueError(f'Malformed render: {path}')
                sustain_rms(signal, path)
                evidence.append({'label': label, 'command': command, 'file': path.name,
                                 'initial_parameters': params.get(label, {}),
                                 'automation': automation.get(label, []),
                                 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), **identity})
                if label == 'reference':
                    comparison['reference'].append(path.name)
                else:
                    comparison['candidates'][label] = path.name
        rows.append(comparison)
        # A requested parameter change must be observable in the render.  This
        # catches stale bundles, wrong descriptor IDs, and hosts that silently
        # ignore an initial parameter before an A/B score is trusted.
        candidate_evidence = [item for item in evidence if item['file'] in comparison['candidates'].values()]
        by_hash = {}
        for item in candidate_evidence:
            by_hash.setdefault(item['sha256'], []).append(item)
        for items in by_hash.values():
            for first in items:
                for second in items:
                    if first['label'] >= second['label']:
                        continue
                    requested_change = (first['initial_parameters'] != second['initial_parameters'] or
                                        first['automation'] != second['automation'])
                    if requested_change:
                        raise ValueError(
                            f'Candidates {first["label"]!r} and {second["label"]!r} requested '
                            'different parameters but rendered byte-identical audio')
    (output/'render-receipt.json').write_text(json.dumps(evidence, indent=2) + '\n')
    (output/'character-matrix.json').write_text(json.dumps(rows, indent=2) + '\n')
    print(output/'character-matrix.json')


if __name__ == '__main__':
    main()
