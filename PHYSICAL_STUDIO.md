# Physical Studio UI contract

## QA status — 2026-12-13

The Cello slice currently has a verified imported 1280×800 surface, responsive
letterboxed geometry, native knob drag, keyboard and musical-typing note input,
stage gesture input, active-note string motion, and native header hit targets.
The standalone surface has been checked live for artwork presence and upright
orientation. AU validation and CLAP validation pass. Candidate offline renders
are audible at the tested sample-rate and block-size combinations.

Remaining release gates are the full imported-state interaction receipt across
all authored controls and pages, additional instrument surfaces, signed and
notarized artifacts, and an audible installed-reference render for private A/B
quality comparison. A silent reference remains an unverified comparison and
does not become a quality verdict.

The instrument UI is schema-driven. Each file in `profiles/` describes the
controls, ranges, gestures, and host parameter bindings for one processor. The
profile is a product contract and is kept separate from the DSP implementation
and from any authored canvas fixture.

## Design import boundary

The Physical Studio authoring flow may begin with a browser or canvas document.
That document is imported into DesignIR during development. A shipped plugin
must carry the resulting native design or use a native `pulp::view` tree. It
does not start a browser, read an authoring file from disk, or depend on a
canvas runtime at plugin load time.

The native path follows the reusable Pulp design pattern.

1. Read the root size from the imported design so the editor and document share
   one viewport contract.
2. Materialize a native view tree from the DesignIR.
3. Bind controls in a separate binding context using stable parameter keys.
4. Render through `Processor::create_view()` and through the format adapter in
   headless checks. A screenshot of an importer is not evidence that a shipped
   editor is wired.

### Import and A/B proof

A Claude Design `.dc.html` file is an authoring input, not a runtime asset. The
export supplied to this repository must be self-contained, including its local
canvas support script, fonts or other local assets, and resolved template data.
An export that reports a missing resource, unresolved template value, or browser
console error is rejected. Do not work around that failure by switching to the
legacy offline parser because it cannot prove CSS layout, SVG effects, or dynamic
state.

Run the current Pulp importer from the design export directory. It evaluates the
source in isolated Chromium, writes versioned DesignIR, and renders the same
accepted frame through Skia for the native comparison:

```sh
mkdir -p build/design-import
pulp-import-design --file /path/to/Instrument.dc.html \
  --emit ir-json --output build/design-import/instrument.ir.json \
  --validate --screenshot-backend skia \
  --dump-layout build/design-import/instrument.layout.json \
  --import-report build/design-import/instrument.report.json \
  --strict-fidelity --fail-on-unresolved --fail-on-unvalidated
```

The browser capture is the reference. Keep its render and the Skia render with
the import artifacts, then inspect layout deltas and the import report before
changing native code. The release gate is the native `pulp::view` or baked C++
materialization rendered by the plugin host, with the same profile bindings. A
canvas screenshot, a generated HTML page, or a profile that merely names a
control does not satisfy this gate.

## Interaction acceptance

Every visible control in an imported surface must have a native interaction
owner. A faithful browser capture can provide artwork, but it cannot own
parameter state or input. The acceptance proof exercises each control through
the shipped view, observes the bound parameter change, and checks that the
rendered state updates. The same rule applies to keyboard notes, bend, vibrato,
expression, articulation, mode switches, and instrument selection. Transparent
hit targets are an integration seam during migration, not the final visual
implementation.

The profile validator enforces the same separation. Every advertised parameter
has an explicit engine binding and an implementation status. A control is not
added to the profile until the processor exposes it. Telemetry and pedal
surfaces currently declare `unavailable` rather than pretending to be live.

## Extending the catalog

Add a profile JSON and keep its `hostId` stable. Put the profile's five or fewer
primary controls in `layout.controls`, and keep secondary controls in `params`
until the shell has a deliberate place for them. Run:

```sh
python3 tools/validate_profiles.py profiles
```

The CMake test `physmod-profile-schema` runs the same check when the test suite
is enabled. The profile contract is deliberately independent of the installed
Pulp SDK, so it can catch UI drift before a native build is available.

## Ambitious instrument roadmap

