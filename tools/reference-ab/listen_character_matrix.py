"""Build a local blind listening page from a hosted character matrix."""
import argparse
from hashlib import sha256
from html import escape
import json
from math import isfinite
from pathlib import Path
from random import SystemRandom

import numpy as np
import soundfile as sf


def read_aligned_take(path, latency, hold_frames=72000):
    audio, rate = sf.read(path)
    if rate != 48000 or audio.shape != (2 * hold_frames, 2) or not np.isfinite(audio).all():
        raise ValueError(f'Invalid render {path}')
    if type(latency) is not int or not 0 <= latency <= min(24000, hold_frames - 1):
        raise ValueError(f'Invalid latency for {path}')
    if latency:
        audio = np.pad(audio[latency:], ((0, latency), (0, 0)))
    return audio


def sustain_rms(audio, path):
    hold = len(audio) // 2
    rms = np.sqrt(np.mean(audio[hold // 3:hold * 14 // 15] ** 2))
    if rms <= 1e-6:
        raise ValueError(f'No sustained audio in {path}')
    return rms


def sweep_key(row, note):
    sweep = row['sweep']
    control, step = sweep['control'], sweep['step']
    if not isinstance(control, str) or not control.strip():
        raise ValueError('A sweep needs a nonempty control name')
    if type(step) not in (int, float) or not isfinite(step):
        raise ValueError(f'Sweep {control} needs a finite numeric step')
    return control, note, row.get('velocity')


def matched_clips(rows, base, anchor, random, hold_frames=72000, named=False, raw_levels=False,
                  reference_repeat=True):
    """Match the sustain at one step per sweep, then keep its gain at every step."""
    include_repeat = not named and reference_repeat
    groups = {}
    for index, row in enumerate(rows, 1):
        key = sweep_key(row, row['note']) if anchor is not None and 'sweep' in row else index
        groups.setdefault(key, []).append((index, row))
    if anchor is not None and all(isinstance(key, int) for key in groups):
        raise ValueError('Sweep matching needs at least one sweep')

    for key, group in groups.items():
        first = group[0][1]
        order = list(first['candidates'])
        if not named:
            if include_repeat:
                order.append(None)
            random.shuffle(order)
        anchor_index = group[0][0]
        if isinstance(key, tuple):
            steps = {row['sweep']['step']: index for index, row in group}
            if len(steps) < 2 or len(steps) != len(group) or anchor not in steps:
                raise ValueError(f'Sweep {key} needs unique steps including the anchor {anchor}')
            if any(row['candidates'].keys() != first['candidates'].keys() for _, row in group):
                raise ValueError(f'Sweep {key} needs matching candidate labels')
            anchor_index = steps[anchor]

        clips, takes, gains = {}, {}, {}
        for index, row in group:
            refs = row['reference']
            required_refs = 2 if include_repeat else 1
            if len(set(refs)) < required_refs or not row['candidates']:
                raise ValueError(f'Row {index} needs {required_refs} distinct reference take(s) and a candidate')
            reference, repeat = (random.sample(list(dict.fromkeys(refs)), 2)
                                 if include_repeat else (refs[0], None))
            latency = row.get('reference_latency', 0)
            label = str(row.get('reference_label') or 'Reference')
            choices = [(label, reference, latency, False)]
            for candidate in order:
                choices.append((label + ' repeat', repeat, latency, True) if candidate is None else (
                    candidate, row['candidates'][candidate],
                    row.get('candidate_latency', {}).get(candidate, 0), False,
                ))
            takes[index] = choices
            clips[index] = [read_aligned_take(base / path, delay, hold_frames) for _, path, delay, _ in choices]
            gains[index] = [sustain_rms(clip, path) for clip, (_, path, _, _) in
                            zip(clips[index], choices)]

        if raw_levels:
            for index, row in group:
                if any(np.abs(clip).max() >= 1 for clip in clips[index]):
                    raise ValueError(f'Full-scale take at row {index}; PCM export would clip')
                yield key, index, row, takes[index], clips[index]
            continue

        # One headroom trim per sweep preserves both the matched anchor and the
        # original within-lane level differences, including quieter steps.
        levels = gains[anchor_index]
        normalized = {index: [clip / level for clip, level in zip(group_clips, levels)]
                      for index, group_clips in clips.items()}
        peak = max(np.abs(clip).max() for group_clips in normalized.values() for clip in group_clips)
        gain = min(10 ** (-30 / 20), 0.98 / peak)
        for index, row in group:
            yield key, index, row, takes[index], [clip * gain for clip in normalized[index]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('matrix', type=Path)
    parser.add_argument('output', type=Path)
    levels = parser.add_mutually_exclusive_group()
    levels.add_argument('--match-sweep-at', type=float, metavar='STEP',
                        help='Match each lane at this step and preserve level changes across the sweep')
    levels.add_argument('--raw-levels', action='store_true',
                        help='Preserve the input levels across tracks and rows')
    parser.add_argument('--hold-seconds', type=float, default=1.5,
                        help='Seconds held before an equally long release (default: 1.5)')
    parser.add_argument('--judgment', choices=('similarity', 'realism'), default='similarity',
                        help='Ask for the closest match or the most convincing instrument')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--named', action='store_true', help='Show the track names for a direct A/B comparison')
    modes.add_argument('--both', action='store_true', help='Link the labeled and blind pages in one output folder')
    parser.add_argument('--no-reference-repeat', action='store_true',
                        help='Hide candidate labels without reserving a second reference take as a control')
    args = parser.parse_args()
    if args.named and args.no_reference_repeat:
        parser.error('--no-reference-repeat applies to blind comparisons')
    requested_frames = args.hold_seconds * 48000
    if not isfinite(requested_frames) or requested_frames < 3:
        parser.error('Hold duration must be finite and cover at least three samples')
    hold_frames = round(requested_frames)
    matrix_data = args.matrix.read_bytes()
    rows = json.loads(matrix_data)
    if not rows:
        parser.error('The comparison matrix is empty')
    if args.match_sweep_at is not None and not isfinite(args.match_sweep_at):
        parser.error('The anchor step must be finite')
    if args.both:
        blind = args.output / 'blind'
        write_page(args, args.output, rows, matrix_data, hold_frames, True, 'blind/', 'Blind test')
        write_page(args, blind, rows, matrix_data, hold_frames, False, '../', 'Labeled A/B')
    else:
        write_page(args, args.output, rows, matrix_data, hold_frames, args.named)


def write_page(args, output, rows, matrix_data, hold_frames, named, other_page=None, other_label=None):
    output.mkdir(parents=True, exist_ok=False)
    similarity = args.judgment == 'similarity'
    random = SystemRandom()
    page = ['''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Instrument listening test</title>
<style>
body { font: 1rem system-ui; background: #181919; color: #fff5e0;
       max-width: 48rem; margin: 3rem auto; padding: 0 1rem; }
section { border-top: 1px solid #777; padding: 1rem 0; }
a { color: #ffd097; }
button, summary { cursor: pointer; }
button { font: inherit; margin: .25rem; padding: .5rem; }
audio { position: sticky; top: .5rem; width: 100%; }
</style>
<h1>Instrument listening test</h1>
<p id="instructions"></p>
<audio controls aria-label="Selected take"></audio>
<p id="status" role="status"></p>
''']
    if other_page:
        page.append(f'<nav aria-label="Listening mode"><a href="{other_page}">{other_label}</a></nav>')
    if not named:
        page.append('<button type="button" id="export">Export choices</button>')
    if args.raw_levels:
        level_note = 'The clips preserve each instrument’s recorded output level.'
    elif args.match_sweep_at is None:
        level_note = 'Sustain levels are matched within each row.'
    else:
        level_note = (f'Each lane is matched at sweep step {args.match_sweep_at:g}. '
                      'Track order stays fixed within a sweep. Rows outside sweeps are matched individually.')
    page.append(f'<p>{level_note}</p>')
    mappings = {}
    sections = {}
    group_ids, reveal_groups = {}, {}
    for key, index, row, takes, clips in matched_clips(rows, args.matrix.parent, args.match_sweep_at,
                                                       random, hold_frames, named=named,
                                                       raw_levels=args.raw_levels,
                                                       reference_repeat=not args.no_reference_repeat):
        reveal_groups[index] = group_ids.setdefault(key, len(group_ids))
        page_body = []
        heading = escape(str(row['name']))
        page_body.append(f'<section><h2>{heading} · MIDI {escape(str(row["note"]))}</h2>')
        reveals = []
        options = []
        mappings[index] = [dict(label=label, reference_repeat=is_repeat)
                           for label, _, _, is_repeat in takes[1:]]
        for lane, ((label, _, _, _), clip) in enumerate(zip(takes, clips)):
            if lane == 0 and not (similarity or named):
                continue
            name = label if lane == 0 or named else f'Take {lane}'
            filename = f'{index}-{lane}.wav'
            sf.write(output / filename, clip, 48000, subtype='PCM_24')
            page_body.append(f'<button type="button" data-src="{filename}">{escape(name)}</button>')
            if lane and not named:
                options.append(f'<option value="{lane}">{name}</option>')
                reveals.append(f'<li>{name} · {escape(label)}</li>')
        if not named:
            question = 'Closest to reference' if similarity else 'Most convincing instrument'
            page_body.append(f'<p><label>{question} <select><option value="">Choose a take</option>'
                        + ''.join(options) + '</select></label></p>')
            page_body.append('<details><summary>Reveal labels</summary><ul>'
                        + ''.join(reveals) + '</ul></details>')
        page_body.append('</section>')
        sections[index] = '\n'.join(page_body)
    page.extend(sections[index] for index in range(1, len(rows) + 1))
    metadata = dict(named=named, judgment=args.judgment, matrix_sha256=sha256(matrix_data).hexdigest(),
                    hold_frames=hold_frames, raw_levels=args.raw_levels,
                    sweep_anchor=args.match_sweep_at,
                    reference_repeat=not named and not args.no_reference_repeat,
                    reveal_groups=[reveal_groups[index] for index in range(1, len(rows) + 1)],
                    take_order=[mappings[index] for index in range(1, len(rows) + 1)])
    page.append('<script type="application/json" id="session">'
                + json.dumps(metadata).replace('<', r'\u003c') + '</script>')
    page.append('''<script>
const player = document.querySelector('audio');
const status = document.querySelector('#status');
const session = JSON.parse(document.querySelector('#session').textContent);
document.querySelector('#instructions').textContent = session.named
  ? 'Select a named track to compare it with the reference.'
  : (session.judgment === 'similarity'
  ? 'Play the reference and pick the closest take in each row. '
      + (session.reference_repeat ? 'One hidden take is another reference recording. ' : '')
  : 'Listen to the numbered takes and pick the one that sounds most like a real instrument. ')
  + 'Export your choices before revealing the labels.';
const sections = [...document.querySelectorAll('section')];
const choices = sections.map(section => section.querySelector('select'));
const reveals = sections.map(section => section.querySelector('details'));
for (const [index, reveal] of reveals.entries()) {
  reveal?.addEventListener('toggle', () => {
    if (!reveal.open) return;
    for (const [other, choice] of choices.entries()) {
      if (session.reveal_groups[index] === session.reveal_groups[other]) choice.disabled = true;
    }
  });
}
document.querySelector('#export')?.addEventListener('click', () => {
  const rows = sections.map((section, index) => {
    const lane = Number(choices[index].value);
    return {
      row: index + 1,
      title: section.querySelector('h2').textContent,
      choice: lane || null,
      selected: session.take_order[index][lane - 1] ?? null,
      revealed: choices[index].disabled || reveals.some((reveal, other) =>
        session.reveal_groups[index] === session.reveal_groups[other] && reveal.open),
    };
  });
  const ballot = {schema_version: 2, judgment: session.judgment, matrix_sha256: session.matrix_sha256,
                  sweep_anchor: session.sweep_anchor, hold_frames: session.hold_frames, rows};
  const blob = new Blob([JSON.stringify(ballot, null, 2) + '\\n'], {type: 'application/json'});
  const download = document.createElement('a');
  download.href = URL.createObjectURL(blob);
  download.download = 'listening-ballot.json';
  download.click();
  setTimeout(() => URL.revokeObjectURL(download.href), 1000);
});
for (const button of document.querySelectorAll('button[data-src]')) {
  button.addEventListener('click', () => {
    player.src = button.dataset.src;
    status.textContent = button.closest('section').querySelector('h2').textContent
      + ' · ' + button.textContent;
    player.play().catch(error => { if (error.name !== 'AbortError') {
      status.textContent = 'Unable to play ' + button.textContent;
    } });
  });
}
</script></html>''')
    (output / 'index.html').write_text('\n'.join(page), encoding='utf-8')


if __name__ == '__main__':
    main()
