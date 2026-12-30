"""Writes a copy of a mod's package whose adult Sim clips carry the IK channels the game's own clips carry, so that
they blend in from the Sims' idles without the jump (tools/ikfix.py tells the why and shows it on a scene).

    python tools/clipfix.py <package> <out.package> [--clip name ...] [--no-arms] [--no-poles]
                            [--arm-slot b__ROOT__]

By default every adult clip (its name starts with "a", after any prefix of the mod's own: actor()) that moves a Sim
(keys b__Pelvis__) and has no rootWorld chain; --clip picks clips by name. Every other resource is copied as it is. Each written clip is read back: its old
curves must decode as before, its IK table and needed events must be the ones meant; the largest quantization error
of the curves added is printed (positions in cm, orientations as quaternion components).

Before that, unless --keep-spikes: a skinned bone that turns more than 90 degrees in one key and comes back within
30 degrees in at most three (a wrist flipped for a frame) gets the rotation between the keys around it: 45 of
FullBuild0's 3343 adult Sim clips have such a spike (19 on fingers only, the rest hands, forearms and thigh twists in
fights, catches and deaths), 74 of the 416 of TheSims3AspirationSystem's rewards. Turns that
stay are listed, not changed, except a key of the body's core (ROOT_bind, pelvis, spine, neck, head) that lies off
the turn between the keys around it (a spin turning back for two frames). Then a hand, foot or head that leaves its path for one to three keys and comes back
(an excursion: the reNuYu's hand 111 cm away and back) gets the bone that moves it smoothed the same way; none of
the game's 3292 adult Sim clips of FullBuild0 has one over the thresholds, 9 of the rewards' clips do. An object's
clip paired with a Sim clip in the package (o2a_x with a2o_x) gets its isolated one-frame keys smoothed
(OBJECT_TURN), and the Sim clip's arms that hold that object by IK the same frames.

Put the copy in place of the original package (keep the original out of Mods: two packages with the same clips
leave it to the load order which one plays).
"""
from __future__ import annotations

import argparse
import re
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


def despike(rig: rigmod.Rig, c: cm.Clip, excursions: bool = True,
            follow: dict[int, list[tuple[int, int]]] | None = None) -> tuple[dict, list[str]]:
    """Skinned bones that turn more than TURN degrees from one key to the next and come back within BACK degrees
    of where they were in at most SPAN keys (a flipped wrist for a frame or two), or a limb bone's smaller isolated
    turn (LOW, ISOLATED): those keys get the rotation between the two around them, in place in the clip, and so do
    the bone's descendants (a body flipped with its pelvis keeps its legs on it). Then, unless `excursions` is false,
    a hand, foot or head that leaves its path and comes back (EXCURSION) gets the bone that moves it smoothed the same
    way. `follow` ({bone: [(frame before, frame after)]}) smooths those bones too, at the end (an arm whose object's
    clip was smoothed there: see fixed). Returns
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
    put_back = set()                    # (bone, frame before, frame after) of spikes left as they were
    for step in range(3):
        ranges, detours = {}, {}
        for track, (name, curve, q) in curves.items():
            found, stays, off = _spikes(name, q)
            for k, turn in stays if step == 0 else ():
                lines.append(f'{name}: turns {turn:.0f}° at frame {int(curve.frames[k])} and stays (left alone)')
            for into, spans in ((ranges, found), (detours, off)):
                for k, back in spans:
                    span = (int(curve.frames[k - 1]), int(curve.frames[back]))
                    if into is ranges and (rig.names.index(name), *span) in put_back:
                        continue
                    into.setdefault(rig.names.index(name), []).append(span)
        if step and not (ranges or detours):
            break
        before = ikfix._poses(rig, c)[1] if ranges else None
        kept = {t: q.copy() for t, (_, _, q) in curves.items()}
        first = {b: list(spans) for b, spans in ranges.items()}
        changed.update(_smooth(rig, c, curves, ranges, 'spike', lines, wrapped if step == 0 else frozenset()))
        # a spike its parent made up for (reNuYu fail_stop, frame 43: the forearm 45 degrees out and back, the upper
        # arm 42 the other way, the hand on its path): smoothed alone it sends the hand 20 cm off, so the parent too
        for _ in range(2):
            ranges = _worse(rig, c, ranges, before)
            if not ranges:
                break
            changed.update(_smooth(rig, c, curves, ranges, 'counter-turn', lines))
        # still worse two parents up: a fast swing the bones share (the game's a2a_soc_Amorous_LeapIntoArms: the
        # hand down 119, 83, 34, 6 cm, the forearm's turn made up by the arm and clavicle), not a spike: put back
        if ranges and _worse(rig, c, ranges, before):
            back = _put_back(rig, c, curves, kept, ranges, first, lines)
            changed.update(back[0])
            put_back |= back[1]
        changed.update(_smooth(rig, c, curves, detours, 'detour', lines))
    # again after each smoothing: an excursion over three keys whose largest part went first (the SimVac's hand:
    # 266-268, then 264-267) shows the rest against the smoothed key
    for _ in range(3 if excursions else 0):
        more = _excursions(rig, c)
        if not more:
            break
        changed.update(_smooth(rig, c, curves, more, 'excursion', lines))
    if follow:
        changed.update(_smooth(rig, c, curves, follow, "object's spike", lines))
    return changed, lines


# A smoothing that puts a hand, foot or head more than MOVE cm farther from the line between the keys around than it
# was: the bone smoothed made up for its parent's turn.
MOVE = 2.0


def _worse(rig: rigmod.Rig, c: cm.Clip, ranges: dict, before: list) -> dict[int, list[tuple[int, int]]]:
    """Of the ranges just smoothed ({bone: [(key before, key after)]}), those where an end below the bone (ENDS) now
    lies farther off its path than `before` (the models before the smoothing), given to the bone's parent."""
    if not ranges:
        return {}
    after = ikfix._poses(rig, c)[1]
    out: dict[int, list[tuple[int, int]]] = {}
    for bone, spans in ranges.items():
        parent = int(rig.parents[bone])
        if parent < 0 or rig.names[parent] == 'b__ROOT__' or any(h in rig.names[parent] for h in HELPERS):
            continue
        ends = []
        for end in ENDS:
            j = rig.names.index(end)
            while j >= 0 and j != bone:
                j = int(rig.parents[j])
            if j == bone:
                ends.append(rig.names.index(end))
        for f0, f1 in spans:
            if f1 - f0 < 2 or f1 >= len(after):
                continue
            for i in ends:
                p0, p1 = _path(before[f0:f1 + 1], i, None), _path(after[f0:f1 + 1], i, None)
                if _off(p1, 1, f1 - f0 - 1) > _off(p0, 1, f1 - f0 - 1) + MOVE:
                    out.setdefault(parent, []).append((f0, f1))
                    break
    return out


