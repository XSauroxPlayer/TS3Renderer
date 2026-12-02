"""Checks engine/driver.py against a .ts3rec file (version 7 or 8): replays one Jazz driver of one object from the
scripts' calls the game recorded (SetParam, EnterState, RequestState), with the object's other plays and its
animation steps, and compares every play the driver makes with the game's: frame, clip, mode and request.

    python tools/jazzwalk.py <file.ts3rec> <object id, hex> <machine instance, hex>

The game's chance (Random nodes, the choice among paths) is not computed: the choices are searched, depth first, for
a sequence that reproduces the recorded plays; the search fails if none does. A clip takes one tick to load. With a
version 8 recording the actor's turns (frame, states at entry, wait) are compared too."""
from __future__ import annotations

import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import jazzplay
import timeline
import ts3rec
from engine import clip as clipmod
from engine import driver as drv
from engine import jazz, pkg
from engine import sequence as sq
from engine.f32 import F
from sequence import OWNER_ID_AT, controller

MOVES = 2           # bit of the clip resource's flags (header +0x1C): the clip carries its object along


class NeedChoice(Exception):
    def __init__(self, weights):
        self.weights = weights


class Diverged(Exception):
    pass


def clip_info(lib):
    cache = {}

    def info(key):
        if key not in cache:
            data = lib.get(key[0], key[2])
            c = clipmod.read(data)
            moves = bool(struct.unpack_from('<I', data, 0x1C)[0] & MOVES)
            cache[key] = (F(F(c.frame_count - 1) * F(c.frame_duration)), moves)
        return cache[key]
    return info


