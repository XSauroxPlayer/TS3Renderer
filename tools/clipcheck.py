"""Checks the Sim clips of packages (a mod's, or a converter's output) for what the game's own clips never do, with no
scene and no game: a quick first pass before tools/animcheck.py.

    python tools/clipcheck.py <package or folder> ... [--turn 90] [--swing 5] [--json out.json] [--all]

Per clip that moves a Sim (it keys b__Pelvis__; a pet's clip, named ad, al, ac, ah..., is left out):
  ik     (adult clips, named a..., after any prefix of the mod's own) the IK chains the game's standing clips carry
         and this one lacks: the feet and root (L/R_footWorld, rootWorld; 793 of 800 of the game's adult a2o clips
         have them) and the arms (711 of 800). Without them the body jumps when the blend in from the idle ends:
         the idle's targets hold it alone until then (the Smart Milk in game: 5 to 11 cm, a hand 50 to 90).
         tools/ikfix.py shows the clip with them.
  poles  IK chains with a target that weighs, without their limb's export pole keyed: the 3-bone IK bends the
         elbow or knee in the rest pole's plane, not the clip's.
  turn   a skinned bone turning more than --turn degrees in one key (in 600 of the game's a2o clips 99% of the
         turns stay under 70): either it comes back within three keys (a wrist flipped for a frame, which
         tools/clipfix.py smooths; 21 of 2500 game clips have one, 74 of 416 converted rewards) or it stays (a
         hand pose switched in one frame: look at it).
  swing  (an arm chain with a target on an object) the hand the IK aims at, between two keys, leaving the straight
         line between its aims at the keys by more than --swing cm: the game blends the targets and the offset (one
         for all a chain's targets) apart, so a switch of targets in one key with offsets apart in space swings the
         hand (a converted clip before ikfix's blend: 50 to 120 cm in game). Each object target's frame is taken
         where the clip's offset puts its own hand at the keys it weighs alone in, and only keys with such a frame
         at most two keys away are checked (a one-key switch always has them); a chain whose object targets never
         weigh alone is left out.
  start  the body starting more than 135 cm from the clip's root (5 of the game's 3343 adult clips, each played after
         a clip that ends there): played from an idle, the Sim slides there during the blend in and stops dead where
         it ends.
  wrap   a bone's twist jumping from near +90 to near -90 degrees (or back) in one key about one of its axes: an
         angle kept in -90..90 by the source or the converter while the motion went on past it (the reNuYu's wrist,
         whose hand turns on smoothly). 13 of the game's own 3343 adult clips have it too (wrists in bed cuddles).
  excursion  a hand, foot or head leaving its path for one to three keys and coming back: the bone that moves it
         (tools/clipfix.py EXCURSION; none of the game's adult clips, 6 of the rewards' after the turn rule).
  detour a key of ROOT_bind, the pelvis, the spine, the neck or the head off the body's turn (a spin turning back
         for two frames; tools/clipfix.py DETOUR; none of the game's adult clips).
--all lists the clips without findings too.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np  # noqa: E402

from engine import clip as cm, ik, pkg, pose  # noqa: E402
from engine import rig as rigmod  # noqa: E402
import clipfix  # noqa: E402
import ikfix  # noqa: E402

AURIG = pkg.fnv64('auRig')
WORLD = ('L_footWorld', 'R_footWorld', 'rootWorld')


def packages(paths: list[str]) -> list[Path]:
    out = []
    for p in map(Path, paths):
        out += sorted(p.rglob('*.package')) if p.is_dir() else [p]
    return out


def _aim(rig, local, model, chain, entries, frames):
    """The point the IK aims the chain's hand at for one pose (engine/ik.py target_frame): the targets blended by
    their weights, then the chain's offset; None when nothing weighs. frames: an object target's frame (q, p)."""
    weights = [max(float(local[chain.info[n], 2]), 0.0) if 0 <= n < len(chain.info) else 0.0 for n, _, _ in entries]
    total = sum(weights)
    if total <= 1e-4:
        return None
    gq, gt = (0.0, 0.0, 0.0, 0.0), np.zeros(3)
    for (n, actor, slot), w, frame in zip(entries, weights, frames):
        if w <= 0.0:
            continue
        if frame is None:       # a slot of the Sim's own: the slot turned by the target's Info bone
            m = model[rig.names.index(slot)]
            frame = (ik._unit4(ik._qmul(tuple(m[4:8]), tuple(local[chain.info[n], 4:8]))), np.array(m[0:3]))
        gq = ik._blend(gq, frame[0], w / total)
        gt = gt + frame[1] * (w / total)
    gq = ik._unit4(gq)
    return gt + np.array(ikfix._rotate(gq, local[chain.slot_offset, 0:3]))


def swing(rig: rigmod.Rig, c: cm.Clip, table) -> list[str]:
    """The swing findings of a clip (see the module's text)."""
    out = []
    chains = [k for k in (0, 1) if k < len(table) and any(a != 'x' for _, a, _ in table[k])]
    if not chains:
        return out
    locals_, models = ikfix._poses(rig, c)
    for k in chains:
        chain, entries = rig.chains[k], table[k]
        hand, offset = chain.bones[-1], chain.slot_offset
        if any(a != 'x' and not 0 <= n < len(chain.info) for n, a, _ in entries) or \
                any(a == 'x' and s not in rig.names for _, a, s in entries):
            continue
        alone = {}                      # object target -> {key: frame} where it weighs alone
        for f, (local, m) in enumerate(zip(locals_, models)):
            w = [max(float(local[chain.info[n], 2]), 0.0) for n, _, _ in entries]
            if sum(w) <= 1e-4:
                continue
            for j, (n, a, _) in enumerate(entries):
                if a != 'x' and w[j] >= 0.999 * sum(w):
                    q = ik._unit4(ik._qmul(tuple(m[hand][4:8]), ikfix._conj(tuple(local[offset, 4:8]))))
                    alone.setdefault(j, {})[f] = (q, np.array(m[hand][0:3]) - np.array(ikfix._rotate(q, local[offset, 0:3])))
        weighs = {j for f in range(len(locals_)) for j, (n, a, _) in enumerate(entries)
                  if a != 'x' and locals_[f][chain.info[n], 2] > 0}
        if not weighs or not weighs <= set(alone):
            continue

        def frames_at(f0, f1):
            out = []
            for j, (n, a, _) in enumerate(entries):
                if a == 'x':
                    out.append(None)
                elif j not in alone:
                    out.append((( 0.0, 0.0, 0.0, 1.0), np.zeros(3)))
                else:
                    keys = alone[j]
                    near = lambda f: keys[min(keys, key=lambda g: abs(g - f))]
                    (q0, p0), (q1, p1) = near(f0), near(f1)
                    q1 = q1 if np.dot(q0, q1) >= 0 else tuple(-v for v in q1)
                    out.append((ik._unit4(tuple((np.array(q0) + np.array(q1)) / 2)), (p0 + p1) / 2))
            return out

        worst = (0.0, -1)
        aims = [_aim(rig, locals_[f], models[f], chain, entries, frames_at(f, f)) for f in range(len(locals_))]
        for f in range(len(locals_) - 1):
            if aims[f] is None or aims[f + 1] is None:
                continue
            # only where each object target that weighs has its frame from a key at most NEAR away: elsewhere (a long
            # blend between two of them) the frame of a moving one (another Sim) is not known well enough
            if any(min(abs(g - x) for g in alone[j]) > NEAR for x in (f, f + 1) for j, (n, a, _) in enumerate(entries)
                   if a != 'x' and max(locals_[f][chain.info[n], 2], locals_[f + 1][chain.info[n], 2]) > 0):
                continue
            local = pose.sample(rig, c, ik.F(f + 0.5) * ik.F(c.frame_duration))
            rows = [[ik.F(v) for v in row] for row in local]
            model = [None] * len(rows)
            ik.rebuild(rig, rows, model, range(len(rows)))
            mid = _aim(rig, local, model, chain, entries, frames_at(f, f + 1))
            if mid is not None:
                d = float(np.linalg.norm(mid - (aims[f] + aims[f + 1]) / 2)) * 100
                worst = max(worst, (d, f))
        if worst[0] > SWING:
            out.append(f"swing: {('left', 'right')[k]} hand leaves its path by {worst[0]:.0f} cm between keys "
                       f"{worst[1]} and {worst[1] + 1} (its targets and offset switch apart)")
    return out


SWING = 5.0
NEAR = 2


# A body that starts this far (cm, along the floor) from the clip's root: 5 of FullBuild0's 3343 adult Sim clips do
# (the bicycle's, the pool's getOut, two portrait poses: each played after a clip that ends there; the game's
# getIn/start clips at most 126 cm), 17 of TheSims3AspirationSystem's rewards (the hot tub's getIn, 157-254 cm: a
# whole-body jump of 17-19 cm in game where the blend in ends, after the body slid there at 13 cm a tick; the
# energizer's thrash and getOut, 140 cm, the getOut played from an idle: 37 cm).
START = 135.0


def start_offset(rig: rigmod.Rig, c: cm.Clip) -> float:
    """How far along the floor b__ROOT_bind__ is from b__ROOT__ at the clip's first frame, in cm."""
    local = pose.sample(rig, c, ik.F(0))
    frames = [[ik.F(v) for v in row] for row in local]
    model = [None] * len(frames)
    ik.rebuild(rig, frames, model, range(len(frames)))
    a, b = model[rig.names.index('b__ROOT_bind__')], model[rig.names.index('b__ROOT__')]
    return float(np.hypot(float(a[0]) - float(b[0]), float(a[2]) - float(b[2]))) * 100


def _live(rig: rigmod.Rig, c: cm.Clip, k: int, targets: list) -> bool:
    """Whether one of chain k's targets weighs in some key (its Info bone keyed above 0): a chain whose targets
    never weigh does not bend the limb, and its pole does not matter (the TS4 conversions' template chains)."""
    info = rig.chains[k].info
    return any(0 <= n < len(info) and (curve := c.tracks.get(rig.hashes[info[n]], {}).get(cm.POSITION)) is not None
               and float(curve.values[:, 2].max()) > 0.0 for n, _, _ in targets)


def check(rig: rigmod.Rig, data: bytes, turn: float) -> tuple[str, list[str]] | None:
    """(clip name, findings) of a clip that moves a Sim, else None."""
    c = cm.read(data)
    who = clipfix.actor(c.name)
    if pkg.fnv32('b__pelvis__') not in c.tracks or who in clipfix.PETS:
        return None                     # not a Sim's (a pet's: the checks are the human rig's)
    names = dict(zip(rig.hashes, rig.names))
    found = []
    table = cm.ik_table(data)
    slots = {s for chain in table for _, _, s in chain}
    adult = who == 'a'                  # the game's child clips mostly have no IK (173 of 200 c2o_)
    missing = [w for w in WORLD if w not in slots] if adult else []
    if missing:
        found.append('ik: no ' + ', '.join(missing) + ' chain (the body jumps when the blend in ends)')
    if adult and not (len(table) > 1 and table[0] and table[1]):
        found.append('ik: no target on ' + ' and '.join(s for k, s in enumerate(('left', 'right'))
                                                        if not (len(table) > k and table[k])) + ' arm chain')
    elif adult and clipfix._armless(rig, c, table):
        found.append('ik: an arm chain\'s targets never weigh (the game holds that hand where the clip before put it '
                     'until the blend in ends; clipfix.py adds a live one)')
    away = start_offset(rig, c)
    if away > START:
        found.append(f'start: the body starts {away:.0f} cm from the clip\'s root: played from an idle, the Sim slides '
                     f'there during the blend in (route the Sim to where the body starts, or move the clip\'s root)')
    for k, chain in enumerate(rig.chains[:len(table)]):
        if table[k] and chain.pole >= 0 and rig.hashes[chain.pole] not in c.tracks and _live(rig, c, k, table[k]):
            found.append(f'poles: chain {k} has targets, {rig.names[chain.pole]} is not keyed')
    if adult:
        found += swing(rig, c, table)
    clipfix.TURN = turn
    for line in clipfix.despike(rig, c)[1]:
        if 'excursion smoothed' in line:
            found.append('excursion: ' + line.replace('excursion smoothed', 'moves a hand, foot or head off its path and '
                                                      'back (clipfix.py smooths it)'))
        elif 'wrap taken back' in line:
            found.append('wrap: ' + line.replace('wrap taken back', 'twist kept in -90..90 jumps to the other end '
                                                 '(clipfix.py turns it on)'))
        elif 'detour smoothed' in line:
            found.append('detour: ' + line.replace('detour smoothed', 'key off the body\'s turn (clipfix.py puts it '
                                                   'in line)'))
        else:
            found.append('turn: ' + line.replace('spike smoothed', 'turns and comes back (clipfix.py smooths it)')
                         .replace(' (left alone)', ''))
    for line in clipfix.stray_start(rig, cm.read(data))[1]:
        found.append('stray: ' + line.replace('stray start: ', '').replace(' took frame', ' hold another pose than frame')
                     + ' (clipfix.py gives them that frame)')
    for line in clipfix.smooth_wobbles(rig, c, table)[1]:      # c: after the spikes above were smoothed
        found.append('wobble: ' + line.replace('wobble smoothed', 'turns there and back within three frames')
                     + ' (clipfix.py smooths it)')
    return c.name, found


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('paths', nargs='+')
    ap.add_argument('--turn', type=float, default=90.0)
    ap.add_argument('--swing', type=float, default=5.0)
    ap.add_argument('--json')
    ap.add_argument('--all', action='store_true')
    a = ap.parse_args(argv[1:])
    global SWING
    SWING = a.swing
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