def _put_back(rig: rigmod.Rig, c: cm.Clip, curves: dict, kept: dict, ranges: dict, first: dict,
              lines: list[str]) -> tuple[dict, set]:
    """For each range's bone, every key of it and its descendants as it was (`kept`) over the frames smoothed in this
    pass below it (`first`, the spikes, and the range): returns the curves written again and the spikes put back,
    (bone, frame before, frame after) each, to be left alone from then on."""
    below = {}
    for i, parent in enumerate(rig.parents):
        below.setdefault(int(parent), []).append(i)
    out, done = {}, set()
    for bone, spans in ranges.items():
        todo, sub = [bone], []
        while todo:
            j = todo.pop()
            sub.append(j)
            todo += below.get(j, [])
        for g0, g1 in spans:
            hits = [(b, f0, f1) for b in sub for f0, f1 in first.get(b, ()) if f0 < g1 and f1 > g0]
            a = min([g0] + [f0 for _, f0, _ in hits])
            z = max([g1] + [f1 for _, _, f1 in hits])
            done |= set(hits)
            for j in sub:
                track = rig.hashes[j]
                if track not in curves:
                    continue
                name, curve, q = curves[track]
                frames = np.asarray(curve.frames, int)
                inside = (frames > a) & (frames < z)
                if not inside.any():
                    continue
                q[inside] = kept[track][inside]
                values = curve.values.copy()
                values[:, :4] = q.astype(np.float32)
                new = cm.Curve(cm.ORIENTATION, curve.frames, values, curve.no_blend)
                c.tracks[track][cm.ORIENTATION] = new
                out[(track, cm.ORIENTATION)] = new
            lines.append(f"{rig.names[bone]} and below: left as they were at frame {a + 1}-{z - 1} (a fast swing "
                         f"its bones share: smoothed, the hand, foot or head left its path)")
    return out, done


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


# An object's clip paired with a Sim clip (o2a_x with a2o_x): a bone whose key turns more than OBJECT_TURN and comes
# back within BACK (and half that turn) in at most SPAN keys, on keys one frame apart, where the keys before it and after its return move less
# than OBJECT_ISOLATED times that turn. The counterfeiting machine's handle counter-rotates its crank; one key of it
# lies halfway across the 360 degree wrap (-39.8 between -244.3 and 100.4 = -259.6), so the crank slot the Sim's hand
# holds by IK turns 148 degrees for a frame and the hand swings 30 cm (64 degrees in counterfeit_loopLook). FullBuild0's 3503 object clips have one
# (a2o_bbq_grill_loopExpert_hotDogs, a hot dog's); the rewards' 32 o2a have two.
OBJECT_TURN, OBJECT_ISOLATED = 45.0, 0.2

