# Hosted instrument comparisons

For audio recordings you already have, create a JSON file with a row for each
matched note or setting. Paths are relative to the file.

```json
[
  {
    "name": "Note at medium velocity",
    "note": 60,
    "reference_label": "Version A",
    "reference": ["version-a.wav"],
    "candidates": {"Version B": "version-b.wav"}
  }
]
```

Run `python3 tools/reference-ab/listen_character_matrix.py takes.json listening --named`
and open `listening/index.html`. Each named button plays a level-matched take.
The WAVs must be 48 kHz stereo with equal hold and release durations. The
blind page uses at least two distinct reference takes.
Pass `--raw-levels` when comparing output levels. The page preserves the level
of each recording and rejects takes that would clip during export.

Use local CLAP, VST3, or macOS Audio Unit builds to compare an instrument with another build or
with different parameter settings. The host repeats the reference three times
per row. Each render uses the same note, velocity, 48 kHz sample rate, and
1.5-second hold and release. The tool records render commands and WAV hashes.

A matrix can use the same bundle for multiple candidates:

```json
{
  "reference": {"path": "reference/Instrument.clap", "format": "clap"},
  "candidates": {
    "Build B": {"path": "candidate/Instrument.clap", "format": "clap"}
  },
  "rows": [
    {"name": "A3 at medium velocity", "note": 57, "velocity": 80},
    {
      "name": "A3 with a different control setting",
      "note": 57,
      "parameters": {"Build B": {"4": 25}}
    }
  ]
}
```

Paths are relative to the matrix location. For a bundle with multiple
instruments, set the plug-in's `id` to its host descriptor ID. The renderer
checks that the host selects that ID before rendering. Supply parameter IDs
and values in each plug-in's plain units.

For Audio Units, use `"format": "au"`, the installed `.component` path,
and the full component ID reported by `pulp audio plugin-inspect`.
The renderer records the reported latency and checks the actual executable
loaded by the render process on every take. It rejects the render if it
cannot verify the loaded component path and binary hash.

Each row can also schedule changes at specific sample frames. For example,
`"automation": {"Build B": [{"id": 4, "value": 20, "frame": 5760}]}` requests a
change to parameter 4 at 120 ms in a 48 kHz render. A plug-in can apply events
at block boundaries, so check the resulting WAV if timing matters. Use `parameters` to set the starting
value and `automation` for changes during the take. The analysis expects a sustained
pitched note at the specified MIDI pitch.

For a transposing plug-in or preset, set `note` to the sounding MIDI pitch
and `midi_notes` to the input notes that differ from it. For example, a row
with `"note": 48, "midi_notes": {"reference": 60}` sends MIDI 60 to the
reference and MIDI 48 to the other tracks. Verify the sounding pitch before
comparing tone. The generated matrix records the notes sent to each track.

```sh
python3 tools/reference-ab/render_character_matrix.py \
  /path/to/pulp matrix.json comparison
PYTHONPATH=/path/to/pulp/tools/audio/quality-lab \
  python3 tools/reference-ab/section_character.py \
  comparison/character-matrix.json --report comparison/report.json
```

The scripts use NumPy and SoundFile. With `visqol-python` installed, add
`--visqol` for advisory audio-mode similarity scores. Compare candidate scores
with the reference repeat scores and review the individual sound measurements.
Optional `reference_latency` and per-label `candidate_latency` values are in
samples at 48 kHz. Both the listening page and analysis subtract that declared
delay before measuring sustain, attack, and release.

The Physical Studio Woodwind CLAP bundle exposes Breath (11), Tongue
Hardness (18), Room (91), and Distance (93) as normalized parameters across
its flute and reed profiles. To compare tonguing at a fixed dynamic, use the
same descriptor for both builds and set parameter 18 on one candidate.
Run `verify_hosted_profiles.py <pulp> <build> <output> --woodwind` to check the
exact descriptor IDs and render a representative note for each profile.

For tuning bow or breath response, include low, middle, and high notes and
repeat the comparison at several control settings. Compare the four attack
windows and the sustain level span alongside harmonic balance. The span is
the difference between the 90th- and 10th-percentile levels of 50 ms sustain
frames. The report flags octave dominance when even harmonics carry at
least half of the measured sustain spectrum and odd harmonics carry at most
2%. Check flagged takes by ear before using their similarity scores to
choose settings. The sustain band levels show where a candidate gains or loses energy across
registers. Each is relative to total sustain spectrum power and has a −100 dB
floor. Compare them alongside the absolute sustain level to distinguish
spectral balance from gain changes. Reserve some notes and settings for a validation pass
after choosing a candidate.

