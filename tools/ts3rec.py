"""Reader for .ts3rec files written by TS3Rec.asi (format: native/recorder/Recorder.h).

    python tools/ts3rec.py <file.ts3rec>     prints a summary per object
"""
from __future__ import annotations

import struct
import sys
from dataclasses import dataclass, field

import numpy as np

MAGIC = b'TS3REC\0\0'
TAG_POSE, TAG_RIG, TAG_OBJ, TAG_MARK, TAG_TREE, TAG_NODE, TAG_ADDITIVE, TAG_TARGET, TAG_GLOBALS, TAG_FRAME, \
    TAG_JAZZ, TAG_ANIM, TAG_STEP, TAG_INSIDE = (
    int.from_bytes(t, 'little')
    for t in (b'POSE', b'RIG ', b'OBJ ', b'MARK', b'TREE', b'NODE', b'ADD ', b'TGT ', b'GLOB', b'FRAM', b'JAZZ', b'ANIM', b'STEP',
              b'JINT'))
FILE_HEADER = struct.Struct('<8sIIQ')
# qpc, seq, thread, simFrame, interp, obj, objId[2], comp, compId[2], world[16], renderState, rig, nBones
POSE_HEADER = struct.Struct('<QIIIfIIIIII16fIII')
POSE_UPDATE = struct.Struct('<I')            # version 3: traced update index after the header
# qpc, thread, simFrame, interp, obj, update, curBytes, prevBytes
TREE_HEADER = struct.Struct('<QIIfIIII')
# qpc, thread, obj, update, enter, depth, node, vtable, ctx, pose, local, nBones
NODE_HEADER = struct.Struct('<QIIIIIIIIIII')
NODE_EXTRA = struct.Struct('<II')            # version 4: ADD chunk index, IK table bytes
NODE_CLOCK = struct.Struct('<f')             # version 9: the animation clock when the node returned
CTX_BYTES_V3, CTX_BYTES, NODE_BYTES, POSE_HEAD_BYTES, POSE_TAIL_BYTES = 0x60, 0x200, 0x400, 0x60, 0x20
IK_CHAIN_HEADER = struct.Struct('<IIIIf')    # entry, begin, end, nGroups, total weight
IK_GROUP_HEADER = struct.Struct('<IIII')     # group, begin, end, nTargets
IK_GROUP_BYTES, IK_TARGET_BYTES = 0x300, 0x40
ADDITIVE_HEADER = struct.Struct('<IIII')     # index, update, buffer, nBones
TARGET_HEADER = struct.Struct('<IIQiIII16f16f')  # update, enter, id, slot, comp, self, hasSlot, world, slot matrix
FRAME_HEADER = struct.Struct('<QIIfI')       # version 6: qpc, thread, frame, time, pending
JAZZ_HEADER = struct.Struct('<QQIIIIII')     # version 6: qpc at entry and return, thread, frame at entry and return,
                                             # result, name bytes, argument dwords
# version 7: qpc, thread, frame, kind, self, nArgs, args[9], controller, its vtable, clip, clip key (instance, type,
# group), 0x30 bytes of clip state, 0x80 raw bytes
ANIM_HEADER = struct.Struct('<QIIIII9IIIIQII48s128s')
INSIDE_HEADER = struct.Struct('<QIIIIIii4I6I')   # version 8, see Inside
INSIDE_KINDS = ('set_state', 'driver', 'actor', 'started', 'progress', 'ended')
STEP_HEADER = struct.Struct('<QIIIIf')       # version 7: qpc, thread, frame, component, owner, dt
SCALED_VTABLE = 0xFC3140     # a controller played at a speed
OWNER_ID_AT = 0x38           # in a component request's raw bytes: the id of the object it belongs to
ANIM_KINDS = ('play', 'stop_track', 'stop_all', 'seq_queue', 'seq_next', 'seq_now', 'seq_stop')
TARGET_BOX = struct.Struct('<8f')            # version 5: the object's bounding box, min and max
RIG_HEAD_BYTES, BONE_ENTRY = 0x40, 0x70
RIG_KEY, BONE_PARENT, BONE_HASH = 0x08, 0x58, 0x5C
OBJ_HEAD_BYTES, COMP_HEAD_BYTES = 0x100, 0x300
NO_FRAME = 0xFFFFFFFF