# A skinned bone turning more than TURN degrees from one frame to the next and staying there (a hand pose switched in
# one frame: LemonadeStandAdult_SellAdult's right hand, 170 degrees at frame 68, 90 degrees per 1/60 s squared in game,
# where EA's clips stay under 30) is spread over the frames around it, at most SPREAD degrees a frame. The game's own
# adult clips have such turns too (85 of 3343, mostly throws and grabs), the converted ones four or five times as often
# (rewards 9 %, Open for Business 13 %). In game no clip got worse (rewards fixed15-17, Open for Business v5-v6),
# and the jumps over 60 degrees per 1/60 s went 11 -> 1: on by default (spread=False in fixed, --keep-turns).
SPREAD = 30.0
FAST = 10.0             # cm a frame: a bone moving faster around its turn swings (a throw), and keeps its turn
# The bones a spread may not turn faster (the fingers under a hand may: a hand's 161 degrees in one frame, spread, is
# worth a finger's few more, Open for Business's blowKiss_kisser_side_reject)
SPREAD_KEEPS = {f'b__{s}_{b}__' for s in 'LR' for b in ('UpperArm', 'Forearm', 'Wrist', 'Hand', 'Thigh', 'Calf', 'Foot')} \
    | {'b__Pelvis__', 'b__Head__'}


def _world_turns(rig: rigmod.Rig, c: cm.Clip, bones: list[int], f0: int, f1: int) -> np.ndarray:
    """Per bone of `bones`, the largest turn (degrees) it makes in the model from one frame to the next, f0..f1."""
    rots = []
    for f in range(max(f0, 0), min(f1, c.frame_count - 1) + 1):
        m = pose.matrices(rig, pose.sample(rig, c, f * c.frame_duration))
        rots.append([np.linalg.svd(m[i][:3, :3]) for i in bones])
    rots = np.array([[u @ vt for u, _, vt in row] for row in rots])
    if len(rots) < 2:
        return np.zeros(len(bones))
    rel = np.einsum('fbji,fbjk->fbik', rots[:-1], rots[1:])
    cos = np.clip((np.trace(rel, axis1=2, axis2=3) - 1) / 2, -1, 1)
    return np.degrees(np.arccos(cos)).max(axis=0)


def spread_turns(rig: rigmod.Rig, c: cm.Clip, table: list | None = None) -> tuple[dict, list[str]]:
    """The turns that stay, of keys one frame apart, spread in place over ceil(turn / SPREAD) frames centred on the
    step: each frame of the window takes the share of the step its place gives (0 before, 1 after), applied to the
    motion without the step, so the bone moves as before around it. Bones stepping on the same frame (a forearm and
    its hand turning against each other) share the window. A bone moving more than FAST cm a frame over the frames
    around its step is left alone (a throw, as the game's own clips turn a wrist), and so are the arm bones of a chain
    that holds an object by IK in `table` (the clip's own IK table): there the turn is the grip changing with the
    target (weatherControlDevice_prolongSeason's right hand, 99 degrees at frame 94 from the brake to the crank; spread,
    the hand left the crank by 14 cm in game). Returns the curves changed and a line each."""
    from scipy.spatial.transform import Rotation, Slerp
    names = dict(zip(rig.hashes, rig.names))
    held = {rig.hashes[b] for k, entries in enumerate((table or [])[:2]) if k < len(rig.chains)
            and any(a != 'x' for _, a, _ in entries) for b in rig.chains[k].bones}
    steps = {}                                  # frame of the step -> [(track, key, degrees)]
    curves = {}
    for track, kinds in c.tracks.items():
        name = names.get(track, '')
        curve = kinds.get(cm.ORIENTATION)
        if not name.startswith('b__') or name == 'b__ROOT__' or any(h in name for h in HELPERS) or curve is None \
                or len(curve.frames) < 3 or track in held:
            continue
        q = curve.values.astype(np.float64)[:, :4].copy()
        _, stays, _ = _spikes(name, q)
        for k, turn in stays:
            if int(curve.frames[k]) - int(curve.frames[k - 1]) == 1:
                steps.setdefault(int(curve.frames[k]), []).append((track, k, turn))
                curves[track] = (name, curve, q)
    changed, lines = {}, []
    at = {h: i for i, h in enumerate(rig.hashes)}
    swung = {}                                  # frame -> its fast steps of bones hanging from a bone spread there
    if steps:
        models = ikfix._poses(rig, c)[1]

        def speed(track: int, frame: int) -> float:
            i = at[track]
            ps = [np.array([float(v) for v in models[f][i][0:3]]) for f in range(max(frame - 2, 0), min(frame + 2, len(models)))]
            return max((float(np.linalg.norm(b - a)) * 100 for a, b in zip(ps, ps[1:])), default=0.0)
        every = steps
        steps = {f: kept for f, items in every.items() if (kept := [x for x in items if speed(x[0], f) <= FAST])}
        for f, items in steps.items():
            tops = {at[track] for track, _, _ in items}
            swung[f] = [x for x in every[f] if x not in items and _hangs_from(rig, at[x[0]], tops)]
    # The bones of the steps and the ones hanging from them, in the model: spread, none may turn more a frame than it
    # did or than SPREAD (Castaway's a2o_y_soc_fightAttack_fightee_start, frame 43: thigh 169, calf 135, foot 158
    # degrees, the foot still in the world; the calf moved too fast to be spread, so spreading the thigh and the foot
    # turned the foot 127 degrees in one frame). Else those steps stay as they were. Steps whose windows meet are
    # judged together (Open for Business's blowKiss_kisser_side_reject: the hand's 151 degrees at frame 97 after a
    # step at 96; spread alone, the first made the hand turn 179 degrees instead of 176, both 82).
    # A group that fails is tried again with the fast bones hanging from a bone spread on the same frame: their speed is
    # that bone's turn, not a throw (hotTub_cuddler_makeout_reject, frame 32: the thigh's 93 degrees swing the calf
    # 55 cm; the calf spread too, no leg bone turns over 33 degrees a frame, 105 before).
    def width(items: list) -> int:
        return int(np.ceil(max(t for _, _, t in items) / SPREAD))
    groups = []
    for frame in sorted(steps):
        lo, hi = frame - width(steps[frame]) - 1, frame + width(steps[frame]) + 1
        if groups and lo <= groups[-1][1]:
            groups[-1][1] = max(groups[-1][1], hi)
            groups[-1][2].append(frame)
        else:
            groups.append([lo, hi, [frame]])
    for _, _, frames_of in groups:
        tries = [{f: steps[f] for f in frames_of}]
        if any(swung[f] for f in frames_of):
            tries.append({f: steps[f] + swung[f] for f in frames_of})
        for spread in tries:
            if _spread_group(rig, c, {f: (items, width(items)) for f, items in spread.items()}, curves, changed, lines):
                break
    return changed, lines


