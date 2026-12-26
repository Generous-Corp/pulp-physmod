"""Stage a macOS installer from verified imported standalone apps."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import plistlib
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from release_inputs import verify_release_inputs, verify_browser_inputs
from physical_studio_qa import (
    NATIVE_CLAP_PROFILES, PERCUSSION_AU_EDITOR_MODES, artifact_gate,
    au_audio_gates, au_editor_gate, bow_control_evidence, bowed_au_editor_gate,
    hosted_plugin_gates, imported_editor_gates, imported_editors, native_clap_editor_gates,
    payload_manifest, standalone_keyboard_evidence, string_evidence, wind_au_names,
)


def signed_manifest(path, before):
    """Allow only code seals to change when signing the private copies."""
    document = json.loads(path.read_text())
    if document.get("schema") != "pulp.signed-payload-manifest.v1":
        raise ValueError("Unrecognized signed staging manifest")
    signed = document.get("payload")
    if not isinstance(signed, dict) or not signed or not before:
        raise ValueError("Missing signed payload")
    for name in before.keys() | signed.keys():
        if before.get(name) == signed.get(name):
            continue
        if name.endswith("/Contents/_CodeSignature/CodeResources") and name in signed:
            continue
        # In-place signature replacement of a Mach-O image changes its bytes.
        # Its path must already exist in the verified source bundle. The full
        # signed digest is independently compared to the expanded package.
        if (name in before and name in signed and before[name][0] == signed[name][0] == "file"
                and ("/Contents/MacOS/" in name or ("/Contents/Frameworks/" in name
                                                    and name.endswith(".dylib")))):
            continue
        raise ValueError(f"Installer staging changed a verified resource: {name}")
    return signed


def verify_package_payload(package, expected, expanded):
    """Compare installed paths and bytes after expanding a flat or product archive."""
    subprocess.run(['pkgutil', '--expand-full', str(package), str(expanded)], check=True)
    components = sorted(expanded.glob('*.pkg/PackageInfo'))
    if (expanded / 'PackageInfo').is_file():
        components.append(expanded / 'PackageInfo')
    if not components:
        raise ValueError('The installer contains no component metadata')

    installed = {}
    extracted_apps = {}
    extracted_plugins = {}
    for info in components:
        location = PurePosixPath(ET.parse(info).getroot().get('install-location', '/'))
        if not location.is_absolute() or '..' in location.parts:
            raise ValueError(f'Invalid install location in {info.parent.name}: {location}')
        prefix = location.relative_to(location.anchor)
        for name, identity in payload_manifest(info.parent / 'Payload').items():
            path = (prefix / name).as_posix()
            if path in installed:
                raise ValueError(f'Two components install the same path: {path}')
            installed[path] = identity
            parts = PurePosixPath(path).parts
            if len(parts) == 4 and parts[0] == 'Applications' and parts[2:] == ('Contents', 'Info.plist'):
                extracted_apps[Path(parts[1]).stem] = (info.parent / 'Payload' / name).parent.parent
            if (len(parts) == 7 and parts[:3] == ('Library', 'Audio', 'Plug-Ins')
                    and parts[5:] == ('Contents', 'Info.plist')):
                extracted_plugins[(parts[3], parts[4])] = (info.parent / 'Payload' / name).parent.parent

    if installed != expected:
        mismatch = sorted(key for key in installed.keys() | expected.keys()
                          if installed.get(key) != expected.get(key))
        raise ValueError(f'Expanded payload differs from staging: {mismatch[:10]}')
    print(f'Verified {len(installed)} files and symlinks in expanded payload')
    return extracted_apps, extracted_plugins


def verify_extracted_package(package, expected, expanded, editors, plugins,
                             destinations, wind_aus, notices, digest):
    """Validate one concrete package archive, including its native probes.

    This is deliberately callable both before and after notarization.  The
    first call is the payload gate that protects Apple submission.  The second
    call proves that stapling did not replace, redirect, or otherwise alter the
    installed payload that the user will receive.
    """
    extracted_apps, extracted_plugins = verify_package_payload(package, expected, expanded)
    expected_plugins = {(destinations[item['format']], Path(item['bundle']).name)
                        for item in plugins}
    if extracted_plugins.keys() != expected_plugins:
        raise ValueError('The expanded installer does not contain the expected plug-in bundles')
    if set(extracted_apps) != set(editors):
        raise ValueError("The expanded installer does not contain the expected standalone apps")

    notice_hashes = {file: digest(notices / file)
                     for file in ("PMS-NOTICE.txt", "PMS-Apache-2.0.txt")}
    for target in [*extracted_apps.values(), *extracted_plugins.values()]:
        for file, expected_hash in notice_hashes.items():
            notice = target / "Contents/Resources" / file
            if notice.is_symlink() or digest(notice) != expected_hash:
                raise ValueError(f"Missing or altered PMS notice in {target.name}: {file}")
        subprocess.run(['codesign', '--verify', '--deep', '--strict', str(target)], check=True)

    extracted_aus = {Path(name).stem: bundle for (kind, name), bundle in extracted_plugins.items()
                     if kind == 'Components'}
    editor_checks = [bowed_au_editor_gate(extracted_aus['BowedString'])]
    editor_checks.extend(au_editor_gate(f'au-editor-{name}', extracted_aus[name], mode)
                         for name, mode in PERCUSSION_AU_EDITOR_MODES.items())
    editor_checks.extend(au_editor_gate(f'wind-au-editor-{name}', extracted_aus[name], '--wind-catalog')
                         for name in wind_aus)
    failed_editors = [gate for gate in editor_checks if gate['status'] != 'pass']
    if failed_editors:
        raise ValueError('Extracted AU editor verification failed\n' + '\n'.join(
            gate['name'] + ': ' + gate['stdout'] + gate['stderr'] for gate in failed_editors))
    audio_checks = au_audio_gates(extracted_aus)
    failed_audio = [gate for gate in audio_checks if gate['status'] != 'pass']
    if failed_audio:
        raise ValueError('Extracted AU audio verification failed\n' + '\n'.join(
            gate['name'] + ': ' + gate['stdout'] + gate['stderr'] for gate in failed_audio))
    return extracted_apps, extracted_plugins, editor_checks, audio_checks


def require_verified_plugins(gate, plugins):
    if not gate or gate.get('status') != 'pass':
        raise ValueError('Signing requires a passing plug-in artifact receipt')
    manifests = {item['bundle']: item.get('bundle_manifest')
                 for item in gate['present'] if item['format'] != 'standalone'}
    for plugin in plugins:
        bundle = plugin['bundle']
        if not manifests.get(bundle) or manifests[bundle] != plugin['bundle_manifest']:
            raise ValueError(f'Plug-in changed after verification or lacks a manifest: {bundle}')


def require_native_editors(gates, plugins, wind_aus):
    """Only accept the exact editor bundles exercised by the native host probes."""
    for item in plugins:
        name = item['instrument']
        kind = item['format']
        if kind == 'AU' and name == 'BowedString':
            gate_name = 'bowed-string-au-editor'
        elif kind == 'AU' and name in PERCUSSION_AU_EDITOR_MODES:
            gate_name = f'au-editor-{name}'
        elif kind == 'CLAP' and name in NATIVE_CLAP_PROFILES:
            gate_name = f'native-clap-editor-{name}'
        elif kind == 'AU' and name in wind_aus:
            gate_name = f'wind-au-editor-{name}'
        else:
            continue
        gate = gates.get(gate_name, {})
        if gate.get('status') != 'pass' or gate.get('bundle_manifest') != item['bundle_manifest']:
            raise ValueError(f'Missing native {kind} editor verification for {name}')

def require_runtime_probes(gates, plugins, probe):
    """Inventory, editor and audio receipts must identify the same artifact."""
    probe_hash = hashlib.sha256(probe.read_bytes()).hexdigest()
    for item in plugins:
        kind, instrument = item["format"], item["instrument"]
        key = f"au-audio-{instrument}" if kind == "AU" else f"hosted-{kind}-{instrument}"
        result = gates.get(key, {})
        if (result.get("status") != "pass" or result.get("exit_code") != 0
                or not result.get("bundle_manifest")
                or result["bundle_manifest"] != item["bundle_manifest"]
                or (kind != "AU" and result.get("probe_sha256") != probe_hash)):
            raise ValueError(f"Missing or stale hosted verification: {key}")


def build_signed_installer(args, root, scratch, version, apps, plugins, destinations):
    pulp = os.environ.get('PULP_REPO')
    if not pulp:
        raise ValueError('PULP_REPO must point to the checkout with the combined installer recipe')
    recipe = Path(pulp).resolve() / 'tools/scripts/build_combined_installer.sh'
    if not recipe.is_file():
        raise ValueError(f'Missing combined installer recipe: {recipe}')
    release = scratch / 'signed'
    command = [
        'bash', str(recipe), '--name', 'PulpPhysmod', '--version', version,
        '--sign-identity', args.sign_app, '--installer-identity', args.sign_installer,
        '--out', str(release), '--keep-symbols',
        '--signed-payload-manifest', str(scratch / 'signed-payload.json'),
    ]
    # Always defer notarization until after the package has been expanded and
    # compared against the verified staging manifest.  Submitting first can
    # notarize a package whose install destinations or payload are wrong.
    command.append('--no-notarize')
    for item in plugins:
        kind = item['format']
        bundle = root / 'Library/Audio/Plug-Ins' / destinations[kind] / Path(item['bundle']).name
        command.extend(['--plugin', kind.lower(), str(bundle)])
    for source, _ in apps:
        command.extend(['--app-for', source.stem, f'{source.stem} standalone',
                        str(root / 'Applications' / source.name)])
    subprocess.run(command, check=True)
    package = release / f'PulpPhysmod-{version}.pkg'
    subprocess.run(['pkgutil', '--check-signature', str(package)], check=True)
    return package


def notarize_and_staple_package(package):
    """Use Pulp's canonical notarize primitive, then run final Apple gates.

    Credential layering, ASC request polling, and stapling belong to the Pulp
    CLI. Keeping them there avoids a second parser that can drift from the
    released SDK. The CLI's `--path` flow submits exactly this package and
    returns nonzero on a failed or ambiguous submission. We deliberately do
    not retry it here.
    """
    pulp_repo = os.environ.get('PULP_REPO')
    candidates = []
    if os.environ.get('PULP_CPP'):
        candidates.append(Path(os.environ['PULP_CPP']).expanduser())
    if pulp_repo:
        candidates.append(Path(pulp_repo).resolve() / 'build/tools/cli/pulp-cpp')
    cli = next((path for path in candidates if path.is_file() and os.access(path, os.X_OK)), None)
    if cli is None:
        raise ValueError('PULP_CPP must point to the released Pulp CLI for notarization')
    cwd = str(Path(pulp_repo).resolve()) if pulp_repo else None
    subprocess.run([str(cli), 'ship', 'notarize', '--path', str(package)],
                   cwd=cwd, check=True)
    subprocess.run(['xcrun', 'stapler', 'validate', str(package)], check=True)
    subprocess.run(['pkgutil', '--check-signature', str(package)], check=True)
    # `stapler validate` proves the ticket is attached.  `spctl` proves the
    # installer is accepted by the same Gatekeeper policy a user will hit.
    subprocess.run(['spctl', '--assess', '--type', 'install', '--verbose=4', str(package)], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('build', 'receipt', 'output'):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument('--sign-app')
    parser.add_argument('--sign-installer')
    parser.add_argument('--notarize', action='store_true')
    parser.add_argument('--runtime-evidence', type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    build, receipt_path, output = args.build, args.receipt, args.output
    signing = bool(args.sign_app and args.sign_installer)
    if bool(args.sign_app) != bool(args.sign_installer) or (args.notarize and not signing):
        parser.error('Signing and notarization require both signing identities')
    if signing and args.runtime_evidence is None:
        parser.error('Signing requires --runtime-evidence for the extracted installer checks')
    receipt = json.loads(receipt_path.read_text())
    if receipt.get('status') != 'pass' or Path(receipt['build']) != build:
        raise ValueError('Expected a passing standalone receipt for this build directory')
    if output.exists():
        raise FileExistsError(output)
    if signing:
        cache = (build / 'CMakeCache.txt').read_text().splitlines()
        if 'PULP_SDK_DISTRIBUTION_ELIGIBLE:INTERNAL=TRUE' not in cache:
            raise ValueError('Signing requires a distribution-eligible Pulp SDK build')
    gates = {gate['name']: gate for gate in receipt['gates']}
    if len(gates) != len(receipt['gates']):
        raise ValueError("Ambiguous QA receipt with duplicate gates")
    if signing or args.runtime_evidence:
        if any(g.get('status') != 'pass' for g in gates.values()):
            raise ValueError("A release QA receipt cannot contain skipped or failing checks")
        instrument_tests = gates.get('instrument-tests', {})
        expected_command = ['ctest', '--test-dir', str(build), '--output-on-failure', '--no-tests=error']
        if (receipt.get('scope') != 'full' or instrument_tests.get('status') != 'pass'
                or instrument_tests.get('exit_code') != 0 or instrument_tests.get('command') != expected_command):
            raise ValueError('Signing requires a full QA receipt with passing instrument tests')
    plugins = [item for item in artifact_gate(build)['present'] if item['format'] != 'standalone']
    editors = imported_editors(build)
    wind_aus = wind_au_names(build)
    if signing and ('Woodwind' not in editors or set(wind_aus) != {'Trumpet', 'Woodwind'}):
        raise ValueError('The signed Physical Studio release requires native Trumpet and Woodwind AU coverage')
    if signing and 'VaDrum' not in editors:
        raise ValueError('The signed Physical Studio release requires the native VaDrum editor')
    expected = {(kind, name) for name in (*editors, 'VaDrum')
                for kind in (('CLAP',) if name in ('Trumpet', 'Woodwind') else ('AU', 'CLAP', 'VST3'))}
    expected.update(('AU', name) for name in wind_aus)
    if {(item['format'], item['instrument']) for item in plugins} != expected:
        raise ValueError('Build is missing one or more expected plug-in bundles')

    if signing or args.runtime_evidence:
        require_verified_plugins(gates.get('plugin-artifacts'), plugins)
        require_native_editors(gates, plugins, wind_aus)
        require_runtime_probes(gates, plugins, build / "physical-studio-host-probe")

    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    apps = []
    version = None
    for name, (directory, script) in editors.items():
        gate = gates[f'native-imported-editor-{name}']
        app = build / directory / f'{name}.app'
        contents = app / 'Contents'
        manifest = gate.get('bundle_manifest', {})
        required = {f'Contents/MacOS/{name}', f'Contents/Resources/{script}', 'Contents/Info.plist'}
        if gate['status'] != 'pass' or not required.issubset(manifest):
            raise ValueError(f'Missing complete standalone verification for {name}')
        if name == 'BowedString':
            if not gate.get('evidence') or not gate.get('string_frames'):
                raise ValueError('Missing eight-profile string verification')
            if string_evidence(contents / 'Resources', Path(gate['evidence'])) != gate['string_frames']:
                raise ValueError('String verification frames changed after the run')
            if not gate.get('standalone_keyboard_audio'):
                raise ValueError('Missing standalone keyboard verification')
            if (standalone_keyboard_evidence(Path(gate['evidence']) / 'standalone-keyboard')
                    != gate['standalone_keyboard_audio']):
                raise ValueError('Standalone keyboard audio changed after the run')
            if gate.get('bow_control_exit_code') != 0 or not gate.get('bow_control_audio'):
                raise ValueError('Missing Pro Studio audio and pin verification')
            if bow_control_evidence(Path(gate['evidence']) / 'pro-studio') != gate['bow_control_audio']:
                raise ValueError('Pro Studio audio evidence changed after the run')
        if payload_manifest(app, omit_finder_metadata=True) != manifest:
            raise ValueError(f'Packaged editor changed after verification: {name}')
        plist = plistlib.loads((contents/'Info.plist').read_bytes())
        current = plist['CFBundleShortVersionString']
        if version and current != version:
            raise ValueError(f'Version mismatch for {name}: {current} vs {version}')
        version = current
        apps.append((app, manifest))

    provenance = None
    if signing or args.runtime_evidence:
        provenance = verify_release_inputs(build, [source for source, _ in apps] +
                                            [Path(item['bundle']) for item in plugins])
        provenance["browser"] = verify_browser_inputs(gates, build)
    destinations = {'AU': 'Components', 'CLAP': 'CLAP', 'VST3': 'VST3'}
    output.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(prefix='physmod-package-', dir=output.parent) as scratch:
        root = Path(scratch)/'root'
        for source, manifest in apps:
            target = root/'Applications'/source.name
            subprocess.run(['ditto', '--norsrc', str(source), str(target)], check=True)
            if payload_manifest(target, omit_finder_metadata=True) != manifest:
                raise ValueError(f'Staged copy does not match verified app: {source.name}')
        for item in plugins:
            source = Path(item['bundle'])
            target = root/'Library/Audio/Plug-Ins'/destinations[item['format']]/source.name
            subprocess.run(['ditto', '--norsrc', str(source), str(target)], check=True)
            if payload_manifest(target, omit_finder_metadata=True) != item['bundle_manifest']:
                raise ValueError(f'Staged copy differs from checked plug-in: {source.name}')
        notices = Path(__file__).resolve().parents[2] / 'notices'
        targets = sorted(root.glob('Applications/*.app')) + sorted(
            (root / 'Library/Audio/Plug-Ins').glob('*/*'))
        for target in targets:
            for name in ('PMS-NOTICE.txt', 'PMS-Apache-2.0.txt'):
                file = target / 'Contents/Resources' / name
                if file.is_symlink() or not file.is_file() or digest(file) != digest(notices / name):
                    raise ValueError(f"Missing or altered PMS notice before signing: {file}")
        subprocess.run(['xattr', '-rc', str(root)], check=True)
        if signing:
            before = payload_manifest(root, omit_finder_metadata=True)
            package = build_signed_installer(args, root, Path(scratch), version, apps, plugins, destinations)
            if before != payload_manifest(root, omit_finder_metadata=True):
                raise ValueError("The installer recipe modified its input bundles")
            expected_payload = signed_manifest(Path(scratch) / "signed-payload.json", before)
        else:
            # Seal the assembled standalone and plug-in bundles after staging.
            for target in sorted(root.glob('Applications/*.app')) + sorted(
                    (root / 'Library/Audio/Plug-Ins').glob('*/*')):
                subprocess.run(['codesign', '--force', '--sign', '-', str(target)], check=True)
                subprocess.run(['codesign', '--verify', '--deep', '--strict', str(target)], check=True)
            package = Path(scratch)/'payload.pkg'
            subprocess.run(['pkgbuild', '--root', str(root),
                            '--filter', r'(^|/)\._.*$', '--filter', r'(^|/)\.DS_Store$',
                            '--identifier', 'com.pulp.physmod', '--version', version,
                            '--install-location', '/', str(package)], check=True)
            expected_payload = payload_manifest(root, omit_finder_metadata=True)
        # This is intentionally before Apple submission.  A package that has
        # a wrong install destination or stale payload must never be sent to
        # notarization.  The same full payload/editor/audio gate is repeated
        # after stapling below against the final archive.
        extracted_apps, extracted_plugins, editor_checks, audio_checks = verify_extracted_package(
            package, expected_payload, Path(scratch) / "expanded", editors, plugins,
            destinations, wind_aus, notices, digest)
        if args.notarize:
            notarize_and_staple_package(package)
            extracted_apps, extracted_plugins, editor_checks, audio_checks = verify_extracted_package(
                package, expected_payload, Path(scratch) / "expanded-final", editors,
                plugins, destinations, wind_aus, notices, digest)
        notice_hashes = {file: digest(notices / file)
                         for file in ("PMS-NOTICE.txt", "PMS-Apache-2.0.txt")}
        if args.runtime_evidence:
            evidence = args.runtime_evidence
            evidence.mkdir(parents=True, exist_ok=False)
            try:
                checks = imported_editor_gates(build, evidence, extracted_apps=extracted_apps,
                                              require_library_trace=not signing)
            finally:
                # AppKit can register a bundle even when its verifier never activates.
                # Remove only the expanded copies, before the scratch directory is deleted.
                lsregister = ('/System/Library/Frameworks/CoreServices.framework/Frameworks/'
                              'LaunchServices.framework/Support/lsregister')
                for app in extracted_apps.values():
                    subprocess.run([lsregister, '-u', str(app)], check=True)
            checks.extend([*editor_checks, *audio_checks])
            extracted_claps = {Path(name).stem: bundle for (kind, name), bundle in extracted_plugins.items()
                               if kind == 'CLAP'}
            checks.extend(native_clap_editor_gates(build, editors, extracted_claps=extracted_claps))
            checks.extend(hosted_plugin_gates(build, [
                {"format": kind, "instrument": bundle.stem, "bundle": str(bundle)}
                for (kind, _), bundle in sorted(extracted_plugins.items()) if kind in ("CLAP", "VST3")
            ]))
            (evidence / 'receipt.json').write_text(json.dumps({
                'package_sha256': digest(package), 'gates': checks,
                'provenance': provenance, 'notices': notice_hashes, 'bundle_count': len(targets),
                'payload': expected_payload,
            }, indent=2) + '\n')
            failed = [gate['name'] for gate in checks if gate['status'] != 'pass']
            if failed:
                raise ValueError('Extracted runtime verification failed: ' + ', '.join(failed))
        # The temporary directory shares the destination filesystem, so a hard
        # link publishes a complete file atomically without overwriting one.
        os.link(package, output)
    print(f'{output} {output.stat().st_size} bytes SHA-256 {digest(output)}')


if __name__ == '__main__':
    main()