Every authored board in the Physical Studio catalog is a landing candidate. A
board becomes shippable when its profile, processor, native imported view,
interaction proof, and audio-quality receipt all exist. A visual board without
an engine remains an explicit unavailable profile until its processor is built.

### Wave 1 — reference-matched bowed sections

- Cello Section
- Violin Section
- Viola Section
- Double Bass Section

These share the bowed-string shell and receive the first private host A/B
matrix. Each comparison uses identical MIDI phrases, tuning, velocity curve,
sample rate, block sizes, articulation state, loudness alignment, and Audio
Quality Lab measurements.

### Wave 2 — modeled winds and brass

- Flute, Alto Flute, Bass Flute, and Piccolo
- Clarinet and Bass Clarinet
- Oboe, English Horn, Bassoon, and Contrabassoon
- Soprano, Alto, Tenor, and Baritone Saxophone
- Trumpet, Piccolo Trumpet, Flugelhorn, and French Horn
- Trombone, Alto Trombone, Bass Trombone, Euphonium, and Tuba

Each instrument gets a stable profile and a processor-specific control map.
Matching installed reference instruments are preferred for private calibration.
The shared shell does not advertise controls the engine cannot implement.

### Wave 3 — plucked, struck, and keyboard instruments

- Acoustic and electric guitar boards
- Plucked-string and monochord boards
- Prepared piano and plate cello
- Modal mallets and resonators
- Gong and other pitched percussion
- Analog drum and the complete PulpKit family

These use the PMS catalog and its physical-modeling patterns where no
reference-matched instrument is available. PMS-derived code and artwork remain
licensed and credited in the private product repository.

### Wave 4 — experimental and user-defined models

- VariFlute-style bore, material, and size synthesis
- Organ and accordion views with bellows controls
- Additional modal, plate, and prepared-string instruments
- User-authored profile bundles using stable host IDs and the DesignIR import
  path

The private comparison harness stores renders, frequency-response and spectral
metrics, null/alignment results, parameter sweeps, and host receipts separately
from public source and release notes. Reference names never become product
runtime dependencies.

## PMS bowed-string learnings

The PMS bowed-string implementation provides several independently useful model
patterns for later calibration. Its string loss is expressed per period, which
keeps decay behavior consistent across registers. Its bridge path combines a
frequency-shaped termination with passive body admittance, and its nut path uses
stiff-string dispersion filters. The bow junction runs oversampled with a
hysteretic stick-slip state, then decimates to the output rate. Release behavior
separates hair-on-string damping from a lifted bow, so note-off character stays
expressive.

These are implementation candidates for the shared bowed engine. They require a
measured regression at each change across sample rates, block sizes, onset,
sustain, release, and pitch stability. The current Cello engine already has
per-period decay mapping and bounded friction. Bridge admittance, dispersion,
and oversampled junction behavior remain unimplemented candidates. PMS source
and artwork stay under their recorded license and provenance notices.

## Host A/B quality matrix

The private host render is the source of truth for plugin audio comparisons.
For each instrument and reference pair, render the same MIDI phrase through the
same format host with 32, 64, 128, 256, 512, and 1024 frame blocks at 44.1,
48, 96, 176.4, and 192 kHz where the format supports them. Keep a five-second
sustain window for bowed or wind instruments so onset and steady-state behavior
are both measured. Record peak, RMS, loudness, DC, silence runs, finite values,
frequency, spectral centroid, harmonic energy, alignment, and parameter-sweep
results with the Audio Quality Lab.

A reference render that is silent, unavailable, or license-gated is recorded as
an unverified reference-host result. It cannot be used as a quality pass or a
quality failure. The host receipt retains the exact bundle path, format, unique
ID, source/build identity, sample rate, block size, MIDI phrase, and output
metrics so a later installed or activated reference can be rendered without
changing the comparison protocol.

## Shared interaction and motion architecture

The authored Claude board is the source of truth for visible layout, labels,
control states, stage motion, and interaction feedback. PMS patterns can inform
an engine or a missing motion primitive only when the authored board does not
supply one. PMS never replaces an authored control or changes its semantics.

The native shell is organized around shared roles rather than instrument-
specific widget trees:

- `InstrumentSurface` owns the root viewport, stage renderer, header, Easy/Pro
  mode, and state transitions.
