"""Checks engine.jazz.request against a .ts3rec file (version 7): every clip the game asked an object to play that
is a Play node of one of the recorded state machines must have been asked the way the node says (priority, blend
times, loops, interruptible flag, held pose; the mirror flag follows the actor operations around the node).

    python tools/jazzplay.py <file.ts3rec> <object id, hex>

Clips that are in no machine come from elsewhere (idles, facial overlays): they are listed, not checked."""
from __future__ import annotations

import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import timeline
import ts3rec
from engine import jazz, pkg
from sequence import LENGTH_AT, MIRRORED_AT, OWNER_ID_AT

INTERRUPTIBLE_AT = 0x2A     # in the clip controller's state


def play_nodes(rec: ts3rec.Recording) -> dict[tuple, list]:
    """Clip key -> the Play nodes of the machines the recording acquired, each with whether an actor operation
    right above it mirrors its actor."""
    found: dict[tuple, list] = {}
    seen = set()
    for call in rec.jazz:
        instance = call.args[2] | call.args[3] << 32 if call.name.startswith('AcquireDriver') else None
        data = pkg.jazz().get(pkg.STATE_MACHINE, instance) if instance not in seen | {None} else None
        seen.add(instance)
        chunks = jazz.read(data).chunks if data else ()
        mirrors = {id(node): chunk.operand != 0 for chunk in chunks
                   if chunk.kind == 'AcOp' and chunk.operation == jazz.SET_MIRROR for node in chunk.next}
        for chunk in chunks:
            if chunk.kind == 'Play':
                found.setdefault(chunk.clip, []).append((chunk, mirrors.get(id(chunk))))
    return found


def asked(a: ts3rec.Anim) -> tuple:
    f, s = a.floats(), a.clip_state
    return (a.args[0], f[3], f[4], struct.unpack_from('<I', s, LENGTH_AT + 4)[0], bool(s[INTERRUPTIBLE_AT]),
            bool(a.args[8] & 0xFF))


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    rec, obj = ts3rec.read(sys.argv[1]), int(sys.argv[2], 16)
    nodes, name = play_nodes(rec), timeline.Namer()
    equal = different = elsewhere = 0
    for a in rec.anims:
        if a.kind != 'play' or not a.clip or struct.unpack_from('<Q', a.raw, OWNER_ID_AT)[0] != obj:
            continue
        label = f'{a.frame} {name(struct.pack("<IIQ", *a.clip))}'
        mirrored = bool(a.clip_state[MIRRORED_AT])
        choices = nodes.get(a.clip)
        if not choices:
            elsewhere += 1
            print(label, 'in no machine')
            continue
        ok = False
        for node, mirrors in choices:
            r = jazz.request(node, mirrored)
            want = (r.priority, r.blend_in, r.blend_out, r.loops, r.interruptible, r.hold)
            same = struct.pack('<i2fI2?', *want) == struct.pack('<i2fI2?', *asked(a))
            ok |= same and mirrors in (None, mirrored)
        equal += ok
        different += not ok
        if not ok:
            print(label, 'asked', asked(a), 'mirrored' if mirrored else '', 'nodes',
                  [(n.flags, n.blend_in, n.blend_out, m) for n, m in choices])
    print('equal', equal, 'different', different, 'in no machine', elsewhere)
    return 1 if different else 0


if __name__ == '__main__':
    sys.exit(main())