@dataclass
class Pose:
    qpc: int
    seq: int
    thread: int
    sim_frame: int | None
    interp: float
    obj: int
    obj_id: int
    comp: int
    comp_id: int
    world: np.ndarray       # (4, 4) float32, as stored (row-major memory order)
    render_state: int
    rig: int
    matrices: np.ndarray    # (nBones, 4, 4) float32, model space
    update: int | None = None   # traced update that built this pose (version 3, traced objects only)


@dataclass
class Tree:
    """The serialized pose trees one traced object update received (docs/albero-pose.md)."""
    qpc: int
    thread: int
    sim_frame: int
    interp: float
    obj: int
    update: int
    cur: bytes              # record of the older frame, sim_frame - 1 (prev: of sim_frame, despite the names):
                            # int32 size, u32 flags, the tree (engine/tree.py); empty when not read
    prev: bytes


@dataclass
class Node:
    """One pose node evaluation inside a traced update, written when it returned."""
    qpc: int
    thread: int
    obj: int
    update: int
    enter: int              # order of entry in the update
    depth: int
    node: int
    vtable: int
    ctx_ptr: int
    pose_ptr: int
    ctx: bytes              # evaluation context after the evaluation (0x200 bytes; 0x60 in version 3)
    raw: bytes              # node memory before the evaluation (0x400 bytes)
    pose_head: bytes        # RigPose +0..0x60 after the evaluation
    pose_tail: bytes        # RigPose +0x19B10..+0x19B30 after the evaluation
    local: np.ndarray       # (nBones, 12) float32 after the evaluation: position, quaternion xyzw, scale
    ctx_before: bytes = b''         # version 4: evaluation context before the evaluation
    additive: int | None = None     # version 4: index in Recording.additives of the buffer the ctx pointed at
    ik: list[IkChain] = field(default_factory=list)   # version 4: the pose's IK target table after the evaluation
    clock: float | None = None      # version 9: the animation clock (0x11CEDA8) when the node returned


@dataclass
class IkGroup:
    """Targets one clip (or blend of clips) set for one IK chain."""
    raw: bytes              # the game's 0x300-byte group
    targets: np.ndarray     # (n, 16) float32 view of the 0x40-byte targets: quat xyzw, position, ...
    ids: list[int]          # per target: object id, 0 = none
    slots: list[int]        # per target: slot bone, -1 = none

    @property
    def weight_sum(self) -> float:
        return struct.unpack_from('<f', self.raw, 0x2F0)[0]

    @property
    def weight(self) -> float:
        return struct.unpack_from('<f', self.raw, 0x2F4)[0]

    @property
    def mask(self) -> int:
        return struct.unpack_from('<I', self.raw, 0x2F8)[0]


@dataclass
class IkChain:
    total: float            # total weight of the groups
    groups: list[IkGroup]


@dataclass
class Additive:
    index: int
    update: int             # traced update that first showed this content
    buffer: int
    local: np.ndarray       # (nBones, 12) float32 deltas, same layout as a local pose


@dataclass
class Target:
    """What the game's lookups returned for an object an IK or look-at node aimed at."""
    update: int
    enter: int
    object_id: int
    slot: int
    comp: int               # 0: object not found
    self_comp: int
    has_slot: bool
    world: np.ndarray       # (4, 4) float32 world matrix of the object
    slot_matrix: np.ndarray # (4, 4) float32, zeros unless has_slot
    box: np.ndarray | None = None   # version 5: (2, 4) float32 bounding box of the object, min and max


