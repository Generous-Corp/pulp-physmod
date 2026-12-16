#!/bin/bash
# Build all instruments and assemble a single component-selectable macOS
# installer (.pkg) — each instrument is a choice in the installer's Customize
# pane, with its standalone app nested alongside its plugins. Signs + notarizes
# when a Developer ID is supplied, otherwise produces an unsigned local-install
# package.
#
#   PULP_REPO=/path/to/pulp tools/package.sh --sdk /path/to/pulp-sdk \
#       [--sign-app HASH --sign-installer HASH] [--notarize]
# To package the imported editors, pass their existing build and QA receipt:
#   PULP_REPO=/path/to/pulp tools/package.sh --verified-build /path/to/build \
#       --receipt /path/to/qa.json --out /path/to/PulpPhysmod.pkg \
#       [--runtime-evidence /path/to/evidence] \
#       [--sign-app HASH --sign-installer HASH] [--notarize]
#
# The build is always routed through the Pulp governed-build wrapper. This keeps
# a release build from claiming every core on a shared host. Signing/notarization
# reuses the canonical Pulp packaging recipe
# (build_combined_installer.sh) when PULP_REPO points at a Pulp checkout.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="$(tr -d '[:space:]' < "$HERE/release-version.txt")"
SDK=""; SIGN_APP=""; SIGN_INST=""; NOTARIZE=0
VERIFIED_BUILD=""; RECEIPT=""; PACKAGE_OUT=""; RUNTIME_EVIDENCE=""
while [[ $# -gt 0 ]]; do case "$1" in
  --verified-build) VERIFIED_BUILD="$2"; shift 2;;
  --receipt) RECEIPT="$2"; shift 2;;
  --out) PACKAGE_OUT="$2"; shift 2;;
  --runtime-evidence) RUNTIME_EVIDENCE="$2"; shift 2;;
  --sdk) SDK="$2"; shift 2;;
  --sign-app) SIGN_APP="$2"; shift 2;;
  --sign-installer) SIGN_INST="$2"; shift 2;;
  --notarize) NOTARIZE=1; shift;;
  *) echo "unknown arg: $1" >&2; exit 2;; esac; done
if [[ -n "$VERIFIED_BUILD" ]]; then
  [[ -n "$RECEIPT" && -n "$PACKAGE_OUT" ]] || {
    echo "--verified-build requires --receipt and --out" >&2; exit 2;
  }
  args=("$VERIFIED_BUILD" "$RECEIPT" "$PACKAGE_OUT")
  [[ -z "$RUNTIME_EVIDENCE" ]] || args+=(--runtime-evidence "$RUNTIME_EVIDENCE")
  [[ -z "$SIGN_APP" ]] || args+=(--sign-app "$SIGN_APP")
  [[ -z "$SIGN_INST" ]] || args+=(--sign-installer "$SIGN_INST")
  [[ "$NOTARIZE" == 0 ]] || args+=(--notarize)
  python3 "$HERE/tools/qa/package_verified_build.py" "${args[@]}"
  exit
fi
[[ -z "$RUNTIME_EVIDENCE" ]] || { echo "--runtime-evidence requires --verified-build" >&2; exit 2; }
[[ -n "$SDK" ]] || { echo "need --sdk /path/to/pulp-sdk (cmake --install a Pulp build)"; exit 2; }
PULP_REPO="${PULP_REPO:-}"
[[ -n "$PULP_REPO" && -x "$PULP_REPO/tools/ci/governed-build.sh" ]] || {
  echo "need PULP_REPO pointing at a current Pulp checkout with tools/ci/governed-build.sh" >&2
  exit 2
}

cmake -S "$HERE" -B "$HERE/build" -DCMAKE_BUILD_TYPE=Release -DPulp_DIR="$SDK/lib/cmake/Pulp"
bash "$PULP_REPO/tools/ci/governed-build.sh" cmake --build "$HERE/build"

NAMES=(VaDrum PulpKit ModalInstrument PreparedPiano BowedString Gong)
app_dir_for() {
  case "$1" in
    VaDrum) echo va-drum;; PulpKit) echo pulp-kit;;
    ModalInstrument) echo modal-instrument;; PreparedPiano) echo prepared-piano;;
    BowedString) echo bowed-string;; Gong) echo gong;;
    *) echo "unknown instrument: $1" >&2; return 1;;
  esac
}

require_bundle() {
  local path="$1" label="$2"
  [[ -d "$path" ]] || { echo "missing $label bundle: $path" >&2; exit 1; }
}

