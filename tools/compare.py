"""Engine against game on whole pose trees: every traced update of a version 4 recording, run through the engine
from the leaves up and compared with what the game computed.

    python tools/compare.py <file.ts3rec>

Each tree is evaluated bottom-up with the engine alone: a node takes the engine's output of its children, not the
recorded one, so a difference anywhere reaches the root. What the engine takes from the recording is the game's
own input: clip key and time of the clip nodes, node weights, the additive buffer, the look-at state and targets,
and the pose of the nodes that are not computed from children (the cached frame, the reset node). The IK target
table is the engine's (engine/iktargets.py, from the clip nodes' records up), and a target on another object takes
that object's slot from its last drawn pose (engine/slots.py); an object never drawn posed in the recording takes the
world and slot matrices the game recorded for it. Compared: every node's local pose, and at the root of an update's last tree the bone matrices the
game handed to the renderer. A difference of 0 means equal to the bit.
"""
from __future__ import annotations

import bisect
import os
import struct
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import blend, heading, ik, lookat, mixer, pkg, pose, slots  # noqa: E402
from engine import clip as clipmod  # noqa: E402
from engine import rig as rigmod  # noqa: E402

import blend as blendtool  # noqa: E402
import ik as iktool  # noqa: E402
import iktargets as iktable  # noqa: E402
import lookat as lookattool  # noqa: E402
import mixer as mixertool  # noqa: E402
import trees  # noqa: E402
import ts3rec  # noqa: E402
from frameblend import trees_of  # noqa: E402

VT_ADDITIVE, VT_FRAME_BLEND = 0xFC2174, 0xFC21F8
VT_HEADING = 0xFC2678
VT_BLEND, VT_OUTGOING = blendtool.VT_BLEND, blendtool.VT_OUTGOING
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
        self.count: dict[str, int] = {}
        self.worst: dict[str, tuple[float, str, int]] = {}

    def rig(self, obj: int) -> rigmod.Rig:
        key = self.rig_of[obj]
        if key not in self.rigs:
            self.rigs[key] = rigmod.read(self.lib.get(pkg.RIG, key))
        return self.rigs[key]

    def own(self, obj: int) -> int:
        raw = self.rec.objs.get(obj)
        return ts3rec.object_id(raw) if raw else 0

    def resolver(self, update: int):
        """engine.ik's lookup of another object's slot: the engine's scene of the objects as last drawn before this
        update (engine/slots.py); for an object the recording never draws posed, what the game answered."""
        def resolve(object_id: int, slot: int):
            obj = self.native.get(object_id)
            if obj in self.drawn:
                qpcs, poses = self.drawn[obj]
                at = bisect.bisect_left(qpcs, self.start[update]) - 1
                if at >= 0:
                    scene = slots.Scene()
                    scene.drawn(object_id, poses[at].world, poses[at].matrices)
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
            if clip is not None and not clip.skipped:
                return 'clip', pose.sample(rig, clip, trees.clip_time(node), mirrored=bool(node.raw[trees.CLIP_FLAGS]))
        elif vt == VT_MIXER and kids:
            bones = len(node.local)
            return 'mixer', mixer.evaluate(rig, [(local, mixertool.layer_weight(nodes[k]), self.masks.of(nodes, k, bones))
                                                 for local, k in zip(kids, below)])
        elif vt == VT_BLEND and len(kids) == 2:
            # The bones the node does not write keep the buffer's old content, which only the recording has.
            out, _ = blend.evaluate(rig, kids[0], kids[1], blendtool.child_weight(nodes[below[1]]),
                                    self.masks.of(nodes, i, len(node.local)), node.local)
            return 'blend of two', out
        elif vt in (VT_BLEND, VT_OUTGOING) and len(kids) == 1:
            return 'pass-through', kids[0]
        elif vt == VT_HEADING and len(kids) == 1:
            before = np.frombuffer(node.ctx_before, '<f4')
            out, angle = heading.evaluate(rig, kids[0], struct.unpack_from('<I', node.raw, 0x50)[0],
                                          struct.unpack_from('<f', node.raw, 0x38)[0], before[0x9C // 4],
                                          before[0x50 // 4], bool(node.ctx_before[0x54] & heading.ACTIVE))
            if angle is not None and angle != np.frombuffer(node.ctx, '<f4')[0x11C // 4]:
                raise SystemExit(f'update {node.update}: heading angle {angle!r} differs from the recorded one')
            return 'heading', out
        elif vt == VT_ADDITIVE and len(kids) == 1 and node.additive in self.buffers:
            return 'additive', pose.add_deltas(kids[0], self.buffers[node.additive].local)
        elif vt in (VT_IK_SINGLE, VT_IK_LIMBS) and len(kids) == 1:
            reqs = self.tables.table(nodes, below[0])
            return ('IK root' if vt == VT_IK_SINGLE else 'IK limbs',
                    ik.evaluate(rig, kids[0], reqs, self.own(node.obj), vt == VT_IK_SINGLE,
                                self.resolver(node.update), np.frombuffer(node.ctx_before, '<f4')[0:16],
                                *iktool.weight(node)))
        elif vt == VT_LOOKAT and len(kids) == 1:
            *offset, object_id, slot = lookattool.BODY.unpack_from(node.raw, 0x30)
            aim = None
            if object_id:
                t = self.aims.get((node.update, object_id, slot))
                if t is None or (slot != -1 and not t.has_slot):
                    raise SystemExit(f'update {node.update}: look-at target {object_id} slot {slot} not recorded')
                if t.comp:
                    aim = lookat.Aim(t.world, t.slot_matrix if slot != -1 else None, t.box)
            before = np.frombuffer(node.ctx_before, '<f4')
            try:
                out, _ = lookat.evaluate(rig, kids[0], before[0:16], lookattool.state(node.ctx_before, 0x60),
                                         before[0x14], aim, offset)
            except NotImplementedError:
                return RECORDED, node.local
            return 'look-at', out
        elif vt == VT_FRAME_BLEND and len(kids) == 2:
            return 'frame blend', blend.frame_blend(kids[0], kids[1], blendtool.child_weight(nodes[below[1]]))
        return RECORDED, node.local

    def evaluate(self, nodes: list[ts3rec.Node], i: int = 0) -> np.ndarray:
        node = nodes[i]
        kids = [self.evaluate(nodes, k) for k in blendtool.children(nodes, i)]
        what, out = self.compute(nodes, i, kids)
        out = np.asarray(out, np.float32)
        label = f'{node.vtable:X} {trees.NODE_NAMES.get(trees.NODE_TYPES.get(node.vtable), "")}: {what}'
        self.count[label] = self.count.get(label, 0) + 1
        if what != RECORDED and len(node.local):
            d = difference(out[:, COLUMNS], node.local[:, COLUMNS])
            b = int(d.argmax())
            self.worst[label] = max(self.worst.get(label, (0.0, '', 0)), (float(d[b]), self.rig(node.obj).names[b],
                                                                         node.update))
        return out


def main(argv: list[str]) -> int:
    rec = ts3rec.read(argv[1])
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
    for label, n in sorted(engine.count.items()):
        w = engine.worst.get(label)
        print(f'  {label}: {n}' + (f', worst {w[0]:.2e} ({w[1]}, update {w[2]})' if w else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
