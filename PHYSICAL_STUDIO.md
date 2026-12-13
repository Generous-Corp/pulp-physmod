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