class Replay:
    """The recording cut to what one driver needs."""

    def __init__(self, rec: ts3rec.Recording, obj: int, instance: int):
        self.rec, self.obj = rec, obj
        self.machine = jazz.read(pkg.jazz().get(pkg.STATE_MACHINE, instance))
        clips = {c.clip for c in self.machine.chunks if c.kind == 'Play'}
        calls = [j for j in rec.jazz if j.frame is not None]
        start = next(i for i, j in enumerate(calls) if j.name.startswith('AcquireDriver')
                     and (j.args[0] | j.args[1] << 32) == obj and (j.args[2] | j.args[3] << 32) == instance)
        self.handle = calls[start + 1].args[0]
        self.first = calls[start].frame
        mine = [a for a in rec.anims if not a.kind.startswith('seq') and a.frame is not None
                and struct.unpack_from('<Q', a.raw, OWNER_ID_AT)[0] == obj]
        comps = {a.self for a in mine}
        release = next((j.frame for j in calls[start:] if j.name == 'ReleaseDriver' and j.args[0] == self.handle),
                       None)
        self.last = release if release is not None else max(a.frame for a in mine)
        self.ours = [a for a in mine if a.kind == 'play' and a.clip in clips and self.first <= a.frame <= self.last]
        ours = {id(a) for a in self.ours}
        events = [(a.qpc, 'anim', a) for a in mine if id(a) not in ours]
        events += [(s.qpc, 'step', s) for s in rec.steps if s.comp in comps and s.frame is not None]
        events += [(j.qpc, 'call', j) for j in calls if j.args and j.args[0] == self.handle]
        self.events = sorted((e for e in events if e[2].frame <= self.last), key=lambda e: e[0])
        self.clip_info = clip_info(pkg.game())
        # Version 8: the frames the game updated this driver. An update the model does not schedule comes from
        # outside the machine (it is forced, and counted).
        names = {c.name for c in self.machine.states}
        turn = next((i for i in rec.inside if i.kind == 'actor' and any(h in names for h in i.states)), None)
        self.sim_actor, self.driver = (turn.actor, turn.self) if turn else (None, None)
        self.game_updates = {i.frame for i in rec.inside if i.kind == 'driver' and i.self == self.driver}

    def recorded(self, a: ts3rec.Anim) -> tuple:
        return a.frame, a.clip, a.args[2], jazzplay.asked(a), bool(a.clip_state[0x29])

    def run(self, choices: list[int], check: bool = True):
        """Replays with these choices. Raises NeedChoice when it needs one more, Diverged when a play differs."""
        used = iter(choices)

        def choose(kind, weights):
            try:
                return next(used)
            except StopIteration:
                raise NeedChoice(weights) from None

        d = drv.Driver(self.machine, self.clip_info, choose)
        self.end = None
        tracks = sq.Tracks(sim=True)
        actor, live = None, {}
        want = [self.recorded(a) for a in self.ours]
        made = []

        def watch():
            for ident, c in drv.live(tracks).items():
                if isinstance(c, drv.Watched):
                    live.setdefault(ident, c)

        at, frame = 0, self.events[0][2].frame
        self.forced = []
        while frame <= self.last:
            if frame in self.game_updates and not d.scheduled:
                d.scheduled = True
                self.forced.append(frame)
            d.tick(frame)
            watch()
            while at < len(self.events) and self.events[at][2].frame <= frame:
                _, kind, e = self.events[at]
                at += 1
                if kind == 'step':
                    watch()
                    tracks.update(e.dt)
                    gone = drv.live(tracks)
                    for ident, c in list(live.items()):
                        if ident not in gone:
                            del live[ident]
                            if not c.over:
                                c.over = True
                                c.watcher.ended(c)
                elif kind == 'anim':
                    if e.kind == 'play':
                        f = e.floats()
                        tracks.play(e.args[0], e.args[2], controller(e), f[3], f[4], hold=bool(e.args[8]),
                                    sync=e.args[6], wait=e.args[7] == 1)
                    else:
                        tracks.stop(None if e.kind == 'stop_all' else e.args[0])
                elif e.name == 'SetActor':
                    if e.args[2] | e.args[3] << 32 == self.obj and actor is None:
                        actor = d.bind(e.args[1], tracks)
                elif e.name in ('SetParam', 'SetParamString'):
                    d.set_param(e.args[1], e.args[2])
                elif e.name == 'EnterState' and actor is not None and e.args[1] == actor.name:
                    d.enter_state(actor, e.args[2])
                elif e.name == 'RequestState' and actor is not None and e.args[1] == actor.name:
                    d.request_state(actor, e.args[2], e.args[3])
                watch()
            plays = [(f, x) for f, what, x in d.log if what == 'play']
            made = [(f, r.clip, mode, (r.priority, r.blend_in, r.blend_out, r.loops, r.interruptible, r.hold),
                     r.mirrored) for f, (r, mode) in plays]
            if self.end is None and actor is not None and finished(actor):
                self.end = frame
            if check:
                upto = [w for w in want if w[0] <= frame and (self.end is None or w[0] <= self.end)]
                if not same(made, upto):
                    raise Diverged(frame)
            frame += 1
        return d, made, want


def finished(actor: drv.Actor) -> bool:
    """In an exit state with an empty graph, with nowhere to go: the driver cannot play any more."""
    s = actor.current
    return (s is not None and bool(s.chunk.flags & jazz.EXIT) and not (s.graph and s.graph.children)
            and actor.target is None and actor.next is None and not actor.requests)


def same(made, want) -> bool:
    if len(made) != len(want):
        return False
    for m, w in zip(made, want):
        if m[:3] != w[:3] or m[4] != w[4]:
            return False
        if struct.pack('<i2fI2?', *m[3]) != struct.pack('<i2fI2?', *w[3]):
            return False
    return True


def search(replay: Replay, limit: int = 20000) -> list[int] | None:
    """Depth first, the likelier outcomes first."""
    tried = 0
    replay.best = (-1, [])

    def go(prefix):
        nonlocal tried
        tried += 1
        if tried > limit:
            raise SystemExit(f'no choices found in {limit} runs')
        try:
            replay.run(prefix)
            return prefix
        except Diverged as e:
            if e.args[0] > replay.best[0]:
                replay.best = (e.args[0], prefix)
            return None
        except NeedChoice as need:
            order = sorted(range(len(need.weights)), key=lambda i: -need.weights[i])
            for i in order:
                found = go(prefix + [i])
                if found is not None:
                    return found
            return None

    found = go([])
    print('runs', tried)
    return found


