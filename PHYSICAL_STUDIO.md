# Physical Studio UI contract

The macOS QA suite runs the eight imported standalone editors and checks
their native frames, input handling, and audio. The same verifiers run on the
apps extracted from the installer. The hosted CLAP suite checks all 37
BowedString, Trumpet, and Woodwind descriptors. BowedString compares the
vibrating and released string spans against the resting frame for each of its
eight profiles.

For publication, verify live input and presentation on the candidate app,
then sign and notarize a build made with a distribution-eligible Pulp SDK.
Keep private listening results tied to the corresponding hosted renders.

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


### BowedString Vellum development build

Use the Vellum checkout that supplies the embedded application host and its
matching SDK. The capture command stages the export, adds stable identities and
the static artwork boundary to the copy, and records the browser actions with
each imported state.

```sh
python3 tools/qa/capture_imported_editor.py "$vellum" "$export/Instrument.dc.html" "$proof"
node tools/qa/build_imported_editor.mjs "$vellum" \
  "$proof/easy/project" "$proof/bow/project" "$proof/physical-studio.js" \
  "$proof/strings/project" "$proof/body/project" "$proof/space/project" "$proof/pinned/project"
```

Configure the BowedString build with
`-DPHYSMOD_VELLUM_BUNDLE="$proof/physical-studio.js"` and
`-DVellum_DIR="$vellum_sdk/lib/cmake/Vellum"`. Build `BowedString_Standalone`
through the governed build command. Run the resulting app executable with
`--verify-imported-ui "$proof/standalone"` to check the packaged editor off-screen.
The verifier writes Skia frames and a Perfetto-compatible interaction trace.
Query the `mouseDragged` slices separately from the PNG readbacks. The drag
slices time Cocoa dispatch through native tree updates. Window presentation
happens on the display link and is outside those slices.
The bundle builder writes `<bundle>.interaction-audit.json` by comparing
authored browser gestures with the assembled native event bindings. Pass
`--strict-interactions` as the final builder argument to refuse a bundle
when a capture has missing evidence or a required gesture has no binding.
Successful strict builds also write `<bundle>.binding-overlays.json` with the
resolved action names from the running editor for each captured state. To
verify the same design through the Pulp CLI, use these overlays for a fresh
capture and assemble the resulting projects with the same bundle command.

```sh
python3 tools/qa/capture_imported_editor.py "$vellum" "$export/Instrument.dc.html" "$fresh" \
  --pulp "$pulp" --binding-overlays "$proof/physical-studio.js.binding-overlays.json"
```

Every strict capture runs `pulp import-design --project` with
`--fail-on-unbound-interactions`, `--fail-on-unbound-buttons` and
`--fail-on-unresolved-svg` for each state. The export's preset buttons have
no authored events. Each editor binds both arrows and the preset name to
cycle through the current sound and two instrument-specific variations.
Returning to the original restores just the affected parameters. Check that removing the
previous preset binding fails with `unbound_browser_buttons` before any
materialization. Use a Pulp CLI that routes `--project` to Vellum and a
Vellum CLI that supports these flags. A
`could not infer the design source` error from the legacy importer's
`--file` help indicates that the installed Pulp CLI lacks project routing.
For a development run, point `--pulp` at the rebuilt `pulp-cpp`, or set
`PULP_RS_CPP_BINARY` when running through the Rust front end.

### Capturing the full collection

Use a clean product checkout, a published Pulp SDK and the Vellum checkout
pinned by that SDK. Install the UI builder with `npm ci` in Vellum's
`packages/vellum-ui` directory. Set `VELLUM_CHROME_PATH` to the pinned
Chrome executable and keep captures and staged output outside the checkout.

```sh
python3 tools/qa/studio_imports.py --export "$export" --pms "$pms" \
  --vellum "$vellum" --sdk "$sdk" --captures "$proof/captures" --output "$proof/bundles"
```

The first check runs a JSX transform with the locked esbuild version.
After an interruption, repeat the command with `--resume`. The importer
checks the source revisions, CLI binaries, plate manifest, browser, build
tools and exported files before reusing a profile. It verifies each saved
profile against its receipt and preserves interrupted projects for diagnosis.
Use `--stage-only` to rebuild from a complete set of verified captures.
Choose a fresh output directory for either command. Changed inputs or old
captures without receipts need a fresh capture directory.

