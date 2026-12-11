"""Engine against game on whole pose trees: every traced update of a version 4 recording, run through the engine
from the leaves up and compared with what the game computed.

    python tools/compare.py <file.ts3rec>

Each tree is evaluated bottom-up with the engine alone: a node takes the engine's output of its children, not the
recorded one, so a difference anywhere reaches the root.

What the engine takes from the recording is the game's own input:
- the tree's shape, the clip key and time of the clip nodes and the node weights (engine/sequence.py makes them, see
  tools/sequence.py, except for clips started before the recording);
- routing: an object's world matrix, the heading's wish angle, the IK node's wish weight, the context's dt;
- the look-at target the script chose, with its bounding box;
- the additive buffer, only in a recording without the probe's "outfit" marks (else engine/bodyshape.py builds it);
- an object's first look-at, IK weight and heading state, and cached frames from before the recording;
- the world and slot matrices of an object never drawn posed in the recording.

Everything else is the engine's:
- the reset node gives the rig's rest pose;
- a cached frame (B3F291F8) is the engine's own pose of that simulation frame, computed when its tree first came;
- the look-at state, the IK weight and the heading angle carry from update to update (docs/albero-pose.md);
- the IK target table comes from the clip nodes' records up (engine/iktargets.py);
- a target or look-at slot on another object comes from that object's last drawn pose (engine/slots.py).

Compared: every node's local pose, and at the root of an update's last tree the bone matrices the game handed to the
renderer. A difference of 0 means equal to the bit.
"""
from __future__ import annotations

import bisect
import os
import struct
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import blend, bodyshape, heading, ik, lookat, mixer, pets, pkg, pose, slots  # noqa: E402
from engine import clip as clipmod  # noqa: E402
from engine import rig as rigmod  # noqa: E402
from engine.f32 import F  # noqa: E402

import blend as blendtool  # noqa: E402
import ik as iktool  # noqa: E402
import iktargets as iktable  # noqa: E402
import lookat as lookattool  # noqa: E402
import mixer as mixertool  # noqa: E402
import trees  # noqa: E402
import ts3rec  # noqa: E402
from frameblend import trees_of  # noqa: E402

VT_ADDITIVE, VT_FRAME_BLEND, VT_CACHED = 0xFC2174, 0xFC21F8, 0xFC2554
VT_PET_PASS = 0xFC2848     # 0B1DC7DC, in a pet's tree above its IK: passes its child's pose (every recorded node)
VT_ROOT_BIND = 0xFC29A8    # 0BFF764E, below it: engine/pets.py root_bind
VT_BREATHING = 0xFC2950    # 0BB6D0A5, a pet's breathing: engine/pets.py breathing
VT_HEADING = 0xFC2678
IK_WEIGHT, HEADING_ANGLE, SIDE_ANGLE, BREATH_PHASE = 0x90, 0x9C, 0xA0, 0xD0   # context states: read there, left 0x80 on
VT_BLEND, VT_OUTGOING, VT_RESET = blendtool.VT_BLEND, blendtool.VT_OUTGOING, blendtool.VT_RESET
VT_IK_SINGLE, VT_IK_LIMBS = iktool.VT_IK_SINGLE, iktool.VT_IK_LIMBS
VT_LOOKAT, VT_MIXER = lookattool.VT_LOOKAT, mixertool.VT_MIXER
COLUMNS = blendtool.COLUMNS
RECORDED = 'from the recording'