def _spread_group(rig: rigmod.Rig, c: cm.Clip, group: dict, curves: dict, changed: dict, lines: list) -> bool:
    """Spreads the steps of a group (frame -> its items and width, spread_turns); all put back, and False, if a bone of
    SPREAD_KEEPS of the steps or hanging from them then turns more a frame than before and than SPREAD."""
    at = {h: i for i, h in enumerate(rig.hashes)}
    lo, hi = min(f - n - 1 for f, (_, n) in group.items()), max(f + n + 1 for f, (_, n) in group.items())
    tracks = {track for items, _ in group.values() for track, _, _ in items}
    under = [i for i, name in enumerate(rig.names)
             if name in SPREAD_KEEPS and _hangs_from(rig, i, {at[track] for track in tracks})]
    before = _world_turns(rig, c, under, lo, hi) if under else None
    kept = {track: (curves[track], c.tracks[track][cm.ORIENTATION], changed.get((track, cm.ORIENTATION)))
            for track in tracks}
    lines_before = len(lines)
    for frame, (items, n) in group.items():
        _spread_step(c, items, n, frame, curves, changed, lines)
    if not under or len(lines) == lines_before \
            or not np.any(_world_turns(rig, c, under, lo, hi) > np.maximum(before, SPREAD) + 1.0):
        return True
    for track, (entry, curve, old) in kept.items():
        curves[track] = entry
        c.tracks[track][cm.ORIENTATION] = curve
        if old is None:
            changed.pop((track, cm.ORIENTATION), None)
        else:
            changed[(track, cm.ORIENTATION)] = old
    del lines[lines_before:]
    return False


def _spread_step(c: cm.Clip, items: list, n: int, frame: int, curves: dict, changed: dict, lines: list) -> None:
    """Spreads the steps of one frame (spread_turns) over n frames, the curves put in c, curves and changed."""
    from scipy.spatial.transform import Rotation, Slerp
    for track, k, turn in items:
        name, curve, q = curves[track]
        q = q.copy()
        frames = np.asarray(curve.frames, int)
        a, b = k - (n + 1) // 2, k + n // 2          # keys a..b-1 take a share; a-1 keeps all, b on unchanged
        a, b = max(a, 1), min(b, len(q))
        if np.any(np.diff(frames[a - 1:b + 1]) != 1):
            continue                                # keys not one frame apart around the step
        r = Rotation.from_quat(q)
        jump = r[k] * r[k - 1].inv()
        share = Slerp([0.0, 1.0], Rotation.concatenate([Rotation.identity(), jump]))
        for j in range(a, b):
            s = (j - a + 1) / (b - a + 1)
            base = r[j] if j < k else jump.inv() * r[j]
            q[j] = (share([s])[0] * base).as_quat()
        values = curve.values.copy()
        values[:, :4] = q.astype(np.float32)
        new = cm.Curve(cm.ORIENTATION, curve.frames, values, curve.no_blend)
        c.tracks[track][cm.ORIENTATION] = new
        curves[track] = (name, new, q)
        changed[(track, cm.ORIENTATION)] = new
        lines.append(f'{name}: turn of {turn:.0f}° at frame {frame} spread over frames {int(frames[a])}-'
                     f'{int(frames[b - 1])}')


def _hangs_from(rig: rigmod.Rig, bone: int, tops: set[int]) -> bool:
    while bone >= 0:
        if bone in tops:
            return True
        bone = rig.parents[bone]
    return False


