"""Writes a copy of a mod's package whose adult Sim clips carry the IK channels the game's own clips carry, so that
they blend in from the Sims' idles without the jump (tools/ikfix.py tells the why and shows it on a scene).

    python tools/clipfix.py <package> <out.package> [--clip name ...] [--no-arms] [--no-poles]
                            [--arm-slot b__ROOT__]

By default every adult clip (its name starts with "a") that moves a Sim (keys b__Pelvis__) and has no rootWorld
chain; --clip picks clips by name. Every other resource is copied as it is. Each written clip is read back: its old
curves must decode as before, its IK table and needed events must be the ones meant; the largest quantization error
of the curves added is printed (positions in cm, orientations as quaternion components).

Before that, unless --keep-spikes: a skinned bone that turns more than 90 degrees in one key and comes back within
30 degrees in at most three (a wrist flipped for a frame) gets the rotation between the keys around it: 45 of
FullBuild0's 3343 adult Sim clips have such a spike (19 on fingers only, the rest hands, forearms and thigh twists in
fights, catches and deaths), 74 of the 416 of TheSims3AspirationSystem's rewards. Turns that
stay are listed, not changed, except a key of the body's core (ROOT_bind, pelvis, spine, neck, head) that lies off
the turn between the keys around it (a spin turning back for two frames). Then a hand, foot or head that leaves its path for one to three keys and comes back
(an excursion: the reNuYu's hand 111 cm away and back) gets the bone that moves it smoothed the same way; none of
the game's 3292 adult Sim clips of FullBuild0 has one over the thresholds, 9 of the rewards' clips do.

A Sim clip longer than its object's clip in the package (a2o_X against o2a_X) whose extra frames hold the object's
last frame is cut to the object's length (held): TheSims3AspirationSystem's converter adds 16 such frames to 74 of
its 76 pairs, which leaves the Sim 0.53 s behind the object after every clip of a chain.

Put the copy in place of the original package (keep the original out of Mods: two packages with the same clips
leave it to the load order which one plays).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from engine import clip as cm, clipwrite, ik, pkg, pose  # noqa: E402
from engine import rig as rigmod  # noqa: E402
import ikfix  # noqa: E402

AURIG = pkg.fnv64('auRig')
HELPERS = ('noBind', 'slot', 'Target', 'carry', 'Prop')    # and b__ROOT__ itself
TURN, BACK, SPAN = 90.0, 30.0, 3
# A smaller turn counts as a spike when it is isolated: it comes back within ISOLATED of its size and the bone moves
# less than that in the key before it and in the key after its return (the reNuYu's upper arm, 71 degrees for one
# key: the hand 60 cm away and back; a shaking hand moves as much in the keys around and is left alone).
LOW, ISOLATED = 45.0, 0.2
# Only for the bones that carry the hands, feet and head: the game's own clips move fingers, eyelids, lips and
# skirts that fast (a grip snapping shut, a blink: 60 of its 3343 adult clips).
LIMBS = ('L_Clavicle', 'R_Clavicle', 'L_UpperArm__', 'R_UpperArm__', 'L_Forearm__', 'R_Forearm__', 'L_Hand__',
         'R_Hand__', 'L_Thigh__', 'R_Thigh__', 'L_Calf__', 'R_Calf__', 'L_Foot__', 'R_Foot__', 'Neck', 'Head__',
         'Spine', 'Pelvis', 'ROOT_bind')
# A key of the body's core that turns more than TURN and does not come back, but lies off the turn between the keys
# around it: the way through it is more than DETOUR degrees longer than the direct one (the coolShades and thinkingHat
# spins: headings 162, 218, 117, 317, 343; 117 should be about 268, so the body turned back for two frames). None of
# FullBuild0's 3343 adult Sim clips has one over 60 degrees on these bones; the hands and fingers of its fights do.
CORE = ('b__ROOT_bind', 'b__Pelvis', 'b__Spine', 'b__Neck', 'b__Head__')
DETOUR = 90.0
# A turn spread over two or three keys escapes the angle rules (the reNuYu's upper arm turning 15, 57 and 38 degrees
# and back: its hand 111 cm off a 1 cm line). So, by position: a hand, foot or head whose one to three keys (EXCURSION_SPAN)
# lie more than EXCURSION cm off the line between the keys around them, that line being shorter than LINE times that,
# gets the bone that makes the swing smoothed over those keys, with its descendants: the deepest of its ancestors
# whose parent's frame still sees SHARE of the swing.
ENDS = ('b__L_Hand__', 'b__R_Hand__', 'b__L_Foot__', 'b__R_Foot__', 'b__Head__')
EXCURSION, LINE, EXCURSION_SPAN = 40.0, 0.35, 3
# Over three keys the game's own clips swing up to 80 cm (a head in the fishing cast mess-up, a hand in a fight);
# the SimVac's hand 99.
EXCURSION_LONG = 90.0
SHARE = 0.7


def _angle(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.degrees(2 * np.arccos(min(1.0, abs(float(np.dot(a, b)))))))


# A bone turning more than WRAP degrees in one key about one of its own axes (AXIS) and on from there: an angle the
# source kept in -90..90 (or a converter wrapped), so a twist going on past 90 shows as a jump to -90. The reNuYu's
# right wrist: twist about y 83, 85, -83, -78 while the hand it follows turns on through 178, 188, 197. The keys from
# the jump on get 180 degrees about that axis back (85, 97, 102, ...), up to the jump the other way. Only with the
# signature of such an angle (near +90 before, near -90 after: EDGE), when no step grows, and with no other jump within
# SPAN keys: a jump out and one back a key or two later is a flip, which the spike rule smooths (taking each jump as
# a wrap left the reNuYu's succeed with its right upper arm turned 180 degrees from frame 493 to the end). 6 of the rewards' 348 adult clips have such a wrap; so do 13 of FullBuild0's 3343 (wrists
# in bed cuddles, thigh twists): likely the same slip in EA's exporter.
WRAP, AXIS, EDGE = 150.0, 0.95, 70.0


def _qmul(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    x1, y1, z1, w1 = a
    x2, y2, z2, w2 = b
    return np.array([w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2, w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
                     w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2, w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2])


def _unwrap(q: np.ndarray) -> list[int]:
    """Unwraps one bone's keys in place (WRAP, AXIS); returns the keys where a wrap was taken back."""
    out = []
    big = [False] + [_angle(q[k - 1], q[k]) > TURN for k in range(1, len(q))]
    for k in range(1, len(q)):
        if _angle(q[k - 1], q[k]) <= WRAP:
            continue
        # another jump within SPAN keys: a flip for a key or two (the spike rule smooths it), not a twist going on
        if any(big[j] for j in range(max(1, k - SPAN), min(len(q), k + SPAN + 1)) if j != k):
            continue
        d = _qmul(q[k - 1] * [-1, -1, -1, 1], q[k])
        axis = d[:3] / max(np.linalg.norm(d[:3]), 1e-12)
        if np.abs(axis).max() < AXIS:
            continue
        # the signature of an angle kept in -90..90: near +90 on one side of the jump, near -90 on the other
        t0, t1 = (np.degrees(2 * np.arctan2(float(np.dot(v[:3], axis)), float(v[3]))) for v in (q[k - 1], q[k]))
        t0, t1 = ((t + 180) % 360 - 180 for t in (t0, t1))
        if not (EDGE < abs(t0) <= 180 - EDGE / 2 and EDGE < abs(t1) <= 180 - EDGE / 2 and t0 * t1 < 0):
            continue
        flip = np.array([*axis, 0.0])                   # 180 degrees about the axis; its inverse is -flip
        new = np.array([_qmul(v, -flip) for v in q[k:]])
        steps = lambda v: [_angle(v[j - 1], v[j]) for j in range(1, len(v))]
        if max(steps(new), default=0) > max(steps(q[k:]), default=0) + 1e-3:
            continue
        q[k:] = new
        out.append(k)
    return out