def inner(replay: Replay, d: drv.Driver) -> int:
    """Version 8: the actor's turns and the driver's updates against the game's. Returns the differences."""
    if replay.driver is None:
        return 0
    actor, me = replay.sim_actor, replay.driver
    print('driver updates from outside the machine:', ' '.join(map(str, replay.forced)) or 'none')
    end = replay.end if replay.end is not None else replay.last
    game_turns = [(i.frame, tuple(i.states), i.wait[0]) for i in replay.rec.inside
                  if i.kind == 'actor' and i.actor == actor and i.frame <= end]
    game_updates = [i.frame for i in replay.rec.inside if i.kind == 'driver' and i.self == me and i.frame <= end]
    hashes = lambda t: tuple(0 if s is None else s.name for s in t)
    my_turns = [(f, hashes(x[:4]), x[4]) for f, what, x in d.log if what == 'turn' and f <= end]
    my_updates = [f for f, what, _ in d.log if what == 'update' and f <= end]
    differences = 0
    for label, mine, game in (('turns', my_turns, game_turns), ('updates', my_updates, game_updates)):
        equal = mine == game
        differences += not equal
        print(label, len(mine), 'equal' if equal else f'DIFFERENT from the game, {len(game)}')
        if not equal:
            k = next((k for k, (a, b) in enumerate(zip(mine, game)) if a != b), min(len(mine), len(game)))
            for a, b in list(zip(mine + [None] * 3, game + [None] * 3))[max(0, k - 2):k + 3]:
                print('   engine', a, '  game', b)
    return differences


def main() -> int:
    if len(sys.argv) != 4:
        print(__doc__)
        return 2
    rec = ts3rec.read(sys.argv[1])
    replay = Replay(rec, int(sys.argv[2], 16), int(sys.argv[3], 16))
    name = timeline.Namer()
    choices = search(replay)
    if choices is None:
        # show how far the closest run went: the run without a search, choosing the likeliest outcome
        frame, prefix = replay.best
        print(f'no sequence of choices reproduces the plays; the furthest run fails at frame {frame}, choices {prefix}')
        try:
            d, made, want = replay.run(prefix, check=False)
        except NeedChoice:
            return 1
        for m, w in zip(made + [None] * len(want), want + [None] * len(made)):
            if m is None and w is None:
                break
            show = lambda x: '-' if x is None else f'{x[0]} mode {x[2]} {name(struct.pack("<IIQ", *x[1]))}'
            print(f'{show(m):60} {show(w)}' + ('' if m and w and same([m], [w]) else '   <<'))
        for f, what, x in d.log:
            if what != 'update' and frame - 40 <= f <= frame + 2:
                print(f, what, x if what == 'turn' else (x[1], name(struct.pack('<IIQ', *x[0].clip))))
        return 1
    d, made, want = replay.run(choices, check=False)
    after = [w for w in want if replay.end is not None and w[0] > replay.end]
    want = [w for w in want if w not in after]
    print('choices', choices)
    for m in made:
        print(f'{m[0]} mode {m[2]} {name(struct.pack("<IIQ", *m[1]))}' + (' mirrored' if m[4] else ''))
    print('plays', len(made), 'equal' if same(made, want) else 'DIFFERENT')
    differences = inner(replay, d)
    if after:
        print(f'after the actor left the machine at frame {replay.end}, not compared:',
              ', '.join(f'{w[0]} {name(struct.pack("<IIQ", *w[1]))}' for w in after))
    return 0 if same(made, want) and not differences else 1


if __name__ == '__main__':
    sys.exit(main())