@dataclass
class Rig:
    rig: int
    head: bytes
    entries: list[bytes]    # raw 0x70-byte bone entries
    names: list[str]        # bone names (version 2 files; empty strings in version 1)

    @property
    def key(self) -> tuple[int, int]:
        """(resource type, instance) of the _RIG the game loaded."""
        instance, rtype = struct.unpack_from('<QI', self.head, RIG_KEY)
        return rtype, instance

    @property
    def parents(self) -> list[int]:
        return [struct.unpack_from('<i', e, BONE_PARENT)[0] for e in self.entries]

    @property
    def hashes(self) -> list[int]:
        return [struct.unpack_from('<I', e, BONE_HASH)[0] for e in self.entries]


@dataclass
class Obj:
    obj: int
    comp: int
    obj_head: bytes
    comp_head: bytes


@dataclass
class Frame:
    """The simulation closed a frame (version 6): what it has built since the previous one is this frame's."""
    qpc: int
    thread: int
    frame: int
    time: float
    pending: int


@dataclass
class JazzCall:
    """A script's Jazz request (version 6), written when the native call returned."""
    qpc: int                # at entry
    qpc_exit: int
    thread: int
    frame: int | None       # the last frame the simulation had closed at entry, None before the first one
    frame_exit: int | None
    result: int
    name: str               # ScriptCore.SACS method without SACS_ and Impl
    args: tuple[int, ...]   # stack dwords
    strings: list[str]      # the string arguments, in order


@dataclass
class Anim:
    """A request to an object's animation tracks (version 7), written at its entry. kind 'play', 'stop_track' and
    'stop_all' are the animation component's (self = the component); 'seq_*' are the SequenceController's of one
    priority (self = the controller), also when they come from a component request."""
    qpc: int
    thread: int
    frame: int | None       # the last frame the simulation had closed
    kind: str
    self: int
    args: tuple[int, ...]   # stack dwords (floats as their bits)
    controller: int
    controller_vtable: int
    clip: tuple[int, int, int] | None   # (type, group, instance) of a ClipController's clip
    clip_state: bytes       # ClipController + 0x5D0
    raw: bytes              # component: its first 0x30 bytes, 0x40 of its owner, the track manager pointer;
                            # SequenceController: its 0x70 bytes
    birth: bool = False     # a Sim's first idle whose inner clip was not recorded (see mark_births)

    @property
    def speed(self) -> float | None:
        """Of a controller that plays a ClipController at a speed (vtable 0xFC3140, recorded from 2026-12-04 with
        the inner clip in clip and clip_state): that speed, kept at raw + 0x7C."""
        if self.controller_vtable != SCALED_VTABLE or self.clip is None:
            return None
        return struct.unpack_from('<f', self.raw, 0x7C)[0]

    @property
    def owner(self) -> int:
        """The object a component request is for (its address)."""
        return struct.unpack_from('<I', self.raw, 4)[0]

    @property
    def owner_id(self) -> int:
        """The id of the object a component request is for."""
        return struct.unpack_from('<Q', self.raw, OWNER_ID_AT)[0] if len(self.raw) >= OWNER_ID_AT + 8 else 0

    def floats(self) -> tuple[float, ...]:
        return struct.unpack(f'<{len(self.args)}f', struct.pack(f'<{len(self.args)}I', *self.args))


@dataclass
class Step:
    """One step of an animation component's tracks (version 7)."""
    qpc: int
    thread: int
    frame: int | None
    comp: int
    owner: int
    dt: float


