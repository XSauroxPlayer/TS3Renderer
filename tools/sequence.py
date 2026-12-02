"""Checks engine/sequence.py against a .ts3rec file (version 7): replays the animation requests and the steps the
game recorded for one object and compares, frame by frame and track by track, what the model writes with the game's
pose tree: the nodes, each clip's key, time, step, mirror flag and mask, and every weight, bit for bit.

    python tools/sequence.py <file.ts3rec> <object id, hex> [first simulation frame] [last] [frames to print]

The controllers that are not clips (routing, reset) are not replicated: the frames they are in count as different
only for what stands around them."""
from __future__ import annotations

import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import jazzlog
import timeline
import ts3rec
from engine import sequence as sq
from engine import tree
from engine.f32 import F

OWNER_ID_AT = 0x38      # in the raw request: the id of the object the component belongs to
# In the clip controller's state (0x30 bytes from +0x5D0): mask, duration and loops, then the flag bytes.
MASK_AT, LENGTH_AT, MIRRORED_AT, MOVES_AT, BACKWARDS_AT = 4, 0x18, 0x29, 0x2B, 0x2D
KINDS = {tree.BLEND: 'blend', tree.LEAVING: 'leaving', tree.RESET: 'reset'}
RESET_VTABLE = 0xFC35B0  # the controller of a Jazz Stop node


class Foreign:
    """A controller the model does not replicate: it only keeps its place in the track."""

    def __init__(self, vtable: int):
        self.kind = f'{vtable:X}'

    def update(self, dt) -> None:
        pass

    def remaining(self):
        return sq.ZERO

    left = remaining

    def node(self) -> sq.Out:
        return sq.Out(self.kind)


def controller(a: ts3rec.Anim):
    if not a.clip:
        return sq.Reset() if a.controller_vtable == RESET_VTABLE else Foreign(a.controller_vtable)
    s = a.clip_state
    length, loops = struct.unpack_from('<fI', s, LENGTH_AT)
    return sq.Clip(a.clip, length, loops, mirrored=bool(s[MIRRORED_AT]),
                   mask=struct.unpack_from('<I', s, MASK_AT)[0] or None, backwards=bool(s[BACKWARDS_AT]),
                   moves=bool(s[MOVES_AT]))


def bits(x) -> bytes:
    return F(x).tobytes()


def same(o: sq.Out, n) -> bool:
    if n.type == tree.CLIP:
        b = n.body
        return o.kind == 'clip' and struct.pack('<IIQ', *o.key) == b['key'] and bits(o.time) == bits(b['time']) \
            and bits(o.step) == bits(b['step']) and o.mirrored == bool(b['flags'] & tree.MIRRORED) \
            and (o.mask is None) == (b['key2'] is None) and bits(o.weight) == bits(n.weight)
    if n.type not in KINDS:
        return o.kind not in ('clip', *KINDS.values())
    return o.kind == KINDS[n.type] and bits(o.weight) == bits(n.weight) and len(o.children) == len(n.children) \
        and all(same(a, b) for a, b in zip(o.children, n.children))


def show(o: sq.Out, name) -> str:
    w = f' *{float(o.weight):.4f}' if o.weight != 1 else ''
    if o.kind == 'clip':
        return f'{name(struct.pack("<IIQ", *o.key))} @{float(o.time):.4f}{w}'
    return f'{o.kind}{w} (' + ', '.join(show(c, name) for c in o.children) + ')'


def check(rec: ts3rec.Recording, obj: int, first: int = 0, last: int = 1 << 31, prints: int = 0) -> tuple[int, int]:
    """(frames equal, frames different) between `first` and `last`."""
    mine = [a for a in rec.anims if not a.kind.startswith('seq')
            and struct.unpack_from('<Q', a.raw, OWNER_ID_AT)[0] == obj]
    comps = {a.self for a in mine}
    trees: dict[int, dict] = {}
    for (who, frame), root in timeline.frames(rec).items():
        trees.setdefault(who, {})[frame] = root
    by_frame = next(frames for frames in trees.values() for root in frames.values() if root for n in root.walk()
                    if n.type == tree.CLIP and any(t[0] == obj for chain in n.body['ik'] for t in chain))
    # A request or a step made after frame N closed acts on the tree of frame N + 1.
    events = sorted([(a.qpc, 0, a) for a in mine] + [(s.qpc, 1, s) for s in rec.steps if s.comp in comps],
                    key=lambda e: e[:2])
    tracks, name, at, equal, different = sq.Tracks(), timeline.Namer(), 0, 0, 0
    for frame in sorted(by_frame):
        while at < len(events) and (-1 if events[at][2].frame is None else events[at][2].frame) < frame:
            e = events[at][2]
            at += 1
            if isinstance(e, ts3rec.Step):
                tracks.update(e.dt)
            elif e.kind == 'play':
                f = e.floats()
                tracks.play(e.args[0], e.args[2], controller(e), f[3], f[4], hold=bool(e.args[8]), sync=e.args[6],
                            wait=e.args[7] == 1)
            else:
                tracks.stop(None if e.kind == 'stop_all' else e.args[0])
        root = by_frame[frame]
        if not first <= frame <= last or not root:
            continue
        mixer = next((n for n in root.walk() if n.type == tree.MIXER), None)
        want = dict(zip(mixer.priorities, mixer.children)) if mixer else {}
        got = tracks.nodes()
        if set(got) == set(want) and all(same(got[p], want[p]) for p in got):
            equal += 1
            continue
        different += 1
        if different <= prints:
            print(frame, 'model', {p: show(o, name) for p, o in got.items()})
            print(frame, 'game ', {p: jazzlog.line(n, name, True) for p, n in want.items()})
    return equal, different


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    numbers = [int(a) for a in sys.argv[3:]]
    first, last, prints = (numbers + [0, 1 << 31, 6][len(numbers):])[:3]
    equal, different = check(ts3rec.read(sys.argv[1]), int(sys.argv[2], 16), first, last, prints)
    print('equal', equal, 'different', different)
    return 1 if different else 0


if __name__ == '__main__':
    sys.exit(main())
