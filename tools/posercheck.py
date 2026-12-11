"""engine/poser.py against the game: every traced object update of a recording (format 9) run from the simulation's
TREE records alone, without the recorded pose nodes, and its drawn pose compared with the game's.

    python tools/posercheck.py <file.ts3rec> [differences to print]

Taken from the recording, the game's inputs:
- per update, the TREE record (the two frames' trees, their flags, the interpolation);
- the evaluation context's in half (world matrix, dt, flags byte), the breathing clock, and the breathing phase the
  game draws when the state is 0;
- the scene: other objects' slots and the look-at targets (as tools/compare.py takes them);
- the body shape, as tools/compare.py builds or takes it;
- an object's states and cached frames from before the recording, and when the game emptied an object's cache.

Compared: the local pose the update draws (the root of its last evaluated tree), the bone matrices handed to the
renderer, and the context states the update leaves.
"""
from __future__ import annotations

import os
import struct
import sys
from collections import Counter, defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import lookat, pose, poser, slots, tree  # noqa: E402
from engine.f32 import F  # noqa: E402

import blend as blendtool  # noqa: E402
import compare  # noqa: E402
import lookat as lookattool  # noqa: E402
import trees  # noqa: E402
import ts3rec  # noqa: E402
from frameblend import trees_of  # noqa: E402

VT_FRAME_BLEND, VT_CACHED, VT_ADDITIVE, VT_BREATHING = 0xFC21F8, 0xFC2554, 0xFC2174, 0xFC2950
FLOATS = (poser.IK_WEIGHT, poser.HEADING_ANGLE, poser.SIDE_ANGLE, poser.BREATH_PHASE)
LOOK_AT, OUT = 0x60, 0x80


def flags(record: bytes) -> int:
    return struct.unpack_from('<I', record, 4)[0] if len(record) >= 8 else 0