def _spikes(name: str, q: np.ndarray) -> tuple[list[tuple[int, int]], list[tuple[int, float]], list[tuple[int, int]]]:
    """One bone's keys: the spikes, (first key, key it is back at) each; the turns that stay, (key, degrees) each;
    the keys of the body's core out of its turn (DETOUR), (key, key after) each."""
    found, stays, detours = [], [], []
    k = 1
    while k < len(q):
        turn = _angle(q[k - 1], q[k])
        back = None
        if turn > TURN:
            # the spike may start a key or two before its largest turn (a spin the long way round: 76, 137, 147
            # degrees, back where it was): the earliest start that comes back within SPAN keys of it
            for start in range(max(1, k - SPAN + 1), k + 1):
                back = next((j for j in range(k + 1, min(start + SPAN + 1, len(q)))
                             if _angle(q[start - 1], q[j]) < BACK), None)
                if back is not None:
                    found.append((start, back))
                    break
            if back is None and name.startswith(CORE) and k + 1 < len(q) and \
                    turn + _angle(q[k], q[k + 1]) - _angle(q[k - 1], q[k + 1]) > DETOUR:
                detours.append((k, k + 1))              # a key out of the body's turn
                k += 2
                continue
            if back is None:
                stays.append((k, turn))
            else:
                k = back + 1
                continue
        elif turn > LOW and any(name.startswith(f'b__{x}') for x in LIMBS):
            small = ISOLATED * turn
            back = next((j for j in range(k + 1, min(k + SPAN + 1, len(q))) if _angle(q[k - 1], q[j]) < small), None)
            if back is not None and ((k >= 2 and _angle(q[k - 2], q[k - 1]) >= small) or
                                     (back + 1 < len(q) and _angle(q[back], q[back + 1]) >= small)):
                back = None
        if back is not None:
            found.append((k, back))
            k = back
        k += 1
    return found, stays, detours