def difference(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Per bone, the largest absolute difference; a NaN on one side alone counts as infinite."""
    d = np.abs(a.astype(float) - b.astype(float))
    d[np.isnan(a) & np.isnan(b)] = 0
    d[np.isnan(d)] = np.inf
    return d.reshape(len(d), -1).max(axis=1)


class Engine:
    def __init__(self, rec: ts3rec.Recording) -> None:
        self.rec = rec
        self.lib = pkg.game()
        self.masks = blendtool.Masks()
        self.rig_of = {p.obj: rec.rigs[p.rig].key[1] for p in rec.poses if p.rig in rec.rigs}
        self.rigs: dict[int, rigmod.Rig] = {}
        self.clips: dict[int, clipmod.Clip | None] = {}
        self.buffers = {a.index: a for a in rec.additives}
        # A Sim's body shape: built from the outfit the probe recorded (format with "outfit" marks), else the game's.
        self.outfits = {o.object_id: o for o in (bodyshape.parse_outfit(text) for _, text in rec.marks
                                                 if text.startswith('outfit '))}
        self.object_ids = {obj: m.object_id for obj, m in ts3rec.identify(rec).items()}
        self.shapes: dict[int, np.ndarray] = {}
        self.shape_library: bodyshape.Library | None = None
        self.game_buffers = 0
        self.undefined = self.undefined_at_root = 0
        self.species: dict[int, tuple] | None = None
        self.aims = {(t.update, t.object_id, t.slot): t for t in rec.targets}
        self.tables = iktable.Check(rec)
        self.tables.prints = 0
        self.native = {m.object_id: obj for obj, m in ts3rec.identify(rec).items()}
        self.drawn: dict[int, tuple[list[int], list[ts3rec.Pose]]] = {}
        for p in sorted(rec.poses, key=lambda p: p.qpc):
            qpcs, poses = self.drawn.setdefault(p.obj, ([], []))
            qpcs.append(p.qpc)
            poses.append(p)
        self.start: dict[int, int] = {}
        for n in rec.nodes:
            self.start[n.update] = min(self.start.get(n.update, n.qpc), n.qpc)
        self.recorded_slots = 0
        self.sim_frame = {(t.obj, t.update): t.sim_frame for t in rec.trees}
        self.frames: dict[tuple[int, int], np.ndarray] = {}     # (object, simulation frame) -> the engine's pose
        self.alone: dict[tuple[int, int], list[int]] = {}       # (object, update) -> entry order of its lone trees
        for n in sorted(rec.nodes, key=lambda n: n.enter):
            if n.depth == 0 and n.vtable != VT_FRAME_BLEND:
                self.alone.setdefault((n.obj, n.update), []).append(n.enter)
        self.cached_before = 0
        self.engine_aims = 0
        self.chain: dict[tuple[int, int], tuple[int, F, F]] = {}     # (object, offset) -> (update, in, last out)
        self.chain_differs: dict[int, int] = {}
        self.root_deltas: dict[int, np.ndarray] = {}    # id of a heading node (the recording keeps it) -> its delta
        self.previous_update: dict[tuple[int, int], int] = {}
        updates: dict[int, list[int]] = {}
        for n in rec.nodes:
            if n.vtable not in (VT_FRAME_BLEND, VT_CACHED):     # an update of cached frames only keeps the context
                updates.setdefault(n.obj, []).append(n.update)
        for obj, us in updates.items():
            us = sorted(set(us))
            self.previous_update.update({(obj, b): a for a, b in zip(us, us[1:])})
        self.looks: dict[int, tuple[int, lookat.State, lookat.State]] = {}  # object -> (update, state in, last out)
        self.count: dict[str, int] = {}
        self.worst: dict[str, tuple[float, str, int]] = {}

    def body_shape(self, obj: int, rig: rigmod.Rig) -> np.ndarray | None:
        """The Sim's additive buffer from its recorded outfit (engine/bodyshape.py), or None without one."""
        if obj not in self.shapes:
            outfit = self.outfits.get(self.object_ids.get(obj))
            if outfit is None:
                return None
            if self.shape_library is None:
                self.shape_library = bodyshape.Library()
            self.shapes[obj] = bodyshape.build(self.shape_library, rig, outfit)
        return self.shapes[obj]

    def breath_tuning(self, flags: int) -> tuple | None:
        if self.species is None:
            self.species = {}
            for path in reversed(pkg.game_packages()):       # a later pack's entry is not wanted over Pets'
                for e in pkg.read_index(path):
                    if e.type == pets.SPECIES_DEFINITIONS and e.group == 0x48000000:
                        self.species.update(pets.species_breathing(pkg.read(e)))
        return self.species.get(flags)

    def rig(self, obj: int) -> rigmod.Rig:
        key = self.rig_of[obj]
        if key not in self.rigs:
            self.rigs[key] = rigmod.read(self.lib.get(pkg.RIG, key))
        return self.rigs[key]

    def own(self, obj: int) -> int:
        raw = self.rec.objs.get(obj)
        return ts3rec.object_id(raw) if raw else 0

    def drawn_before(self, object_id: int, update: int) -> ts3rec.Pose | None:
        """The object's last drawn pose before the update started, or None."""
        obj = self.native.get(object_id)
        if obj not in self.drawn:
            return None
        qpcs, poses = self.drawn[obj]
        at = bisect.bisect_left(qpcs, self.start[update]) - 1
        return poses[at] if at >= 0 else None

    def resolver(self, update: int):
        """engine.ik's lookup of another object's slot: the engine's scene of the objects as last drawn before this
        update (engine/slots.py); for an object the recording never draws posed, what the game answered."""
        def resolve(object_id: int, slot: int):
            drawn = self.drawn_before(object_id, update)
            if drawn is not None:
                scene = slots.Scene()
                scene.drawn(object_id, drawn.world, drawn.matrices)
                return scene.resolve(object_id, slot)
            t = self.aims.get((update, object_id, slot))
            if t is None or (t.comp and not t.has_slot):
                raise SystemExit(f'update {update}: IK target {object_id:X} slot {slot} neither drawn nor recorded')
            self.recorded_slots += 1
            return (t.world, t.slot_matrix) if t.comp else None
        return resolve

    def clip(self, node: ts3rec.Node) -> clipmod.Clip | None:
        instance, = struct.unpack_from('<Q', trees.clip_key(node))
        if instance not in self.clips:
            data = self.lib.get(pkg.CLIP, instance)
            self.clips[instance] = clipmod.read(data) if data else None
        return self.clips[instance]

    def compute(self, nodes: list[ts3rec.Node], i: int, kids: list[np.ndarray]) -> tuple[str, np.ndarray]:
        """(what was done, local pose) of node i from its children's poses."""
        node, rig = nodes[i], self.rig(nodes[i].obj)
        vt, below = node.vtable, blendtool.children(nodes, i)
        if vt == trees.VT_CLIP:
            clip = self.clip(node)
            # Morph curves (kind 7) drive no bone: a clip whose only undecoded curves are those is sampled.
            if clip is not None and all(kind == clipmod.MORPH for _, kind, _ in clip.skipped):
                return 'clip', pose.sample(rig, clip, trees.clip_time(node), mirrored=bool(node.raw[trees.CLIP_FLAGS]))
        elif vt == VT_MIXER and kids:
            bones = len(node.local)
            return 'mixer', mixer.evaluate(rig, [(local, mixertool.layer_weight(nodes[k]), self.masks.of(nodes, k, bones))
                                                 for local, k in zip(kids, below)])
        elif vt == VT_BLEND and len(kids) == 2:
            # The bones the node does not write keep the buffer's old content: NaN here. The mixer above never takes
            # them (measured: every root equal without that content).
            out, _ = blend.evaluate(rig, kids[0], kids[1], blendtool.child_weight(nodes[below[1]]),
                                    self.masks.of(nodes, i, len(node.local)))
            return 'blend of two', out
        elif vt in (VT_BLEND, VT_OUTGOING, VT_PET_PASS) and len(kids) == 1:
            return 'pass-through', kids[0]
        elif vt == VT_HEADING and len(kids) == 1:
            before = np.frombuffer(node.ctx_before, '<f4')
            previous, side_previous = self.chained(node, HEADING_ANGLE), self.chained(node, SIDE_ANGLE)
            active = bool(node.ctx_before[0x54] & heading.ACTIVE)
            try:
                r = heading.evaluate(rig, kids[0], struct.unpack_from('<I', node.raw, 0x50)[0],
                                     struct.unpack_from('<f', node.raw, 0x38)[0], previous, before[0x50 // 4], active,
                                     struct.unpack_from('<f', node.raw, 0x3C)[0], side_previous, node.raw[0x54] != 0)
            except NotImplementedError:
                # A mode not modelled: the game's output, and the angles and root delta the game left go on.
                after = np.frombuffer(node.ctx, '<f4')
                self.leave(node, HEADING_ANGLE, previous, F(after[(HEADING_ANGLE + 0x80) // 4]))
                self.leave(node, SIDE_ANGLE, side_previous, F(after[(SIDE_ANGLE + 0x80) // 4]))
                self.root_deltas[id(node)] = np.frombuffer(node.pose_tail, '<f4', 8)
                return RECORDED, node.local
            self.leave(node, HEADING_ANGLE, previous, r.angle if r.angle is not None else previous)
            # Only the pets' modes write the side angle; the out half of the context starts at 0.
            self.leave(node, SIDE_ANGLE, side_previous, r.side if r.side is not None else
                       side_previous if r.angle is None else F(0.0))
            if r.root is not None:
                self.root_deltas[id(node)] = r.root
            return 'heading', r.local
        elif vt == VT_ADDITIVE and len(kids) == 1 and (node.obj in self.shapes or node.additive in self.buffers):
            deltas = self.body_shape(node.obj, rig)
            if deltas is None:
                self.game_buffers += 1
                deltas = self.buffers[node.additive].local
            return 'additive', pose.add_deltas(kids[0], deltas)
        elif vt in (VT_IK_SINGLE, VT_IK_LIMBS) and len(kids) == 1:
            reqs = self.tables.table(nodes, below[0])
            before = np.frombuffer(node.ctx_before, '<f4')
            previous = self.chained(node, IK_WEIGHT)
            weight = ik.smooth(struct.unpack_from('<f', node.raw, 0x24)[0], previous, before[0x50 // 4])
            self.leave(node, IK_WEIGHT, previous, weight)
            return ('IK root' if vt == VT_IK_SINGLE else 'IK limbs',
                    ik.evaluate(rig, kids[0], reqs, self.own(node.obj), vt == VT_IK_SINGLE,
                                self.resolver(node.update), before[0:16], weight if node.raw[0x28] else None,
                                before[0x114 // 4]))
        elif vt == VT_LOOKAT and len(kids) == 1:
            *offset, object_id, slot = lookattool.BODY.unpack_from(node.raw, 0x30)
            aim = None
            if object_id:
                t = self.aims.get((node.update, object_id, slot))
                drawn = self.drawn_before(object_id, node.update)
                if drawn is not None and (slot != -1 or t is not None):
                    # The object's world is where routing has it now (the game's input); the slot is the engine's.
                    scene = slots.Scene()
                    scene.drawn(object_id, drawn.world, drawn.matrices)
                    world, slot_matrix = scene.resolve(object_id, max(slot, 0))
                    aim = lookat.Aim(t.world if t is not None else world, slot_matrix if slot != -1 else None,
                                     t.box if t is not None else None)
                    self.engine_aims += slot != -1
                else:
                    if t is None or (slot != -1 and not t.has_slot):
                        raise SystemExit(f'update {node.update}: look-at target {object_id} slot {slot} not recorded')
                    if t.comp:
                        aim = lookat.Aim(t.world, t.slot_matrix if slot != -1 else None, t.box)
            before = np.frombuffer(node.ctx_before, '<f4')
            start = self.look_state(node)
            try:
                out, after = lookat.evaluate(rig, kids[0], before[0:16], start, before[0x14], aim, offset)
            except NotImplementedError:
                # Not modelled: the game's output, and the state the game left goes on.
                self.looks[node.obj] = (node.update, start, lookattool.state(node.ctx, 0xE0))
                return RECORDED, node.local
            self.looks[node.obj] = (node.update, start, after)
            return 'look-at', out
        elif vt == VT_ROOT_BIND and len(kids) == 1:
            delta = self.root_delta(nodes, i)
            return 'root bind', pets.root_bind(rig, kids[0], delta, bool(node.ctx_before[0x54] & 2))
        elif vt == VT_BREATHING and len(kids) == 1 and node.clock is not None:
            flags = struct.unpack_from('<I', node.raw, 0x34)[0]
            previous = self.chained(node, BREATH_PHASE)
            if previous == 0:       # the game draws a random phase: take the one it left
                previous = F(np.frombuffer(node.ctx, '<f4')[(BREATH_PHASE + 0x80) // 4])
            self.leave(node, BREATH_PHASE, previous, previous)
            if flags & 0xCF00 == 0x100 or not node.ctx_before[0x54] & 2:
                return 'breathing', kids[0]
            return 'breathing', pets.breathing(rig, kids[0], node.clock, previous,
                                               struct.unpack_from('<f', node.raw, 0x30)[0],
                                               self.breath_tuning(flags))
        elif vt == VT_RESET:
            return 'reset', pose.rest(rig)      # FUN_005744a0: the rig's rest pose (and a mask of 0 everywhere)
        elif vt == VT_FRAME_BLEND and len(kids) == 2:
            return 'frame blend', blend.frame_blend(kids[0], kids[1], blendtool.child_weight(nodes[below[1]]))
        elif vt == VT_CACHED and nodes[0].vtable == VT_FRAME_BLEND and node.depth == 1:
            pose_ = self.frames.get((node.obj, self.frame(nodes, i)))
            if pose_ is not None:
                return 'cached frame', pose_
            self.cached_before += 1
        return RECORDED, node.local

    def root_delta(self, nodes: list[ts3rec.Node], i: int) -> np.ndarray:
        """The root delta at the end of the pose that node i reads: what a pets' heading below it wrote, else none
        (measured on the cat and dog: identity in every tree without a heading)."""
        for j in range(i + 1, len(nodes)):
            if nodes[j].depth <= nodes[i].depth:
                break
            if id(nodes[j]) in self.root_deltas:
                return self.root_deltas[id(nodes[j])]
        return heading.NO_ROOT_MOVE

    def chained(self, node: ts3rec.Node, at: int) -> F:
        """A float of the context state an update starts from (read at `at`, left at `at` + 0x80): what the last
        node of the object's previous update left, the engine's own, or 0 if that update had no such node; the
        recorded one for the object's first."""
        seen = self.chain.get((node.obj, at))
        if seen is None:
            return F(np.frombuffer(node.ctx_before, '<f4')[at // 4])
        update, start, last = seen
        if update == node.update:
            return start
        return last if self.carried(node, update) else F(0.0)

    def carried(self, node: ts3rec.Node, update: int) -> bool:
        """Whether a state left in `update` reaches this node's update. The context's out half starts at 0 in each
        update that evaluates a tree: a node absent from the object's previous such update left nothing (an update
        of cached frames only keeps the context as it was). Measured on IK, heading and look-at states."""
        return update == self.previous_update.get((node.obj, node.update))

    def leave(self, node: ts3rec.Node, at: int, start: F, value: F) -> None:
        self.chain[(node.obj, at)] = (node.update, start, value)
        if F(value).view('<u4') != np.frombuffer(node.ctx, '<u4')[(at + 0x80) // 4]:
            self.chain_differs[at] = self.chain_differs.get(at, 0) + 1

    def look_state(self, node: ts3rec.Node) -> lookat.State:
        """The look-at state an update starts from: what the object's last look-at of its previous update left
        (every look-at of an update reads the same; measured on 7247 evaluations), the engine's own; the recorded
        one for the object's first."""
        seen = self.looks.get(node.obj)
        if seen is None:
            return lookattool.state(node.ctx_before, 0x60)
        update, start, after = seen
        if update == node.update:
            return start
        if self.carried(node, update):
            return after
        return lookat.State((F(0.0),) * 3, *(F(0.0),) * 5)

    def frame(self, nodes: list[ts3rec.Node], i: int) -> int:
        """The simulation frame a frame tree stands for: an update of simulation frame F first evaluates alone the
        trees of the frames that came since the last update (F, or F - 1 and F), then the frame blend of F - 1
        (child 0) and F (child 1)."""
        key = (nodes[0].obj, nodes[0].update)
        f = self.sim_frame[key]
        if nodes[0].vtable != VT_FRAME_BLEND:
            alone = self.alone[key]
            return f - (len(alone) - 1) + alone.index(nodes[0].enter)
        return f - 1 + blendtool.children(nodes, 0).index(i)

    def evaluate(self, nodes: list[ts3rec.Node], i: int = 0) -> np.ndarray:
        node = nodes[i]
        kids = [self.evaluate(nodes, k) for k in blendtool.children(nodes, i)]
        what, out = self.compute(nodes, i, kids)
        out = np.asarray(out, np.float32)
        if (i == 0 or node.depth == 1 and nodes[0].vtable == VT_FRAME_BLEND) and node.vtable != VT_FRAME_BLEND \
                and (node.obj, node.update) in self.sim_frame:
            self.frames[(node.obj, self.frame(nodes, i))] = out       # a frame sent again replaces the old one
        label = f'{node.vtable:X} {trees.NODE_NAMES.get(trees.NODE_TYPES.get(node.vtable), "")}: {what}'
        self.count[label] = self.count.get(label, 0) + 1
        if what != RECORDED and len(node.local):
            # A bone the engine leaves NaN is one nothing below defines (the old content of a blend's buffer, passed
            # up by the nodes that copy it); it is counted, not compared. The root must have none.
            rows = ~np.isnan(out[:, COLUMNS]).any(axis=1)
            self.undefined += int((~rows).sum())
            self.undefined_at_root += int((~rows).sum()) if i == 0 else 0
            d = np.zeros(len(out))
            d[rows] = difference(out[rows][:, COLUMNS], node.local[rows][:, COLUMNS])
            b = int(d.argmax())
            self.worst[label] = max(self.worst.get(label, (0.0, '', 0)), (float(d[b]), self.rig(node.obj).names[b],
                                                                         node.update))
        return out


def main(argv: list[str]) -> int:
    rec = ts3rec.read(argv[1])
    if any(n.ctx_before == b'' for n in rec.nodes):
        print('the nodes carry no evaluation context (format 3): nothing to compare')
        return 0
    engine = Engine(rec)
    poses = {(p.obj, p.update): p for p in rec.poses if p.update is not None}
    worst_pose, worst_matrix, updates, evaluated = (0.0, '', 0), (0.0, '', 0), 0, 0
    for update, records in trees.by_update(rec).items():
        per_tree = [t for t in trees_of(records) if t[0].obj in engine.rig_of and len(t[0].local)]
        for nodes in per_tree:
            root = nodes[0]
            rig = engine.rig(root.obj)
            local = engine.evaluate(nodes)
            evaluated += 1
            d = difference(local[:, COLUMNS], root.local[:, COLUMNS])
            worst_pose = max(worst_pose, (float(d.max()), rig.names[int(d.argmax())], update))
            p = poses.get((root.obj, update))
            if nodes is not per_tree[-1] or p is None:
                continue        # the recorded matrices are those of the update's last evaluation
            defined = ~np.isnan(root.local[:, COLUMNS]).any(axis=1)
            d = difference(pose.matrices(rig, local)[defined], p.matrices[defined])
            b = int(np.nonzero(defined)[0][d.argmax()])
            worst_matrix = max(worst_matrix, (float(d.max()), rig.names[b], update))
            updates += 1
    print(f'{evaluated} trees run by the engine; root pose worst {worst_pose[0]:.2e} ({worst_pose[1]}, update '
          f'{worst_pose[2]}); bone matrices of {updates} updates worst {worst_matrix[0]:.2e} ({worst_matrix[1]}, '
          f'update {worst_matrix[2]})')
    print(f'  slots of objects never drawn posed, taken from the game: {engine.recorded_slots}')
    print(f'  bones left undefined by a blend (old buffer content), not compared: {engine.undefined}, at a '
          f'root: {engine.undefined_at_root}')
    print(f'  body shapes built from the recorded outfit: {len(engine.shapes)}; additive buffers taken from the game: '
          f'{engine.game_buffers}')
    print(f'  cached frames from before the recording, taken from the game: {engine.cached_before}')
    print(f'  look-at slots from the engine\'s scene: {engine.engine_aims}')
    print(f'  context states the engine left different from the game: {engine.chain_differs or 0}')
    for label, n in sorted(engine.count.items()):
        w = engine.worst.get(label)
        print(f'  {label}: {n}' + (f', worst {w[0]:.2e} ({w[1]}, update {w[2]})' if w else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
