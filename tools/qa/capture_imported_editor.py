#!/usr/bin/env python3
"""Capture and materialize the Physical Studio editor with Vellum's browser importer."""
import argparse
from html.parser import HTMLParser
import json
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
import subprocess
import sys

ANNOTATIONS = (
    ('onPointerDown="{{g.pick}}"', 'onPointerDown="{{g.pick}}" data-studio-group="{{g.n}}"'),
    ('onPointerDown="{{r.pin}}"', 'onPointerDown="{{r.pin}}" data-studio-pin="{{r.n}}"'),
    ('onPointerDown="{{h.easy}}">Easy', 'onPointerDown="{{h.easy}}" data-vellum-id="studio-easy">Easy'),
    ('onPointerDown="{{h.pro}}">Pro Studio', 'onPointerDown="{{h.pro}}" data-vellum-id="studio-pro">Pro Studio'),
    ('<svg class="lay" viewBox="0 0 772 400" aria-hidden="true" style="will-change:transform;pointer-events:none">',
     '<svg data-vellum-static-art="" data-vellum-id="cello-body-art" class="lay" viewBox="0 0 772 400" aria-hidden="true" style="will-change:transform;pointer-events:none">'),
    ('<svg class="lay" viewBox="0 0 772 400" role="img" aria-label="{{p.name}}, playable"',
     '<svg data-vellum-id="cello-stage" class="lay" viewBox="0 0 772 400" role="img" aria-label="{{p.name}}, playable"'),
    ('<polyline points="{{s.pts}}" fill="none" stroke="{{s.c}}" stroke-width="{{s.w}}"></polyline>\n'
     '                <polyline points="{{s.pts}}" fill="none" stroke="#FFFFFF" stroke-opacity=".55"',
     '<polyline id="string-{{s.i}}" points="{{s.pts}}" fill="none" stroke="{{s.c}}" stroke-width="{{s.w}}"></polyline>\n'
     '                <polyline id="string-{{s.i}}-shine" points="{{s.pts}}" fill="none" stroke="#FFFFFF" stroke-opacity=".55"'),
    ('<g opacity="{{v.bow.o}}">', '<g id="cello-bow" opacity="{{v.bow.o}}">'),
    ('<div style="width:96px;display:flex;flex-direction:column;align-items:center;gap:3px;position:relative;cursor:ns-resize;touch-action:none"',
     '<div data-vellum-id="parameter-{{k.id}}" style="width:96px;display:flex;flex-direction:column;align-items:center;gap:3px;position:relative;cursor:ns-resize;touch-action:none"'),
    ('<svg width="60" height="60" viewBox="0 0 56 56" aria-hidden="true">',
     '<svg data-vellum-id="dial-{{k.id}}" width="60" height="60" viewBox="0 0 56 56" aria-hidden="true">'),
    ('<path d="{{k.arc}}"', '<path id="indicator-arc-{{k.id}}" d="{{k.arc}}"'),
    ('<line x1="{{k.ix}}"', '<line id="indicator-needle-{{k.id}}" x1="{{k.ix}}"'),
    ('<svg width="1168" height="104" viewBox="0 0 1168 104"',
     '<svg data-vellum-id="performance-keyboard" width="1168" height="104" viewBox="0 0 1168 104"'),
    ('<rect x="{{w.x}}" y="0"', '<rect id="note-{{w.note}}" x="{{w.x}}" y="0"'),
    ('<rect x="{{b.x}}" y="0"', '<rect id="note-{{b.note}}" x="{{b.x}}" y="0"'),
    ('return { label, val: t,', "return { id: id.replace(/[^A-Za-z0-9_-]/g, '-'), label, val: t,"),
    ('return { y, pts: vib(150, 588, y, A, i, now)', 'return { i, y, pts: vib(150, 588, y, A, i, now)'),
    ('whites.push({ x: f1(x), w: f1(ww - 2),', 'whites.push({ note: n, x: f1(x), w: f1(ww - 2),'),
    ('blacks.push({ x: f1(x), w: f1(w),', 'blacks.push({ note: n, x: f1(x), w: f1(w),'),
)


def click(target):
    return {"action": "click", "target": target}


def text(value):
    return {"action": "assert-text", "text": value}


PRO = click('[data-vellum-id="studio-pro"]')
EASY = click('[data-vellum-id="studio-easy"]')
PIN_POSITION = click('[data-studio-pin="Bow position"]')
PLANS = {
    "easy": [text("0.62 N")],
    "bow": [PRO, text("Bow speed")],
    "strings": [PRO, click('[data-studio-group="Strings"]'), text("Stiffness")],
    "body": [PRO, click('[data-studio-group="Body"]'), text("Body size")],
    "space": [PRO, click('[data-studio-group="Space"]'), text("Distance")],
    "pinned": [PRO, PIN_POSITION, EASY, text("near bridge")],
}
OVERLAY_STATES = {
    "easy": "Easy", "bow": "Pro Bow", "strings": "Pro Strings",
    "body": "Pro Body", "space": "Pro Space", "pinned": "Easy with pinned Bow Position",
}
TRUMPET_PLANS = {
    "easy": [text("Lyrical Lead · Mid Hall")],
    "breath": [PRO, text("Breath noise")],
    "tube": [PRO, click('[data-studio-group="Tube"]'), text("Half valve")],
    "mute": [PRO, click('[data-studio-group="Mute"]'), text("Mute depth")],
    "space": [PRO, click('[data-studio-group="Space"]'), text("Bell direction")],
    "pinned": [PRO, click('[data-studio-pin="Breath noise"]'), EASY, text("Breath noise")],
}
TRUMPET_OVERLAY_STATES = {
    "easy": "Easy", "breath": "Pro Breath", "tube": "Pro Tube", "mute": "Pro Mute",
    "space": "Pro Space", "pinned": "Easy with pinned Breath Noise",
}
WOODWIND_PLANS = {
    "easy": [text("Studio Wind · Mid Hall")],
    "breath": [PRO, text("Tongue hardness")],
    "tube": [PRO, click('[data-studio-group="Resonance"]'), text("Half hole")],
    "mute": [PRO, click('[data-studio-group="Performance"]'), text("Compression")],
    "space": [PRO, click('[data-studio-group="Space"]'), text("Mic spread")],
    "pinned": [PRO, click('[data-studio-pin="Breath noise"]'), EASY, text("Breath noise")],
}
WOODWIND_OVERLAY_STATES = {
    "easy": "Easy", "breath": "Pro Breath", "tube": "Pro Resonance",
    "mute": "Pro Performance", "space": "Pro Space", "pinned": "Easy with pinned Breath Noise",
}
PIANO_PLANS = {
    "easy": [text("Bolts & Rubber · Gamelan")],
    "hammer": [PRO, text("Hammer hardness")],
    "preparations": [PRO, click('[data-studio-group="Preparations"]'), text("Bolt mass")],
    "strings": [PRO, click('[data-studio-group="Strings"]'), text("Inharmonicity")],
    "space": [PRO, click('[data-studio-group="Space"]'), text("Mic distance")],
    "pinned": [PRO, click('[data-studio-pin="Hammer hardness"]'), EASY, text("Hammer hardness")],
    "bolt-moved": [
        {"action": "drag", "target": "#preparation-0", "dx": 92, "dy": 0},
    ],
    "octave-up": [click('[aria-label="Octave up"]'), text("C3–C7 · more notes both ways · Z X octave · A–K play")],
    "range-high": [
        {"action": "drag", "target": '[aria-label^="Keyboard range map"]',
         "startX": 0.96, "startY": 0.5, "dx": 1, "dy": 0},
        text("C4–C8 · more notes below · Z X octave · A–K play"),
    ],
}
PIANO_OVERLAY_STATES = {
    "easy": "Easy", "hammer": "Pro Hammer", "preparations": "Pro Preparations",
    "strings": "Pro Strings", "space": "Pro Space", "pinned": "Easy with pinned Hammer hardness",
    "bolt-moved": "Easy", "octave-up": "Easy", "range-high": "Easy",
}


MODAL_PLANS = {
    "easy": [text("Rosewood · Wide")],
    "mallet": [PRO, text("Mallet mass")],
    "bar-centre": [click("#bar-57"), text("A3 · struck at the centre (warm)")],
    "bar-end": [
        {"action": "drag", "target": "#bar-57", "startX": 0.5, "startY": 0.1, "dx": 0, "dy": 1},
        text("A3 · struck off centre (brighter)"),
    ],
    "bars": [PRO, click('[data-studio-group="Bars"]'), text("Bar damping")],
    "resonators": [PRO, click('[data-studio-group="Resonators"]'), text("Tube tuning")],
    "space": [PRO, click('[data-studio-group="Space"]'), text("Stereo spread")],
    "pinned": [PRO, click('[data-studio-group="Space"]'), click('[data-studio-pin="Distance"]'), EASY, text("Distance")],
}
MODAL_OVERLAY_STATES = {
    "easy": "Easy", "mallet": "Pro Mallet", "bars": "Pro Bars",
    "resonators": "Pro Resonators", "space": "Pro Space", "pinned": "Easy with pinned Distance",
    "bar-centre": "Easy", "bar-end": "Easy",
}


def read_browser_capture(lane):
    if (lane / "interaction-plan.json").exists():
        result = json.loads((lane / "import.json").read_text())
        revision = result["data"]["backend"]["data"]["activeRevision"]
        path = lane / "project/sources/imported/main" / revision / "capture.json"
    else:
        path = lane / "capture.json"
    return json.loads(path.read_text())


def write_modal_geometry(output):
    def walk(node):
        yield node
        for child in node["children"]:
            yield from walk(child)

    def bars(state):
        receipt = read_browser_capture(output / state)
        targets = {}
        for node in walk(receipt["root"]):
            attrs = node["properties"].get("attributes", {})
            target = re.fullmatch(r"bar-(\d+)", attrs.get("id", ""))
            if not target:
                continue
            note = int(target[1])
            geometry = {key: float(attrs[key]) for key in ("x", "y", "width", "height")}
            if note in targets or min(geometry["width"], geometry["height"]) <= 0:
                raise ValueError(f"{state}: invalid or duplicate bar {note}")
            targets[note] = {"note": note, **geometry}
        if len(targets) != 8:
            raise ValueError(f"{state}: expected eight bar targets, found {len(targets)}")
        return list(targets.values())

    geometry = bars("easy")
    for state in ("bar-centre", "bar-end"):
        if bars(state) != geometry:
            raise ValueError(f"{state}: bar geometry changed during a strike")
    (output / "modal-geometry.json").write_text(json.dumps({"bars": geometry}, indent=2) + "\n")