All profiles are rebuilt and compared byte for byte before the output
directory appears. Replay both Cello designs with the captured Node and
Chrome executables. The release check matches their versions or file hashes
to the capture receipt and checks esbuild against the packaged Vellum lock.
It rejects links in the editor resources, even when their targets look
identical. A successful capture still needs native and hosted tests.

### Verifying the imported controls

Inspect the six import reports before treating the packaged test as release
evidence. Remove one required gesture from a copy of the overlay to check
failure handling. The strict importer should exit 5 with
`unbound_browser_interactions` before materializing the affected view.

For development builds with an instrument picker, capture Violin, Viola, and
Double Bass with `--solo-plate` and the matching PMS solo SVG. Assemble each
capture with the same bundle command. Place the resulting bundles and sidecars
in one directory under the names `violin.js`, `viola.js`, and `double-bass.js`,
and pass that directory as `-DPHYSMOD_VELLUM_STRING_BUNDLES`. Use the Cello
capture as the primary `PHYSMOD_VELLUM_BUNDLE`. The verifier switches all eight
solo and section entries inside its single hidden window. It checks voice
release, artwork, QWERTY playback and bowing after each switch, and captures
the string stage at rest, while vibrating and after release. The picker keeps
each profile’s Easy pins for the lifetime of the editor. The verifier returns
to every profile and drags its restored Bow Speed pin.

When staging a plate, keep the playable string span and its shadow together in
the live SVG. Keep the body and the string segments outside the playable span
in the static artwork. The PMS staging step takes each string's nut and bridge
coordinates from the plate and checks for one corresponding shadow path before
trimming the static span. Use those same four coordinates for the resting line,
vibration endpoints and pointer hit testing. The authored Cello uses horizontal
strings. Staging reads their heights and playable span from the export and joins
them to the fixed tail segments at the bridge. The bundle builder checks the imported
endpoints, highlight geometry, and moving shadow in each captured state.

The bowed instrument's Body controls shape the pickup signal before room
simulation. Body Size shifts the body mode and tilts the overall response.
Wood adjusts upper-partial radiation. Resonance changes the level of a
profile-dependent body band, and Wolf Tone changes beating in a narrow band
near the body mode. The wolf effect approximates the audible beating without
feeding the body back into the string waveguide. The authored defaults leave the
existing voicings neutral.

Pro Studio groups the adjustable settings into Bow, Strings, Body and Space.
Pin individual settings to Easy when they belong in the performance view.
Run the standalone executable with `--verify-bow-controls <evidence-directory>`
to click all 22 sliders to 15%, drag each thumb to 85%, and click back to
15%, rendering a take at each stop. The check requires a reproducible low take, a changed high take
and a working Easy-mode pinned dial for every slider. It also checks that
stereo width affects side energy and that increasing String damping shortens
release. The evidence directory contains WAVs and screenshots for each take.
Standalone QA runs this check automatically for BowedString and records the
66 take hashes in the receipt. The package builder checks those hashes before
staging and repeats the native check when verifying the extracted apps.

When evaluating the range by ear, use the part of the note the control acts
on. Finger Noise is a short note-on transient, String damping is most apparent
after note-off, and Early Reflections and Tail require Room to be enabled.

For section audio comparisons, run the packaged executable with
`--render-section-ab "$proof/section-audio"`. This mounts the editor
off-screen, selects each Section through the standalone picker, and writes
stereo 48 kHz float WAVs at MIDI 57, 60 and 62. It processes 512-frame
blocks with an initial discarded block containing CC7, CC11 and CC2 at 100,
followed by a velocity-100 note, a five-second hold and a five-second release.
Append MIDI note numbers to run a different sweep. For example,
`--render-section-ab "$proof/section-audio" 60 61 62 63 64 65 67` probes
the Violin Section middle register and neighboring notes. Capture each
reference in the Pulp AU probe using the same events and `--warmup-ms 2000`.
Keep the reference WAVs private. For a before/after comparison, pass the
candidate WAVs, the repeated reference WAVs and the AU probe's reported
latency to `tools/qa/compare_section_audio.py` to measure held RMS and early
release relative to the held level.

## Interaction acceptance

The export calls its B-flat Trumpet variant `reed`. Use
`capture_imported_editor.py --trumpet` with `Instrument.dc.html` to capture
Easy, the four Pro Studio tabs, and Easy with Breath Noise pinned. The
staged copy identifies the playable stage, valve stems and caps, air path,
and bell so native actions and paint updates can target those elements.