def despike(rig: rigmod.Rig, c: cm.Clip, excursions: bool = True) -> tuple[dict, list[str]]:
    """Skinned bones that turn more than TURN degrees from one key to the next and come back within BACK degrees
    of where they were in at most SPAN keys (a flipped wrist for a frame or two), or a limb bone's smaller isolated
    turn (LOW, ISOLATED): those keys get the rotation between the two around them, in place in the clip, and so do
    the bone's descendants (a body flipped with its pelvis keeps its legs on it). Then, unless `excursions` is false,
    a hand, foot or head that leaves its path and comes back (EXCURSION) gets the bone that moves it smoothed the same
    way. Returns
    the curves changed and a line each; turns that do not come back are left alone and listed."""
    names = dict(zip(rig.hashes, rig.names))
    curves = {}
    for track, kinds in c.tracks.items():
        name = names.get(track, '')
        curve = kinds.get(cm.ORIENTATION)
        if not name.startswith('b__') or name == 'b__ROOT__' or any(h in name for h in HELPERS) or curve is None \
                or len(curve.frames) < 3:
            continue
        curves[track] = (name, curve, curve.values.astype(np.float64)[:, :4].copy())
    lines, wrapped, changed = [], set(), {}
    for track, (name, curve, q) in curves.items():
        keys = _unwrap(q)
        if keys:
            wrapped.add(name)
            lines.append(f'{name}: wrap taken back at frame ' + ', '.join(str(int(curve.frames[k])) for k in keys))
    # again after each smoothing: a smaller flip next to a large one is isolated only once the large one is gone
    # (profVonBall_end's hand: 154 degrees at 38, then 58 at 35)
    for step in range(3):
        ranges, detours = {}, {}
        for track, (name, curve, q) in curves.items():
            found, stays, off = _spikes(name, q)
            for k, turn in stays if step == 0 else ():
                lines.append(f'{name}: turns {turn:.0f}° at frame {int(curve.frames[k])} and stays (left alone)')
            for into, spans in ((ranges, found), (detours, off)):
                for k, back in spans:
                    into.setdefault(rig.names.index(name), []).append((int(curve.frames[k - 1]),
                                                                       int(curve.frames[back])))
        if step and not (ranges or detours):
            break
        changed.update(_smooth(rig, c, curves, ranges, 'spike', lines, wrapped if step == 0 else frozenset()))
        changed.update(_smooth(rig, c, curves, detours, 'detour', lines))
    # again after each smoothing: an excursion over three keys whose largest part went first (the SimVac's hand:
    # 266-268, then 264-267) shows the rest against the smoothed key
    for _ in range(3 if excursions else 0):
        more = _excursions(rig, c)
        if not more:
            break
        changed.update(_smooth(rig, c, curves, more, 'excursion', lines))
    return changed, lines


