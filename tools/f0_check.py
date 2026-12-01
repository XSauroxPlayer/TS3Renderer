"""F0 check of a real recording: where the bone name hash sits in the rig entries, and whether Sim poses are plausible.

    python tools/f0_check.py <file.ts3rec>
"""
import struct
import sys
from collections import Counter

import numpy as np

import ts3rec

SIM_BONES = ['b__ROOT__', 'b__Pelvis__', 'b__Spine0__', 'b__Spine1__', 'b__Spine2__', 'b__Neck__', 'b__Head__',
             'b__L_Thigh__', 'b__R_Thigh__', 'b__L_Calf__', 'b__R_Calf__', 'b__L_Foot__', 'b__R_Foot__',
             'b__L_UpperArm__', 'b__R_UpperArm__', 'b__L_Forearm__', 'b__R_Forearm__', 'b__L_Hand__', 'b__R_Hand__',
             'b__ROOT_bind__', 'b__L_Clavicle__', 'b__R_Clavicle__']


def fnv32(name: str) -> int:
    h = 0x811C9DC5
    for c in name.lower().encode('ascii'):
        h = (h * 0x01000193) & 0xFFFFFFFF
        h ^= c
    return h


def main(path: str) -> int:
    rec = ts3rec.read(path)
    hashes = {fnv32(n): n for n in SIM_BONES}
    print(f'{len(rec.poses)} poses, {len(rec.rigs)} rigs, {len(rec.objs)} objects')
    hits = Counter()
    named = {}
    for rig in rec.rigs.values():
        for i, e in enumerate(rig.entries):
            for off in range(0, len(e) - 3, 4):
                v = struct.unpack_from('<I', e, off)[0]
                if v in hashes:
                    hits[off] += 1
                    named[(rig.rig, i)] = hashes[v]
    print('hash offset hits:', dict(hits))
    if not hits:
        return 1
    off = hits.most_common(1)[0][0]
    sim_rigs = {r for (r, _) in named}
    for rig_ptr in sim_rigs:
        idx = {n: i for (r, i), n in named.items() if r == rig_ptr}
        poses = [p for p in rec.poses if p.rig == rig_ptr and p.obj]
        if not poses:
            continue
        p = poses[len(poses) // 2]
        m = p.matrices
        print(f'rig 0x{rig_ptr:08X}: {len(rig_entries := rec.rigs[rig_ptr].entries)} bones, '
              f'{len(poses)} poses, {len({x.obj for x in poses})} objects, hash at +0x{off:X}')
        for name in ('b__ROOT__', 'b__Pelvis__', 'b__Head__', 'b__L_Hand__', 'b__R_Hand__', 'b__L_Foot__'):
            if name in idx:
                print(f'   {name:14s} row3 {np.round(m[idx[name], 3], 3)}  col3 {np.round(m[idx[name], :, 3], 3)}')
        print('   world row3', np.round(p.world[3], 3), 'col3', np.round(p.world[:, 3], 3))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
