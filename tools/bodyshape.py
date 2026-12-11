"""Explains each additive buffer of a .ts3rec file (version 4 or later) with engine/bodyshape.py, without knowing the
Sim's outfit: it searches the outfit parts and body shape weights that give the body bones bit for bit, then fits
the face modifiers' amounts to the remaining bones (least squares, amounts in [-1, 1]).

    python tools/bodyshape.py <file.ts3rec>

Per distinct buffer of each Sim (a recording may store the same one thousands of times): the Sim, the parts found, the shape weights, bones equal from the parts alone, and the face fit's worst
error on the others. A recording with the probe's "outfit" marks is rebuilt from them instead (engine
bodyshape.build) and compared bone by bone. The search only shows that the game's rule explains the buffer; the real outfit and amounts
(SimOutfit.Parts, MorphWeightA..D, Blends) are needed to rebuild it bit for bit.
"""
from __future__ import annotations

import os
import sys

import numpy as np
from scipy.optimize import lsq_linear

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import bodyshape, pkg  # noqa: E402
from engine import rig as rigmod  # noqa: E402

import ts3rec  # noqa: E402

F = np.float32
FACE_COLUMNS = [0, 1, 2, 4, 5, 6, 7, 8, 9, 10]
AGES = {0x02: 'toddler', 0x04: 'child', 0x08: 'teen', 0x10: 'young adult', 0x20: 'adult', 0x40: 'elder'}