KIT_TARGETS = {
    "hihat": "Hi-hat", "snare": "Snare", "tom1": "High tom", "tom2": "Mid tom",
    "floortom": "Floor tom", "crash": "Crash", "ride": "Ride", "kick": "Kick",
}
KIT_PLANS = {
    "easy": [text("Natural Maple · Live Room")],
    **{name: [click(f"#kit-pad-{name}"), text(label + (" · bell" if name == "ride" else " · centre"))]
       for name, label in KIT_TARGETS.items()},
    "ride-edge": [
        {"action": "drag", "target": "#kit-pad-ride", "startX": 0.91, "startY": 0.5, "dx": 0, "dy": 1},
        text("Ride · edge"),
    ],
    "pro": [PRO, text("Beater")],
    "pro-snare": [PRO, click('[data-studio-group="Snare"]'), text("Wires")],
    "pro-toms": [PRO, click('[data-studio-group="Toms"]'), text("Resonant head")],
    "pro-cymbals": [PRO, click('[data-studio-group="Cymbals"]'), text("Bell level")],
    "pinned": [PRO, click('[data-studio-pin="Beater"]'), EASY, text("Beater")],
}
KIT_OVERLAY_STATES = dict.fromkeys(KIT_PLANS, "Easy")
KIT_OVERLAY_STATES.update({"pro": "Pro Kick", "pro-snare": "Pro Snare", "pro-toms": "Pro Toms",
                           "pro-cymbals": "Pro Cymbals", "pinned": "Easy with pinned Beater"})


def percussion_hit(x, y, expected):
    return [{"action": "drag", "target": '[data-vellum-id="percussion-stage"]',
             "startX": x / 772, "startY": y / 400, "dx": 0, "dy": 1}, text(expected)]


PERCUSSION_PLANS = {
    "easy": [text("Wind Gong · Hall")],
    "gong-centre": percussion_hit(300, 215, "Gong · struck at r 0.00 (deep)"),
    "gong-edge": percussion_hit(425, 215, "Gong · struck at r 0.83 (bright, shimmering)"),
    "drum-centre": percussion_hit(640, 244, "Analog drum · centre hit"),
    "drum-rim": percussion_hit(736, 244, "Analog drum · edge hit"),
    "gong": [PRO, text("Plate thickness")],
    "drum": [PRO, click('[data-studio-group="Drum"]'), text("Pitch drop")],
    "beater": [PRO, click('[data-studio-group="Beater"]'), text("Felt hardness")],
    "space": [PRO, click('[data-studio-group="Space"]'), text("Distance")],
    "pinned": [PRO, click('[data-studio-pin="Shimmer"]'), EASY, text("Shimmer")],
}
PERCUSSION_OVERLAYS = dict.fromkeys(PERCUSSION_PLANS, "Easy")
PERCUSSION_OVERLAYS.update({name.lower(): "Pro " + name for name in ("Gong", "Drum", "Beater", "Space")})
PERCUSSION_OVERLAYS["pinned"] = "Easy with pinned Shimmer"

# Gong ships as a single-instrument editor. Keep the historical combined
# percussion plans for compatibility, but make the product capture explicit.
GONG_PLANS = {name: steps for name, steps in PERCUSSION_PLANS.items()
              if not name.startswith("drum") and name != "drum"}
GONG_OVERLAYS = dict.fromkeys(GONG_PLANS, "Easy")
GONG_OVERLAYS.update({name.lower(): "Pro " + name for name in ("Gong", "Beater", "Space")})
GONG_OVERLAYS["pinned"] = "Easy with pinned Shimmer"


VA_DRUM_PLANS = {
    "easy": [text("VaDrum")],
    "drum-centre": percussion_hit(386, 188, "Analog drum · centre hit"),
    "drum-rim": percussion_hit(482, 188, "Analog drum · edge hit"),
    "circuit": [PRO, text("Pulse Width"), text("Attack Gate"), text("Pitch Sigh")],
    "pinned": [PRO, click('[data-studio-pin="Pulse Width"]'), EASY, text("Pulse Width")],
}


def stage_va_drum(html):
    """Derive a single-instrument browser source from the authored percussion stage."""
    def replace_once(old, new):
        nonlocal html
        if html.count(old) != 1:
            raise ValueError(f"Expected one VaDrum source target: {old[:80]}")
        html = html.replace(old, new, 1)

    static = re.search(
        r'(?s)(<!-- GONG FRAME \+ DRUM \(static art\) -->.*?hint-placeholder-val="\{\{false\}\}">)'
        r'\s*<g>.*?(<g filter="url\(#drop\)">\s*<line x1="560".*?)'
        r'\s*<g transform="rotate\(-24 210 352\)".*?</sc-if>', html)
    if not static:
        raise ValueError("Could not isolate the original percussion drum artwork")
    replace_once(static[0], f'{static[1]}<g transform="translate(-254 -56)">{static[2]}</g></sc-if>')
    swing = re.search(r'(?s)<!-- the gong swings as its own layer.*?</sc-if>', html)
    if not swing:
        raise ValueError("Could not identify the original gong artwork")
    replace_once(swing[0], "")
    motion = re.search(r'(?s)<g clip-path="url\(#gongclip\)">.*?</g>\s*'
                       r'<g clip-path="url\(#headclip\)">(.*?)</g>', html)
    if not motion:
        raise ValueError("Could not isolate the original drum motion")
    replace_once(motion[0], '<g transform="translate(-254 -56)" clip-path="url(#drumclip)">'
                 + motion[1] + '</g>')
    replace_once('<clipPath id="gongclip"><circle cx="300" cy="215" r="150"></circle></clipPath>',
                 '<clipPath id="drumclip"><ellipse cx="640" cy="244" rx="112" ry="34"></ellipse></clipPath>')
    replace_once('opacity="{{v.headGlow}}"', 'id="drum-glow" opacity="{{v.headGlow}}"')
    replace_once('data-vellum-id="cello-stage"', 'data-vellum-id="percussion-stage"')
    down = re.search(r"(?m)^    if \(K === 'perc'\) \{ const dg = .*?$", html)
    if not down:
        raise ValueError("Could not find the percussion pointer handler")
    replace_once(down[0], """    if (K === 'perc') { const x = p.x + 254, y = p.y + 56;
      if (Math.hypot((x - 640) / 114, (y - 244) / 36) < 1) this.strikeDrum(x, y); }""")
    note = re.search(r"(?m)^    if \(K === 'perc'\) \{ if \(m < 50\).*?$", html)
    if not note:
        raise ValueError("Could not find the percussion keyboard handler")
    replace_once(note[0], "    if (K === 'perc') this.strikeDrum(640, 244, hz(m));")
    profile = re.search(r"(?ms)^  perc: \{ viz: 'perc'.*?(?=^\};)", html)
    if not profile:
        raise ValueError("Could not find the percussion profile")
    replace_once(profile[0], """  perc: { viz: 'perc', name: 'VaDrum', family: 'Percussion', tint: '#F08A6E',
    preset: 'Analog Bass Drum', hint: 'Tap the drum head to strike.', idle: 'Play the keyboard for pitched strikes.',
    range: [24, 84], controls: [{ l: 'Tune', t: '50%', v: 0.5 }, { l: 'Decay', t: '50%', v: 0.5 },
      { l: 'Tone', t: '50%', v: 0.5 }, { l: 'Level', t: '80%', v: 0.8 }],
    articLabel: 'Accent', artic: ['Soft', 'Medium', 'Hard'], ai: 1,
    pro: [{ n: 'Circuit', p: [['Pulse Width', 0.090909, '1.00 ms'],
      ['Attack Gate', 0.27, '5.4 ms'], ['Pitch Sigh', 1, 'On']] }] }
""")
    controls_override = re.search(r"(?m)^Object.assign\(PROFILES.perc, \{ controls: .*?\n", html)
    if not controls_override:
        raise ValueError("Could not find the percussion control override")
    replace_once(controls_override[0], "Object.assign(PROFILES.perc, {\n")
    performance = re.search(
        r'(?s)(<div style="flex:1;display:flex;gap:12px;padding:0 20px 12px;min-height:0">)'
        r'\s*<div style="display:flex;gap:8px">.*?(?=\s*<svg data-vellum-id="performance-keyboard")', html)
    if not performance or 'Pitch bend wheel' not in performance[0] or '{{pd.label}} pedal' not in performance[0]:
        raise ValueError("Could not identify the original performance wheels and pedal")
    replace_once(performance[0], performance[1])

    return html