# A limb bone that wobbles: a step over WOBBLE degrees (its own frame) next to a step over WOBBLE_BACK the other way,
# where the way across the four keys around it is under a third of WOBBLE a frame (reNuYuSenso_getOut's upper arm
# rolls 21, -63, +32 degrees at frames 27-29 between steps of 4 to 9: the hand turned 52 degrees per 1/60 s in game).
# The game's own adult clips have them in 55 of 3343 (on fire, fights, slaps, tantrums), the converted ones three to
# five times as often (rewards 5.5 %, Open for Business 8.4 %). With the turn spreading (--keep-turns leaves both).
WOBBLE, WOBBLE_BACK = 45.0, 15.0
# A wobble is smoothed only if the limb's end (hand or foot; the head for neck and spine) does not move more jerkily
# for it: its change of velocity around the keys grows by under JERK cm a frame. flourSackBaby_rock's forearm turns
# 49 degrees there and back while the hand keeps a steady path (the hand turns the other way): smoothed alone, the
# hand jumped 8 cm off its path, 16 cm a frame in game.
JERK = 1.0
# An arm's wobble is left to the IK only where its object's target weighs in full: reNuYuSenso_succeed's arm swings
# 71 degrees out and 84 back at frame 409 while the target ramps from the handle (0.35) to the world: 35 cm in game.
HELD = 0.99


def _end(name: str) -> str | None:
    """The bone at the end of the limb a LIMBS bone moves (none for the end bones themselves and the root)."""
    for side in 'LR':
        if name.startswith((f'b__{side}_Clavicle', f'b__{side}_UpperArm__', f'b__{side}_Forearm__')):
            return f'b__{side}_Hand__'
        if name.startswith((f'b__{side}_Thigh__', f'b__{side}_Calf__')):
            return f'b__{side}_Foot__'
    if name.startswith(('b__Neck', 'b__Spine')):
        return 'b__Head__'
    return None


def _jerk(rig: rigmod.Rig, c: cm.Clip, bone: str, f0: int, f1: int) -> float:
    """The largest change of velocity of a bone (model space, cm) over frames f0..f1."""
    i = rig.names.index(bone)
    f0, f1 = max(f0, 0), min(f1, c.frame_count - 1)
    model = ikfix._poses(rig, c, range(f0, f1 + 1))[1]
    p = np.array([[float(x) for x in m[i][0:3]] for m in model]) * 100
    return float(np.linalg.norm(np.diff(p, 2, axis=0), axis=1).max()) if len(p) > 2 else 0.0


def smooth_wobbles(rig: rigmod.Rig, c: cm.Clip, table: list | None = None) -> tuple[dict, list[str]]:
    """The wobbles of limb bones (keys one frame apart) smoothed in place: the two keys inside the four around the
    step take the rotation between the outer two. An arm chain's bones are left alone where an object target of
    `table` weighs in full (HELD) over those keys (the IK holds the hand there). Returns the curves changed and a line each."""
    from scipy.spatial.transform import Rotation, Slerp
    names = dict(zip(rig.hashes, rig.names))
    found = {}                                  # track -> [(first inner key, inner keys, degrees)]
    for track, kinds in c.tracks.items():
        name = names.get(track, '')
        curve = kinds.get(cm.ORIENTATION)
        if not any(name.startswith(f'b__{x}') for x in LIMBS) or curve is None or len(curve.frames) < 6 \
                or np.any(np.diff(curve.frames) != 1):
            continue
        r = Rotation.from_quat(curve.values[:, :4].astype(np.float64))
        v = (r[:-1].inv() * r[1:]).as_rotvec()
        deg = np.degrees(np.linalg.norm(v, axis=1))
        k = 1
        while k < len(v) - 1:
            back = [j for j in (k - 1, k + 1) if deg[j] > WOBBLE_BACK and np.dot(v[j], v[k]) < 0]
            if deg[k] > WOBBLE and back:
                a = min(back[0], k)                 # step a goes from key a to a + 1
                b = max(back[-1], k) + 1            # keys a+1 .. b-1 lie inside, a and b around
                a, b = max(a, 0), min(b, len(r) - 1)
                if b - a >= 2 and np.degrees((r[a].inv() * r[b]).magnitude()) / (b - a) < WOBBLE / 3:
                    found.setdefault(track, []).append((a, b, float(deg[k])))
                    k = b
                    continue
            k += 1
    if not found:
        return {}, []
    held = {}
    if table:
        locals_ = ikfix._poses(rig, c)[0]
        for k, entries in enumerate(table[:2]):
            if k >= len(rig.chains):
                continue
            chain = rig.chains[k]
            info = [chain.info[n] for n, actor, _ in entries if actor != 'x' and 0 <= n < len(chain.info)]
            weighs = [any(float(local[i, 2]) >= HELD for i in info) for local in locals_]
            for bone in chain.bones:
                held[rig.hashes[bone]] = weighs
    changed, lines = {}, []
    for track, spans in found.items():
        curve = c.tracks[track][cm.ORIENTATION]
        frames = np.asarray(curve.frames, int)
        values = curve.values.copy()
        r = Rotation.from_quat(values[:, :4].astype(np.float64))
        done = []
        for a, b, deg in spans:
            weighs = held.get(track)
            if weighs and any(weighs[f] for f in range(int(frames[a]), min(int(frames[b]) + 1, len(weighs)))):
                continue
            between = Slerp([0.0, 1.0], Rotation.concatenate([r[a], r[b]]))
            trial = values.copy()
            for j in range(a + 1, b):
                trial[j, :4] = between([(j - a) / (b - a)])[0].as_quat().astype(np.float32)
            end = _end(names[track])
            if end is not None and end in rig.names:
                f0, f1 = int(frames[a]) - 1, int(frames[b]) + 1
                before = _jerk(rig, c, end, f0, f1)
                c.tracks[track][cm.ORIENTATION] = cm.Curve(cm.ORIENTATION, curve.frames, trial, curve.no_blend)
                after = _jerk(rig, c, end, f0, f1)
                c.tracks[track][cm.ORIENTATION] = cm.Curve(cm.ORIENTATION, curve.frames, values, curve.no_blend)
                if after > before + JERK:
                    continue
            values = trial
            done.append(f'{int(frames[a + 1])}-{int(frames[b - 1])} ({deg:.0f}°)')
        if done:
            new = cm.Curve(cm.ORIENTATION, curve.frames, values, curve.no_blend)
            c.tracks[track][cm.ORIENTATION] = new
            changed[(track, cm.ORIENTATION)] = new
            lines.append(f'{names[track]}: wobble smoothed at frame ' + ', '.join(done))
    return changed, lines