def _off(p: np.ndarray, k: int, span: int) -> float:
    """How far keys k..k+span-1 of a path lie from the line between keys k-1 and k+span."""
    a, b = p[k - 1], p[k + span]
    t = np.arange(1, span + 1)[:, None] / (span + 1)
    return float(np.linalg.norm(p[k:k + span] - (a + t * (b - a)), axis=1).max())


def _path(models: list, i: int, parent: int | None) -> np.ndarray:
    """Bone i's position at each frame in cm, in model space or in the frame of `parent`."""
    if parent is None:
        return np.array([[float(v) for v in m[i][0:3]] for m in models]) * 100
    out = []
    for m in models:
        rows = np.array([[float(v) for v in row] for row in ik.matrix(m[parent])])
        out.append(rows @ np.array([float(m[i][k]) - float(m[parent][k]) for k in range(3)]))
    return np.array(out) * 100


def _excursions(rig: rigmod.Rig, c: cm.Clip) -> dict[int, list[tuple[int, int]]]:
    """Frames where a hand, foot or head leaves the line between two keys for one or two keys and comes back near
    it, each given to the bone that makes it: {bone: [(key before, key after), ...]}."""
    locals_, models = ikfix._poses(rig, c)
    out: dict[int, list[tuple[int, int]]] = {}
    for end in ENDS:
        i = rig.names.index(end)
        chain = []                          # the end's ancestors below b__ROOT__, deepest first
        j = int(rig.parents[i])
        while j >= 0 and rig.names[j] != 'b__ROOT__':
            chain.append(j)
            j = int(rig.parents[j])
        p = _path(models, i, None)
        k = 1
        while k < len(p) - 1:
            hit = None
            for span in range(1, EXCURSION_SPAN + 1):
                if k + span >= len(p):
                    break
                off = _off(p, k, span)
                if off > (EXCURSION if span < 3 else EXCURSION_LONG) and np.linalg.norm(p[k + span] - p[k - 1]) < LINE * off:
                    hit = (k - 1, k + span, span, off)
                    break
            if hit is None:
                k += 1
                continue
            # the deepest bone whose parent still sees most of the swing: the bone that makes it (an upper arm
            # turning, or the pelvis flipping the whole body for a key)
            f0, f1, span, off = hit
            parts = models[f0:f1 + 1]
            bone = next((b for b in chain if rig.parents[b] >= 0 and
                         _off(_path(parts, i, int(rig.parents[b])), 1, span) >= SHARE * off), chain[-1])
            # not a bone that turns more than TURN between the keys around: a body spinning round (thinkingHat)
            # swings its hands as far, and the rotation between those keys would turn it the short way back (an
            # upper arm twisting 45 degrees while its hand swings out and back, the SimVac's, is fine)
            q0, q1 = (np.array([float(v) for v in locals_[f][bone][4:8]]) for f in (f0, f1))
            if _angle(q0, q1) < TURN:
                out.setdefault(bone, []).append((f0, f1))
            k = f1
    return out