def stage_gong(html):
    """Derive the shipped Gong editor from the authored combined percussion scene.

    The source design is intentionally retained as a combined percussion prototype.
    Product capture must materialize a single Gong surface so its artwork, hit
    targets, keyboard routing, and controls agree with the instrument name.
    """
    def replace_once(old, new, description):
        nonlocal html
        if html.count(old) != 1:
            raise ValueError(f"Expected one Gong source target for {description}")
        html = html.replace(old, new, 1)

    replace_once('<!-- GONG FRAME + DRUM (static art) -->',
                 '<!-- GONG FRAME (static art) -->', 'static-art heading')
    replace_once('<clipPath id="headclip"><ellipse cx="640" cy="244" rx="112" ry="34"></ellipse></clipPath>',
                 '', 'drum clip')

    # Keep the wooden frame and animated Gong-independent bow marker while
    # removing the entire red drum shell, head, lugs, and static drum glow.
    drum_start = '            <g filter="url(#drop)">\n              <line x1="560" y1="330"'
    drum_finish = '                        <g transform="rotate(-24 210 352)"'
    start = html.find(drum_start)
    finish = html.find(drum_finish, start)
    if start < 0 or finish < 0:
        raise ValueError('Could not isolate combined percussion drum artwork')
    html = html[:start] + html[finish:]

    # The moving Gong layer is retained. Mark it as its own stable art node and
    # leave the live ripple layer below it for the native importer.
    replace_once('<svg class="lay" viewBox="0 0 772 400" aria-hidden="true" style="pointer-events:none;will-change:transform;',
                 '<svg data-vellum-static-art="" data-vellum-id="gong-art" class="lay" viewBox="0 0 772 400" aria-hidden="true" style="pointer-events:none;will-change:transform;',
                 'gong artwork identity')
    replace_once('opacity="{{v.gongGlow}}"', 'id="gong-glow" opacity="{{v.gongGlow}}"',
                 'live Gong strike highlight')

    replace_once('<g clip-path="url(#headclip)">\n              <sc-for list="{{v.drip}}" as="r" hint-placeholder-count="2"><ellipse cx="{{r.x}}" cy="{{r.y}}" rx="{{r.r}}" ry="{{r.ry}}" fill="none" stroke="{{p.tint}}" stroke-width="2.5" opacity="{{r.o}}"></ellipse></sc-for>\n              <ellipse cx="640" cy="244" rx="112" ry="34" fill="{{p.tint}}" opacity="{{v.headGlow}}"></ellipse>\n            </g>',
                 '', 'drum live overlay')

    replace_once("if (K === 'perc') { const dg = Math.hypot(p.x - 300, p.y - 215); if (dg < 150) this.strikeGong(p.x, p.y, dg / 150); else if (Math.pow((p.x - 640) / 114, 2) + Math.pow((p.y - 244) / 36, 2) < 1 || (p.x > 528 && p.x < 752 && p.y > 244 && p.y < 350)) this.strikeDrum(p.x, p.y); }",
                 "if (K === 'perc') { const dg = Math.hypot(p.x - 300, p.y - 215); if (dg < 150) this.strikeGong(p.x, p.y, dg / 150); }",
                 'Gong pointer routing')
    replace_once("if (K === 'perc') { if (m < 50) this.strikeDrum(640, 244, hz(m + 12)); else this.strikeGong(300, 215, 0.4, hz(m) / hz(50)); }",
                 "if (K === 'perc') this.strikeGong(300, 215, 0.4, hz(m) / hz(50));",
                 'Gong keyboard routing')
    drum_method = "  strikeDrum(x, y, f) { const e = clamp(Math.hypot((x - 640) / 112, (y - 244) / 34), 0, 1); this.play(this.drum(f || 62, e), 0.9); this.hit({ k: 'drum', i: 0, a: 1, tau: 400, x, y: Math.min(y, 268) }); this.say('Analog drum · ' + (e > 0.6 ? 'edge hit' : 'centre hit')); }\n"
    replace_once(drum_method, '', 'drum synthesis method')

    # Render only Gong motion. Do not leave a hidden drum state or stale drip
    # collection in the imported source because those become observable binding
    # candidates during strict materialization.
    replace_once("v.gongGlow = f1(Math.min(0.22, this.amp('gong', 0, now) * 0.22)); v.headGlow = f1(Math.min(0.3, this.amp('drum', 0, now) * 0.3));",
                 "v.gongGlow = f1(Math.min(0.22, this.amp('gong', 0, now) * 0.22));",
                 'Gong glow')
    drip = "      v.drip = []; S.hits.filter((q) => q.k === 'drum').slice(-2).forEach((q) => { const t = now - q.t0; [0, 90].forEach((d) => { const tt = t - d; if (tt > 0) v.drip.push({ x: f1(q.x), y: f1(q.y), r: f1(tt * 0.34), ry: f1(tt * 0.105), o: f1(Math.max(0, Math.exp(-tt / 350))) }); }); });\n"
    replace_once(drip, '', 'drum ripple state')

    # Keep the same control surface shape while removing the Drum group and
    # drum-specific wording. This is the source of truth for Easy/Pro labels.
    profile_start = html.find("  perc: { viz: 'perc'")
    profile_end = html.find("\n};", profile_start)
    if profile_start < 0 or profile_end < 0:
        raise ValueError('Could not locate combined percussion profile')
    profile = """  perc: { viz: 'perc', name: 'Gong', family: 'Percussion', tint: '#F08A6E', preset: 'Wind Gong · Hall', hint: 'Tap anywhere on the gong, centre or edge.', idle: 'Play the keyboard to strike the Gong', range: [36, 96],
    controls: [{ l: 'Beater', t: 'Medium', v: 0.5 }, { l: 'Bloom', t: '58%', v: 0.58 }, { l: 'Damping', t: '10%', v: 0.1 }, { l: 'Size', t: '80 cm', v: 0.55 }, { l: 'Room', t: 'Hall', v: 0.6 }], articLabel: 'Hit', artic: ['Soft', 'Medium', 'Hard', 'Choke'], ai: 1,
    pro: [{ n: 'Gong', p: [['Plate thickness', 0.5, '2 mm'], ['Bloom time', 0.6, '1.4 s'], ['Shimmer', 0.55, '55%'], ['Hammered', 0.7, '70%']] },
      { n: 'Beater', p: [['Beater mass', 0.5, '220 g'], ['Felt hardness', 0.4, '40%'], ['Rebound', 0.3, '30%']] },
      { n: 'Space', p: [['Room', 0.4, 'Hall'], ['Distance', 0.5, '4 m'], ['Stereo width', 0.7, '70%'], ['Tail', 0.65, '3.2 s']] }] }"""
    html = html[:profile_start] + profile + html[profile_end:]
    controls_start = html.find('Object.assign(PROFILES.perc, {')
    controls_end = html.find('\nObject.assign(PROFILES.kit', controls_start)
    if controls_start < 0 or controls_end < 0:
        raise ValueError('Could not locate percussion control override')
    controls = """Object.assign(PROFILES.perc, { controls: [{ l: 'Beater', t: 'Medium', v: 0.5 }, { l: 'Strike Point', t: 'Middle', v: 0.5 }, { l: 'Bloom', t: '58%', v: 0.58 }, { l: 'Size', t: '80 cm', v: 0.55 }],
  pedal: { role: 'damp', label: 'Damping', tag: 'CC4', cc: [4, 11], v: 0 }, mod: 0, modLabel: 'Mod', modKnob: null });"""
    html = html[:controls_start] + controls + html[controls_end:]
    return html


def stage_kit(html, artwork):
    html = html.replace('data-vellum-id="cello-', 'data-vellum-id="kit-')
    changes = (
        ('<svg x="0" y="0" width="772" height="400" viewBox="{{pl.vb}}"',
         '<svg id="kit-overlay-coordinates" x="0" y="0" width="772" height="400" viewBox="{{pl.vb}}"'),
        ('v.kp = KIT.map((q, i) => ({ i, x: q.x,', 'v.kp = KIT.map((q, i) => ({ i, name: q.n, x: q.x,'),
        ('<ellipse cx="{{q.x}}" cy="{{q.y}}" rx="{{q.rx}}" ry="{{q.ry}}" fill="{{p.tint}}" opacity="{{q.g}}">',
         '<ellipse id="kit-pad-{{q.name}}" cx="{{q.x}}" cy="{{q.y}}" rx="{{q.rx}}" ry="{{q.ry}}" fill="{{p.tint}}" opacity="{{q.g}}">'),
    )
    for old, new in changes:
        if html.count(old) != 1:
            raise ValueError(f"Expected one Studio Kit annotation target: {old}")
        html = html.replace(old, new, 1)
    plate = artwork.read_text()
    if plate.count('<svg xmlns=') != 1:
        raise ValueError("Expected one Static Kit plate SVG")
    artwork.write_text(plate.replace('<svg xmlns=',
                                     '<svg data-vellum-static-art="" data-vellum-id="kit-plate-art" xmlns=', 1))
    return html


def write_kit_geometry(output):
    # Keep the per-lane capture copies for the standalone geometry verifier.
    for state in KIT_PLANS:
        lane = output / state
        if (lane / "interaction-plan.json").exists():
            result = json.loads((lane / "import.json").read_text())
            revision = result["data"]["backend"]["data"]["activeRevision"]
            capture = lane / "project/sources/imported/main" / revision / "capture.json"
            (lane / "capture.json").write_bytes(capture.read_bytes())

    def walk(node):
        yield node
        for child in node["children"]:
            yield from walk(child)

    def read_geometry(state):
        receipt = read_browser_capture(output / state)
        pads = []
        view_box = None
        for node in walk(receipt["root"]):
            attrs = node["properties"].get("attributes", {})
            target = attrs.get("id", "")
            if target == "kit-overlay-coordinates":
                view_box = list(map(float, attrs["viewBox"].split()))
            if target.startswith("kit-pad-"):
                pads.append({"id": target.removeprefix("kit-pad-"),
                             **{key: float(attrs[key]) for key in ("cx", "cy", "rx", "ry")}})
        if [pad["id"] for pad in pads] != list(KIT_TARGETS) or not view_box:
            raise ValueError(f"{state}: missing or reordered kit hit geometry")
        if any(min(pad["rx"], pad["ry"]) <= 0 for pad in pads):
            raise ValueError(f"{state}: found a drum pad without a positive hit area")
        return {"viewBox": view_box, "pads": pads}

    geometry = read_geometry("easy")
    for state in KIT_PLANS:
        if read_geometry(state) != geometry:
            raise ValueError(f"{state}: kit hit geometry moved")
    (output / "kit-geometry.json").write_text(json.dumps(geometry, indent=2) + "\n")


def stage_prepared_piano(html):
    replacements = (
        ('whites.push({ note: n,', 'whites.push({ note: n, slot: n - base,'),
        ('blacks.push({ note: n,', 'blacks.push({ note: n, slot: n - base,'),
        ('<g style="cursor:pointer" onPointerDown="{{w.play}}"',
         '<g id="key-{{w.slot}}" style="cursor:pointer" onPointerDown="{{w.play}}"'),
        ('<g style="cursor:pointer" onPointerDown="{{b.play}}"',
         '<g id="key-{{b.slot}}" style="cursor:pointer" onPointerDown="{{b.play}}"'),
        ('title="Add a control from Pro Studio"', 'data-vellum-id="add-control" title="Add a control from Pro Studio"'),
        ('onPointerDown="{{a.pick}}"', 'data-vellum-id="preparation-material-{{a.t}}" onPointerDown="{{a.pick}}"'),
        ('onPointerDown="{{h.mapDown}}"', 'data-vellum-id="keyboard-range" onPointerDown="{{h.mapDown}}"'),
        ('aria-label="Pitch bend wheel"', 'data-vellum-id="pitch-bend-wheel" aria-label="Pitch bend wheel"'),
        ('aria-label="Modulation wheel"', 'data-vellum-id="modulation-wheel" aria-label="Modulation wheel"'),
        ('aria-label="{{pd.label}} pedal"', 'data-vellum-id="performance-pedal" aria-label="{{pd.label}} pedal"'),
        ('aria-label="Octave up"', 'data-vellum-id="octave-up" aria-label="Octave up"'),
        ('aria-label="Octave down"', 'data-vellum-id="octave-down" aria-label="Octave down"'),
        ('data-vellum-id="cello-stage"', 'data-vellum-id="piano-stage"'),
        ('data-vellum-id="cello-body-art"', 'data-vellum-id="piano-body-art"'),
        ('<polyline points="{{c.pts}}" fill="none" stroke="{{c.col}}"',
         '<polyline id="course-{{c.i}}" points="{{c.pts}}" fill="none" stroke="{{c.col}}"'),
        ('<polyline points="{{c.pts}}" fill="none" stroke="#FFFFFF"',
         '<polyline id="course-{{c.i}}-shine" points="{{c.pts}}" fill="none" stroke="#FFFFFF"'),
        ('return { y, sy: y + 3, y2: y, end: pEnd(i)', 'return { i, y, sy: y + 3, y2: y, end: pEnd(i)'),
        ('<sc-for list="{{v.preps}}" as="pr" hint-placeholder-count="6">\n              <g>',
         '<sc-for list="{{v.preps}}" as="pr" hint-placeholder-count="6">\n              <g id="preparation-{{pr.k}}">'),
        ('return { x: f1(x), y, rx: f1(x - sz[0] / 2)', 'return { k, x: f1(x), y, rx: f1(x - sz[0] / 2)'),
    )
    for old, new in replacements:
        if html.count(old) != 1:
            raise ValueError(f"Expected one Prepared Piano annotation target: {old}")
        html = html.replace(old, new, 1)
    return html