# A loop whose first frames hold another pose: repossess_loopUpDown's left hand is 66 cm off in frames 0-1, and its
# last frame is within 2 cm of frame 2, so each round the hand jumps there and back. The ends that tell it: hands, feet
# and head (model space); the last frame closes on frame k (CLOSE cm) and not on frame 0 (OPEN cm). Rewards 1 of 341
# clips, Open for Business and 500 of FullBuild0's none.
STRAY_ENDS = ('b__L_Hand__', 'b__R_Hand__', 'b__L_Foot__', 'b__R_Foot__', 'b__Head__')
STRAY_KEYS, CLOSE, OPEN = 2, 3.0, 10.0


def stray_start(rig: rigmod.Rig, c: cm.Clip) -> tuple[dict, list[str]]:
    """A clip whose last frame closes on frame k (1 or 2) but not on frame 0: the keys before frame k of every bone
    curve take their value at frame k, in place. Returns the curves changed and a line."""
    if c.frame_count < 2 * STRAY_KEYS + 4:
        return {}, []
    models = ikfix._poses(rig, c)[1]
    ends = [rig.names.index(b) for b in STRAY_ENDS]
    pos = np.array([[[float(v) for v in models[f][i][0:3]] for i in ends] for f in range(len(models))]) * 100
    gap = lambda f: float(np.linalg.norm(pos[-1] - pos[f], axis=1).max())
    if gap(0) <= OPEN:
        return {}, []
    k = next((k for k in range(1, STRAY_KEYS + 1) if gap(k) < CLOSE), None)
    if k is None:
        return {}, []
    changed = {}
    for track, kinds in c.tracks.items():
        for kind, curve in kinds.items():
            frames = np.asarray(curve.frames, int)
            if frames[0] >= k or k not in frames:
                continue
            values = curve.values.copy()
            values[frames < k] = values[int(np.nonzero(frames == k)[0][0])]
            if np.array_equal(values, curve.values):
                continue
            new = cm.Curve(kind, curve.frames, values, curve.no_blend)
            kinds[kind] = new
            changed[(track, kind)] = new
    if not changed:
        return {}, []
    first = 'frame 0' if k == 1 else f'frames 0-{k - 1}'
    return changed, [f'stray start: {first} took frame {k} (the last frame closes on it within {gap(k):.1f} cm, '
                     f'{gap(0):.0f} cm from frame 0)']


def despike_object(c: cm.Clip, names: dict[int, str] | None = None) -> tuple[dict, list[str], list[tuple[int, int]]]:
    """The isolated spikes of an object's clip (see OBJECT_ISOLATED) smoothed in place, the bone alone (its children
    are relative to it); returns the curves changed, a line each and the spans smoothed (frame before, frame after)."""
    names = names or {}
    changed, lines, spans_all = {}, [], []
    for track, kinds in c.tracks.items():
        curve = kinds.get(cm.ORIENTATION)
        if curve is None or len(curve.frames) < 3:
            continue
        q = curve.values.astype(np.float64)[:, :4].copy()
        frames = [int(f) for f in curve.frames]
        spans, k0 = [], 1
        while k0 < len(q):
            turn = _angle(q[k0 - 1], q[k0])
            back = next((j for j in range(k0 + 1, min(k0 + SPAN + 1, len(q)))
                         if _angle(q[k0 - 1], q[j]) < min(BACK, turn / 2)), None) if turn > OBJECT_TURN else None
            if back is not None:
                turn = max(_angle(q[k0 - 1], q[j]) for j in range(k0, back))
                around = max(_angle(q[k0 - 2], q[k0 - 1]) if k0 >= 2 else 0.0,
                             _angle(q[back], q[back + 1]) if back + 1 < len(q) else 0.0)
                if frames[back] - frames[k0 - 1] == back - k0 + 1 and around < OBJECT_ISOLATED * turn:
                    spans.append((k0, back))
                    k0 = back
            k0 += 1
        if not spans:
            continue
        spans_all += [(frames[k0 - 1], frames[back]) for k0, back in spans]
        for k0, back in spans:
            a, b = q[k0 - 1], q[back] * (1 if np.dot(q[k0 - 1], q[back]) >= 0 else -1)
            for k in range(k0, back):
                t = (frames[k] - frames[k0 - 1]) / (frames[back] - frames[k0 - 1])
                v = (1 - t) * a + t * b
                q[k] = v / np.linalg.norm(v)
        values = curve.values.copy()
        values[:, :4] = q.astype(np.float32)
        new = cm.Curve(cm.ORIENTATION, curve.frames, values, curve.no_blend)
        c.tracks[track][cm.ORIENTATION] = new
        changed[(track, cm.ORIENTATION)] = new
        lines.append(f"{names.get(track, f'{track:08X}')}: spike smoothed at frame "
                     + ', '.join(f'{frames[k0]}' if back - k0 == 1 else f'{frames[k0]}-{frames[back - 1]}'
                                 for k0, back in spans))
    return changed, lines, spans_all