For a local Trumpet build, configure `PHYSMOD_PMS_SOURCE` with the PMS
checkout. Cargo links the PMS brass engine for B-flat, C, and piccolo
trumpet, B-flat and E-flat flugelhorn, French horn in F and B-flat,
Euphonium, E-flat Tuba, Bass Tuba, and five trombones (alto, tenor,
tenor-bass, bass, and double bass).
Each has its own CLAP descriptor. To build the Trumpet standalone,
assemble its six captures and configure `PHYSMOD_TRUMPET_VELLUM_BUNDLE`
with the resulting JS file. For the additional profiles, use the matching
PMS SVG with `capture_imported_editor.py --trumpet-plate`, then point
`PHYSMOD_TRUMPET_VARIANT_BUNDLES` at the generated JS bundles and image
sidecars.

```sh
node tools/qa/build_imported_editor.mjs --trumpet "$vellum" \
  "$capture/easy/project" "$capture/breath/project" "$bundle" \
  "$capture/tube/project" "$capture/mute/project" "$capture/space/project" \
  "$capture/pinned/project" --strict-interactions
```

Use the emitted binding overlays with `capture_imported_editor.py --trumpet
--pulp "$pulp" --binding-overlays "$bundle.binding-overlays.json"` to verify
fresh imports through Pulp. The packaged `--verify-imported-ui` command checks
performance gestures, all Pro sliders, and pinning off-screen. Pass an output
directory to retain the Skia frames.

For the other brass profiles, substitute `--trumpet-plate` for `--trumpet` and
pass the matching PMS plate from `docs/pms-studio/svg_plates`. Repeat
the six-state assembly and strict Pulp recapture for each plate, then copy
each profile's JS bundle and image sidecar into
`PHYSMOD_TRUMPET_VARIANT_BUNDLES`. Trombone plates use separate body and
slide images from the PMS manifest. Dragging the slide changes between
seven semitone positions while the engine transitions legato.
The standalone verifier selects each profile in the same window and checks
voice switching, all 14 Pro sliders, pinning and pinned-dial edits on each
profile, and the piccolo's fourth valve. For trombones it checks six
semitones of slide travel, sustained artwork position after release, and
restoration of the keyboard breath setting. With an output directory, it
writes a Perfetto-compatible trace of native pointer dispatch alongside
the Skia frames.

C and Piccolo use longer PMS mouth-pressure release constants than the
PMS factory voicings. Verify the change against the installed reference with matched MIDI
65, 67, 69, 72 and 74 at velocity 100 and identical five-second holds.
The attack and sustain WAV payload through note-off should remain byte
identical to the baseline. Also check a G4, C5, G4 phrase with 40 ms
gaps to verify that short rests still allow clean pitch changes.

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

## Woodwind

The Woodwind standalone uses the exported wind studio with the matching PMS
plate and engine for each of its 14 flute and reed models. Select an instrument
in the same window. Stage drags vary breath at the held pitch. Easy controls
include the keyboard, breath pedal, pitch bend, and four tonguing presets.
Pro Studio exposes 13 controls that can be pinned to Easy.

Capture each woodwind with `capture_imported_editor.py --woodwind-plate` and
assemble the Easy, Breath, Resonance, Performance, Space, and pinned captures
using `build_imported_editor.mjs --trumpet --strict-interactions`. The positional
arguments match the brass builder. Recapture through `pulp import-design` with
the generated binding overlays. Set `PHYSMOD_WOODWIND_VELLUM_BUNDLES` to the
directory of strictly verified bundles and image sidecars. The native QA
verifier switches through all 14 models, checks the controls and audio, and
retains Skia frames and a Perfetto-compatible pointer trace.

## Rebuilding an editor from a fresh export

Generate browser bindings and run the strict Pulp import in one command.

```sh
python3 tools/qa/capture_imported_editor.py "$vellum" \
  "$export/Instrument.dc.html" "$proof" --pulp "$pulp" --bundle physical-studio.js
```