def verify_prepared_piano_capture(output):
    def walk(node):
        yield node
        for child in node["children"]:
            yield from walk(child)

    def capture(state):
        file = output / state / "project/ui/generated/main.materialized.json"
        nodes = list(walk(json.loads(file.read_text(encoding="utf-8"))["root"]))
        stage = next(node for node in nodes if node["id"] == "main/piano-stage")
        paths = {node["id"].split("_")[-1] for node in walk(stage)
                 if node["kind"] == "path" and "_course-" in node["id"]}
        expected = {f"course-{index}{suffix}" for index in range(12) for suffix in ("", "-shine:shape")}
        if paths != expected:
            raise ValueError(f"{state} did not retain all twelve piano courses and highlights")
        bolt = next(node for node in walk(stage) if node["id"].endswith("_preparation-0"))
        body = next(node["properties"]["layout"] for node in walk(bolt)
                    if node["kind"] == "path" and node["properties"]["path"].get("stroke") == "#4a4e56")
        return stage["properties"], (body["x"] + body["width"] / 2, body["y"] + body["height"] / 2)

    keys = {f"key-{i}" for i in range(49)}
    for state in ("easy", "pinned", "octave-up", "range-high"):
        file = output / state / "project/ui/generated/main.materialized.json"
        root = json.loads(file.read_text(encoding="utf-8"))["root"]
        ids = {match[1] for node in walk(root)
               if (match := re.fullmatch(r"main/browser-svg-anchor-performance-keyboard:\d+_(key-\d+)", node["id"]))}
        if ids != keys:
            raise ValueError(f"{state} changed the set of keyboard hit target identities")

    stage, (before_x, before_y) = capture("easy")
    _, (after_x, after_y) = capture("bolt-moved")
    view_width = float(stage["attributes"]["viewBox"].split()[2])
    drag_pixels = PIANO_PLANS["bolt-moved"][0]["dx"]
    expected_delta = drag_pixels * view_width / stage["layout"]["width"]
    if abs(after_x - before_x - expected_delta) > 0.2 or abs(after_y - before_y) > 0.1:
        raise ValueError(f"Prepared Piano bolt moved from {(before_x, before_y)} to {(after_x, after_y)}")
    # The authored second course spans x=120 to x=658 in SVG coordinates.
    receipt = {
        "course": 1, "note": 38, "drag_css_px": drag_pixels,
        "before": {"x": before_x, "y": before_y, "position": (before_x - 120) / 538},
        "after": {"x": after_x, "y": after_y, "position": (after_x - 120) / 538},
    }
    (output / "preparation-drag.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")


TRUMPET_PLATES = {
    "c_trumpet": ("c-trumpet", "C Trumpet", (54, 88), 48),
    "piccolo_trumpet": ("piccolo-trumpet", "Piccolo Trumpet", (62, 93), 58),
    "bb_flugelhorn": ("bb-flugelhorn", "B-flat Flugelhorn", (40, 92), 46),
    "eb_flugelhorn": ("eb-flugelhorn", "E-flat Flugelhorn", (45, 96), 51),
    "french_horn_f": ("french-horn-f", "French Horn in F", (35, 77), 41),
    "french_horn_bb": ("french-horn-bb", "French Horn in B-flat", (35, 81), 46),
    "euphonium": ("euphonium", "Euphonium", (34, 74), 34),
    "bass_tuba": ("eb-tuba", "E-flat Tuba", (24, 65), 27),
    "contrabass_tuba": ("bass-tuba", "Bass Tuba", (22, 60), 22),
    "alto_trombone": ("alto-trombone", "Alto Trombone", (45, 77), 39),
    "tenor_trombone": ("tenor-trombone", "Tenor Trombone", (34, 74), 34),
    "tenor_bass_trombone": ("tenor-bass-trombone", "Tenor-Bass Trombone", (34, 72), 34),
    "bass_trombone": ("bass-trombone", "Bass Trombone", (29, 70), 34),
    "double_bass_trombone": ("double-bass-trombone", "Double Bass Trombone", (24, 65), 29),
}


SOLO_PLATES = {
    "solo_violin": ("violin", "Violin", (55, 96), (76, 69, 62, 55)),
    "solo_viola": ("viola", "Viola", (48, 88), (69, 62, 55, 48)),
    "solo_bass": ("double-bass", "Double Bass", (28, 67), (43, 38, 33, 28)),
}

WOODWIND_PLATES = {
    "flute": ("Flute", 60, 91), "piccolo": ("Piccolo", 74, 98),
    "alto_flute": ("Alto Flute", 55, 84), "bass_flute": ("Bass Flute", 48, 79),
    "bb_clarinet": ("Clarinet", 50, 92), "bass_clarinet": ("Bass Clarinet", 34, 77),
    "soprano_sax": ("Soprano Sax", 56, 88), "alto_sax": ("Alto Sax", 49, 81),
    "tenor_sax": ("Tenor Sax", 44, 76), "baritone_sax": ("Baritone Sax", 36, 69),
    "oboe": ("Oboe", 58, 91), "english_horn": ("English Horn", 52, 84),
    "bassoon": ("Bassoon", 34, 75), "contrabassoon": ("Contrabassoon", 22, 58),
}


def stage_woodwind(html, plate, assets):
    """Adapt the exported wind studio to a modeled woodwind and its PMS plate."""
    name, low, high = WOODWIND_PLATES[plate.stem]
    flute = plate.stem in {"flute", "piccolo", "alto_flute", "bass_flute"}
    base = max(24, min(60, 12 * int((((low + high) / 2 - 24) / 12) + 0.5)))
    root_note = max(low, base + 12)
    records = json.loads(plate.with_name("manifest.json").read_text())
    record = records[plate.stem]
    if record["svg"] != plate.name or ET.parse(plate).getroot().get("viewBox") != "0 0 800 320":
        raise ValueError(f"Unexpected PMS artwork for {name}")
    anchor = record["anchor"]
    artwork = "woodwind-plate.svg"
    (assets / artwork).write_bytes(plate.read_bytes())
    start = html.index('<svg data-vellum-static-art="" data-vellum-id="trumpet-body-art"')
    finish = html.index("</svg>", start) + len("</svg>")
    # Keyboard and dial gradients reference definitions in the stage SVG.
    defs_end = html.index("</defs>", start) + len("</defs>")
    html = html[:defs_end] + (
        '</svg>'
        f'<img data-vellum-id="woodwind-body" alt="" src="{artwork}" '
        'style="position:absolute;left:-16.8px;top:48px;width:960px;height:384px;pointer-events:none">'
    ) + html[finish:]
    start = html.index('<sc-if value="{{is.reed}}"', html.index('data-vellum-id="trumpet-stage"'))
    finish = html.index('<sc-if value="{{is.perc}}"', start)
    html = html[:start] + (
        '<sc-if value="{{is.reed}}" hint-placeholder-val="{{false}}"><g>'
        '<path id="trumpet-air" d="{{v.air}}" fill="none" stroke="{{p.tint}}" '
        'stroke-width="3" stroke-dasharray="6 10" stroke-dashoffset="{{v.dash}}" opacity="{{v.airO}}"></path>'
        '</g></sc-if>\n        '
    ) + html[finish:]
    x0, y0 = anchor["mouth_x"] - 14, anchor["mouth_y"] + 40
    x1, y1 = anchor["bell_x"] - 14, anchor["bell_y"] + 40
    # The path is a breath cue, so keep it near the mouthpiece instead of
    # drawing a straight line across the empty interior of a curved tube.
    air = f"M{x0 - 18:g} {y0 + 7:g} Q{x0 - 9:g} {y0 - 5:g} {x0:g} {y0:g}"
    pro = [
        ["Breath", [["Breath noise", 0 if flute else 0.5], ["Tongue hardness", 0.5],
                    ["Overblow", 0], ["Flutter rate", 6 / 13 if flute else 0.5]]],
        ["Resonance", [["Half hole", 0], ["Key noise", 0 if flute else 0.35],
                       ["Growl rate", 1 / 3 if flute else 0.339]]],
        ["Performance", [["Compression", 0 if flute else 0.35], ["Output level", 0.826]]],
        ["Space", [["Distance", 0.38 if flute else 0.35], ["Mic spread", 0.92 if flute else 0.5],
                   ["Room", 0.55], ["Room size", 1.05 / 1.15 if flute else 0.739]]],
    ]
    pro = [{"n": group, "p": [[label, value, f"{round(100 * value)}%"] for label, value in rows]}
           for group, rows in pro]
    controls = [
        {"cc": 1, "l": "Vibrato", "v": 0, "t": "0%", "src": "CC1"},
        {"cc": 76, "l": "Vibrato Speed", "v": 0.426 if flute else 0.44, "t": "5.1 Hz" if flute else "5.2 Hz"},
        {"cc": 22, "l": "Growl", "v": 0, "t": "0%"},
        {"cc": 20, "l": "Flutter", "v": 0, "t": "Off"},
        {"cc": 5, "l": "Portamento", "v": 3 / 149 if flute else 0.1633, "t": "4 ms" if flute else "10 ms"},
    ]
    hint = "Hold the stage to play. Drag upward for more breath, or use the keyboard and breath pedal."
    body = {
        "viz": "reed", "name": name, "family": "Woodwind", "tint": "#F2B544",
        "preset": "Studio Wind · Mid Hall", "hint": hint, "idle": "Breath shapes intensity",
        "range": [low, high], "controls": controls, "articLabel": "Tonguing",
        "artic": ["Soft", "Natural", "Firm", "Hard"], "ai": 1, "pro": pro,
    }
    beginning = html.index("  reed: { viz: 'reed',")
    ending = html.index("  perc: {", beginning)
    html = html[:beginning] + "  reed: " + json.dumps(body) + ",\n" + html[ending:]
    beginning = html.index("Object.assign(PROFILES.reed,")
    ending = html.index("Object.assign(PROFILES.plucked,", beginning)
    defaults = {"pedal": {"role": "breath", "label": "Breath", "tag": "CC2", "cc": [2, 11, 7],
                          "v": 0.74 if flute else 0.72}, "mod": 0, "modLabel": "Vib", "modKnob": 0}
    html = html[:beginning] + "Object.assign(PROFILES.reed, " + json.dumps(defaults) + ");\n" + html[ending:]
    beginning = html.index("    if (K === 'reed') { const vx")
    ending = html.index("    if (K === 'pcello')", beginning)
    html = html[:beginning] + "    if (K === 'reed') this.startBlow(p.y);\n" + html[ending:]
    html, count = re.subn(r"  trumpetF\(v, br\) \{[^\n]+", f"  trumpetF(v, br) {{ return hz({root_note}); }}", html)
    if count != 1:
        raise ValueError("Expected one exported wind pitch handler")
    html = html.replace("M60 190 H310 M398 190 H540 C620 190 680 175 738 150", air, 1)
    return html, {
        "woodwind": "flute" if flute else "reed", "instrument": plate.stem,
        "keyboardBase": base, "range": [low, high], "openNote": root_note,
        "controls": controls, "pressure": defaults["pedal"]["v"], "valves": [],
        "bell": {"x": x1, "y": y1, "radius": 0},
        "proDefaults": {label: value for group in pro for label, value, _ in group["p"]},
    }