def _smooth(rig: rigmod.Rig, c: cm.Clip, curves: dict, ranges: dict, what: str, lines: list[str],
            also: set[str] = frozenset()) -> dict:
    """Each range smooths its bone and the bone's descendants over the same frames, in place in `curves` and the
    clip; returns the curves changed, those of the bones named in `also` too (changed in `curves` before)."""
    children = {}
    for i, parent in enumerate(rig.parents):
        children.setdefault(int(parent), []).append(i)

    def below(i):
        out, todo = [], [i]
        while todo:
            j = todo.pop()
            out.append(j)
            todo += children.get(j, [])
        return out
    done, report = set(), {}
    for bone, spans in ranges.items():
        for f0, f1 in spans:
            for j in below(bone):
                if rig.hashes[j] not in curves:
                    continue
                name, curve, q = curves[rig.hashes[j]]
                frames = [int(f) for f in curve.frames]
                if f0 not in frames or f1 not in frames:
                    continue
                k0, k1 = frames.index(f0), frames.index(f1)
                a, b = q[k0], q[k1] * (1 if np.dot(q[k0], q[k1]) >= 0 else -1)
                for k in range(k0 + 1, k1):
                    t = (frames[k] - f0) / (f1 - f0)
                    v = (1 - t) * a + t * b
                    q[k] = v / np.linalg.norm(v)
                if k1 - k0 > 1:
                    done.add(name)
                    report.setdefault(rig.names[bone], set()).add((f0 + 1, f1 - 1))
    changed = {}
    for track, (name, curve, q) in curves.items():
        if name not in done and name not in also:
            continue
        values = curve.values.copy()
        values[:, :4] = q.astype(np.float32)
        new = cm.Curve(cm.ORIENTATION, curve.frames, values, curve.no_blend)
        c.tracks[track][cm.ORIENTATION] = new
        changed[(track, cm.ORIENTATION)] = new
    for name, spans in report.items():
        lines.append(f'{name}: {what} smoothed at frame ' + ', '.join(f'{a}' if a == b else f'{a}-{b}'
                                                                      for a, b in sorted(spans)))
    return changed


def wanted(c: cm.Clip, table: list, names: set[str]) -> bool:
    if names:
        return c.name in names
    slots = {s for chain in table for _, _, s in chain}
    return c.name.lower().startswith('a') and pkg.fnv32('b__pelvis__') in c.tracks and 'rootWorld' not in slots


def held(rig: rigmod.Rig, c: cm.Clip, data: bytes, length: int) -> tuple[int, dict] | None:
    """(frames, curves) to cut the clip to `length` frames, its object's (the o2a clip of the pair), when the frames
    past it repeat the frame `length - 1` (a hold the converter added) and no needed event is past it; the IK weights
    (`Info` bones) that fall to 0 on that last frame keep the frame before's, else the hand leaves its target there.

    TheSims3AspirationSystem's converter makes every a2o clip 16 frames (0.53 s) longer than its o2a: the object's
    last frame held, its IK weights at 0. Played in a chain, the Sim ends each clip 0.53 s after the object, and the
    object starts the next pair without it: in the reNuYu's fail_loop the object ran 0.698 s ahead, its handle swept
    35 cm from where the clip's hand is, and the left elbow flipped (48-58 cm in game). Shifted by 0.70 s, the handle
    and the clip's own hand meet within 1.2 cm."""
    n = c.frame_count
    if not 2 <= length < n:
        return None
    end = cm.last_needed_event(data)
    if end is not None and float(end) > (length - 1) * c.frame_duration + 1e-4:
        return None
    last = np.asarray(pose.sample(rig, c, ik.F(length - 1) * ik.F(c.frame_duration)), np.float64)
    for f in range(length, n):
        if np.abs(np.asarray(pose.sample(rig, c, ik.F(f) * ik.F(c.frame_duration)), np.float64) - last).max() > 1e-4:
            return None
    before = np.asarray(pose.sample(rig, c, ik.F(length - 2) * ik.F(c.frame_duration)), np.float64)
    curves = {}
    for i, name in enumerate(rig.names):
        if 'Info' not in name or not (last[i, 2] <= 0.0 < before[i, 2]):
            continue
        track = rig.hashes[i]
        curve = c.tracks.get(track, {}).get(cm.POSITION)
        if curve is None:
            continue
        values = np.array([np.asarray(pose.sample(rig, c, ik.F(f) * ik.F(c.frame_duration)), np.float64)[i, 0:4]
                           for f in range(length)], np.float32)
        values[-1, 2] = values[-2, 2]
        curves[(track, cm.POSITION)] = cm.Curve(cm.POSITION, np.arange(length), values)
    return length, curves