def paired_objects(clips: dict[str, bytes]) -> set[str]:
    """Of a package's clips by name, the objects' clips (o2a_x) whose Sim clip (a2o_x) is there too."""
    lower = {n.lower() for n in clips}
    return {n for n in clips if n.lower().startswith('o2a_') and 'a2o_' + n[4:].lower() in lower}


def fixed_object(data: bytes, names: dict[int, str] | None = None) -> tuple[bytes | None, list[str], list[tuple[int, int]]]:
    """An object's clip with its isolated spikes smoothed (None when it has none), a line each and the spans
    smoothed (frame before, frame after)."""
    before = cm.read(data)
    c = cm.read(data)
    changed, lines, spans = despike_object(c, names)
    if not changed:
        return None, [], []
    out = clipwrite.write(data, changed, cm.ik_table(data))
    after = cm.read(out)
    for track, kinds in before.tracks.items():
        for kind, curve in kinds.items():
            again = after.tracks[track][kind]
            if (track, kind) in changed:
                if np.abs(again.values - changed[(track, kind)].values).max() > 1e-3:
                    raise AssertionError(f'{before.name}: curve {track:08X} not written as meant')
            elif not (np.array_equal(curve.values, again.values) and np.array_equal(curve.frames, again.frames)):
                raise AssertionError(f'{before.name}: curve {track:08X}/{kind} changed')
    if cm.last_needed_event(out) != cm.last_needed_event(data):
        raise AssertionError(f'{before.name}: events changed')
    return out, lines, spans


def rig_names(package: str) -> dict[int, str]:
    """Bone names by track hash of the rigs in a package (an object's)."""
    out = {}
    for e in pkg.read_index(package):
        if e.type == pkg.RIG:
            r = rigmod.read(pkg.read(e))
            out.update(zip(r.hashes, r.names))
    return out


def _armless(rig: rigmod.Rig, c: cm.Clip, table: list) -> bool:
    """An arm chain with no target whose Info bone weighs in some key (keyed position z above 0), in a clip whose
    feet and root are not held on another actor (a Sim seated on a chair or lying in bed by its sit_template: in game
    without the chair such clips jumped 35 to 60 cm more at the blend end with a live arm added, and the test cannot
    play them with it, so they are left as they are)."""
    if any(a != 'x' for chain in table[2:5] for _, a, _ in chain):
        return False
    return not all(live(rig, c, k, table[k] if k < len(table) else []) for k in range(2))


def live(rig: rigmod.Rig, c: cm.Clip, k: int, targets: list) -> bool:
    """Whether one of chain k's targets weighs in some key: its Info bone keyed with a position z above 0 (one not
    keyed, or keyed at 0 throughout, never weighs)."""
    info = rig.chains[k].info
    return any(0 <= n < len(info) and (curve := c.tracks.get(rig.hashes[info[n]], {}).get(cm.POSITION)) is not None
               and float(curve.values[:, 2].max()) > 0.0 for n, _, _ in targets)


# The actors a clip's name can start with: a (adult, young adult, elder; t teen, on the same rig), c (child),
# p (toddler), b (baby); ad, al, ac, ah (adult dog, little dog, cat, horse) and cd, cl, cc, ch (their young), alone
# or before the one they act with (a2o, ac2a, a2p). The name ends with whose clip it is: _x the first's (or no such ending), _y the
# second's, _z a third's (of the same kind as the first where the name gives no second: a2o_..._y, a_..._z).
ACTOR = re.compile(r'(a|t|c|p|b|ad|al|ac|ah|cd|cl|cc|ch)(?:2([a-z]{1,3}))?')
PETS = ('ad', 'al', 'ac', 'ah', 'cd', 'cl', 'cc', 'ch')


