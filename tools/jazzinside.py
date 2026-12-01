"""What happens inside the Jazz driver for one object of a .ts3rec file (format 8), in time order:
python tools/jazzinside.py <file.ts3rec> <object id hex> [first frame] [last frame] [-q]

Lines are `frame what`: the object's plays, its animation steps, the scripts' state requests and the calls inside
the driver (see ts3rec.Inside). An inner line gives the actor, its wait state before and after, the name hashes of
its current, loop, next and target states and, for a watcher call, the clip's controller id, the notification
bytes, the clip the watcher waits for, and the clip's time and duration. All actors of the recording are listed
(the link from an actor to its object is not recorded): keep the ones whose plays follow. -q leaves out the
progress calls that change nothing."""
from __future__ import annotations

import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import timeline
import ts3rec


def lines(rec: ts3rec.Recording, obj: int, first: int, last: int, quiet: bool):
    name = timeline.Namer()
    as_float = lambda bits: struct.unpack('<f', struct.pack('<I', bits))[0]
    events, comps = [], set()
    for a in rec.anims:
        if a.kind == 'play' and struct.unpack_from('<Q', a.raw, 0x38)[0] == obj:
            comps.add(a.self)
            clip = name(struct.pack('<IIQ', *a.clip))[4:] if a.clip else ''
            events.append((a.qpc, a.frame, f'PLAY priority {a.args[0]} mode {a.args[2]} {clip}'))
    events += [(s.qpc, s.frame, f' step {s.dt:.6f}') for s in rec.steps if s.comp in comps]
    events += [(j.qpc, j.frame, f'  script {j.name} ' + ' '.join(f'{x:08X}' for x in j.args[:4]))
               for j in rec.jazz if j.name == 'RequestState']
    for i in rec.inside:
        v = i.values
        if i.kind == 'set_state':
            what = f'ask {v[0] - (v[0] >> 31 << 32)} -> {v[1]}'
        elif i.kind == 'driver':
            what = f'pending {v[0] // 12} flags {v[1]:08X}'
        elif i.kind == 'actor':
            what = ''
        else:
            if quiet and i.kind == 'progress' and i.wait[0] == i.wait[1]:
                continue
            what = (f'controller {v[0]:X} notification {v[1]:08X} waits for {v[2]:X} target {v[3]} '
                    f'time {as_float(v[4]):.7f} of {as_float(v[5]):.7f}')
        states = ' '.join(f'{x:08X}' for x in i.states)
        events.append((i.qpc, i.frame, f'    {i.kind:9} {i.self:08X} actor {i.actor:08X} wait {i.wait[0]}->'
                                       f'{i.wait[1]} [{states}] {what}'))
    for _, frame, text in sorted(events, key=lambda e: e[0]):
        if frame is not None and first <= frame <= last:
            yield f'{frame} {text}'


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if a != '-q']
    if len(args) < 2:
        sys.exit(__doc__)
    for line in lines(ts3rec.read(args[0]), int(args[1], 16), int(args[2]) if len(args) > 2 else 0,
                      int(args[3]) if len(args) > 3 else 1 << 30, '-q' in sys.argv):
        print(line)