@dataclass
class Inside:
    """A call inside the Jazz driver (version 8), written when it returned. `wait` is the actor's wait state before
    and after: 0 free, 1 its clip is queued, 2 started, 3 started and interruptible, 7 almost over."""
    qpc: int                # at entry
    thread: int
    frame: int | None
    kind: str               # set_state, driver (its update), actor (its turn in it), started / progress / ended (what
                            # a clip tells the actor's watcher)
    self: int               # actor, driver, driver, watcher
    actor: int              # 0 for driver
    wait: tuple[int, int]
    states: tuple[int, ...]  # name hashes of the actor's current, loop, next and target states at entry, 0 = none
    values: tuple[int, ...]  # set_state: state asked, result. driver: pending bytes, flags. actor: its dword at +0x70
                            # before and after (+0x72 heading, +0x73 left its loop; 0 before 2026-12-09). Watcher:
                            # controller id, notification bytes (the last needed event has fired, ?, ?), the watcher's
                            # clip id, its target byte, the clip's time and duration as float bits


@dataclass
class Recording:
    exe_stamp: int
    qpc_frequency: int
    poses: list[Pose] = field(default_factory=list)
    rigs: dict[int, Rig] = field(default_factory=dict)
    objs: dict[int, Obj] = field(default_factory=dict)
    marks: list[tuple[int, str]] = field(default_factory=list)
    trees: list[Tree] = field(default_factory=list)
    nodes: list[Node] = field(default_factory=list)
    additives: list[Additive] = field(default_factory=list)
    targets: list[Target] = field(default_factory=list)
    globals: dict[int, bytes] = field(default_factory=dict)   # VA of a dumped TS3W.exe region -> bytes
    frames: list[Frame] = field(default_factory=list)
    jazz: list[JazzCall] = field(default_factory=list)
    anims: list[Anim] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    inside: list[Inside] = field(default_factory=list)

    def global_bytes(self, va: int, size: int) -> bytes:
        for base, data in self.globals.items():
            if base <= va and va + size <= base + len(data):
                return data[va - base:va - base + size]
        raise KeyError(f'0x{va:X} not in the dumped globals')

    def global_float(self, va: int) -> float:
        return struct.unpack('<f', self.global_bytes(va, 4))[0]


def _ik_table(body: bytes, at: int, end: int) -> list[IkChain]:
    chains = []
    while at < end:
        _, _, _, n_groups, total = IK_CHAIN_HEADER.unpack_from(body, at)
        at += IK_CHAIN_HEADER.size
        groups = []
        for _ in range(n_groups):
            n = IK_GROUP_HEADER.unpack_from(body, at)[3]
            at += IK_GROUP_HEADER.size
            raw, at = body[at:at + IK_GROUP_BYTES], at + IK_GROUP_BYTES
            blob, at = body[at:at + n * IK_TARGET_BYTES], at + n * IK_TARGET_BYTES
            groups.append(IkGroup(
                raw, np.frombuffer(blob, '<f4').reshape(n, 16),
                [struct.unpack_from('<Q', blob, i * IK_TARGET_BYTES + 0x20)[0] for i in range(n)],
                [struct.unpack_from('<i', blob, i * IK_TARGET_BYTES + 0x28)[0] for i in range(n)]))
        chains.append(IkChain(total, groups))
    return chains