The first capture discovers bindings for this export. The second capture
checks those bindings through Pulp with unresolved interactions, buttons,
and SVGs treated as errors. Use the bundle in the proof directory after the
command succeeds. The capture options above also select the artwork or
wrapper and its matching Pro Studio views.
For a wrapper that imports one supported Instrument profile, the tool selects
the matching editor from the `profile` attribute. This works when the wrapper
is renamed. An explicit artwork option selects the corresponding instrument.
The tool rejects ambiguous or unsupported wrappers before running Chromium.
`CelloPMS.dc.html` uses the exported PMS plate and the same bowed engine.
The capture verifies the live string, highlight, and outline against the
exported bridge and nut coordinates. Use the resulting bundle as the existing
BowedString app's editor to audition this plate.

## Installer verification

The standalone receipt includes hashes of resting, vibrating and released
frames for the four solo strings and their four sections. The native verifier
compares the string span within those frames. Packaging rechecks the hashes
and requires the instrument picker resources. Signed releases require the full
QA receipt with passing instrument tests and the woodwind suite. Developer ID
signing also requires the live, Forge and REAPER evidence from that candidate.

Build a QA package after the standalone suite passes.

```sh
tools/package.sh --verified-build "$build" --receipt "$receipt" --out "$package"
```

The packager
expands the finished archive and compares bytes, symlink targets, and install
paths against staging. The signed path compares against the staging copies
sealed by the combined installer recipe.
Before exposing the installer, the packager opens the extracted BowedString
AU through its Cocoa editor factory and checks that a Bow Pressure drag changes
the AU parameter. This runs against the extracted component without installing it.

Keep each external report with its original files. The live directory contains
the four trace folders, including the raw Metal clocks. In the Forge
qualification directory keep `consumer.json`, the focused, legacy, full and
targeted CTest XML files, and `build/hosted.json` with `build/assertions.xml`.
The host uses the qualified Forge build with Pulp 1.310.0. Its receipt records
the Studio producer SDK separately. In the REAPER replay directory keep
`reaper-viewport.json`, the approved unobstructed desktop as `reference.png`,
the gesture script in `vm-private/paired.py` and the complete `guest/pair` tree.
Keep the raw evidence private. A rehearsal or an earlier candidate cannot
authorize signing.

After the release checks and `pulp ship doctor` pass, supply the three reports
and a fresh runtime evidence directory when signing.

```sh
tools/package.sh --verified-build "$build" --receipt "$receipt" --out "$package" \
  --runtime-evidence "$evidence" --live-receipt "$trace_output/receipt.json" \
  --forge-receipt "$forge_qualification/build/hosted.json" \
  --reaper-receipt "$reaper_replay/reaper-viewport.json" \
  --sign-app "$app_identity" --sign-installer "$installer_identity" --notarize
```

The packager rechecks these files before signing. The runtime receipt records
the hashes of the full QA report and each external report. It also retains
the package digest, verifier logs and native frames. Every extracted app runs
`--verify-imported-ui` from `/` before submission and again after stapling.
For an unsigned QA package, `--runtime-evidence` is optional. Unsigned builds
must show package-local Vellum libraries in
the dyld trace. Hardened signed apps may suppress that trace, in which case
the receipt records an empty library list alongside the native test result.
The CLAP host can render directly from the expanded package's
`Library/Audio/Plug-Ins/CLAP` payload. To use the same descriptor checks for a
flat installer, pass the extracted plug-in directory to the host verifier:

```sh
pkgutil --expand-full "$package" "$expanded"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=tools/reference-ab python3 - "$pulp" "$expanded" "$audio_evidence" <<'PYTHON'
import json
from pathlib import Path
import sys
from verify_hosted_profiles import BRASS_IDS, STRING_IDS, WOODWIND_NOTES, verify

pulp, expanded, output = (Path(arg).resolve() for arg in sys.argv[1:])
bundles = expanded / "Payload/Library/Audio/Plug-Ins/CLAP"
output.mkdir(parents=True)
results = {}
for name, identifiers, notes in (
    ("BowedString", STRING_IDS, None),
    ("Trumpet", BRASS_IDS, None),
    ("Woodwind", tuple(WOODWIND_NOTES), WOODWIND_NOTES),
):
    results[name] = verify(pulp, bundles / f"{name}.clap", identifiers, output, notes)
(output / "hosted-profiles.json").write_text(json.dumps(results, indent=2) + "\n")
PYTHON
```

The browser check holds the left button through two complete Bow Pressure
sweeps in each original design. It records the 96 pointer offsets, SVG needle
positions, readouts and capture state. A hover after release must leave the
value unchanged. A short drag inside the control cannot establish capture.

