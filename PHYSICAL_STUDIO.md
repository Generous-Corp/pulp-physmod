# Physical Studio UI contract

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