def read(path: str) -> Recording:
    data = open(path, 'rb').read()
    magic, version, stamp, freq = FILE_HEADER.unpack_from(data, 0)
    if magic != MAGIC or version not in range(1, 10):
        raise ValueError(f'{path}: not a version 1-9 .ts3rec file')
    pose_data = POSE_HEADER.size + (POSE_UPDATE.size if version >= 3 else 0)
    rec = Recording(stamp, freq)
    pos = FILE_HEADER.size
    while pos + 8 <= len(data):
        tag, size = struct.unpack_from('<II', data, pos)
        body = data[pos + 8:pos + 8 + size]
        pos += 8 + size
        if len(body) < size:
            break  # truncated tail (game closed while recording)
        if tag == TAG_POSE:
            h = POSE_HEADER.unpack_from(body, 0)
            n = h[-1]
            mats = np.frombuffer(body, '<f4', n * 16, pose_data).reshape(n, 4, 4)
            update = POSE_UPDATE.unpack_from(body, POSE_HEADER.size)[0] if version >= 3 else NO_FRAME
            rec.poses.append(Pose(
                qpc=h[0], seq=h[1], thread=h[2], sim_frame=None if h[3] == NO_FRAME else h[3], interp=h[4],
                obj=h[5], obj_id=h[6] | h[7] << 32, comp=h[8], comp_id=h[9] | h[10] << 32,
                world=np.array(h[11:27], np.float32).reshape(4, 4), render_state=h[27], rig=h[28], matrices=mats,
                update=None if update == NO_FRAME else update))
        elif tag == TAG_TREE:
            h = TREE_HEADER.unpack_from(body, 0)
            at = TREE_HEADER.size
            rec.trees.append(Tree(*h[:6], cur=body[at:at + h[6]], prev=body[at + h[6]:at + h[6] + h[7]]))
        elif tag == TAG_NODE:
            h = NODE_HEADER.unpack_from(body, 0)
            at = NODE_HEADER.size
            additive, table_bytes, ctx_before, clock = NO_FRAME, 0, b'', None
            if version >= 4:
                additive, table_bytes = NODE_EXTRA.unpack_from(body, at)
                at += NODE_EXTRA.size
                if version >= 9:
                    clock, = NODE_CLOCK.unpack_from(body, at)
                    at += NODE_CLOCK.size
                ctx_before, at = body[at:at + CTX_BYTES], at + CTX_BYTES
            ctx_bytes = CTX_BYTES if version >= 4 else CTX_BYTES_V3
            ctx, at = body[at:at + ctx_bytes], at + ctx_bytes
            raw, at = body[at:at + NODE_BYTES], at + NODE_BYTES
            head, at = body[at:at + POSE_HEAD_BYTES], at + POSE_HEAD_BYTES
            tail, at = body[at:at + POSE_TAIL_BYTES], at + POSE_TAIL_BYTES
            local = np.frombuffer(body, '<f4', h[11] * 12, at).reshape(h[11], 12)
            at += h[11] * 48
            rec.nodes.append(Node(*h[:10], ctx=ctx, raw=raw, pose_head=head, pose_tail=tail, local=local,
                                  ctx_before=ctx_before, additive=None if additive == NO_FRAME else additive, clock=clock,
                                  ik=_ik_table(body, at, at + table_bytes)))
        elif tag == TAG_ADDITIVE:
            index, update, buffer, n = ADDITIVE_HEADER.unpack_from(body, 0)
            rec.additives.append(Additive(
                index, update, buffer, np.frombuffer(body, '<f4', n * 12, ADDITIVE_HEADER.size).reshape(n, 12)))
        elif tag == TAG_TARGET:
            h = TARGET_HEADER.unpack_from(body, 0)
            rec.targets.append(Target(*h[:6], has_slot=bool(h[6]), world=np.array(h[7:23], np.float32).reshape(4, 4),
                                      slot_matrix=np.array(h[23:39], np.float32).reshape(4, 4),
                                      box=np.array(TARGET_BOX.unpack_from(body, TARGET_HEADER.size),
                                                   np.float32).reshape(2, 4) if version >= 5 else None))
        elif tag == TAG_FRAME:
            rec.frames.append(Frame(*FRAME_HEADER.unpack_from(body, 0)))
        elif tag == TAG_JAZZ:
            h = JAZZ_HEADER.unpack_from(body, 0)
            at = JAZZ_HEADER.size
            name, at = body[at:at + h[6]].decode('ascii'), at + h[6]
            args, at = struct.unpack_from(f'<{h[7]}I', body, at), at + h[7] * 4
            strings = []
            while at + 4 <= len(body):
                n, = struct.unpack_from('<I', body, at)
                strings.append(body[at + 4:at + 4 + n * 2].decode('utf-16-le', 'replace'))
                at += 4 + n * 2
            rec.jazz.append(JazzCall(h[0], h[1], h[2], None if h[3] == NO_FRAME else h[3],
                                     None if h[4] == NO_FRAME else h[4], h[5], name, args, strings))
        elif tag == TAG_ANIM:
            h = ANIM_HEADER.unpack_from(body, 0)
            rec.anims.append(Anim(h[0], h[1], None if h[2] == NO_FRAME else h[2], ANIM_KINDS[h[3]], h[4],
                                  h[6:6 + h[5]], h[15], h[16], (h[19], h[20], h[18]) if h[17] else None, h[21],
                                  h[22]))
        elif tag == TAG_STEP:
            h = STEP_HEADER.unpack_from(body, 0)
            rec.steps.append(Step(h[0], h[1], None if h[2] == NO_FRAME else h[2], *h[3:]))
        elif tag == TAG_INSIDE:
            h = INSIDE_HEADER.unpack_from(body, 0)
            rec.inside.append(Inside(h[0], h[1], None if h[2] == NO_FRAME else h[2], INSIDE_KINDS[h[3]], h[4], h[5],
                                     (h[6], h[7]), h[8:12], h[12:18]))
        elif tag == TAG_GLOBALS:
            at = 0
            while at + 8 <= len(body):
                va, n = struct.unpack_from('<II', body, at)
                rec.globals[va] = body[at + 8:at + 8 + n]
                at += 8 + n
        elif tag == TAG_RIG:
            rig, n = struct.unpack_from('<II', body, 0)
            head = body[8:8 + RIG_HEAD_BYTES]
            at = 8 + RIG_HEAD_BYTES
            entries = [body[at + i * BONE_ENTRY:at + (i + 1) * BONE_ENTRY] for i in range(n)]
            names, at = [], at + n * BONE_ENTRY
            for _ in range(n if version >= 2 else 0):
                names.append(body[at + 1:at + 1 + body[at]].decode('ascii', 'replace'))
                at += 1 + body[at]
            rec.rigs[rig] = Rig(rig, head, entries, names or [''] * n)
        elif tag == TAG_OBJ:
            obj, comp = struct.unpack_from('<II', body, 0)
            rec.objs[obj] = Obj(obj, comp, body[8:8 + OBJ_HEAD_BYTES], body[8 + OBJ_HEAD_BYTES:])
        elif tag == TAG_MARK:
            rec.marks.append((struct.unpack_from('<Q', body, 0)[0], body[8:].decode('ascii', 'replace')))
    mark_births(rec)
    return rec