For the isolated REAPER CLAP replay, check the host PID, loaded plug-in inode
and executable digest before sending input. The floating-window flag can be
true before the dial is painted. Call `wait_for_pressure_canvas` with a
passive screen capture function, the known editor width in pixels and an
unobstructed desktop loaded with `load_reference(path, sha256)`. Review
and freeze that separate reference before testing. Wait for two uncovered
frames at the starting value without activating the editor. A host dialog
can cover most of the instrument while leaving the needle visible. Save
`first.png`, make one 108-pixel upward drag, release, and save
`first-after.png`. Keep the original and saved projects, editor status and
release marker in the same directory. Verify against the frozen project's
digest recorded before the run.

```sh
python3 tools/qa/verify_reaper_pressure.py "$replay" \
  --project-sha256 "$frozen_sha256" --upward-pixels 108 --backing-scale 2 \
  --reference-path "$clear_desktop" --reference-sha256 "$clear_sha256"
```

This check uses the 2048 by 1536 replay desktop with the editor at the
origin. It derives the expected parameter step from the saved canvas size.
The needle, first host value and saved state must agree. A changed label
alone, a second drag or an edit to another control fails the check.
Verify the offline render and note release separately.

Measure the verified BowedString app with a silent offscreen replay by default.
Use the Vellum checkout matching the build, the full QA receipt and a fresh
evidence directory. The check compares each browser sample with the same
step in Vellum's GestureTracker and the standalone parameter trace. These
samples describe the control state. Display timing needs the live check.

```sh
python3 tools/qa/verify_bow_trace.py "$app" "$qa_receipt" "$trace_processor_shell" "$vellum" "$trace_output"
```

For signing, add both `--live-bow --live-drag` to the command in a fresh
directory on a dedicated unlocked display. Keep each silent window fully
visible during its capture. The live pressure sweep must match all 96 steps
of the offscreen sweep.
The live gate checks the editor layer’s Metal presentation times, Perfetto
intervals, continuous visibility and the first non-silent software audio block.
An occluded run or a virtual GPU that supplies callbacks without timestamps
cannot pass. The first newly acquired drawable after the press measures
presentation. The separate offscreen PNG comparison proves a visual change.
Neither time measures the hardware audio path. Keep the receipt and raw clocks
with the exact executable and QA hashes.

## Prepared Piano reference capture

Run the staging tool against the original wrapper and its local export
dependencies. It annotates the staged copy of `Instrument.dc.html` and
keeps `PreparedPiano.dc.html` as the browser entry.

```sh
python3 tools/qa/capture_imported_editor.py "$vellum" \
  "$export/PreparedPiano.dc.html" "$proof" --prepared-piano
```

The capture includes Easy, all four Pro tabs, Easy with Hammer hardness
pinned, Easy after dragging the first bolt, and the Easy octave and range
strip states. The bolt must move along its string by the measured stage-space
equivalent of the browser drag. The tool checks all twelve string courses and highlights and writes
the measured positions to `preparation-drag.json`.

The processor exposes global preparation parameters and accepts note-specific
type and position overrides. The next strike of an edited note reads its
override. Other notes inherit the global preparation. All notes share the
global strength. The development bundle assembled by
`build_imported_editor.mjs --prepared-piano` passes updates from the imported
stage to the processor. Set `PHYSMOD_PREPARED_PIANO_VELLUM_BUNDLE` to that JS
file and run `--verify-imported-ui` on the resulting standalone. This checks
the string tap, dragging and releasing a bolt, mouse and QWERTY playback,
and the Hammer and Preparation knobs through to rendered audio. The Easy
knobs control hammer contact duration and preparation strength. The Pro
Hammer hardness slider and its pinned Easy dial share the Hammer parameter.
Easy can hold up to three pins for Pro controls with engine bindings. The
layout compacts the material selector to keep all five choices reachable.
Earlier saved Hammer hardness pins restore into the new pin list.
Strike point moves the excitation along the string, and Velocity curve changes
how MIDI velocity scales the excitation. Key noise adds a filtered 14 ms
mechanical attack without changing the string tail. Existing saved layouts
and the plugin default keep Key noise at zero. The authored standalone
default is 20%. The plugin defaults preserve the original
engine response. In Pro Preparations, Bolt mass varies the point loading,
Rattle varies the contact gap, and Rubber damping varies the decay of
damped modes. Mix with open blends independent prepared and open-string
responses at the same strike velocity. Its setting applies at the next
strike, so it leaves ringing notes alone. In Pro Strings, Inharmonicity
changes stiffness dispersion while anchoring the nominal fundamental. The Easy
and Pro sustain controls send the same CC64 pedal state. Released keyboard
notes ring while the pedal is down and damp when it lifts. The legacy plugin
render path keeps its one-shot behavior until the MIDI channel receives CC64. The verifier checks both mix
endpoints, the midpoint, the edited note, and an unaffected note.
It also exercises slider drag, pin, pinned dial drag, and unpin through
the staged native controls. Strict assembly checks the browser gesture
coverage for every bundled view. The strict CLI capture reuses the Easy
overlay for the moved bolt, octave and range states. The staged export gives
the key hit targets position-based IDs and names the Easy controls so their
bindings survive DOM insertions and register changes.
In the native editor, selecting Bolt, Screw, Rubber, Felt or None arms the
next string tap. The tap adds or replaces one preparation and auditions the
string. None removes the preparation and auditions the open string. This
extends the original selector, which changes its highlight without editing the
preparations. Rubber and Felt use the same engine damping model.