def stage_bowed_engine_controls(html):
    """Extend the imported Pro groups with processor controls absent from the design."""
    anchor = "PROFILES.pcello.pro = PROFILES.bowed.pro;"
    if html.count(anchor) != 1:
        raise ValueError("Expected the shared Bowed Pro Studio groups")
    additions = """
PROFILES.bowed.pro.find(g => g.n === 'Strings').p.push(['Tuning', 0.5, '0 st']);
PROFILES.bowed.pro.find(g => g.n === 'Body').p.push(['Tone', 0.55, '55%']);
PROFILES.bowed.pro.find(g => g.n === 'Space').p.push(['Output level', 0.8, '80%']);
"""
    return html.replace(anchor, anchor + additions, 1)


def stage_cello_strings(html):
    # Keep the offset shadow on the same animated path as the string,
    # outside the browser snapshot of the body.
    html, count = re.subn(
        r'<g filter="url\(#blur1\)" opacity="\.5" stroke="#000">\s*'
        r'(?:<line x1="152" y1="\d+" x2="590" y2="\d+" stroke-width="[\d.]+"></line>){4}</g>',
        "", html,
    )
    if count != 1:
        raise ValueError("Expected one Cello string shadow group")
    shadow_target = '<polyline id="string-{{s.i}}"'
    if html.count(shadow_target) != 1:
        raise ValueError("Expected one live Cello string template")
    html = html.replace(
        shadow_target,
        '<polyline style="filter:drop-shadow(2px 4px 1.1px rgba(0,0,0,.5))" id="string-{{s.i}}"',
    )
    pitch = re.search(r"^const CELLO = \{ ys: (\[[^\n]+?\]), notes: (\[[^\n]+?\]) \};$",
                      html, re.MULTILINE)
    span = re.search(r"\bvib\((\d+), (\d+), y, A, i, now\)", html)
    if not pitch or not span:
        raise ValueError("Missing authored Cello string geometry")
    string_ys, notes = (json.loads(value) for value in pitch.groups())
    if len(string_ys) != 4 or len(notes) != 4:
        raise ValueError("Expected four authored Cello strings and pitches")
    nut_x, bridge_x = map(int, span.groups())
    strings = [
        {"nutX": nut_x, "nutY": y, "bridgeX": bridge_x, "bridgeY": y, "note": note}
        for y, note in zip(string_ys, notes, strict=True)
    ]
    # Join the moving span to the static tail at the authored string heights.
    for string in strings:
        y = string["bridgeY"]
        tail = f'<line x1="590" y1="{y}" x2="652" y2="{y}"'
        if html.count(tail) != 1:
            raise ValueError(f"Expected one Cello tail segment at y={y}")
        html = html.replace(tail, tail.replace('x1="590"', f'x1="{bridge_x}"'))
    return html, {
        "instrument": "cello", "keyboardBase": 36, "range": [36, 76],
        "nut": nut_x, "bridge": bridge_x, "bowMin": 480, "bowMax": 584,
        "bowHome": 548, "strings": strings,
    }


def stage_pms_cello(html, artwork):
    """Keep the exported plate and give each live string layer a native identity."""
    contract = re.search(r"^const PC = (\{[^\n]+\});$", html, re.MULTILINE)
    if not contract:
        raise ValueError("Missing CelloPMS string coordinates")
    pc = json.loads(re.sub(r"\b([A-Za-z]+):", r'"\1":', contract[1]))
    box = re.search(r"pcello: \{.*?plate: \{ box: (\[[^\]]+\])", html, re.DOTALL)
    if not box:
        raise ValueError("Missing CelloPMS plate viewport")
    vx, vy, width, height = json.loads(box[1])
    scale = min(772 / width, 400 / height)
    x0 = (772 - width * scale) / 2 - vx * scale
    y0 = (400 - height * scale) / 2 - vy * scale
    x = lambda value: value * scale + x0
    y = lambda value: value * scale + y0

    plate = artwork.read_text(encoding="utf-8")
    plate, count = re.subn(r'<svg xmlns=', '<svg data-vellum-static-art="" xmlns=', plate)
    if count != 1:
        raise ValueError("Expected one CelloPMS plate SVG")
    artwork.write_text(plate, encoding="utf-8")

    group = '<sc-if value="{{is.pcello}}" hint-placeholder-val="{{false}}">'
    nested = html.index('<svg x="0" y="0" width="772" height="400" viewBox="{{pl.vb}}"')
    start = html.index(group, nested)
    close = '</sc-if>'
    end = html.index(close, start) + len(close)
    live = html[start:end]
    for stroke, suffix in (("#2b2d31", "-shadow"), ("{{s.c}}", ""), ("#FFFFFF", "-shine")):
        old = '<polyline points="{{s.pts}}" fill="none" stroke="' + stroke + '"'
        new = old.replace("<polyline ", '<polyline id="string-{{s.i}}' + suffix + '" ')
        if live.count(old) != 1:
            raise ValueError(f"Missing CelloPMS live string layer {stroke}")
        live = live.replace(old, new)
    transform = f"matrix({scale} 0 0 {scale} {x0} {y0})"
    live = live.replace('<g opacity="{{v.pbow.o}}">',
                        f'<g id="cello-bow" opacity="{{{{v.pbow.o}}}}"><g transform="{transform}">', 1)
    live = live.replace('</g>\n              </g>', '</g></g>\n              </g>', 1)
    outer = html.rfind('<sc-if value="{{is.plate}}"', 0, nested)
    html = html[:outer] + live + "\n" + html[outer:start] + html[end:]
    old = "return { pts: vibL(PC.nut, yy[0], PC.bx, yy[1], A, k, now), w: f1(t), w0: f1(t + 0.7), w1: f1(t * 0.34)"
    new = (f"return {{ i: k, pts: vibL({x(pc['nut'])}, yy[0] * {scale} + {y0}, "
           f"{x(pc['bx'])}, yy[1] * {scale} + {y0}, A * {scale}, k, now), "
           f"w: f1(t * {scale}), w0: f1((t + 0.7) * {scale}), w1: f1(t * 0.34 * {scale})")
    if html.count(old) != 1:
        raise ValueError("Expected one CelloPMS vibration template")
    html = html.replace(old, new)
    strings = [{"nutX": x(pc["nut"]), "bridgeX": x(pc["bx"]), "nutY": y(nut_y),
                "bridgeY": y(bridge_y), "note": note}
               for (nut_y, bridge_y), note in zip(pc["s"], pc["notes"], strict=True)]
    return html, {
        "instrument": "cello", "keyboardBase": 36, "range": [36, 76],
        "nut": x(pc["nut"]), "bridge": x(pc["bx"]),
        "bowMin": x(pc["bmin"]), "bowMax": x(pc["bmax"]), "bowHome": x(478),
        "strings": strings, "separateStringShadow": True,
    }


def stage_trumpet(html):
    # Instrument.dc.html is also used by Reed.dc.html with profile="reed".
    # Select that authored variant on the staged copy while keeping its runtime
    # and assigning stable identities to the moving trumpet artwork.
    changes = (
        ('"default":"bowed"', '"default":"reed"'),
        ("this.props.profile ?? 'bowed'", "this.props.profile ?? 'reed'"),
        ('data-vellum-id="cello-body-art"', 'data-vellum-id="trumpet-body-art"'),
        ('data-vellum-id="cello-stage"', 'data-vellum-id="trumpet-stage"'),
        ('<rect x="{{vl.sx}}"', '<rect id="valve-stem-{{vl.i}}" x="{{vl.sx}}"'),
        ('<ellipse cx="{{vl.mx}}"', '<ellipse id="valve-cap-{{vl.i}}" cx="{{vl.mx}}"'),
        ('return { sx: x + 10, sy: by', 'return { i: k, sx: x + 10, sy: by'),
        ('<path d="{{v.air}}"', '<path id="trumpet-air" d="{{v.air}}"'),
        ("['Tail', 0.55, '2.2 s']] }] },",
         "['Tail', 0.55, '2.2 s'], ['Output level', 0.7874016, '79%']] }] },"),
        ('<ellipse cx="742" cy="190" rx="10" ry="90" fill="{{p.tint}}"',
         '<ellipse id="trumpet-bell" cx="742" cy="190" rx="10" ry="90" fill="{{p.tint}}"'),
    )
    for original, staged in changes:
        expected = 2 if original == "this.props.profile ?? 'bowed'" else 1
        if html.count(original) != expected:
            raise ValueError(f"Expected {expected} Trumpet annotation target(s): {original}")
        html = html.replace(original, staged)
    return html