def mark_births(rec: Recording) -> None:
    """Marks the plays that start a Sim's life but lack their inner clip. When the game creates a Sim it plays,
    before any of its drivers, a_idle_neutral_loop_1 on its body track through the controller that scales time, at
    speed 1, now: 13 of the 13 Sims born in the recordings that keep the inner clip (from 2026-12-04). Before, the
    recorder did not keep it: an object's first play of that controller, with no clip, is such a play."""
    seen: set[int] = set()
    for a in rec.anims:
        if a.kind != 'play':
            continue
        owner = a.owner_id
        if owner not in seen:
            seen.add(owner)
            a.birth = a.controller_vtable == SCALED_VTABLE and a.clip is None and a.args[0] == 10000 and a.args[2] == 2


@dataclass
class ManifestObj:
    """One "obj" mark of the probe mod (src/TS3RendererProbe/Recorder.cs): a script object at the recording start."""
    object_id: int
    position: np.ndarray    # game space (x, y up, z)
    forward: np.ndarray
    cls: str
    name: str


def manifest(rec: Recording) -> list[ManifestObj]:
    out = []
    for _, text in rec.marks:
        if text.startswith('obj '):
            f = text.split(' ', 9)
            out.append(ManifestObj(int(f[1], 16), np.array(f[2:5], float), np.array(f[5:8], float), f[8],
                                   f[9] if len(f) > 9 else ''))
    return out


