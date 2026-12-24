"""Fixes a mod's Sim animations in one go and writes a report for its author: every package of the given files or
folders goes through tools/clipfix.py (IK channels, flips, excursions, spins), the result through
tools/clipcheck.py and tools/paircheck.py (each Sim clip against its object's), the package's Jazz machines through
tools/jazzcheck.py (a clip pattern without its zero unit is mended; a prop object no installed package has is
listed), the package's seats and its clips for a seated Sim through tools/seatcheck.py (a Sim floating over the seat,
sinking into it, half off it, arms in the armrests, or standing in it), and what is left needs the author's hands.

    python tools/modfix.py <package or folder> ... --out <folder> [--report report.md] [--keep-spikes] [--keep-turns]
        [--no-seats]

<out> receives a fixed copy of each package that had something to fix, under the same name and subfolder; put them in
place of the originals (keep the originals out of Mods: two packages with the same clips leave it to the load order
which one plays). The report (default <out>/report.md) lists per package and clip what was changed and what is left,
with what to do about it. No game needed: the game's installed packages are read for the Sim rig.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from engine import clip as cm, pkg  # noqa: E402
from engine import rig as rigmod  # noqa: E402
import clipcheck  # noqa: E402
import clipfix  # noqa: E402
import jazzcheck  # noqa: E402
import paircheck  # noqa: E402
import seatcheck  # noqa: E402

# What the author can do about each finding clipfix leaves (clipcheck's kinds).
ADVICE = {
    'start': 'route the Sim to where the body starts, or move the clip\'s root to it, in the mod or its converter '
             '(nothing to do when the object\'s script already puts the Sim there, at a slot: check it in game)',
    'turn': 'a bone turning far in one frame and staying there (a hand pose switched at once, or a wrist twisted '
            'the long way): look at it in the source animation',
    'swing': 'an arm switching targets in one key with offsets far apart: key the switch over a few frames',
    'poles': 'key the limb\'s export pole in the plane of its bend',
    'ik': 'the IK chains the game\'s clips carry are missing (child, toddler or pet clips: clipfix writes adult ones '
          'only)',
    'excursion': 'a hand, foot or head left its path again after the fix: look at those frames',
    'detour': 'a key of the body left its turn again after the fix: look at those frames',
    'wobble': 'a limb turning there and back within three frames, left where the hand or foot at its end keeps a '
              'steady path through it (smoothed alone, it would jump): look at those frames',
    'wrap': 'a twist kept within -90..90 degrees by the source or the converter jumps to the other end: let it turn '
            'on past 90 there',
    'stray': 'a loop\'s first frames hold another pose than the one its last frame closes on: key them as that one',
    'not changed': 'the clip already carries the IK channels the game\'s clips carry (made like the game\'s own, '
                   'or fixed before), or is not an adult\'s: modfix leaves it as it is, and lists what clipcheck '
                   'finds in it for a look',
    'not written': 'clipfix could not write the fixed clip (a layout it does not know): the clip is copied as it is',
    'not read': 'the clip format is not known to the reader: the clip is copied as it is',
    'pair': 'where the Sim\'s IK holds the object, the hand is pulled off the clip\'s own arm, or the object\'s slot '
            'jumps: look at both clips at those frames',
    'jazz': 'a state machine not laid out as EA\'s: write clip patterns with their zero unit (s3py\'s writer leaves it '
            'out), or use the fixed copy',
    'seat': 'a Sim seated on this seat with the game\'s seated loops floats, sinks, sits half off or has its arms in '
            'the armrests: move the seat\'s sit_template bones (or the mesh) by the gap, as tools/seatcheck.py '
            '--package --rows shows per bone and loop',
    'seated': 'the clip, played on a Sim seated on the game\'s chairs and sofa, floats, sinks, has its arms in the '
              'armrests, or keeps straight legs (an upper body clip made into a whole body one): look at it with '
              'tools/seatcheck.py --clips --rows',
    'prop': 'a state machine makes a prop from an object that no installed package has: ship the object\'s package '
            'with the mod (or name the expansion or store item it needs), else the Sim\'s hand stays empty',
}


def run(paths: list[str], out: Path, keep_spikes: bool = False, spread: bool = True, seats: bool = True) -> list[dict]:
    """Fixes every package; returns per package {name, written, clips: [{name, changed, notes, left}], jazz, seats}."""
    packages = clipcheck.packages(paths)
    if seats:
        pkg.use([str(p) for p in packages])     # a seat's own rig and mesh, when the mod is not installed
    rig = rigmod.read(pkg.game().get(pkg.RIG, clipfix.AURIG))
    results = []
    roots = [Path(p) for p in paths]
    sitter = None
    for path in packages:
        base = next((r for r in roots if r.is_dir() and r in path.parents), path.parent)
        rel = path.relative_to(base)
        replace, clips, read = {}, [], []
        for e in pkg.read_index(str(path)):
            if e.type != pkg.CLIP:
                continue
            data = pkg.read(e)
            try:
                read.append((e, data, cm.read(data)))
            except Exception as ex:
                clips.append({'name': f'{e.instance:016X}', 'changed': '', 'notes': [], 'left': [f'not read: {ex!r}'[:100]]})
        objects = clipfix.paired_objects({c.name: data for _, data, c in read}) if not keep_spikes else set()
        bones = clipfix.rig_names(str(path)) if objects else {}
        spans = {}              # a2o name (lower case) -> its object's smoothed spans
        for e, data, c in read:
            if c.name in objects:
                try:
                    now, notes, spans['a2o_' + c.name[4:].lower()] = clipfix.fixed_object(data, bones)
                except Exception as ex:     # copied as it is
                    clips.append({'name': c.name, 'changed': '', 'notes': [], 'left': [f'not written: {ex!r}'[:120]]})
                    continue
                if now is not None:             # an object's clip paired with a Sim clip: its spikes
                    replace[(e.type, e.group, e.instance)] = now
                    clips.append({'name': c.name, 'changed': 'object clip', 'notes': notes, 'left': []})
        for e, data, c in read:
            if c.name in objects or pkg.fnv32('b__pelvis__') not in c.tracks or clipfix.actor(c.name) in clipfix.PETS:
                continue                        # not a Sim clip (an object's or a pet's)
            changed, notes, now = '', [], data
            if clipfix.wanted(c, cm.ik_table(data), set(), rig):
                try:
                    now, changed, notes = clipfix.fixed(rig, data, True, True, 'b__ROOT__', not keep_spikes,
                                                        spans.get(c.name.lower(), ()), spread)
                    replace[(e.type, e.group, e.instance)] = now
                except Exception as ex:     # the clip is copied as it is
                    clips.append({'name': c.name, 'changed': '', 'notes': [],
                                  'left': [f'not written: {ex!r}'[:120]]})
                    continue
            checked = clipcheck.check(rig, now, clipfix.TURN)
            left = checked[1] if checked else []
            if changed:     # a flip still found in the written clip sits at the edge of clipfix's rule (rounding)
                left = [line.replace('(clipfix.py smooths it)', '(at the edge of clipfix\'s rule)') for line in left]
            elif left:      # a clip clipfix does not take: what clipcheck finds, without what clipfix would do
                why = ('it already carries the game\'s IK channels' if clipfix.actor(c.name) == 'a'
                       else 'clipfix changes adult clips only')
                left = [f'not changed: {why}'] + [re.sub(r' \(clipfix\.py [^)]*\)', '', line) for line in left]
            notes = [n for n in notes if not n.endswith('(left alone)')]     # listed under "left"
            clips.append({'name': c.name, 'changed': changed, 'notes': notes, 'left': left})
        fixed = len(replace)
        machines, mended = jazzcheck.check(str(path))
        machines += jazzcheck.missing_props(str(path), jazzcheck.installed_objects())
        replace.update(mended)
        written = None
        if replace:
            written = out / rel
            written.parent.mkdir(parents=True, exist_ok=True)
            pkg.copy_package(str(path), str(written), replace)
        by_name = {c['name']: c for c in clips}
        for pair in paircheck.check(str(written or path)):
            if pair['clip'] in by_name:
                by_name[pair['clip']]['left'] += paircheck.lines(pair)
        seat_lines = []
        target = str(written or path)
        if seats and (seatcheck.seats(target) or seatcheck.seated_clips(target)):
            sitter = sitter or seatcheck.Sitter()
            seat_lines = ['seat: ' + item['line'] for item in seatcheck.seat_results(target, sitter)
                          if item['faulted'] or item['error']]
            for item in seatcheck.clip_results(target, sitter):
                if item['faulted'] or item['error']:
                    line = 'seated: ' + item['line'].split(': ', 1)[1]
                    if item['name'] in by_name:
                        by_name[item['name']]['left'].append(line)
                    else:
                        seat_lines.append(f"seated: {item['line']}")
        if clips or machines or seat_lines:
            results.append({'name': str(rel), 'written': written, 'clips': clips, 'fixed': fixed,
                            'jazz': machines, 'seats': seat_lines})
    return results


def report(results: list[dict]) -> str:
    lines = ['# Sim animation report', '',
             'Made by TS3Renderer `tools/modfix.py`. "Fixed" clips got the IK channels the game\'s own clips carry '
             '(so they blend in from the idles without a jump) and had their one-frame flips, excursions and spin '
             'keys smoothed; an object\'s clip paired with a Sim clip had its one-frame bad keys smoothed, and the '
             'arms that hold it the same frames. "Left" lists what needs the author.', '',
             '| package | Sim clips | fixed | with something left |', '|---|---|---|---|']
    for r in results:
        left = sum(1 for c in r['clips'] if c['left'])
        lines.append(f"| {r['name']} | {len(r['clips'])} | {r['fixed']} | {left} |")
    kinds: dict[str, int] = {}
    for r in results:
        for c in r['clips']:
            for k in {line.split(':')[0] for line in c['left']}:
                kinds[k] = kinds.get(k, 0) + 1
        for k in {jazzcheck.lines(m)[0].split(':')[0] for m in r['jazz']} | {line.split(':')[0]
                                                                             for line in r['seats']}:
            kinds[k] = kinds.get(k, 0) + 1
    if kinds:
        lines += ['', '## What is left, by kind', '']
        for k, n in sorted(kinds.items(), key=lambda x: -x[1]):
            lines.append(f'- **{k}** ({n} {"packages" if k in ("jazz", "prop", "seat") else "clips"}): {ADVICE.get(k, "")}')
    for r in results:
        lines += ['', f"## {r['name']}", '']
        if r['written']:
            mended = sum(1 for m in r['jazz'] if m.get('mended'))
            lines.append(f"Fixed copy: `{r['written'].name}` ({r['fixed']} clips changed"
                         + (f", {mended} state machines mended" if mended else '') + ').')
            lines.append('')
        for m in r['jazz']:
            lines.append('- ' + jazzcheck.lines(m)[0])
        for line in r['seats']:
            lines.append('- ' + line)
        for c in sorted(r['clips'], key=lambda c: c['name']):
            if not (c['notes'] or c['left']):
                continue
            lines.append(f"- `{c['name']}`")
            for n in c['notes']:
                lines.append(f'  - changed: {n}')
            for n in c['left']:
                lines.append(f'  - left: {n}')
    return '\n'.join(lines) + '\n'


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('paths', nargs='+')
    ap.add_argument('--out', required=True)
    ap.add_argument('--report')
    ap.add_argument('--keep-spikes', action='store_true')
    ap.add_argument('--keep-turns', action='store_true',
                    help="no turn spreading or wobble smoothing (clipfix.SPREAD, clipfix.WOBBLE)")
    ap.add_argument('--no-seats', action='store_true', help='skip the seat checks (tools/seatcheck.py)')
    a = ap.parse_args(argv[1:])
    out = Path(a.out)
    sources = [Path(p).resolve() for p in a.paths]
    if any(out.resolve() == s or s in out.resolve().parents for s in sources if s.is_dir()):
        raise SystemExit('write to a folder outside the mod: the originals are read while the copies are written')
    out.mkdir(parents=True, exist_ok=True)
    results = run(a.paths, out, a.keep_spikes, not a.keep_turns, not a.no_seats)
    text = report(results)
    target = Path(a.report) if a.report else out / 'report.md'
    target.write_text(text, encoding='utf-8')
    fixed = sum(r['fixed'] for r in results)
    print(f"{len(results)} packages with Sim clips, {fixed} clips fixed, "
          f"{sum(1 for r in results for c in r['clips'] if c['left'])} with something left; report {target}")
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