def stage_trumpet_plate(html, plate_path, assets):
    instrument, name, note_range, open_note = TRUMPET_PLATES[plate_path.stem]
    record = json.loads(plate_path.with_name("manifest.json").read_text())[plate_path.stem]
    if record["svg"] != plate_path.name:
        raise ValueError("PMS manifest does not name the supplied trumpet plate")
    anchor = record["anchor"]
    root = ET.parse(plate_path).getroot()
    if root.get("viewBox") != "0 0 800 320":
        raise ValueError(f"Unexpected PMS {name} viewport")

    upright = anchor["bell_dir"] == [0, -1]
    slide = bool(record.get("slide"))
    rotary = slide or plate_path.stem.startswith("french_horn_") or plate_path.stem == "contrabass_tuba"
    scale, left, top = (0.75, 10, 80) if slide else (1.0, -14, 40)
    point_x = lambda value: round(left + scale * value, 4)
    point_y = lambda value: round(top + scale * value, 4)
    valves = []
    pieces = list(root)
    anchors = list(anchor["valves"])
    if upright or plate_path.stem == "french_horn_bb":
        # These models have the five-semitone attachment shown on the plate.
        # Its control is spaced from the third valve like the other valves.
        x, y, radius = anchors[-1]
        attachment_x = x + (x - anchors[-2][0])
        if not any(node.tag.endswith("}ellipse") and abs(float(node.get("cx", -1)) - attachment_x) < 0.1
                   and abs(float(node.get("cy", -1)) - y) < 1
                   and (rotary or node.get("stroke") == "#6a5526")
                   and float(node.get("rx", 0)) >= radius * 0.7
                   for node in pieces):
            raise ValueError(f"Expected the {name} fourth valve on the supplied plate")
        anchors.append((attachment_x, y, radius))
    for x, y, radius in anchors:
        if rotary:
            valves.append({"x": point_x(x), "y": point_y(y), "radius": radius * scale})
            continue
        caps = [i for i, node in enumerate(pieces)
                if node.tag.endswith("}ellipse") and node.get("stroke") == "#6a5526"
                and abs(float(node.get("cx", -1)) - x) < 0.1 and abs(float(node.get("cy", -1)) - y) < 1]
        if len(caps) != 1:
            raise ValueError(f"Expected an identifiable valve cap at {x}, {y}")
        cap = caps[0]
        moving = pieces[cap - 4:cap + 1]
        if [node.tag.rsplit("}", 1)[-1] for node in moving] != ["path", "path", "path", "ellipse", "ellipse"]:
            raise ValueError(f"Unexpected PMS valve structure at {x}, {y}")
        for node in moving:
            root.remove(node)
        valves.append({"x": x - 14, "y": y + 40, "radius": radius, "travel": 8, "stemHeight": 17})

    ET.register_namespace("", "http://www.w3.org/2000/svg")
    art = ET.tostring(root, encoding="unicode")
    start = html.index('<svg data-vellum-static-art="" data-vellum-id="trumpet-body-art"')
    finish = html.index("</svg>", start)
    defs_end = html.index("</defs>", start) + len("</defs>")
    if rotary or upright:
        # Keep dense static artwork in a local image and retain the interactive
        # rotors as live vectors in the adjacent stage SVG.
        artwork = f"{instrument}-plate.svg"
        width, height = 960 * scale, 384 * scale
        absolute = f"position:absolute;top:{top * 1.2:g}px;width:{width:g}px;height:{height:g}px;pointer-events:none"
        image = (f'<img data-vellum-id="trumpet-body-image" alt="" src="{artwork}" '
                 f'style="{absolute};left:{left * 1.2:g}px">')
        if slide:
            for section in ("body", "slide"):
                source = plate_path.with_suffix(f".{section}.svg")
                destination = artwork if section == "body" else f"{instrument}-slide.svg"
                (assets / destination).write_bytes(source.read_bytes())
            image = (f'<img data-vellum-id="trumpet-slide-image" alt="" src="{instrument}-slide.svg" '
                     f'style="{absolute};left:{{{{v.slideLeft}}}}px">') + image
        else:
            (assets / artwork).write_text(art, encoding="utf-8")
        html = html[:defs_end] + "</svg>" + image + html[finish + len("</svg>"):]
    else:
        art = '<svg x="-14" y="40" width="800" height="320"' + art[art.index(" viewBox="):]
        html = html[:defs_end] + art + html[finish:]

    bell = {"x": point_x(anchor["bell_x"]), "y": point_y(anchor["bell_y"]),
            "radius": anchor["bell_r"] * scale}
    mouth = {"x": point_x(anchor["mouth_x"]), "y": point_y(anchor["mouth_y"])}
    valve_intervals = [2, 1, 3, 5]
    if slide:
        valve_intervals = {
            "tenor-bass-trombone": [5], "bass-trombone": [5, 8],
            "double-bass-trombone": [3, 7],
        }.get(instrument, [])
    lowering = " + ".join(f"(v[{index}] || 0) * {value}" for index, value in enumerate(valve_intervals)) or "0"
    if slide:
        lowering += " + Math.round(this.state.slide * 6)"
    if upright:
        bell["facingUp"] = True
        bell_hit = f"p.y < {bell['y'] + 24} && Math.abs(p.x - {bell['x']}) < {bell['radius']}"
        bell_transform = f' transform="rotate(-90 {bell["x"]} {bell["y"]})"'
    else:
        bell_hit = f"p.x > {bell['x'] - 24} && Math.abs(p.y - {bell['y']}) < {bell['radius']}"
        bell_transform = ""
    valve_coordinates = json.dumps(valves)
    changes = (
        ("name: 'Trumpet', family: 'Brass',", f"name: '{name}', family: 'Brass',"),
        ("range: [52, 82]", f"range: {json.dumps(note_range)}"),
        ("valves: [0, 0, 0]", f"valves: {json.dumps([0] * len(valves))}"),
        ("const vx = [329, 363, 397]; for (let k = 0; k < 3; k++) if (Math.abs(p.x - vx[k]) < 20 && Math.abs(p.y - 110) < 22)",
         f"const vx = {valve_coordinates}; for (let k = 0; k < vx.length; k++) if (Math.abs(p.x - vx[k].x) < vx[k].radius && Math.abs(p.y - vx[k].y) < 14)"),
        ("p.x > 690 && Math.abs(p.y - 190) < 95", bell_hit),
        ("v[0] * 2 + v[1] * 1 + v[2] * 3; return n * 116.54", f"{lowering}; return n * hz({open_note})"),
        ("v.valves = [316, 350, 384].map((x, k) => { const d = S.valves[k], by = d ? 120 : 106; return { i: k, sx: x + 10, sy: by, sh: 138 - by, mx: x + 13, by,",
         f"v.valves = {valve_coordinates}.map((v, k) => {{ const d = S.valves[k], travel = d ? v.travel : 0, by = v.y + travel; return {{ i: k, sx: v.x - 3, sy: by + 3, sh: v.stemHeight - travel, mx: v.x, by, rx: v.radius * .72, ry: v.radius * .20,"),
        ('cy="{{vl.by}}" rx="16" ry="8.5"', 'cy="{{vl.by}}" rx="{{vl.rx}}" ry="{{vl.ry}}"'),
        ('cx="742" cy="190" rx="10" ry="90" fill="{{p.tint}}"',
         f'cx="{bell["x"]}" cy="{bell["y"]}" rx="10" ry="{bell["radius"]}"{bell_transform} fill="{{{{p.tint}}}}"'),
        ("v.air = 'M60 190 H310 M398 190 H540 C620 190 680 175 738 150'",
         f"v.air = 'M{mouth['x']} {mouth['y']:.2f} Q{bell['x'] - 150} {mouth['y']:.2f} {bell['x']} {bell['y']}'"),
        ("748 + ph * 14", f"{bell['x'] + 6} + ph * 14"),
        ("760 + ph * 18", f"{bell['x'] + 18} + ph * 18"),
        ("f1(190 - r)", f"f1({bell['y']} - r)"),
        (" + ' 190 ' + ", f" + ' {bell['y']} ' + "),
        ("f1(190 + r)", f"f1({bell['y']} + r)"),
        ('<g filter="url(#lift)"><path d="M696,150',
         f'<g transform="translate({bell["x"] - 742} {bell["y"] - 190})" filter="url(#lift)"><path d="M696,150'),
    )
    for original, replacement in changes:
        expected = 2 if original == "748 + ph * 14" else 1
        if html.count(original) != expected:
            raise ValueError(f"Expected {expected} PMS Trumpet stage target(s): {original}")
        html = html.replace(original, replacement)
    if upright:
        html = html.replace('<path d="{{w.d}}" fill="none" stroke="{{p.tint}}" stroke-width="2.5"',
                            f'<path d="{{{{w.d}}}}"{bell_transform} fill="none" stroke="{{{{p.tint}}}}" stroke-width="2.5"', 1)
        mute_transform = f'translate({bell["x"] - 742} {bell["y"] - 190})'
        html = html.replace(f'transform="{mute_transform}" filter="url(#lift)"><path d="M696,150',
                            f'transform="{mute_transform} rotate(-90 742 190)" filter="url(#lift)"><path d="M696,150', 1)
    if rotary:
        start = html.index('<rect id="valve-stem-{{vl.i}}"')
        finish = html.index("</ellipse>", start) + len("</ellipse>")
        html = html[:start] + (
            '<circle id="valve-rotor-{{vl.i}}" cx="{{vl.mx}}" cy="{{vl.by}}" '
            'r="{{vl.rx}}" fill="none" stroke="{{vl.ring}}" stroke-width="2"></circle>'
        ) + html[finish:]
        html = html.replace(
            "travel = d ? v.travel : 0, by = v.y + travel",
            "travel = 0, by = v.y",
            1,
        )
    keyboard_base = max(24, min(60, 12 * int(((sum(note_range) / 2 - 24) / 12) + 0.5)))
    geometry = {"instrument": instrument, "keyboardBase": keyboard_base, "range": note_range,
                "openNote": open_note, "valves": valves, "valveIntervals": valve_intervals, "bell": bell}
    if slide:
        instructions = "Hold to blow, move up for a higher partial. Drag the slide to lower the note. Tap the bell to mute."
        if valves:
            instructions += " Tap a rotor to engage its attachment."
        html, hint_count = re.subn(
            r"Press and hold to blow; higher means more breath and a higher note\. "
            r"(?:Or hold a key and push the Breath pedal\. )?Tap the valves, or the bell for a mute\.",
            instructions, html,
        )
        if hint_count != 2:
            raise ValueError(f"Expected two brass hints, found {hint_count}")
        html = html.replace("Breath picks the partial, valves lengthen the tube",
                            "Breath picks the partial, the slide sets the position", 1)
        grip = {
            "x0": point_x(anchor["slide_x1"] - 170), "x1": point_x(anchor["slide_x1"] + 16),
            "y0": point_y(anchor["slide_y0"] - 8), "y1": point_y(anchor["slide_y1"] + 8),
            "travel": anchor["slide_ext"] * scale,
        }
        geometry["slide"] = grip
        html = html.replace("blow: null, valves:", "blow: null, slide: 0, valves:", 1)
        html = html.replace(
            "      this.startBlow(p.y); }",
            f"""      const dx = this.state.slide * {grip['travel']};
      if (p.x >= {grip['x0']} + dx && p.x <= {grip['x1']} + dx &&
          p.y >= {grip['y0']} && p.y <= {grip['y1']}) this.g.slide = true;
      this.startBlow(p.y); }}""", 1,
        )
        html = html.replace(
            "    if (K === 'reed' && S.blow) this.setBreath(p.y);",
            f"""    if (K === 'reed' && S.blow) {{
      if (this.g.slide) this.setState(
        {{ slide: clamp(S.slide + (p.x - this.g.x) / {grip['travel']}, 0, 1) }},
        () => this.setBreath(p.y));
      else this.setBreath(p.y);
    }}""", 1,
        )
        html = html.replace("      v.air =", f"      v.slideLeft = {(left * 1.2):g} + S.slide * {grip['travel'] * 1.2};\n      v.air =", 1)
    return html, geometry