- `ParameterControl` owns a stable host ID, normalized value, range display,
  pointer drag, wheel, keyboard accessibility, modulation source, and visible
  value feedback.
- `PerformanceKeyboard` owns note-on/off routing, pressed-key highlighting,
  octave range, velocity, and keyboard focus.
- `ExpressionLane` owns bend, vibrato, expression, and controller gestures with
  the same pointer and MIDI/MPE mapping.
- `ArticulationPicker` owns Arco, Pizzicato, Tremolo, Harmonics, and equivalent
  instrument-specific choices through a shared enum/state contract.
- `StageMotion` owns authored animation state such as bow travel, vibrating
  strings, resonator motion, drum membranes, and key or valve movement. It reads
  lock-free telemetry snapshots from the processor and fails closed to a stable
  authored idle pose when telemetry is unavailable.
- `NativeImportBindingContext` resolves all controls by stable profile keys and
  records unresolved bindings as failures. Positional or bitmap-only controls do
  not count as shipped interaction.

Every visible state in the browser capture must have a native state owner. A
pressed key must highlight, a parameter drag must update both the processor and
its visible readout, a gesture must move its lane or stage, and a mode or
articulation change must be observable in the rendered view. Knob paint bounds
include the full glow and arc ink, with no parent clip truncating the authored
highlight. An asymmetric screenshot and an interaction receipt cover this
contract for every imported board.

### Per-instrument state and automation

The shell persists display choices, selected Easy/Pro mode, visible control
selection, articulation, keyboard range, and stage view per plugin state blob.
These are instance state values with stable schema keys, so one instrument's
view choices never leak into another instrument or another plugin family.

Every audible performance control remains host-automatable. Bow pressure,
bow position, vibrato depth and rate, expression, bend, articulation, and
future stage controls use the same normalized parameter and MIDI/MPE mapping in
the UI, plugin formats, state restore, and offline host renderer. UI motion is
derived from the same parameter and telemetry snapshots used by audio, so
automation moves the visible bow, strings, keys, valves, or resonator without
creating a second unsynchronized state path.

### Private comparison matrix

The checked-in `tools/reference-ab/matrix.example.json` is a reference-free
schema for local A/B runs. Copy it outside the repository, set the candidate
and installed-reference paths through environment variables, then validate it
with `tools/reference-ab/validate_matrix.py`. The validator fails closed on
unresolved variables, missing bundles, malformed pairs, or an unknown schema
version. Keep the copied matrix, rendered WAVs, host receipts, and quality-lab
reports outside the product repository. Each receipt must include the exact
bundle path, inode and SHA-256, format, sample rate, block size, MIDI stimulus,
and whether the reference produced audible output. A silent or unavailable
reference remains `unverified`, and never becomes a quality verdict.

## Automated QA receipt

The repository includes one fail-closed orchestration entry point for the
repeatable local gates. It validates profiles, runs the configured CTest suite,
checks every AU, CLAP, VST3, and standalone bundle, and writes a JSON receipt.
It does not convert missing artifacts or skipped profiling into a pass.

```sh
python3 tools/qa/physical_studio_qa.py \
  --build-dir build \
  --report build/qa/physical-studio-qa.json
```

Pass an authoring export to run the strict browser-backed DesignIR gate in the
same receipt. The importer must resolve all local resources and templates and
must produce validated IR, layout, and import-report artifacts.

```sh
python3 tools/qa/physical_studio_qa.py \
  --build-dir build \
  --design-file /path/to/Instrument.dc.html \
  --importer pulp-import-design
```

Add `--allow-browser-network` only for exports that intentionally reference
public resources such as hosted fonts. The strict unresolved-resource gate still
rejects missing local components and runtime failures.

When a concrete performance question exists, provide a checked-in Perfetto
configuration and request a trace explicitly. A missing or invalid trace
configuration fails a required trace run and is recorded separately from the
audio and interaction gates.

```sh
python3 tools/qa/physical_studio_qa.py \
  --build-dir build \
  --trace-config path/to/trace-config.pbtxt \
  --trace-output build/qa/physical-studio.pftrace \
  --require-perfetto
```
