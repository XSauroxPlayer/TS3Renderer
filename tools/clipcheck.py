"""Checks the Sim clips of packages (a mod's, or a converter's output) for what the game's own clips never do, with no
scene and no game: a quick first pass before tools/animcheck.py.

    python tools/clipcheck.py <package or folder> ... [--turn 90] [--json out.json] [--all]

Per clip that moves a Sim (it keys b__Pelvis__):
  ik     (adult clips, named a...) the IK chains the game's standing clips carry and this one lacks: the feet and root (L/R_footWorld,
         rootWorld; 793 of 800 of the game's adult a2o clips have them) and the arms (711 of 800). Without them the
         body jumps when the blend in from the idle ends: the idle's targets hold it alone until then (the Smart
         Milk in game: 5 to 11 cm, a hand 50 to 90). tools/ikfix.py shows the clip with them.
  poles  IK chains without their limb's export pole keyed: the 3-bone IK bends the elbow or knee in the rest pole's
         plane, not the clip's.
  turn   a skinned bone turning more than --turn degrees in one key (in 600 of the game's a2o clips 99% of the
         turns stay under 70): either it comes back within three keys (a wrist flipped for a frame, which
         tools/clipfix.py smooths; 21 of 2500 game clips have one, 74 of 416 converted rewards) or it stays (a
         hand pose switched in one frame: look at it).
--all lists the clips without findings too.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from engine import clip as cm, pkg  # noqa: E402
from engine import rig as rigmod  # noqa: E402
import clipfix  # noqa: E402

AURIG = pkg.fnv64('auRig')
WORLD = ('L_footWorld', 'R_footWorld', 'rootWorld')


def packages(paths: list[str]) -> list[Path]:
    out = []
    for p in map(Path, paths):
        out += sorted(p.rglob('*.package')) if p.is_dir() else [p]
    return out


def check(rig: rigmod.Rig, data: bytes, turn: float) -> tuple[str, list[str]] | None:
    """(clip name, findings) of a clip that moves a Sim, else None."""
    c = cm.read(data)
    if pkg.fnv32('b__pelvis__') not in c.tracks:
        return None
    names = dict(zip(rig.hashes, rig.names))
    found = []
    table = cm.ik_table(data)
    slots = {s for chain in table for _, _, s in chain}
    adult = c.name.lower().startswith('a')       # the game's child clips mostly have no IK (173 of 200 c2o_)
    missing = [w for w in WORLD if w not in slots] if adult else []
    if missing:
        found.append('ik: no ' + ', '.join(missing) + ' chain (the body jumps when the blend in ends)')
    if adult and not (len(table) > 1 and table[0] and table[1]):
        found.append('ik: no target on ' + ' and '.join(s for k, s in enumerate(('left', 'right'))
                                                        if not (len(table) > k and table[k])) + ' arm chain')
    for k, chain in enumerate(rig.chains[:len(table)]):
        if table[k] and chain.pole >= 0 and rig.hashes[chain.pole] not in c.tracks:
            found.append(f'poles: chain {k} has targets, {rig.names[chain.pole]} is not keyed')
    clipfix.TURN = turn
    for line in clipfix.despike(rig, c)[1]:
        found.append('turn: ' + line.replace('spike smoothed', 'turns and comes back (clipfix.py smooths it)')
                     .replace(' (left alone)', ''))
    return c.name, found


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('paths', nargs='+')
    ap.add_argument('--turn', type=float, default=90.0)
    ap.add_argument('--json')
    ap.add_argument('--all', action='store_true')
    a = ap.parse_args(argv[1:])
    rig = rigmod.read(pkg.game().get(pkg.RIG, AURIG))
    report = {}
    for path in packages(a.paths):
        for e in pkg.read_index(str(path)):
            if e.type != pkg.CLIP:
                continue
            try:
                result = check(rig, pkg.read(e), a.turn)
            except Exception as ex:     # a clip the reader does not know: say so, go on
                report.setdefault(path.name, {})[f'{e.instance:016X}'] = [f'not read: {ex!r}'[:120]]
                continue
            if result and (result[1] or a.all):
                report.setdefault(path.name, {})[result[0]] = result[1]
    clips = sum(len(v) for v in report.values())
    for package, found in report.items():
        print(package)
        for clip, lines in sorted(found.items()):
            print(f'  {clip}' + ('' if lines else ': ok'))
            for line in lines:
                print(f'    {line}')
    kinds = {}
    for found in report.values():
        for lines in found.values():
            for k in {line.split(':')[0] for line in lines}:
                kinds[k] = kinds.get(k, 0) + 1
    print(f'{clips} clips listed; with findings, by kind: ' + ', '.join(f'{k} {n}' for k, n in sorted(kinds.items())))
    if a.json:
        Path(a.json).write_text(json.dumps(report, indent=1), encoding='utf-8')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