def stage_solo_plate(html, plate_path):
    """Replace the body artwork while retaining the original studio controls."""
    instrument, name, note_range, pitches = SOLO_PLATES[plate_path.stem]
    record = json.loads(plate_path.with_name("manifest.json").read_text())[plate_path.stem]
    if record["svg"] != plate_path.name:
        raise ValueError("PMS manifest does not name the supplied plate")
    anchor = record["anchor"]
    root = ET.parse(plate_path).getroot()
    if root.get("viewBox") != "0 0 800 320":
        raise ValueError(f"Unexpected PMS {name} viewport")
    # Trim the playable span from the plate. The live layer redraws it
    # between the exact endpoints pulled from the plate's string paths.
    lines = {}
    for path in root.findall("{http://www.w3.org/2000/svg}path"):
        coords = re.fullmatch(
            r"M([\d.]+ [\d.]+)L([\d.]+ [\d.]+)L([\d.]+ [\d.]+)L([\d.]+ [\d.]+)",
            path.get("d", ""),
        )
        if not coords:
            continue
        start, nut, bridge, tail = coords.groups()
        nut_x, nut_y = map(float, nut.split())
        bridge_x, bridge_y = map(float, bridge.split())
        if abs(nut_x - anchor["nut_x"]) > 3 or abs(bridge_x - anchor["bridge_x"]) > 1:
            continue
        lines[nut] = (nut_x, nut_y, bridge_x, bridge_y)
        path.set("d", f"M{start}L{nut}M{bridge}L{tail}")
    if len(lines) != 4:
        raise ValueError(f"Expected four identifiable strings on the PMS {name} plate")

    span_xs = {(x0, x1) for x0, _, x1, _ in lines.values()}
    shadow_count = 0
    for path in root.findall("{http://www.w3.org/2000/svg}path[@stroke='#000']"):
        shadow = re.fullmatch(r"M([\d.]+ [\d.]+)L([\d.]+ [\d.]+)L([\d.]+ [\d.]+)", path.get("d", ""))
        if not shadow:
            continue
        start, bridge, tail = shadow.groups()
        if (float(start.split()[0]), float(bridge.split()[0])) not in span_xs:
            continue
        path.set("d", f"M{bridge}L{tail}")
        shadow_count += 1
    if shadow_count != len(lines):
        raise ValueError(f"Expected one static shadow per string on the PMS {name} plate")

    ET.register_namespace("", "http://www.w3.org/2000/svg")
    art = ET.tostring(root, encoding="unicode")
    marker = '<svg data-vellum-static-art="" data-vellum-id="cello-body-art"'
    start = html.index(marker)
    finish = html.index("</svg>", start)
    defs_end = html.index("</defs>", start) + len("</defs>")
    # The original definitions also supply paint for the live bow.
    art = '<svg x="-14" y="40" width="800" height="320"' + art[art.index(" viewBox="):]
    html = html[:defs_end] + art + html[finish:]
    endpoints = sorted(lines.values(), key=lambda line: line[1])
    nut = endpoints[0][0] - 14
    bridge = endpoints[0][2] - 14
    bow_min, bow_max = (anchor[key] - 14 for key in ("bow_min_x", "bow_max_x"))
    strings = [
        {"nutX": x0 - 14, "nutY": y0 + 40, "bridgeX": x1 - 14, "bridgeY": y1 + 40, "note": pitch}
        for (x0, y0, x1, y1), pitch in zip(endpoints, pitches, strict=True)
    ]
    html = html.replace("name: 'Cello', family: 'Bowed strings',", f"name: '{name}', family: 'Bowed strings',")
    old = "idle: 'Closer to the bridge sounds brighter, faster bowing sounds louder', range: [36, 76]"
    html = html.replace(old, old.replace("[36, 76]", json.dumps(note_range)))
    coordinates = ", ".join(
        f'{json.dumps([string[key] for string in strings])}[i]'
        for key in ("nutX", "nutY", "bridgeX", "bridgeY")
    )
    html = html.replace("vib(150, 588, y, A, i, now)",
                        f"vibL({coordinates}, A, i, now)")
    html = html.replace(
        '<polyline id="string-{{s.i}}"',
        '<polyline style="filter:drop-shadow(0px 4px 1.1px rgba(0,0,0,.35))" id="string-{{s.i}}"',
        1,
    )
    bow_home = (bow_min + bow_max) / 2
    html = html.replace("x = b ? b.x : 548", f"x = b ? b.x : {bow_home}")
    keyboard_base = max(24, min(60, 12 * int(((sum(note_range) / 2 - 24) / 12) + 0.5)))
    return html, {
        "instrument": instrument, "keyboardBase": keyboard_base, "range": note_range,
        "nut": nut, "bridge": bridge, "bowMin": bow_min, "bowMax": bow_max,
        "bowHome": bow_home, "strings": strings,
    }



class InstrumentImportParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.profiles = []

    def handle_starttag(self, tag, attrs):
        if tag == "dc-import":
            values = dict(attrs)
            if values.get("name") == "Instrument":
                self.profiles.append(values.get("profile"))


def select_source_profile(args):
    source = InstrumentImportParser()
    source.feed(args.source.read_text(encoding="utf-8"))
    source.close()
    if len(source.profiles) > 1:
        raise ValueError("Choose an export with a single Instrument import")
    wrapper_profiles = {
        "bowed": ("solo_plate",),
        "pcello": (),
        "reed": ("trumpet", "trumpet_plate", "woodwind_plate"),
        "piano": ("prepared_piano",),
        "modal": ("modal",),
        "perc": ("percussion", "gong", "va_drum"),
        "kit": ("kit",),
    }
    requested = next((flag for flags in wrapper_profiles.values() for flag in flags
                      if getattr(args, flag)), None)
    if not source.profiles:
        if requested in {"prepared_piano", "modal", "percussion", "gong", "va_drum", "kit"}:
            raise ValueError(f"Expected an Instrument wrapper for --{requested.replace('_', '-')}")
        return None

    profile = source.profiles[0]
    if profile not in wrapper_profiles:
        raise ValueError(f"No native Physical Studio editor for wrapper profile {profile!r}")
    flags = wrapper_profiles[profile]
    if requested and requested not in flags:
        raise ValueError(f"Requested editor conflicts with Instrument wrapper profile {profile!r}")
    if not requested and profile not in {"bowed", "pcello"}:
        setattr(args, flags[0], True)
    return profile

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vellum_checkout", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    variant = parser.add_mutually_exclusive_group()
    variant.add_argument("--solo-plate", "--violin-plate", type=Path)
    variant.add_argument("--trumpet", action="store_true", help="capture the authored B-flat Trumpet variant")
    variant.add_argument("--trumpet-plate", type=Path, help="capture the brass studio with a matching PMS valve instrument plate")
    variant.add_argument("--woodwind-plate", type=Path, help="capture a woodwind studio with matching PMS artwork")
    variant.add_argument("--prepared-piano", action="store_true",
                         help="capture the authored PreparedPiano.dc.html wrapper")
    variant.add_argument("--modal", action="store_true", help="capture the authored Modal.dc.html wrapper")
    variant.add_argument("--percussion", action="store_true")
    variant.add_argument("--gong", action="store_true", help="capture the Gong-only variant of Percussion.dc.html")
    variant.add_argument("--va-drum", action="store_true", help="capture the drum-only variant of Percussion.dc.html")
    variant.add_argument("--kit", action="store_true", help="capture the authored KitPMS.dc.html wrapper")
    parser.add_argument("--pulp", type=Path, help="Pulp executable for strict Vellum project imports")
    parser.add_argument("--binding-overlays", type=Path, help="verified overlays from the editor bundle builder")
    parser.add_argument("--bundle", metavar="NAME.js",
                        help="discover bindings, run strict Pulp imports, and build the verified editor")
    args = parser.parse_args()
    try:
        args.wrapper_profile = select_source_profile(args)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if args.bundle:
        if not args.pulp or args.binding_overlays:
            parser.error("--bundle requires --pulp and discovers its own binding overlays")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*\.js", args.bundle):
            parser.error("--bundle must be a JavaScript filename such as physical-studio.js")
        build_verified_bundle(args)
    else:
        if bool(args.pulp) != bool(args.binding_overlays):
            parser.error("--pulp and --binding-overlays must be supplied together")
        overlays = json.loads(args.binding_overlays.read_text()) if args.binding_overlays else None
        capture(args, args.output.resolve(), overlays)