Pro Space Mic distance attenuates and filters the direct pickup. Stereo width
pans strings by pitch while preserving their mono sum. The standalone starts
at the authored 1.2 m and 70% width for new layouts. Pro Room sets the level
of Pulp's stereo room reverb and Tail sets its decay from 0.25 to 3.25 seconds.
Fresh layouts start at the authored Pro values of 40% and 1.6 seconds. The Easy
Lid dial and Pro Lid slider share an upper-frequency radiation filter before
the room response. The authored 80% opening is the reference response. Older
layouts and plugin defaults keep the previous close, centered, dry signal.
The zero Room setting bypasses the wet path. Easy Soft Pedal reduces hammer
excitation and lengthens contact at the next strike. MIDI CC67 applies the
same soft-pedal response on its incoming channel. The editor setting applies
across channels and is saved with the layout.

Pro Strings Unison detune splits the modeled paired courses above E2 by 0–10
cents around the nominal pitch on the next strike. Lower wound courses
remain single strings. Fresh standalone layouts start at the authored 2
cents. Older layouts and plugin defaults use the original single-bank sound
at zero cents. Duplex adds a short, undamped bridge-segment response from F3
upward. It uses three weak modes driven by a short pulse at the next strike.
Fresh standalone layouts use the authored 30% setting. Older layouts and CLAP
defaults keep it at zero.

Easy Sympathetic adds a weak bridge-driven response at three harmonically
related upper courses when their keys are held or sustain lifts their dampers.
Releasing the receiving key or sustain damps the resonance when both are up.
Fresh standalone layouts use the authored 45%. Older layouts and CLAP defaults
keep it at zero.

Easy pitch bend and Mod send channel-one MIDI to the same processor handlers
used by external pitch wheel and CC1. Bend moves a ringing note by up to
two semitones and springs back on release or cancel. Mod latches and applies
5.4 Hz vibrato. Both controls update the modal rotation without restarting
the string, and neutral controls preserve the original CLAP render.

The standalone saves preparation materials and positions, Hammer and
Preparation values, the active pins, and keyboard range in its
Application Support layout file. On reopen the
editor seeds a fresh packaged Vellum snapshot with those values. Active notes
and pointer gestures are transient. The verifier uses a separate layout file
inside its evidence directory.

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

For AU instruments that initialize asynchronously, the Pulp AU probe can run
the main run loop before sending MIDI. The Cello Section reference rendered
audibly with the following settings at the probe's 48 kHz and 512-frame defaults.
The CC messages are sent in a discarded block before the note.

```sh
pulp-au-instrument-probe --name "$PHYS_MOD_CELLO_REFERENCE_NAME" --note 60 --seconds 10 \
  --warmup-ms 2000 --cc 7=100 --cc 11=100 --cc 2=100 --out "$proof/reference.wav"
```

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

For a macOS build of the imported standalone apps, run the packaged interaction
and audio checks separately:

```sh
python3 tools/qa/physical_studio_qa.py \
  --build-dir build-ui-vellum --standalone-only
```

