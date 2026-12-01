"""Reader for .ts3rec files written by TS3Rec.asi (format: native/recorder/Recorder.h).

    python tools/ts3rec.py <file.ts3rec>     prints a summary per object
"""
from __future__ import annotations

import struct
import sys
from dataclasses import dataclass, field

import numpy as np

MAGIC = b'TS3REC\0\0'
TAG_POSE, TAG_RIG, TAG_OBJ, TAG_MARK = (int.from_bytes(t, 'little') for t in (b'POSE', b'RIG ', b'OBJ ', b'MARK'))
FILE_HEADER = struct.Struct('<8sIIQ')
# qpc, seq, thread, simFrame, interp, obj, objId[2], comp, compId[2], world[16], renderState, rig, nBones
POSE_HEADER = struct.Struct('<QIIIfIIIIII16fIII')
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
class Recording:
    exe_stamp: int
    qpc_frequency: int
    poses: list[Pose] = field(default_factory=list)
    rigs: dict[int, Rig] = field(default_factory=dict)
    objs: dict[int, Obj] = field(default_factory=dict)
    marks: list[tuple[int, str]] = field(default_factory=list)


def read(path: str) -> Recording:
    data = open(path, 'rb').read()
    magic, version, stamp, freq = FILE_HEADER.unpack_from(data, 0)
    if magic != MAGIC or version not in (1, 2):
        raise ValueError(f'{path}: not a version 1-2 .ts3rec file')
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
            mats = np.frombuffer(body, '<f4', n * 16, POSE_HEADER.size).reshape(n, 4, 4)
            rec.poses.append(Pose(
                qpc=h[0], seq=h[1], thread=h[2], sim_frame=None if h[3] == NO_FRAME else h[3], interp=h[4],
                obj=h[5], obj_id=h[6] | h[7] << 32, comp=h[8], comp_id=h[9] | h[10] << 32,
                world=np.array(h[11:27], np.float32).reshape(4, 4), render_state=h[27], rig=h[28], matrices=mats))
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
    return rec


def main(argv: list[str]) -> int:
    rec = read(argv[1])
    print(f'stamp 0x{rec.exe_stamp:08X}, {len(rec.poses)} poses, {len(rec.rigs)} rigs, {len(rec.objs)} objects')
    for q, text in rec.marks:
        print(f'  mark {(q - rec.marks[0][0]) / rec.qpc_frequency:8.3f} s  {text}')
    by_obj: dict[int, list[Pose]] = {}
    for p in rec.poses:
        by_obj.setdefault(p.obj, []).append(p)
    for obj, poses in sorted(by_obj.items(), key=lambda kv: -len(kv[1])):
        p = poses[0]
        frames = {x.sim_frame for x in poses}
        print(f'  obj 0x{obj:08X} id 0x{p.obj_id:016X} comp id 0x{p.comp_id:016X}: {len(poses)} poses, '
              f'{len(frames)} sim frames, {p.matrices.shape[0]} bones, rig 0x{p.rig:08X}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