def rest_targets(rig: rigmod.Rig, bonds: list, buf: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Bones the part's BONDs hold, and its five positions minus rest there: (bones, (5, len, 3))."""
    hashes = set()
    for b in bonds:
        if b:
            hashes |= set(b)
    bones = np.array([i for i, h in enumerate(rig.hashes) if h in hashes], int)
    p = np.zeros((5, len(bones), 3))
    for s, b in enumerate(bonds):
        for k, i in enumerate(bones):
            if b and rig.hashes[i] in b:
                p[s, k] = b[rig.hashes[i]].pos - rig.pos[i]
    return bones, p


def shape_of(p: np.ndarray, target: np.ndarray) -> tuple[np.ndarray, int]:
    """Shape weights that best give `target` from the part's five deltas (robust: bones another part wins are
    dropped), rounded to 1/256, and how many bones they hit within 2e-6."""
    a = np.stack([(p[s] - p[0]).reshape(-1) for s in range(1, 5)], 1)
    y = (target - p[0]).reshape(-1)
    keep = np.ones(len(target), bool)
    w = np.zeros(4)
    for _ in range(6):
        rows = np.repeat(keep, 3)
        if not rows.any():
            break
        w = np.linalg.lstsq(a[rows], y[rows], rcond=None)[0]
        e = np.abs(a @ w - y).reshape(-1, 3).max(1)
        keep = e < max(1e-4, np.sort(e)[len(e) // 2] * 3)
    w = np.clip(np.round(w * 256) / 256, 0, 1)
    e = np.abs(a @ w - y).reshape(-1, 3).max(1)
    return w, int((e < 2e-6).sum())


def body(lib: bodyshape.Library, casps: list[int], rig: rigmod.Rig, buf: np.ndarray) -> dict:
    """The outfit parts and shape weights that give most body bones bit for bit (greedy)."""
    target = np.nan_to_num(buf[:, 0:3])
    parts = {}
    for c in casps:
        try:
            bonds = lib.part(c)
        except (KeyError, IndexError, ValueError):
            continue
        if not any(bonds):
            continue
        bonds = (bonds + [None] * 5)[:5]
        bones, p = rest_targets(rig, bonds, buf)
        if len(bones):
            parts[c] = (bonds, bones, p)
    best = max(parts, key=lambda c: shape_of(parts[c][2], target[parts[c][1]])[1])
    shape = tuple(float(x) for x in shape_of(parts[best][2], target[parts[best][1]])[0])
    single = {c: bodyshape.slot_deltas(rig, [parts[c][0]], shape) for c in parts}
    useful = [c for c, d in single.items() if np.any(np.all(d == buf[:, 0:3], axis=1) & np.any(d != 0, axis=1))]

    def score(cs):
        return int(np.all(bodyshape.slot_deltas(rig, [parts[c][0] for c in cs], shape) == buf[:, 0:3], axis=1).sum())

    chosen: list[int] = []
    while True:
        base = score(chosen)
        gains = sorted(((score(chosen + [c]), c) for c in useful if c not in chosen), reverse=True)
        if not gains or gains[0][0] <= base:
            break
        chosen.append(gains[0][1])
    slots = bodyshape.slot_deltas(rig, [parts[c][0] for c in chosen], shape)
    rest = [i for i in range(len(rig.names)) if not np.all(slots[i] == buf[i, 0:3])]
    return {'parts': chosen, 'shape': shape, 'slots': slots, 'rest': rest}


def face(lib: bodyshape.Library, rig: rigmod.Rig, buf: np.ndarray, slots: np.ndarray, rest: list[int],
         age_gender: int) -> tuple[float, int]:
    """Worst error of the best face modifier amounts in [-1, 1] on the bones the parts leave, and how many
    modifiers the Sim's age and gender have."""
    mods = []
    for k in lib.lib.by_key:
        if k[0] == bodyshape.FACE:
            try:
                m = lib.modifier(k[1], age_gender)
            except (KeyError, IndexError, ValueError):
                continue
            if m:
                mods.append(m)
    if not rest or not mods:
        return 0.0, len(mods)
    zero = np.zeros_like(slots)
    a = np.array([bodyshape.buffer(rig, zero, [(m, 1.0)])[rest][:, FACE_COLUMNS].reshape(-1) for m in mods],
                 np.float64).T
    y = (np.nan_to_num(buf[rest][:, FACE_COLUMNS]) - np.pad(slots[rest], ((0, 0), (0, 7)))).astype(np.float64)
    sol = lsq_linear(a, y.reshape(-1), bounds=(-1, 1), tol=1e-14)
    return float(np.abs(a @ sol.x - y.reshape(-1)).max()), len(mods)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    rec = ts3rec.read(argv[1])
    lib = bodyshape.Library()
    game = pkg.game()
    casps = [k[1] for k in lib.lib.by_key if k[0] == bodyshape.CASP]
    tied = ts3rec.identify(rec)
    rig_of = {}
    for p in rec.poses:
        if p.rig in rec.rigs:
            rig_of.setdefault(p.obj, rec.rigs[p.rig].key[1])
    users = {}
    for n in rec.nodes:
        if n.additive is not None:
            users.setdefault(n.additive, n.obj)
    outfits = {}
    for _, text in rec.marks:
        if text.startswith('outfit '):
            o = bodyshape.parse_outfit(text)
            outfits[o.object_id] = o
    seen = set()
    for a in rec.additives:
        obj = users.get(a.index)
        if obj not in rig_of:
            continue
        key = (obj, np.nan_to_num(a.local[:, FACE_COLUMNS]).tobytes())
        if key in seen:
            continue
        seen.add(key)
        rig = rigmod.read(game.get(pkg.RIG, rig_of[obj]))
        who = tied[obj].name if obj in tied else f'{obj:X}'
        object_id = tied[obj].object_id if obj in tied else None
        if object_id in outfits:
            made = bodyshape.build(lib, rig, outfits[object_id])
            cols = [0, 1, 2, 4, 5, 6, 7, 8, 9, 10]
            equal = int(np.all(made[:, cols] == a.local[:, cols], axis=1).sum())
            worst = float(np.nan_to_num(np.abs(made[:, cols] - a.local[:, cols])).max())
            print(f'buffer {a.index} ({who}): from the recorded outfit, bones equal {equal} of {len(rig.names)}, '
                  f'worst {worst:.2g}')
            continue
        r = body(lib, casps, rig, a.local)
        print(f'buffer {a.index} ({who}, rig {rig_of[obj]:016X}): parts '
              + ' '.join(f'{c:016X}' for c in r['parts'])
              + f'; shape {[round(x * 256) for x in r["shape"]]}/256; bones equal {len(rig.names) - len(r["rest"])} '
              f'of {len(rig.names)}')
        fits = []
        for age, gender in [(g, s) for g in AGES for s in (bodyshape.MALE, bodyshape.FEMALE)]:
            err, count = face(lib, rig, a.local, r['slots'], r['rest'], age | gender)
            if count:
                fits.append((err, AGES[age] + (' male' if gender == bodyshape.MALE else ' female'), count))
        err, label, count = min(fits)
        print(f'   the other {len(r["rest"])} with face modifiers: best {label}, worst error {err:.2g} over {count} modifiers')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