def fixed(rig: rigmod.Rig, data: bytes, arms: bool, poles: bool, arm_slot: str,
          spikes: bool = True, length: int | None = None) -> tuple[bytes, str, list[str]]:
    """The clip with its spikes smoothed and the IK channels written, a line on its check and the spike lines;
    with `length` (the frames of the clip's object, its o2a pair) its held tail cut (held)."""
    before = cm.read(data)
    c = cm.read(data)
    smoothed, notes = despike(rig, c) if spikes else ({}, [])
    cut = held(rig, c, data, length) if length else None
    if cut:
        notes = notes + [f'held tail cut: {c.frame_count} -> {cut[0]} frames, as its object\'s clip'
                         + (f'; IK weights kept on the last frame' if cut[1] else '')]
        smoothed = {**smoothed, **cut[1]}
        for (track, kind), curve in cut[1].items():
            c.tracks[track][kind] = curve           # ikfix reads the weights the clip will have
    table, added = ikfix.fix(rig, c, arms, poles, arm_slot, cm.ik_table(data))
    out = clipwrite.write(data, {**smoothed, **added}, table, cut[0] if cut else None)
    after = cm.read(out)
    for track, kinds in before.tracks.items():
        for kind, curve in kinds.items():
            if (track, kind) in added or (track, kind) in smoothed:
                continue
            again = after.tracks[track][kind]
            if not (np.array_equal(curve.values, again.values) and np.array_equal(curve.frames, again.frames)):
                raise AssertionError(f'{before.name}: curve {track:08X}/{kind} changed')
    if [list(t) for t in cm.ik_table(out)] != [list(t) for t in table]:
        raise AssertionError(f'{before.name}: IK table not as meant')
    if cm.last_needed_event(out) != cm.last_needed_event(data):
        raise AssertionError(f'{before.name}: events changed')
    pos = max((np.abs(after.tracks[t][k].values[:, :3] - v[:, :3]).max() for (t, k), v in added.items()
               if k == cm.POSITION), default=0.0)
    rot = max((np.abs(after.tracks[t][k].values - v).max() for (t, k), v in added.items()
               if k == cm.ORIENTATION), default=0.0)
    return out, f'{len(added)} curves, IK {[len(t) for t in table]}, error {pos * 100:.3f} cm / {rot:.5f}', notes


def pair_lengths(package: str) -> dict[str, int]:
    """{Sim clip name (lower case): frames of its object's clip} for the pairs of a package: a2o_X with o2a_X (c2o
    with o2c, ...), the object's clip shorter."""
    frames = {}
    for e in pkg.read_index(package):
        if e.type != pkg.CLIP:
            continue
        try:
            c = cm.read(pkg.read(e))
        except Exception:
            continue
        frames[c.name.lower()] = c.frame_count
    out = {}
    for name, n in frames.items():
        if len(name) > 4 and name[1:4] == '2o_':
            other = frames.get(f'o2{name[0]}_{name[4:]}')
            if other is not None and other < n:
                out[name] = other
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('package')
    ap.add_argument('out')
    ap.add_argument('--clip', nargs='*', default=[])
    ap.add_argument('--no-arms', action='store_true')
    ap.add_argument('--no-poles', action='store_true')
    ap.add_argument('--arm-slot', default='b__ROOT__')
    ap.add_argument('--keep-spikes', action='store_true')
    a = ap.parse_args(argv[1:])
    if Path(a.out).resolve() == Path(a.package).resolve():
        raise SystemExit('write to another file: the original is read while the copy is written')
    rig = rigmod.read(pkg.game().get(pkg.RIG, AURIG))
    replace = {}
    lengths = pair_lengths(a.package)
    for e in pkg.read_index(a.package):
        if e.type != pkg.CLIP:
            continue
        data = pkg.read(e)
        try:
            c = cm.read(data)
        except Exception as ex:     # a clip the reader does not know is copied as it is
            print(f'{e.instance:016X}: not read ({ex!r}), copied')
            continue
        if not wanted(c, cm.ik_table(data), set(a.clip)):
            continue
        out, line, notes = fixed(rig, data, not a.no_arms, not a.no_poles, a.arm_slot, not a.keep_spikes,
                                 lengths.get(c.name.lower()))
        replace[(e.type, e.group, e.instance)] = out
        print(f'{c.name}: {line}')
        for note in notes:
            print(f'    {note}')
    pkg.copy_package(a.package, a.out, replace)
    print(f'{len(replace)} clips fixed; {a.out}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
