"""Which Jazz machine each driver handle of a .ts3rec file runs: the machines that hold the states the scripts ask
and the driver's turns name, and the clips its updates played (or an age variant of them, or a machine with
clip patterns). Parameters the scripts set and the machine declares rank them.

    python tools/whichmachine.py <file.ts3rec> [handle, hex ...]

An AcquireDriver call in the recording names the machine outright; this is for drivers acquired before it."""
from __future__ import annotations

import bisect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import jazzwalk
import ts3rec
from engine import jazz, pkg


def machines() -> dict[int, tuple[set, set, set, bool]]:
    """Machine instance -> state names, parameter names, Play clips, whether a Play names its clip by pattern."""
    out = {}
    lib = pkg.jazz()
    for (rtype, instance), e in lib.by_key.items():
        if rtype != pkg.STATE_MACHINE:
            continue
        try:
            m = jazz.read(pkg.read(e))
        except (ValueError, NotImplementedError):
            continue
        plays = [c for c in m.chunks if c.kind == 'Play']
        out[instance] = ({c.name for c in m.chunks if c.kind == 'S_St'},
                         {c.name for c in m.chunks if c.kind == 'S_PD'}, {c.clip for c in plays},
                         any(c.clip[2] & 0xFFFFFFFF == jazz.PATTERN for c in plays))
    return out


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 64
    rec = ts3rec.read(sys.argv[1])
    only = {int(h, 16) for h in sys.argv[2:]}
    calls = [j for j in rec.jazz if j.frame is not None]
    drivers = jazzwalk.game_drivers(rec, calls)
    turns = [i for i in rec.inside if i.kind == 'actor' and i.frame is not None]
    # A play belongs to the driver whose update started last before it (as in jazzwalk).
    updates = sorted((i.qpc, i.self) for i in rec.inside if i.kind == 'driver')
    starts = [q for q, _ in updates]
    played: dict[int, set] = {}
    for a in rec.anims:
        if a.kind == 'play' and a.clip is not None and (k := bisect.bisect_right(starts, a.qpc) - 1) >= 0:
            played.setdefault(updates[k][1], set()).add(a.clip)
    handles: dict[int, tuple[set, set, set]] = {}
    for j in calls:
        if j.args and j.name in ('EnterState', 'RequestState', 'SetParam', 'SetParamString', 'SetActor'):
            states, params, objects = handles.setdefault(j.args[0], (set(), set(), set()))
            if j.name in ('EnterState', 'RequestState'):
                states.add(j.args[2])
            elif j.name == 'SetActor':
                objects.add(j.args[2] | j.args[3] << 32)
            else:
                params.add(j.args[1])
    known = machines()
    for handle, (states, params, objects) in handles.items():
        driver = drivers.get(handle)
        if driver is None or only and handle not in only:
            continue
        states |= {s for i in turns if i.self == driver for s in i.states if s}
        clips = played.get(driver, set())
        fits = []
        for instance, (names, declared, own, pattern) in known.items():
            if not states <= names:
                continue
            mine = {c for c in clips if c in own or jazzwalk.adult(c, own) in own}
            if mine == clips or pattern:
                fits.append((len(mine), len(params & declared), instance))
        fits.sort(reverse=True)
        print(f'{handle:08X} objects {" ".join(f"{o:016X}" for o in sorted(objects))} driver {driver:X}: '
              f'{len(states)} states, {len(clips)} clips, {len(fits)} machines '
              + ' '.join(f'{i:016X} ({c} clips, {p} params)' for c, p, i in fits[:5]))
    return 0


if __name__ == '__main__':
    sys.exit(main())