def poses_by_object(rec: Recording) -> dict[int, list[Pose]]:
    """Poses of each native object (key 0 = poses built outside an object update), in recording order."""
    by_obj: dict[int, list[Pose]] = {}
    for p in rec.poses:
        by_obj.setdefault(p.obj, []).append(p)
    return by_obj


# The native object keeps its script ObjectId at obj+0x10 (found with id_offsets on the F1 in-game recording: Sims and
# a computer, also present at comp+0x10).
OBJECT_ID_AT = 0x10


def object_id(raw: Obj) -> int:
    return struct.unpack_from('<Q', raw.obj_head, OBJECT_ID_AT)[0] if len(raw.obj_head) >= OBJECT_ID_AT + 8 else 0


def identify(rec: Recording, max_distance: float = 0.3) -> dict[int, ManifestObj]:
    """Ties native objects to manifest objects: by the ObjectId in the object dump, else by the manifest object
    nearest to the first recorded world position (translation in row 3), when within max_distance metres and not
    closer to another native object."""
    objs = manifest(rec)
    if not objs:
        return {}
    by_id = {m.object_id: m for m in objs}
    tied: dict[int, ManifestObj] = {}
    for obj, raw in rec.objs.items():
        if object_id(raw) in by_id:
            tied[obj] = by_id[object_id(raw)]
    taken = {m.object_id for m in tied.values()}
    where = np.array([m.position for m in objs])
    best: dict[int, tuple[float, int]] = {}
    for obj, poses in poses_by_object(rec).items():
        if not obj or obj in tied:
            continue
        d = np.linalg.norm(where - poses[0].world[3, :3], axis=1)
        i = int(d.argmin())
        if d[i] <= max_distance and objs[i].object_id not in taken and (i not in best or d[i] < best[i][0]):
            best[i] = (float(d[i]), obj)
    tied.update({obj: objs[i] for i, (_, obj) in best.items()})
    return tied


def id_offsets(rec: Recording, tied: dict[int, ManifestObj]) -> list[str]:
    """Where each tied object's ObjectId appears in the raw object and component dumps ("obj+0x.." / "comp+0x..")."""
    hits = []
    for obj, m in tied.items():
        raw = rec.objs.get(obj)
        if raw is None:
            continue
        needle = struct.pack('<Q', m.object_id)
        for where, blob in (('obj', raw.obj_head), ('comp', raw.comp_head)):
            at = blob.find(needle)
            while at >= 0:
                hits.append(f'{where}+0x{at:X}')
                at = blob.find(needle, at + 1)
    return hits


def main(argv: list[str]) -> int:
    rec = read(argv[1])
    print(f'stamp 0x{rec.exe_stamp:08X}, {len(rec.poses)} poses, {len(rec.rigs)} rigs, {len(rec.objs)} objects, '
          f'{len(rec.trees)} trees, {len(rec.nodes)} nodes, {len(rec.additives)} additive buffers, '
          f'{len(rec.targets)} targets')
    for q, text in rec.marks:
        if not text.startswith('obj '):
            print(f'  mark {(q - rec.marks[0][0]) / rec.qpc_frequency:8.3f} s  {text}')
    objs = manifest(rec)
    tied = identify(rec)
    if objs:
        print(f'  manifest: {len(objs)} objects, {len(tied)} tied to recorded objects; ObjectId found at '
              f'{sorted(set(id_offsets(rec, tied))) or "no offset"}')
    for obj, poses in sorted(poses_by_object(rec).items(), key=lambda kv: -len(kv[1])):
        p = poses[0]
        frames = {x.sim_frame for x in poses}
        rig = rec.rigs.get(p.rig)
        rig_key = f'{rig.key[1]:016X}' if rig else '?'
        who = f'{tied[obj].cls.rsplit(".", 1)[-1]} "{tied[obj].name}"' if obj in tied else ''
        print(f'  obj 0x{obj:08X}: {len(poses)} poses, {len(frames)} sim frames, {p.matrices.shape[0]} bones, '
              f'rig {rig_key} {who}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