Sustain centroid span measures the 90th-to-10th percentile spread of
power-weighted spectral centroids across overlapping 100 ms sustain frames.
Read it alongside sustain level span to distinguish shifts in spectral
balance from changes in loudness. Use the range of reference repeats as
context for both measures.

Pass `--baseline 'Build A'` when every row contains that candidate label and
another build or setting. The report counts matched rows that moved closer to
or farther from the range of the reference repeats for each metric. Values
inside that range have zero distance. The median change retains the metric's
units, and a negative value means the distance narrowed. Use the per-metric
results to see tradeoffs across notes and controls. The JSON report also
includes `paired_changes_by_note` so an improvement in one register is visible
when the aggregate moves in the opposite direction.

To measure the response to a control change, add
`"sweep": {"control": "Bow position", "step": 30}` to each sweep row.
Use the same control name, MIDI note, velocity, and candidate labels for
the steps in a sweep. Hold the other controls fixed. The report measures
signed differences between adjacent steps, including sustain level and
spectral centroid. It bounds each reference difference using the repeats
at both steps. An opposite-direction flag requires that all possible
changes between those repeats agree on the reference direction.
The distances retain each metric's units. With `--baseline`, the JSON report's
`paired_sweep_changes` counts intervals where a revision moved closer to or
farther from the reference's control response, grouped by control and metric.

Generate a local listening page from the same comparison matrix:

```sh
python3 tools/reference-ab/listen_character_matrix.py \
  comparison/character-matrix.json comparison/listening
```

Open `comparison/listening/index.html` in a browser. Each row has a named
reference and shuffled, level-matched takes, including a hidden reference repeat.
Set `reference_label` on a comparison row to name the reference button and
the repeat in the reveal panel.
For longer excerpts, pass `--hold-seconds 5` for WAVs with a five-second hold
and five-second release. All takes in the matrix must use that duration.
Pass `--match-sweep-at 50` to match sustain at step 50 and keep each lane's
relative loudness at the other steps. Every sweep in that matrix must include
the chosen step. Take numbers stay fixed within each sweep, so listeners can
follow one candidate across knob settings before revealing its identity.
Revealing a row locks choices for the entire sweep. Rows outside a sweep
still match and reveal individually.

Pick the closest take before revealing the labels. ViSQOL scores estimate
similarity to a reference. Use the listening page to judge tone and realism. Use `--named` when you want
to see the track labels during playback.
Pass `--both` to generate one entry page with named buttons and a link to
switch directly to the blind test. The blind page links back to labeled A/B.
Use `--both --no-reference-repeat` when only one independent reference take is
available. The blind page shuffles the candidate tracks and keeps the labeled
reference available in similarity mode. No hidden reference control is added.

Choose the closest take in each row, then use **Export choices** to save a
local JSON ballot. The ballot records the matrix digest, any sweep anchor,
selected settings, hidden-reference picks, and which choices were revealed. Run separate ballots for different listeners.

Pass `--judgment realism` to present only numbered takes and ask which sounds
most like a real instrument. The anonymous reference repeat remains in the
lineup. Use a fresh page for each judgment and collect responses before
revealing labels. The ballot records the judgment so realism votes can be
reported independently of closest-match votes. ViSQOL can provide a
reference-similarity score for the same clips.

### Compare matching moments of a held note

A whole-take ViSQOL audio score allows timing adjustments. Its chosen patches may
skip the initial bow or match a release to a different part of the note. To
compare the same part of each performance, run this on a character matrix.

```sh
uv run --no-project --with visqol-python==3.8.0 --with soundfile --with numpy \
  python tools/reference-ab/phase_similarity.py character-matrix.json phases.json
```

The analysis uses the ViSQOL auditory filter bank and NSIM similarity function
with fixed windows. It compares the first 280 ms, sustain from 500 to 1400 ms,
and release from 1500 to 2400 ms. All takes use the matrix latency offsets and
matched sustained mono levels. Pass the same `--hold-seconds` to the renderer,
listening page, and phase report for longer notes. Two distinct reference
takes supply one repeat comparison. Byte-identical files count as one take,
and the report preserves their hashes. A single distinct take still supports
candidate comparison. Its repeat-based numbers are null. Check stereo width
separately.

Each phase reports the average similarity of reference repeats and the average
candidate similarity against those references. Positive gaps indicate lower
similarity than the reference repeats. The largest gaps include center frequencies
and median candidate level minus reference level in dB. Examine those bands in
nearby notes before adjusting a parameter. These are diagnostic measurements.
They do not predict listener preference or give a MOS rating.
