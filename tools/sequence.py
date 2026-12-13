"""Checks engine/sequence.py against a .ts3rec file (version 7): replays the animation requests and the steps the
game recorded for one object and compares, frame by frame and track by track, what the model writes with the game's
pose tree: the nodes, each clip's key, time, step, mirror flag and mask, and every weight, bit for bit.

    python tools/sequence.py <file.ts3rec> <object id, hex> [first simulation frame] [last] [frames to print]
                             [tree=<tree owner, hex>]

The object's pose trees are found by the IK targets that name it; an object no IK target names (the fridge) needs
the owner its trees are recorded under (`tools/timeline.py` lists them).

The controllers that are not clips (routing, reset) are not replicated: the frames they are in count as different
only for what stands around them. Every object's tracks are replayed, with one sync registry, because a request
may wait for a master on another object; the registry is flushed after each run of steps (the game's animation
step of all components)."""
from __future__ import annotations

import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import jazzlog
import timeline
import ts3rec
from engine import clip as clipmod
from engine import pkg
from engine import sequence as sq
from engine import tree
from engine.f32 import F

OWNER_ID_AT = ts3rec.OWNER_ID_AT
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


BIRTH_IDLE = 'a_idle_neutral_loop_1'


def birth_idle() -> sq.Scaled:
    """A Sim's first idle (ts3rec.mark_births): the adult clip, once, at speed 1. The age variant of a child or an
    elder born in a recording before 2026-12-04 is not known."""
    key = (pkg.CLIP, 0, pkg.clip_instance(BIRTH_IDLE))
    c = clipmod.read(pkg.game().get(key[0], key[2]))
    return sq.Scaled(sq.Clip(key, F(F(c.frame_count - 1) * F(c.frame_duration)), 1), 1.0)


def controller(a: ts3rec.Anim):
    if not a.clip:
        if a.birth:
            return birth_idle()
        return sq.Reset() if a.controller_vtable == RESET_VTABLE else Foreign(a.controller_vtable)
    s = a.clip_state
    length, loops = struct.unpack_from('<fI', s, LENGTH_AT)
    clip = sq.Clip(a.clip, length, loops, mirrored=bool(s[MIRRORED_AT]),
                   mask=struct.unpack_from('<I', s, MASK_AT)[0] or None, backwards=bool(s[BACKWARDS_AT]),
                   moves=bool(s[MOVES_AT]))
    return clip if a.speed is None else sq.Scaled(clip, a.speed)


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


def play(tracks: sq.Tracks, a: ts3rec.Anim) -> None:
    """A recorded request: (priority, controller, mode, blend in, blend out, interruptible, sync master, wait,
    hold), the component's 0x93EBB0."""
    if a.kind == 'play':
        f = a.floats()
        tracks.play(a.args[0], a.args[2], controller(a), f[3], f[4], interruptible=bool(a.args[5]),
                    sync=a.args[6] or None, wait=a.args[7] == 1, hold=bool(a.args[8]))
    else:
        tracks.stop(None if a.kind == 'stop_all' else a.args[0])


def replay(rec: ts3rec.Recording, obj: int, tree_owner: int | None = None):
    """Replays every object's recorded requests and steps; yields, for each frame the object's tree was recorded,
    (frame, the model's track nodes {priority: Out}, the recorded tree). The nodes are taken once per frame: writing a
    clip's node takes the seconds it played since (its step)."""
    owner = lambda a: struct.unpack_from('<Q', a.raw, OWNER_ID_AT)[0]
    anims = [a for a in rec.anims if not a.kind.startswith('seq')]
    comps = {a.self: owner(a) for a in anims}
    trees: dict[int, dict] = {}
    for (who, frame), root in timeline.frames(rec).items():
        trees.setdefault(who, {})[frame] = root
    # The object's trees: the owner with the most frames whose clips have IK targets naming it (in a hug the other
    # Sim's clip names it too, in fewer frames).
    names = lambda root: root and any(n.type == tree.CLIP and any(t[0] == obj for chain in n.body['ik'] for t in chain)
                                      for n in root.walk())
    by_frame = trees[tree_owner] if tree_owner is not None else max(
        trees.values(), key=lambda frames: sum(1 for root in frames.values() if names(root)))
    # A request or a step made after frame N closed acts on the tree of frame N + 1.
    events = sorted([(a.qpc, 0, a) for a in anims] + [(s.qpc, 1, s) for s in rec.steps if s.comp in comps],
                    key=lambda e: e[:2])
    sims = {m.object_id for m in ts3rec.manifest(rec) if m.cls.endswith('.Sim')}
    sync = sq.SyncRegistry()
    objects: dict[int, sq.Tracks] = {}
    at = 0
    for frame in sorted(by_frame):
        stepped = False
        while at < len(events) and (-1 if events[at][2].frame is None else events[at][2].frame) < frame:
            e = events[at][2]
            at += 1
            stepping = isinstance(e, ts3rec.Step)
            if stepped and not stepping:
                sync.flush()
            stepped = stepping
            o = comps[e.comp] if stepping else owner(e)
            t = objects.setdefault(o, sq.Tracks(sim=o in sims, sync=sync))
            if stepping:
                t.update(e.dt)
            else:
                play(t, e)
        if stepped:
            sync.flush()
        root = by_frame[frame]
        if root:
            # written in every frame the game writes, so that each clip's step is right
            yield frame, objects.get(obj, sq.Tracks()).nodes(), root


def check(rec: ts3rec.Recording, obj: int, first: int = 0, last: int = 1 << 31, prints: int = 0,
          tree_owner: int | None = None) -> tuple[int, int]:
    """(frames equal, frames different) between `first` and `last`."""
    name, equal, different = timeline.Namer(), 0, 0
    for frame, got, root in replay(rec, obj, tree_owner):
        if not first <= frame <= last:
            continue
        mixer = next((n for n in root.walk() if n.type == tree.MIXER), None)
        want = dict(zip(mixer.priorities, mixer.children)) if mixer else {}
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
    numbers = [int(a) for a in sys.argv[3:] if not a.startswith('tree=')]
    owner = next((int(a[5:], 16) for a in sys.argv[3:] if a.startswith('tree=')), None)
    first, last, prints = (numbers + [0, 1 << 31, 6][len(numbers):])[:3]
    equal, different = check(ts3rec.read(sys.argv[1]), int(sys.argv[2], 16), first, last, prints, owner)
    print('equal', equal, 'different', different)
    return 1 if different else 0


if __name__ == '__main__':
    sys.exit(main())