# The plugins bundle the runtime dylib; point its rpath at @loader_path so the
# bundle is relocatable (installs on any Mac, not just the build host).
for fmt in "AU:component" "CLAP:clap" "VST3:vst3"; do
  d="${fmt%%:*}"; ext="${fmt##*:}"
  for name in "${NAMES[@]}"; do
    bin="$HERE/build/$d/$name.$ext/Contents/MacOS/$name"
    require_bundle "$HERE/build/$d/$name.$ext" "$d $name"
    [[ -f "$bin" ]] || { echo "missing executable for $d $name: $bin" >&2; exit 1; }
    install_name_tool -add_rpath @loader_path "$bin" 2>/dev/null || true
    for rp in $(otool -l "$bin" | awk '/LC_RPATH/{getline;getline;print $2}' | grep -iE 'Caches/Pulp|fetchcontent' || true); do
      install_name_tool -delete_rpath "$rp" "$bin" 2>/dev/null || true
    done
  done
done

for name in "${NAMES[@]}"; do
  app_dir="$(app_dir_for "$name")"
  require_bundle "$HERE/build/$app_dir/$name.app" "Standalone $name"
done

PLUGINS=()
APPS=()
for name in "${NAMES[@]}"; do
  app_dir="$(app_dir_for "$name")"
  PLUGINS+=(--plugin au "$HERE/build/AU/$name.component"
            --plugin clap "$HERE/build/CLAP/$name.clap"
            --plugin vst3 "$HERE/build/VST3/$name.vst3")
  APPS+=(--app-for "$name" "$name standalone" "$HERE/build/$app_dir/$name.app")
done

if [[ -n "$SIGN_APP" && -n "$SIGN_INST" && -n "${PULP_REPO:-}" ]]; then
  # Finder/resource-fork sidecars can survive incremental bundle builds and
  # become payload files when pkgbuild packages a signed component. Remove
  # only named AppleDouble files before the canonical signing pass.
  for bundle_root in "$HERE/build/AU" "$HERE/build/CLAP" "$HERE/build/VST3" \
                     "$HERE/build/va-drum" "$HERE/build/pulp-kit" \
                     "$HERE/build/modal-instrument" "$HERE/build/prepared-piano" \
                     "$HERE/build/bowed-string" "$HERE/build/gong"; do
    [[ -d "$bundle_root" ]] || continue
    find "$bundle_root" -type f -name '._*' -delete
  done
  args=(--name PulpPhysmod --version "$VERSION" --sign-identity "$SIGN_APP"
        --installer-identity "$SIGN_INST" --out "$HERE/dist" "${PLUGINS[@]}" "${APPS[@]}")
  [[ "$NOTARIZE" == 1 ]] || args+=(--no-notarize)
  bash "$PULP_REPO/tools/scripts/build_combined_installer.sh" "${args[@]}"
else
  echo "No signing identity / PULP_REPO: producing an UNSIGNED local package."
  echo "(Sign+notarize needs --sign-app/--sign-installer and PULP_REPO=<pulp checkout>.)"
  ROOT="$HERE/build/pkgroot"
  [[ -e "$ROOT" ]] && trash "$ROOT"
  for name in "${NAMES[@]}"; do
    app_dir="$(app_dir_for "$name")"
    mkdir -p "$ROOT/Library/Audio/Plug-Ins/"{Components,CLAP,VST3}
    # Keep bundle contents while dropping Finder/resource-fork sidecars.
    # pkgbuild otherwise turns those xattrs into `._*` payload files.
    ditto --norsrc "$HERE/build/AU/$name.component" "$ROOT/Library/Audio/Plug-Ins/Components/$name.component"
    ditto --norsrc "$HERE/build/CLAP/$name.clap"    "$ROOT/Library/Audio/Plug-Ins/CLAP/$name.clap"
    ditto --norsrc "$HERE/build/VST3/$name.vst3"    "$ROOT/Library/Audio/Plug-Ins/VST3/$name.vst3"
    mkdir -p "$ROOT/Applications"
    ditto --norsrc "$HERE/build/$app_dir/$name.app" "$ROOT/Applications/$name.app"
  done
  # macOS adds a provenance xattr to locally built files. pkgbuild serializes
  # that xattr as AppleDouble `._*` entries unless the unsigned staging root is
  # scrubbed. Code signatures are embedded in the bundle and are not needed in
  # this explicitly unsigned package.
  xattr -rc "$ROOT" 2>/dev/null || true
  mkdir -p "$HERE/dist"
  pkgbuild --root "$ROOT" \
           --filter '(^|/)\._.*$' \
           --filter '(^|/)\.DS_Store$' \
           --filter '(^|/)(\.svn|CVS)(/|$)' \
           --identifier com.pulp.physmod --version "$VERSION" \
           --install-location / "$HERE/dist/PulpPhysmod-$VERSION-unsigned.pkg"
  echo "wrote $HERE/dist/PulpPhysmod-$VERSION-unsigned.pkg"
fi