def materialize(args, capture_root, bundle):
    if args.trumpet or args.trumpet_plate or args.woodwind_plate:
        variant, groups = "--trumpet", ("breath", "tube", "mute", "space")
    elif args.prepared_piano:
        variant, groups = "--prepared-piano", ("hammer", "preparations", "strings", "space")
    elif args.modal:
        variant, groups = "--modal", ("mallet", "bars", "resonators", "space")
    elif args.kit:
        variant, groups = "--kit", ("pro", "pro-snare", "pro-toms", "pro-cymbals")
    elif args.va_drum:
        variant, groups = "--va-drum", ("circuit",)
    elif args.gong:
        variant, groups = "--gong", ("gong", "beater", "space")
    elif args.percussion:
        variant, groups = "--percussion", ("gong", "drum", "beater", "space")
    else:
        variant, groups = None, ("bow", "strings", "body", "space")
    projects = [capture_root / lane / "project" for lane in ("easy", *groups, "pinned")]
    command = ["node", str(Path(__file__).resolve().with_name("build_imported_editor.mjs"))]
    if variant:
        command.append(variant)
    subprocess.run([*command, str(args.vellum_checkout.resolve()), *projects[:2],
                    bundle, *projects[2:], "--strict-interactions"], check=True)


def build_verified_bundle(args):
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    discovery = output / "discovery"
    strict = output / "strict"

    capture(args, discovery, None)
    seed = discovery / args.bundle
    materialize(args, discovery, seed)
    overlays = json.loads(seed.with_suffix(".js.binding-overlays.json").read_text())
    capture(args, strict, overlays)
    materialize(args, strict, output / args.bundle)
    print(f"Verified editor bundle: {output / args.bundle}", flush=True)


def capture(args, output, overlays):
    vellum = args.vellum_checkout.resolve()
    sys.path.insert(0, str(vellum / "cli"))
    from vellum_cli import write_localized_capture_assets
    from vellum_html_source import stage_html_source
    from vellum_web_backend import run_chrome_interaction_capture

    output.mkdir(parents=True, exist_ok=False)
    annotated = output / "annotated"
    receipt = stage_html_source(args.source.resolve(), annotated)
    entry = annotated / receipt["entry"]
    annotated_source = entry
    if args.wrapper_profile:
        annotated_source = entry.with_name("Instrument.dc.html")
    html = annotated_source.read_text(encoding="utf-8")
    for original, marked in ANNOTATIONS:
        if html.count(original) != 1:
            raise SystemExit(f"Expected one source annotation target: {original}")
        html = html.replace(original, marked, 1)
    is_trumpet = args.trumpet or args.trumpet_plate is not None or args.woodwind_plate is not None
    if is_trumpet:
        html = stage_trumpet(html)
        if args.trumpet_plate or args.woodwind_plate:
            html, geometry = stage_woodwind(html, args.woodwind_plate, annotated) if args.woodwind_plate else (
                stage_trumpet_plate(html, args.trumpet_plate, annotated))
            (output / "trumpet-geometry.json").write_text(json.dumps(geometry), encoding="utf-8")
    elif args.prepared_piano:
        html = stage_prepared_piano(html)
    elif args.modal:
        html = html.replace('data-vellum-id="cello-', 'data-vellum-id="modal-')
        for old, new in (
            ('return { x: b.x, y: b.y, h: b.h,', 'return { note: n, x: b.x, y: b.y, h: b.h,'),
            ('<rect x="{{b.x}}" y="{{b.y}}" width="66" height="{{b.h}}" rx="9" fill="none" stroke="{{p.tint}}"',
             '<rect id="bar-{{b.note}}" pointer-events="all" x="{{b.x}}" y="{{b.y}}" width="66" height="{{b.h}}" rx="9" fill="none" stroke="{{p.tint}}"'),
        ):
            if html.count(old) != 1:
                raise ValueError(f"Expected one Modal Bars annotation target: {old}")
            html = html.replace(old, new, 1)
    elif args.va_drum:
        html = stage_va_drum(html)
    elif args.gong:
        html = stage_gong(html)
        html = html.replace('data-vellum-id="cello-', 'data-vellum-id="percussion-')
    elif args.percussion:
        html = html.replace('data-vellum-id="cello-', 'data-vellum-id="percussion-')
        # The original drum overlay references a clip defined on another SVG.
        # Keep the static hammered plate and the interactive vectors separate.
        for old, new in (
            ('<svg class="lay" viewBox="0 0 772 400" aria-hidden="true" style="pointer-events:none;will-change:transform;',
             '<svg data-vellum-static-art="" data-vellum-id="gong-art" class="lay" viewBox="0 0 772 400" aria-hidden="true" style="pointer-events:none;will-change:transform;'),
            ('<clipPath id="gongclip">', '<clipPath id="drumclip"><ellipse cx="640" cy="244" rx="112" ry="34"></ellipse></clipPath><clipPath id="gongclip">'),
            ('<g clip-path="url(#headclip)">\n              <sc-for list="{{v.drip}}"',
             '<g clip-path="url(#drumclip)">\n              <sc-for list="{{v.drip}}"'),
            ('opacity="{{v.gongGlow}}"', 'id="gong-glow" opacity="{{v.gongGlow}}"'),
            ('opacity="{{v.headGlow}}"', 'id="drum-glow" opacity="{{v.headGlow}}"'),
        ):
            if html.count(old) != 1:
                raise ValueError(f"Expected one percussion target: {old}")
            html = html.replace(old, new, 1)
    elif args.kit:
        html = stage_kit(html, annotated / "PlateKit.dc.html")
    elif args.wrapper_profile == "pcello":
        html, geometry = stage_pms_cello(stage_bowed_engine_controls(html), annotated / "PlateCello.dc.html")
        (output / "string-geometry.json").write_text(json.dumps(geometry), encoding="utf-8")
    elif args.solo_plate:
        html, geometry = stage_solo_plate(stage_bowed_engine_controls(html), args.solo_plate)
        (output / "string-geometry.json").write_text(json.dumps(geometry), encoding="utf-8")
    else:
        html, geometry = stage_cello_strings(stage_bowed_engine_controls(html))
        (output / "string-geometry.json").write_text(json.dumps(geometry), encoding="utf-8")
    annotated_source.write_text(html, encoding="utf-8")

    backend = vellum / "packages/vellum-design-ir/bin/vellum-backend.js"
    vellum_cli = vellum / "cli/vellum"
    cli_env = {**os.environ, "PULP_VELLUM_CLI": str(vellum_cli), "VELLUM_BACKEND": str(backend)}
    plans, overlay_states = PLANS, OVERLAY_STATES
    if args.woodwind_plate:
        plans, overlay_states = WOODWIND_PLANS, WOODWIND_OVERLAY_STATES
    elif is_trumpet:
        plans, overlay_states = TRUMPET_PLANS, TRUMPET_OVERLAY_STATES
    elif args.prepared_piano:
        plans, overlay_states = PIANO_PLANS, PIANO_OVERLAY_STATES
    elif args.modal:
        plans, overlay_states = MODAL_PLANS, MODAL_OVERLAY_STATES
    elif args.va_drum:
        plans = VA_DRUM_PLANS
        overlay_states = {name: "Easy" for name in plans}
        overlay_states.update(circuit="Pro Circuit", pinned="Easy with pinned Pulse Width")
    elif args.percussion:
        plans, overlay_states = PERCUSSION_PLANS, PERCUSSION_OVERLAYS
    elif args.gong:
        plans, overlay_states = GONG_PLANS, GONG_OVERLAYS
    elif args.kit:
        plans, overlay_states = KIT_PLANS, KIT_OVERLAY_STATES
    for name, steps in plans.items():
        lane = output / name
        project = lane / "project"
        overlay = project / "design/overlays"
        plan = {
            "schema": "vellum.browser-interaction-plan.v1", "name": name, "steps": steps,
            "viewport": {"width": 1280, "height": 800},
        }
        if overlays is not None:
            lane.mkdir()
            plan_path = lane / "interaction-plan.json"
            plan_path.write_text(json.dumps(plan), encoding="utf-8")
            with (lane / "create.json").open("w", encoding="utf-8") as report:
                subprocess.run([str(vellum_cli), "create", "Physical Studio", "--no-verify",
                                "--directory", str(project), "--json"], env=cli_env,
                               stdout=report, check=True)
            overlay.mkdir(parents=True, exist_ok=True)
            (overlay / "main.authored.json").write_text(
                json.dumps(overlays[overlay_states[name]]), encoding="utf-8")
            with (lane / "import.json").open("w", encoding="utf-8") as report:
                subprocess.run([
                    str(args.pulp.resolve()), "import-design", "--project", str(project),
                    "--interaction-plan", str(plan_path),
                    "--fail-on-unbound-interactions",
                    "--fail-on-unbound-buttons", "--fail-on-unresolved-svg",
                    "--json", str(entry),
                ], env=cli_env, stdout=report, check=True)
            print(f"{name}: {project}", flush=True)
            continue

        overlay.mkdir(parents=True)
        (project / "framework.lock").write_text('{"schema":"vellum.project-lock.v1"}\n', encoding="utf-8")
        if plans is PLANS and name in {"easy", "pinned"}:
            bindings = [
                {"nodeId": f"main/parameter-{id}", "event": "drag", "action": action}
                for id, action in (("c0", "bowPressure"), ("c1", "bowPosition"))
            ]
            (overlay / "main.authored.json").write_text(json.dumps({
                "$schema": "https://vellum.dev/schemas/design-ir/authored-overlay/v1",
                "schemaVersion": 1, "sourceKey": "main", "bindings": bindings,
                "aliases": {}, "overrides": [], "semanticTokens": {}, "themeOverrides": {},
            }), encoding="utf-8")
        stage = lane / "stage"
        receipt = stage_html_source(entry, stage)
        envelope = run_chrome_interaction_capture(
            stage, plan,
            entry=receipt["entry"], capture_viewport=(1280, 800),
            source_metadata={k: receipt[k] for k in ("producer", "fingerprint", "dependencies", "entry")},
        )
        write_localized_capture_assets(stage, envelope)
        capture = lane / "capture.json"
        capture.write_text(json.dumps(envelope), encoding="utf-8")
        with (lane / "import.json").open("w", encoding="utf-8") as report:
            subprocess.run([
                "node", str(backend), "import", "--project", str(project), "--json",
                str(stage / receipt["entry"]), "--source-type", "claude-design",
                "--capture-envelope", str(capture), "--as", "main",
            ], stdout=report, check=True)
        print(f"{name}: {project}", flush=True)
    if args.prepared_piano:
        verify_prepared_piano_capture(output)
    elif args.modal:
        write_modal_geometry(output)
    elif args.kit:
        write_kit_geometry(output)


if __name__ == "__main__":
    main()
