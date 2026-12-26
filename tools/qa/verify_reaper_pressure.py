"""Check the first CLAP pressure edit against the saved project and visible viewport.

The caller also checks the exact project, gesture script, host, loaded bundle
and offline PCM. This check cannot establish presentation time or audio latency.
"""

import base64
from fractions import Fraction
import hashlib
import math
from pathlib import Path
import re
import struct
import zlib


def _unpack_checked(data, magic):
    if len(data) < 12 or data[:4] != magic or data[4:8] != struct.pack("<I", 1):
        raise ValueError(f"unexpected {magic!r} state header")
    if zlib.crc32(data[:-4]) != struct.unpack_from("<I", data, len(data) - 4)[0]:
        raise ValueError(f"invalid {magic!r} state checksum")
    return data[8:-4]


def _project(path):
    # This replay uses one instrument instance and no other plug-ins.
    text = path.read_text(encoding="utf-8")
    matches = re.findall(
        r'^\s*<CLAP "[^"\n]+" com\.pulp\.bowed-string ""\s+'
        r'CFG 4 (\d+) (\d+) ""\s+<STATE\s+([A-Za-z0-9+/=\s]+)>', text, re.M)
    if len(matches) != 1 or text.count("<CLAP ") != 1:
        raise ValueError("expected a single BowedString CLAP state")
    width, height, state = matches[0]
    envelope = _unpack_checked(base64.b64decode("".join(state.split()), validate=True), b"PLST")
    if len(envelope) < 8:
        raise ValueError("truncated plug-in state")
    params_size, ui_size = struct.unpack_from("<II", envelope)
    if len(envelope) != 8 + params_size + ui_size:
        raise ValueError("inconsistent plug-in state lengths")
    params = _unpack_checked(envelope[8:8 + params_size], b"PULP")
    if len(params) < 4 or len(params) != 4 + 8 * struct.unpack_from("<I", params)[0]:
        raise ValueError("inconsistent parameter count")
    values = dict(struct.iter_unpack("<If", params[4:]))
    if len(values) * 8 != len(params) - 4 or 4 not in values or not all(map(math.isfinite, values.values())):
        raise ValueError("duplicate, missing pressure or invalid parameter")
    return (int(width), int(height)), values, envelope[8 + params_size:]


def expected_pressure(size, upward_pixels, backing_scale):
    """AppKit fits the 1280 by 800 canvas. One dial range spans 200 design points."""
    width, height = size
    if not (640 <= width <= 1280 and 400 <= height <= 800 and backing_scale in (1, 2)):
        raise ValueError("unsupported viewport")
    if not isinstance(upward_pixels, int) or upward_pixels <= 0:
        raise ValueError("expected an upward drag")
    scale = min(Fraction(width, 1280), Fraction(height, 800))
    value = Fraction(1, 5) + Fraction(upward_pixels, backing_scale * 200) / scale
    # Bow Force is expressed as 0..100 with a 0.1 step. Resolve to one
    # discrete position first, then allow only float serialization noise.
    steps = math.floor(value * 1000 + Fraction(1, 2))
    if not 200 < steps < 1000:
        raise ValueError("gesture must move the dial without clipping")
    return steps / 1000


def validate_edit(editor, before, after, expected):
    if (editor.get("fx_ident") != "com.pulp.bowed-string" or editor.get("gestures") != "1"
            or editor.get("floating_at_open") != "true" or editor.get("floating_at_check") != "true"):
        raise ValueError("expected one activating gesture in the floating editor")
    if before[2] != after[2] or (before[1] | {4: after[1][4]}) != after[1]:
        raise ValueError("gesture changed an unrelated parameter or the profile")
    for name, actual, target in [
        ("saved baseline", before[1][4] / 100, 0.2),
        ("host baseline", float(editor["pressure_before"]), 0.2),
        ("first drag", float(editor["first_drag"]), expected),
        ("host endpoint", float(editor["pressure_after"]), expected),
        ("saved endpoint", after[1][4] / 100, expected),
    ]:
        if not math.isclose(actual, target, rel_tol=0, abs_tol=1e-6):
            raise ValueError(f"{name} expected {target}, got {actual}")


def verify_pressure(directory: Path, *, upward_pixels: int, backing_scale: int, project_sha256: str):
    """Read a completed, origin-aligned 2048 by 1536 desktop replay."""
    from PIL import Image, ImageChops

    frozen = directory / "guest-bowed-a3.rpp"
    if hashlib.sha256(frozen.read_bytes()).hexdigest() != project_sha256:
        raise ValueError("guest project differs from the frozen reference")
    saved = directory / "post-gesture.rpp"
    status = directory / "guest-editor-status.txt"
    entries = [line.split("=", 1) for line in status.read_text().splitlines()]
    editor = dict(entries)
    required = {"pressure_before", "pressure_after", "first_drag"}
    if not required.issubset(editor):
        raise ValueError("missing host pressure evidence")
    if len(entries) != len(editor) or (directory / "second-release.txt").exists():
        raise ValueError("duplicate status or extra gesture")
    if (directory / "drag-release.txt").read_text().strip() != "released":
        raise ValueError("missing mouse release")
    before, after = _project(frozen), _project(saved)
    width, height = after[0]
    expected = expected_pressure(after[0], upward_pixels, backing_scale)
    validate_edit(editor, before, after, expected)

    # Confirm the actual canvas edge independently of the saved host state.
    # A white host margin is visible beside the dark editor in this fixture.
    dial_images = []
    shots = [directory / name for name in ("first.png", "first-after.png")]
    for shot in shots:
        with Image.open(shot) as image:
            if image.size != (2048, 1536):
                raise ValueError("unexpected desktop geometry")
            rgb = image.convert("RGB")
            edge = width * backing_scale
            for y in (509, 714, 836, 931, 1070):
                if not (0 < edge < image.width and max(rgb.getpixel((edge - 1, y))) < 110
                        and min(rgb.getpixel((edge, y))) > 175):
                    raise ValueError("visible editor width disagrees with saved viewport")
            dial_images.append(rgb.crop((40, 995, 232, 1163)))
    changed = sum(ImageChops.difference(*dial_images).convert("L").histogram()[15:])
    if changed <= 100:
        raise ValueError("no visible pressure dial change")
    return {
        "viewport_points": [width, height], "backing_scale": backing_scale,
        "upward_pixels": upward_pixels, "expected": expected,
        "host": float(editor["first_drag"]), "saved": after[1][4] / 100,
        "changed_pixels": changed,
        "sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in [frozen, saved, status, directory / "drag-release.txt", *shots, Path(__file__)]},
    }
