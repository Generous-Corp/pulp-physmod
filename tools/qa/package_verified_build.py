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

from physical_studio_qa import (NATIVE_CLAP_PROFILES, PERCUSSION_AU_EDITOR_MODES, artifact_gate, au_audio_gates, au_editor_gate, bow_control_evidence, bowed_au_editor_gate, imported_editor_gates,
                                imported_editors, payload_manifest, standalone_keyboard_evidence,
                                string_evidence, wind_au_names, native_clap_editor_gates)


def verify_package_payload(package, staged_root, expanded):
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

    expected = payload_manifest(staged_root, omit_finder_metadata=True)
    if installed != expected:
        mismatch = sorted(key for key in installed.keys() | expected.keys()
                          if installed.get(key) != expected.get(key))
        raise ValueError(f'Expanded payload differs from staging: {mismatch[:10]}')
    print(f'Verified {len(installed)} files and symlinks in expanded payload')
    return extracted_apps, extracted_plugins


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
    ]
    if not args.notarize:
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
    if args.notarize:
        subprocess.run(['xcrun', 'stapler', 'validate', str(package)], check=True)
    return package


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
    if signing:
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

    if signing:
        require_verified_plugins(gates.get('plugin-artifacts'), plugins)
        require_native_editors(gates, plugins, wind_aus)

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
                (target / 'Contents/Resources' / name).write_bytes((notices / name).read_bytes())
        subprocess.run(['xattr', '-rc', str(root)], check=True)
        if signing:
            package = build_signed_installer(args, root, Path(scratch), version, apps, plugins, destinations)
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
        # The canonical recipe signs the copies under root in place. Compare
        # the package with those signed bytes before exposing the artifact.
        extracted_apps, extracted_plugins = verify_package_payload(package, root, Path(scratch) / 'expanded')
        expected_plugins = {(destinations[item['format']], Path(item['bundle']).name) for item in plugins}
        if extracted_plugins.keys() != expected_plugins:
            raise ValueError('The expanded installer does not contain the expected plug-in bundles')
        for target in [*extracted_apps.values(), *extracted_plugins.values()]:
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
            (evidence / 'receipt.json').write_text(json.dumps({
                'package_sha256': digest(package), 'gates': checks,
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