def states(ctx: bytes, out: bool) -> poser.States:
    """The context states as an update starts (out False: the in half) or leaves them (out True)."""
    shift = OUT if out else 0
    f = np.frombuffer(ctx, '<f4')
    return poser.States({at: F(f[(at + shift) // 4]) for at in FLOATS}, lookattool.state(ctx, LOOK_AT + shift))


class Check:
    def __init__(self, rec: ts3rec.Recording) -> None:
        self.rec = rec
        self.engine = compare.Engine(rec)       # the scene lookups and the body shapes
        self.assets = poser.Assets()
        self.posers: dict[int, poser.Poser] = {}
        self.counts: Counter = Counter()
        self.shown: list[str] = []
        self.prints = 5
        self.worst_pose = self.worst_matrix = (0.0, '', 0)

    def aim(self, update: int):
        """The look-at target as tools/compare.py resolves it."""
        def find(object_id: int, slot: int) -> lookat.Aim | None:
            e = self.engine
            t = e.aims.get((update, object_id, slot))
            drawn = e.drawn_before(object_id, update)
            if drawn is not None and (slot != -1 or t is not None):
                scene = slots.Scene()
                scene.drawn(object_id, drawn.world, drawn.matrices)
                world, slot_matrix = scene.resolve(object_id, max(slot, 0))
                return lookat.Aim(t.world if t is not None else world, slot_matrix if slot != -1 else None,
                                  t.box if t is not None else None)
            if t is None or (slot != -1 and not t.has_slot):
                raise poser.Unsupported(f'look-at target {object_id} slot {slot} not recorded')
            return lookat.Aim(t.world, t.slot_matrix if slot != -1 else None, t.box) if t.comp else None
        return find

    def body_shape(self, obj: int, rig, evaluated: list[list[ts3rec.Node]]) -> np.ndarray | None:
        shape = self.engine.body_shape(obj, rig)
        if shape is not None:
            return shape
        node = next((n for nodes in evaluated for n in nodes if n.vtable == VT_ADDITIVE and n.additive is not None),
                    None)
        if node is None:
            return None
        self.counts['additive buffers taken from the game'] += 1
        return self.engine.buffers[node.additive].local

    def run(self) -> None:
        per: dict[tuple[int, int], list[list[ts3rec.Node]]] = defaultdict(list)
        for update, records in trees.by_update(self.rec).items():
            for nodes in trees_of(records):
                per[(nodes[0].obj, update)].append(nodes)
        poses = {(p.obj, p.update): p for p in self.rec.poses if p.update is not None}
        for t in sorted(self.rec.trees, key=lambda t: (t.update, t.qpc)):
            evaluated = per.get((t.obj, t.update))
            if not evaluated or t.obj not in self.engine.rig_of or not len(evaluated[0][0].local):
                continue
            self.one(t, evaluated, poses.get((t.obj, t.update)))

    def one(self, t: ts3rec.Tree, evaluated: list[list[ts3rec.Node]], drawn: ts3rec.Pose | None) -> None:
        rig = self.engine.rig(t.obj)
        first = evaluated[0][0]
        p = self.posers.get(t.obj)
        if p is None:
            p = self.posers[t.obj] = poser.Poser(self.assets, rig, self.engine.own(t.obj), None,
                                                 states(first.ctx_before, False))
        if p.body_shape is None:        # an update of cached frames only shows none
            p.body_shape = self.body_shape(t.obj, rig, evaluated)
        before = np.frombuffer(first.ctx_before, '<f4')
        nodes = [n for e in evaluated for n in e]
        breathing = next((n for n in nodes if n.vtable == VT_BREATHING), None)
        ctx = poser.Context(before[0:16], F(before[0x50 // 4]), first.ctx_before[0x54],
                            clock=breathing.clock if breathing else None,
                            resolve=self.engine.resolver(t.update), aim=self.aim(t.update),
                            phase=F(np.frombuffer(breathing.ctx, '<f4')[(poser.BREATH_PHASE + OUT) // 4])
                            if breathing else None)
        frames = poser.Frames(t.sim_frame, tree.read(t.cur), flags(t.cur), tree.read(t.prev), flags(t.prev), t.interp)
        self.cache_from_game(p, ctx, frames, evaluated)
        try:
            local = p.update(ctx, frames)
        except NotImplementedError as e:
            self.counts[f'not reproduced: {e}'] += 1
            # The game's pose and states go on.
            p.incoming = states(evaluated[-1][0].ctx, True)
            return
        self.counts['updates'] += 1
        game = evaluated[-1][0].local
        d = compare.difference(local[:, compare.COLUMNS], game[:, compare.COLUMNS])
        self.worst_pose = max(self.worst_pose, (float(d.max()), rig.names[int(d.argmax())], t.update))
        if d.max() > 0 and len(self.shown) < self.prints:
            self.shown.append(f'update {t.update} object {t.obj:X}: pose differs by {d.max():.2e} at '
                              f'{rig.names[int(d.argmax())]}')
        if drawn is not None:
            defined = ~np.isnan(game[:, compare.COLUMNS]).any(axis=1)
            dm = compare.difference(pose.matrices(rig, local)[defined], drawn.matrices[defined])
            b = int(np.nonzero(defined)[0][dm.argmax()])
            self.worst_matrix = max(self.worst_matrix, (float(dm.max()), rig.names[b], t.update))
        if p.evaluated:     # the states this update left (an object's context keeps others, e.g. 1 at +0x110)
            left = states(evaluated[-1][0].ctx, True)
            for at, value in p.incoming.floats.items():
                self.counts['states compared'] += 1
                if value.view('<u4') != left.float(at).view('<u4'):
                    self.counts[f'state {at:#x} differs'] += 1
            if p.incoming.look is not None:
                self.counts['states compared'] += 1
                if lookattool.flat(p.incoming.look).tobytes() != lookattool.flat(left.look).tobytes():
                    self.counts['look-at state differs'] += 1

    def cache_from_game(self, p: poser.Poser, ctx: poser.Context, frames: poser.Frames,
                        evaluated: list[list[ts3rec.Node]]) -> None:
        """Which frames the game found in its cache is known from the trees it evaluated: frames cached before the
        recording are put in the poser's cache, and an emptied cache is told (ctx.dirty)."""
        blend = not (frames.newer_flags & poser.ALONE or frames.interp < 0 or frames.older is None)
        cached = (frames.older_flags | frames.newer_flags if blend else frames.newer_flags) & poser.CACHED
        if not cached:
            return
        lookups = [frames.frame - 1, frames.frame] if blend else [frames.frame]
        game_misses = sum(1 for nodes in evaluated if nodes[0].vtable not in (VT_FRAME_BLEND, VT_CACHED))

        def misses(cache: poser.Cache) -> list[int]:
            trial = poser.Cache()
            trial.places = list(cache.places)
            out = []
            for f in lookups:
                if trial.find(f) is None:
                    out.append(f)
                    trial.keep(f, np.zeros(0))
            return out
        mine = misses(p.cache)
        if len(mine) < game_misses:
            ctx.dirty = True
            self.counts['caches the game emptied'] += 1
            return
        for f in mine[:len(mine) - game_misses]:        # found by the game: kept before the recording
            last = evaluated[-1]
            if blend:
                k = blendtool.children(last, 0)[lookups.index(f)]
                local = last[k].local
            else:
                local = last[0].local
            p.cache.keep(f, np.asarray(local, np.float32))
            self.counts['cached frames from before the recording'] += 1


def main(argv: list[str]) -> int:
    rec = ts3rec.read(argv[1])
    if any(n.ctx_before == b'' for n in rec.nodes) or not rec.trees:
        print('no evaluation context or no TREE records: nothing to check')
        return 0
    check = Check(rec)
    check.prints = int(argv[2]) if len(argv) > 2 else 5
    check.run()
    for line in check.shown:
        print(line)
    print(f'drawn pose worst {check.worst_pose[0]:.2e} ({check.worst_pose[1]}, update {check.worst_pose[2]}); bone '
          f'matrices worst {check.worst_matrix[0]:.2e} ({check.worst_matrix[1]}, update {check.worst_matrix[2]})')
    for k, n in sorted(check.counts.items()):
        print(f'  {k}: {n}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