The receipt records executable and editor resource hashes and keeps each
verifier's log and frames. It covers offscreen interaction and audio. Visible
presentation, plug-in formats, and signing need their own evidence.

Pass an authoring export to run the strict browser-backed DesignIR gate in the
same receipt. The importer must resolve all local resources and templates and
must produce validated IR, layout, and import-report artifacts.

```sh
python3 tools/qa/physical_studio_qa.py \
  --build-dir build \
  --design-file /path/to/Instrument.dc.html \
  --importer pulp-import-design
```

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

### Installed BowedString Audio Unit

Run `swift tools/qa/verify_bowed_au.swift` on macOS to send A3 to the installed
Pulp BowedString instrument (aumu/PBoS/Pulp). Use `--preview` for a separately
registered BowedString Preview (aumu/PBpv/Pulp). The script does not install or
replace either component. It renders stereo offline at 48 kHz and checks the
quiet lead-in, sustained signal, peak headroom and tail after note-off.

This exercises the default solo cello. It does not exercise the section profiles
or verify the editor. The version printed is the Audio Component version, which
can be shared by different builds. To render a specific solo build, pass
`--solo path/to/BowedString.component`. The verifier loads that bundle's factory
under a process-local subtype and prints the binary it used.

### Cello Section desktop and CLAP comparison

Run the following with an unused output directory and a Pulp CLI that supports
hosted CLAP rendering.

```sh
uv run --no-project --with numpy --with soundfile python tools/qa/verify_cello_controls.py \
  "$pulp" "$build/bowed-string/BowedString.app" "$build/CLAP/BowedString.clap" "$output"
```

The offscreen picker selects Cello Section and renders A2 at five bow positions
and five pressures. With a rebuilt standalone, pass `--note 36` for C2 or
`--note 43` for G2 to check the same settings in the low register.
Each stereo channel must stay within 1% relative RMS error
of its hosted counterpart. The receipt records binary and audio hashes after
the sweep passes. This checks agreement between two builds of the same model.
It cannot establish listener preference or acoustic realism.

### Optional section Audio Unit for local listening

Configure with `-DPHYSMOD_CELLO_SECTION_AU_PREVIEW=ON` and build
`CelloSectionPreview_AU` to audition the section voice independently of the
solo instrument. This local target defaults to off. Its identifier is
`aumu/PCsp/Pulp`. It uses the plug-in editor and the same section processor as
the desktop picker and CLAP descriptor.

After installing the preview component, check it with `auval -v aumu PCsp Pulp`
and `swift tools/qa/verify_bowed_au.swift --section`. To test a freshly built
component in isolation, pass its path as the next argument. The verifier loads
that exact factory with a process-local subtype, so the installed component
stays available to other hosts. Set `PHYSMOD_AU_NOTE` to choose a MIDI note
(default 57). Use the same note in the CLAP render. Set
`PHYSMOD_AU_BOW_POSITION` to test an explicit Bow Position percentage. The
verifier reads the AU parameter back before the take and renders 440 blocks
to leave more time for release. For the corresponding CLAP render, pass
`--initial-param 5=<percentage> --duration-ms 4694 --block 512` and compare the first
225,280 stereo frames. Without an explicit position, use the default timing
below.

To compare both formats
from a fresh output directory, run the following from the repository root.

```sh
mkdir "$output" &&
PHYSMOD_AU_WAV="$output/au.wav" swift tools/qa/verify_bowed_au.swift --section &&
"$pulp" audio render --plugin "$build/CLAP/BowedString.clap" --format clap \
  --id com.pulp.bowed-string.cello-section --out "$output/clap.wav" \
  --in-channels 0 --sample-rate 48000 --duration-ms 3627 --wav-format float32 \
  --midi note:57,100,5120,76800 &&
uv run --no-project --with numpy --with soundfile python - "$output" <<'PY'
from pathlib import Path
import sys
import numpy as np
import soundfile as sf

au, a = sf.read(Path(sys.argv[1]) / "au.wav")
clap, b = sf.read(Path(sys.argv[1]) / "clap.wav")
if (a, b, au.shape, clap.shape) != (48000, 48000, (174080, 2), (174096, 2)):
    raise ValueError("Unexpected sample rates or durations")
# CLI duration rounds up to whole milliseconds. Compare the entire AU take.
if not np.array_equal(au, clap[:len(au)]):
    raise ValueError("AU and CLAP sample values differ")
PY
```
