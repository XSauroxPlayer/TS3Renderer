"""Manifest, identification and measurements on a synthetic recording (no game, no native build)."""
import os
import struct
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import measure  # noqa: E402
import ts3rec  # noqa: E402

SIM_ID, CHAIR_ID = 0x00000123_0000ABCD, 0x0000045600000EF0
FREQ = 1000


def bone_entry(parent: int, name: str) -> bytes:
    e = bytearray(ts3rec.BONE_ENTRY)
    struct.pack_into('<iI', e, ts3rec.BONE_PARENT, parent, measure.fnv32(name))
    return bytes(e)


def pose(q: int, obj: int, at: tuple, bones: list[tuple]) -> ts3rec.Pose:
    world = np.eye(4, dtype=np.float32)
    world[3, :3] = at
    mats = np.tile(np.eye(4, dtype=np.float32), (len(bones), 1, 1))
    for i, b in enumerate(bones):
        mats[i, 3, :3] = b
    return ts3rec.Pose(q, 0, 0, 0, 0.0, obj, 0, 0, 0, world, 0, 0x10, mats)


def recording() -> ts3rec.Recording:
    rec = ts3rec.Recording(0, FREQ)
    rec.rigs[0x10] = ts3rec.Rig(0x10, bytes(0x40), [bone_entry(-1, 'b__ROOT__'), bone_entry(0, 'b__L_Foot__')], ['', ''])
    rec.marks = [(0, 'start 2.000 s test'),
                 (0, f'obj {SIM_ID:016X} 10 0 20 0 0 1 Sims3.Gameplay.Actors.Sim Ada Lovelace'),
                 (0, f'obj {CHAIR_ID:016X} 12 0 20 1 0 0 Sims3.Gameplay.Objects.Seating.ChairDining Sedia')]
    # The Sim (native 0xA0) walks 1 m along x; its foot is down for the first and last 0.5 s, sliding 2 cm in the
    # first contact. The chair (native 0xB0) stays put.
    for k in range(21):
        t = k / 10
        foot_y = 0.0 if t <= 0.5 or t >= 1.5 else 0.3
        slide = 0.02 * min(t, 0.5) / 0.5 if t <= 0.5 else 0.02
        rec.poses.append(pose(int(t * FREQ), 0xA0, (10 + 0.5 * t, 0, 20), [(0, 0, 0), (slide, foot_y, 0)]))
        rec.poses.append(pose(int(t * FREQ), 0xB0, (12, 0, 20), [(0, 0, 0), (0, 0.5, 0)]))
    obj_head = bytearray(ts3rec.OBJ_HEAD_BYTES)
    struct.pack_into('<Q', obj_head, ts3rec.OBJECT_ID_AT, SIM_ID)
    rec.objs[0xA0] = ts3rec.Obj(0xA0, 0, bytes(obj_head), bytes(ts3rec.COMP_HEAD_BYTES))
    return rec


def test_manifest_keeps_names_with_spaces():
    objs = ts3rec.manifest(recording())
    assert [m.object_id for m in objs] == [SIM_ID, CHAIR_ID]
    assert objs[0].name == 'Ada Lovelace' and objs[1].cls.endswith('ChairDining')
    assert objs[1].forward.tolist() == [1, 0, 0]


def test_identify_ties_native_objects_by_start_position():
    rec = recording()
    tied = ts3rec.identify(rec)
    assert {obj: m.object_id for obj, m in tied.items()} == {0xA0: SIM_ID, 0xB0: CHAIR_ID}
    assert ts3rec.id_offsets(rec, tied) == ['obj+0x10']


def test_identify_prefers_the_object_id():
    rec = recording()
    # The Sim starts far from its manifest position: the ObjectId at obj+0x10 still ties it.
    for p in rec.poses:
        if p.obj == 0xA0:
            p.world[3, 0] += 5
    assert ts3rec.identify(rec)[0xA0].object_id == SIM_ID


def test_dist_and_slide(capsys):
    rec = recording()
    measure.dist(rec, 'Ada:b__ROOT__', '0xB0:0', 1.0)
    out = capsys.readouterr().out
    assert 'min 1.000 m at 2.00 s' in out and 'max 2.000 m at 0.00 s' in out
    measure.slide(rec, '0xA0:b__L_Foot__', 0.05)
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 3   # header + two contacts
    # First contact: 0.0-0.5 s, the body moves 0.25 m and the foot 0.02 m more: the bone drifts 27 cm in world.
    assert 'drift   27.0 cm' in out[1]


def test_inside_chunk(tmp_path):
    """A version 8 file with one call inside the Jazz driver."""
    body = ts3rec.INSIDE_HEADER.pack(5, 1, 9, 4, 0x10, 0x20, 2, 7, 1, 2, 3, 4, 0x2DA, 0x47000001, 0x2DA, 1, 0, 0)
    path = tmp_path / 'a.ts3rec'
    path.write_bytes(ts3rec.FILE_HEADER.pack(ts3rec.MAGIC, 8, 0, 1) + struct.pack('<II', ts3rec.TAG_INSIDE, len(body))
                     + body)
    i, = ts3rec.read(str(path)).inside
    assert (i.kind, i.frame, i.actor, i.wait, i.states, i.values[:2]) == \
        ('progress', 9, 0x20, (2, 7), (1, 2, 3, 4), (0x2DA, 0x47000001))