def actor(name: str) -> str | None:
    """The actor a clip is for, from its name: its first part that is an actor prefix, so that a mod's own prefix in
    front is skipped (cpTS4_a2o_cowplant_feed_idle_x is an adult's, rcT_c2o_controller_get_x a child's), and of the
    two it names the second when the name ends with _y (a2p_feedToddlerOnLap_loop2_y is the toddler's). A teen's
    counts as an adult's. None for a name without one, or a third actor's where the name gives two (_z:
    a2a_soc_talkToHeldChild_shy_z is the held child's)."""
    parts = name.lower().split('_')
    for part in parts[:3]:
        if m := ACTOR.fullmatch(part):
            end = re.fullmatch(r'([xyz])\d*', parts[-1])
            two = bool(m[2] and ACTOR.fullmatch(m[2]))          # the name gives a second Sim (a2p, c2a)
            if end and end[1] == 'z' and two:
                return None
            second = m[2] if end and end[1] == 'y' and two else None
            who = second or m[1]
            return 'a' if who == 't' else who
    return None


def wanted(c: cm.Clip, table: list, names: set[str], rig: rigmod.Rig | None = None) -> bool:
    """A Sim's clip to fix: not one with world targets already (ours, or the game's), unless an arm has no live
    target (Open for Business's bag clips: world targets, but the left hand's only target never weighs, and the game
    held that hand where the clip before put it until the blend ended, 33 cm off)."""
    if names:
        return c.name in names
    if not (actor(c.name) == 'a' and pkg.fnv32('b__pelvis__') in c.tracks):
        return False
    slots = {s for chain in table for _, _, s in chain}
    return 'rootWorld' not in slots or (rig is not None and _armless(rig, c, table))


def fixed(rig: rigmod.Rig, data: bytes, arms: bool, poles: bool, arm_slot: str,
          spikes: bool = True, object_spans: list[tuple[int, int]] = (), spread: bool = True) -> tuple[bytes, str, list[str]]:
    """The clip with its spikes smoothed and the IK channels written, a line on its check and the spike lines."""
    before = cm.read(data)
    c = cm.read(data)
    # where its object's clip was smoothed (object_spans), the arms that hold that object by IK: the converter took
    # their keys from the object's spike (counterfeit_stop's right hand 29 cm off the smoothed crank at frame 41)
    follow = {}
    for k, entries in enumerate(cm.ik_table(data)[:2]):
        if k < len(rig.chains) and any(a != 'x' for _, a, _ in entries):
            follow[rig.chains[k].bones[0]] = list(object_spans)
    stray, first = stray_start(rig, c) if spikes else ({}, [])
    smoothed, notes = despike(rig, c, follow={b: s for b, s in follow.items() if s}) if spikes else ({}, [])
    smoothed, notes = {**stray, **smoothed}, first + notes
    if spread:
        more, lines = spread_turns(rig, c, cm.ik_table(data))
        smoothed.update(more)
        more, wobbled = smooth_wobbles(rig, c, cm.ik_table(data))
        smoothed.update(more)
        lines += wobbled
        notes = [n for n in notes if not n.endswith('and stays (left alone)')] + lines
    table, added = ikfix.fix(rig, c, arms, poles, arm_slot, cm.ik_table(data))
    out = clipwrite.write(data, {**smoothed, **added}, table)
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


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('package')
    ap.add_argument('out')
    ap.add_argument('--clip', nargs='*', default=[])
    ap.add_argument('--no-arms', action='store_true')
    ap.add_argument('--no-poles', action='store_true')
    ap.add_argument('--arm-slot', default='b__ROOT__')
    ap.add_argument('--keep-spikes', action='store_true')
    ap.add_argument('--keep-turns', action='store_true',
                    help='leave the turns that stay (SPREAD) and the wobbles (WOBBLE) as they are')
    a = ap.parse_args(argv[1:])
    if Path(a.out).resolve() == Path(a.package).resolve():
        raise SystemExit('write to another file: the original is read while the copy is written')
    rig = rigmod.read(pkg.game().get(pkg.RIG, AURIG))
    replace, read = {}, []
    for e in pkg.read_index(a.package):
        if e.type != pkg.CLIP:
            continue
        data = pkg.read(e)
        try:
            read.append((e, data, cm.read(data)))
        except Exception as ex:     # a clip the reader does not know is copied as it is
            print(f'{e.instance:016X}: not read ({ex!r}), copied')
    objects = paired_objects({c.name: data for _, data, c in read}) if not a.keep_spikes else set()
    bones = rig_names(a.package) if objects else {}
    spans = {}                  # a2o name (lower case) -> its object's smoothed spans
    for e, data, c in read:
        if c.name in objects and (not a.clip or c.name in a.clip):
            out, notes, spans['a2o_' + c.name[4:].lower()] = fixed_object(data, bones)
            if out is not None:
                replace[(e.type, e.group, e.instance)] = out
                print(f'{c.name}: object clip')
                for note in notes:
                    print(f'    {note}')
    for e, data, c in read:
        if c.name in objects or not wanted(c, cm.ik_table(data), set(a.clip), rig):
            continue
        out, line, notes = fixed(rig, data, not a.no_arms, not a.no_poles, a.arm_slot, not a.keep_spikes,
                                 spans.get(c.name.lower(), ()), not a.keep_turns)
        replace[(e.type, e.group, e.instance)] = out
        print(f'{c.name}: {line}')
        for note in notes:
            print(f'    {note}')
    pkg.copy_package(a.package, a.out, replace)
    print(f'{len(replace)} clips fixed; {a.out}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
