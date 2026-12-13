"""Checks engine/driver.py against a .ts3rec file (version 7 or 8): replays one Jazz driver of one object from the
scripts' calls the game recorded (SetParam, EnterState, RequestState), with the object's other plays and its
animation steps, and compares every play the driver makes with the game's: frame, clip, mode and request.

    python tools/jazzwalk.py <file.ts3rec> <object id, hex> <machine instance, hex> [driver handle, hex]

A driver acquired before the recording needs its handle (the first argument of the scripts' calls on it); its
actor starts where its first recorded turn finds it (version 8).

The game's chance (Random nodes, the choice among paths) is not computed: the choices are searched, the likeliest first, for
a sequence that reproduces the recorded plays; the search fails if none does. A clip takes one tick to load, or none if
the game already held it (searched too). With a version 8 recording the actor's turns (frame, states at entry, wait)
are compared too."""
from __future__ import annotations

import bisect
import heapq
import itertools
from collections import Counter
import math
import struct
import sys
from dataclasses import dataclass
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
from sequence import OWNER_ID_AT, RESET_VTABLE, controller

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
            if data is None:
                raise Diverged(-1)      # a clip the game does not have: not the way it went
            c = clipmod.read(data)
            moves = bool(struct.unpack_from('<I', data, 0x1C)[0] & MOVES)
            cache[key] = (F(F(c.frame_count - 1) * F(c.frame_duration)), moves, clipmod.last_needed_event(data))
        return cache[key]
    return info


# How many ticks a clip takes to load: usually one, none if the game holds it already, sometimes two (the carry
# machine's a_idle_JazzUtility, preloaded at 4132, plays at 4134).
LOAD_TICKS, LOAD_WEIGHTS = (1, 0, 2), [3.0, 1.0, 0.25]
REPLAY_ONLY = ('held', 'left loop')     # choices about the state before the recording, not the driver's


@dataclass
class _Bridge:
    frame: int
    actor: int


@dataclass
class _Wait:
    frame: int
    wait: int


WATCHER_KINDS = ('started', 'progress', 'ended')


def old_clips(rec: ts3rec.Recording, actor: int, frame: int) -> list[tuple[int, F, F]]:
    """(tick, duration, time) of the clips a game actor's watcher heard of before this tick and that had not ended
    by then, from the first notification of each: a clip is heard of when it starts, and in its last 35 ticks. Empty
    if one of them is not a ClipController (no duration)."""
    as_float = lambda bits: F(struct.unpack('<f', struct.pack('<I', bits))[0])
    heard = {}
    for i in rec.inside:
        if i.kind in WATCHER_KINDS and i.actor == actor and i.frame is not None and i.frame < frame:
            heard.setdefault(i.values[0], [i.frame, as_float(i.values[5]), as_float(i.values[4]), False])
            heard[i.values[0]][3] |= i.kind == 'ended'
    clips = sorted((f, d, t) for f, d, t, ended in heard.values() if not ended)
    return [] if any(d <= 0 for _, d, _ in clips) else clips


def watcher_waits(rec: ts3rec.Recording, actor: int) -> list[tuple[int, _Wait]]:
    """(time, wait) of every wait state a clip's notification gave this game actor. A call is written when it returns,
    so the record that encloses a SetState is the first one written after it that started before it."""
    found = []
    inside = rec.inside
    for k, i in enumerate(inside):
        if i.kind != 'set_state' or i.self != actor or i.frame is None:
            continue
        parent = next((j for j in itertools.islice(inside, k + 1, None) if j.thread == i.thread and j.qpc < i.qpc),
                      None)
        if parent is not None and parent.kind in WATCHER_KINDS:
            found.append((i.qpc, _Wait(i.frame, i.wait[1])))
    return found


def game_drivers(rec: ts3rec.Recording, calls: list) -> dict[int, int]:
    """Handle -> game driver. In the order the scripts first enter or ask a state of each handle, the first driver not
    yet taken that turns an actor heading to that state after the call. Two bridges requested in the same tick are
    told apart this way (the social driver of `20261204-102424_hug`): the drivers do not turn in the order of the
    requests."""
    key = id(rec)
    if key in _drivers:
        return _drivers[key]
    first = {}
    for j in calls:
        if j.args and j.name in ('EnterState', 'RequestState') and j.args[0] not in first:
            first[j.args[0]] = j
    turns = [i for i in rec.inside if i.kind == 'actor' and i.frame is not None]
    found, taken = {}, set()
    for handle, j in sorted(first.items(), key=lambda kv: kv[1].qpc):
        i = next((i for i in turns if i.qpc >= j.qpc and i.states[3] == j.args[2] and i.self not in taken), None)
        if i:
            taken.add(i.self)
            found[handle] = i.self
    _drivers[key] = found
    return found


_drivers: dict[int, dict[int, int]] = {}


AGE_PARAMS = {jazz.ACTOR_X: (jazz.X_AGE, jazz.X_SPECIES), jazz.ACTOR_Y: (jazz.Y_AGE, jazz.Y_SPECIES)}


def sim_ages(calls: list, obj: int, actor: int) -> dict[int, int]:
    """The age and species parameters of the driver's actor, as the scripts set them on any driver of the same object
    (the Sim's age is the Sim's): a driver acquired before the recording has its own set before it, unknown. The
    elder Samuel of `20261204-102424_hug` is set Elder on his routing driver; searched, his idle took the child's
    variant of a_idleBlend_16frames_x."""
    bound = {}
    for j in calls:
        if j.name == 'SetActor' and (j.args[2] | j.args[3] << 32) == obj and j.args[1] in AGE_PARAMS:
            bound.setdefault(j.args[0], j.args[1])
    found = {}
    for j in calls:
        if j.name == 'SetParam' and j.args[0] in bound:
            age, species = AGE_PARAMS[bound[j.args[0]]]
            if j.args[1] in (age, species):
                found.setdefault((j.args[1] == species, j.args[2]), None)
    mine = AGE_PARAMS.get(actor, AGE_PARAMS[jazz.ACTOR_X])
    out = {}
    for (is_species, value) in found:
        out.setdefault(mine[is_species], value)
    return out


class Replay:
    """The recording cut to what one driver needs."""

    def __init__(self, rec: ts3rec.Recording, obj: int, instance: int, handle: int | None = None):
        self.rec, self.obj = rec, obj
        self.machine = jazz.read(pkg.jazz().get(pkg.STATE_MACHINE, instance))
        clips = {c.clip for c in self.machine.chunks if c.kind == 'Play'}
        calls = [j for j in rec.jazz if j.frame is not None]
        start = next((i for i, j in enumerate(calls) if j.name.startswith('AcquireDriver')
                      and (j.args[0] | j.args[1] << 32) == obj and (j.args[2] | j.args[3] << 32) == instance), None)
        before = start is None
        if not before:
            # AcquireDriver may finish later and does not return the handle: the first SetActor of the object
            # names it.
            self.handle = next(j.args[0] for j in calls[start:]
                               if j.name == 'SetActor' and (j.args[2] | j.args[3] << 32) == obj)
            self.first = calls[start].frame
        elif handle is None:
            raise SystemExit('the driver was acquired before the recording: give its handle')
        else:
            # Acquired before the recording: the actor is bound from the start, where its first turn says it was.
            self.handle, start = handle, 0
        # Every object the scripts bind to this driver: its plays go to that object's tracks.
        self.objects = {obj} | {j.args[2] | j.args[3] << 32 for j in calls[start:]
                                if j.name == 'SetActor' and j.args[0] == self.handle}
        owner = lambda a: struct.unpack_from('<Q', a.raw, OWNER_ID_AT)[0]
        # And every object whose requests wait for a master on one of those: a master someone waits for does not
        # advance in the step it starts (the fridge door for the Sim's openDoor, seen from the carry machine).
        while True:
            masters = {a.args[1] for a in rec.anims if a.kind == 'play' and owner(a) in self.objects}
            more = {owner(a) for a in rec.anims if a.kind == 'play' and a.args[7] == 1 and a.args[6] in masters}
            if more <= self.objects:
                break
            self.objects |= more
        sims = {m.object_id for m in ts3rec.manifest(rec) if m.cls.endswith('.Sim')}
        self.sims = {o: o == obj or o in sims for o in self.objects}
        mine = [a for a in rec.anims if not a.kind.startswith('seq') and a.frame is not None
                and owner(a) in self.objects]
        if before:
            self.first = min(a.frame for a in mine if owner(a) == obj)
        self.comps = {a.self: owner(a) for a in mine}
        # The clips of Play nodes that a pattern names come from the scripts' strings, as they are set over time.
        strings = {}
        for j in calls:
            if j.name == 'SetParamString' and j.args[0] == self.handle:
                strings[j.args[1]] = j.strings[0]
                clips |= {k for c in self.machine.chunks if c.kind == 'Play'
                          if (k := jazz.clip_key(c, strings)) is not None}
        release = next((j for j in calls[start:] if j.name == 'ReleaseDriver' and j.args[0] == self.handle), None)
        self.last = release.frame if release is not None else max(a.frame for a in mine if owner(a) == obj)
        # Version 8: the game's driver is the one whose actor first heads for the state this handle first asks
        # for; the frames the game updated it. An update the model does not schedule comes from outside the
        # machine (it is forced, and counted).
        names = {c.name for c in self.machine.states}
        ask = next(j for j in calls if j.args and j.args[0] == self.handle and j.name in ('EnterState', 'RequestState'))
        self.actor_name = ask.args[1]
        # An exit state left before the scripts' last request is not the end (an idle driver enters A0482D0D, then
        # is asked for its loop).
        self.last_ask = max(j.frame for j in calls if j.args and j.args[0] == self.handle
                            and j.name in ('EnterState', 'RequestState'))
        heading = [i for i in rec.inside if i.kind == 'actor' and i.frame is not None and i.qpc >= ask.qpc
                   and i.states[3] == ask.args[2] and all(h in names for h in i.states if h)]
        # Several drivers of the same machine may head there (the idles of two Sims): the one whose updates played
        # on this object first (the child's idle 20E62B62 in `20261209-193924_child`, after Jennifer's).
        played = {self.updating(a.qpc) for a in mine
                  if owner(a) == obj and a.clip is not None and (a.clip in clips or adult(a.clip, clips) in clips)}
        turn = next((i for i in heading if i.self in played), heading[0] if heading else None)
        self.driver = turn.self if turn else None
        # The game's actors that ever have a state, in the order the driver turns them, which is the order of their
        # names; the scripts name those actors in EnterState and RequestState.
        seen = []
        for i in rec.inside:
            if i.kind == 'actor' and i.self == self.driver and any(i.states) and i.actor not in seen:
                seen.append(i.actor)
        named = sorted({j.args[1] for j in calls[start:] if j.args and j.args[0] == self.handle
                        and j.name in ('EnterState', 'RequestState')})
        self.game_actor = dict(zip(named, seen)) if len(named) == len(seen) else {self.actor_name: turn.actor} if turn else {}
        self.sim_actor = self.game_actor.get(self.actor_name)
        self.game_updates = {i.frame for i in rec.inside if i.kind == 'driver' and i.self == self.driver}
        self.update_counts = Counter(i.frame for i in rec.inside if i.kind == 'driver' and i.self == self.driver)
        self.game_turns = {name: {i.frame for i in rec.inside if i.kind == 'actor' and i.actor == actor}
                           for name, actor in self.game_actor.items()}
        # A Stop node plays the reset controller on the track of the machine or of its node.
        resets = {c.priority if c.flags & jazz.OWN_PRIORITY else self.machine.priority
                  for c in self.machine.chunks if c.kind == 'Stop'}
        # A driver from before the recording is replayed from its first turn at or after its object's first play
        # (below); what it played before that turn came from a graph run before it and is not compared (the elder
        # Samuel's e_idle_neutral_loop_2, chosen at 3683 and played at 3684 in `20261202-093221_hug`).
        start = None
        if before and turn is not None:
            turns = [i for i in rec.inside if i.kind == 'actor' and i.actor == turn.actor and i.frame is not None]
            start = next((i for i in turns if i.frame >= self.first), turns[0])
        self.ours = [a for a in mine if a.kind == 'play' and self.first <= a.frame <= self.last
                     and (start is None or a.qpc >= start.qpc)
                     # The pool may give the released driver to the next one in the same tick (EA6723E0 at 5267 in
                     # `20261202-090143_sit`).
                     and (release is None or a.qpc < release.qpc)
                     and (a.clip in clips or adult(a.clip, clips) in clips
                          or a.controller_vtable == RESET_VTABLE and a.args[0] in resets)
                     and (self.driver is None or self.updating(a.qpc) == self.driver)]
        # (Version 8: a driver plays only in its updates; a clip of this machine played outside them comes from
        # another driver that has it too, such as the carry machine after the fridge, or Pablo's routing driver in
        # the same tick as Samuel's at 46363 in `20261204-102424_hug`.)
        ours = {id(a) for a in self.ours}
        events = [(a.qpc, 'anim', a) for a in mine if id(a) not in ours]
        events += [(s.qpc, 'step', s) for s in rec.steps if s.comp in self.comps and s.frame is not None]
        events += [(j.qpc, 'call', j) for j in calls if j.args and j.args[0] == self.handle]
        events += [(qpc, 'bridge', j) for qpc, j in self.bridges(calls)]
        # A driver from before the recording may wait for a clip it played before: what that clip's notifications
        # did to its actor's wait is taken from the game (the face of D43300F42DCF7C00 in `20261204-102424_hug`,
        # freed at 46291 by a clip queued before the recording).
        if before and turn is not None and start is not None:
            events += [(qpc, 'wait', w) for qpc, w in watcher_waits(rec, start.actor) if qpc > start.qpc]
        self.events = sorted((e for e in events if e[2].frame <= self.last), key=lambda e: e[0])
        # Events of a tick that the game logged before the driver's first update there come before that update: a
        # bridge that frees its actor (the first of the two bridges of the social driver at 46720 in
        # `20261204-102424_hug`), the scripts' calls of a driver acquired and asked in the tick it first updates
        # (20FB8E7D at 3992 in `20261202-093221_hug`).
        self.first_update = {}
        for i in rec.inside:
            if i.kind == 'driver' and i.self == self.driver:
                self.first_update.setdefault(i.frame, i.qpc)
        self.lib = pkg.game()
        self.clip_info = clip_info(self.lib)
        self.initial = None
        if before:
            if turn is None:
                raise SystemExit('the driver was acquired before the recording and has no recorded turn')
            # Where it is when the replay starts: its first turn from then on (the actor may have turned before).
            first = start
            self.initial = first.states[0], first.states[1], first.states[2], first.wait[0]
            self.initial_frame = first.frame
            # Since 2026-12-09 an actor's turn records its dword at +0x70 (+0x72 heading, +0x73 left its loop);
            # older files have 0 in every turn.
            has_bytes = any(i.kind == 'actor' and (i.values[0] or i.values[1]) for i in rec.inside)
            self.initial_bytes = first.values[0] if has_bytes else None
            if not first.states[0]:     # not in a state yet: the scripts bind it and enter its first state
                self.initial = None
        # The clips its track played before, from when its watcher first heard of them. Their blends are not
        # recorded: taken as the machine's commonest blend out.
        self.old = old_clips(rec, start.actor, self.initial_frame) if self.initial else []
        outs = Counter(c.blend_out for c in self.machine.chunks if c.kind == 'Play' and c.flags & jazz.BLEND_OUT)
        self.old_blend = outs.most_common(1)[0][0] if outs else 0.0
        self.ages = sim_ages(calls, obj, self.actor_name)

    def updating(self, qpc: int) -> int | None:
        """The driver whose update was the last to start before this time."""
        if not hasattr(self, '_updates'):
            self._updates = sorted((i.qpc, i.self) for i in self.rec.inside if i.kind == 'driver')
            self._update_qpcs = [q for q, _ in self._updates]
        at = bisect.bisect_right(self._update_qpcs, qpc)
        return self._updates[at - 1][1] if at else None

    def bridges(self, calls: list) -> list:
        """A RequestState of another driver with this handle as its bridge frees the bridged actor here when that
        driver's actor enters the requested state: at the first recorded turn of that actor that starts there."""
        found, used = [], set()
        for j in calls:
            if j.name != 'RequestState' or len(j.args) < 7 or j.args[5] != self.handle or j.args[0] == self.handle:
                continue
            # Which game driver has that handle is not recorded: the one game_drivers gives it, else the first actor
            # of another driver, not taken by an earlier bridge, that heads there after the call.
            owner = game_drivers(self.rec, calls).get(j.args[0])
            heads = next((i for i in self.rec.inside if i.kind == 'actor' and i.frame is not None
                          and i.qpc >= j.qpc and i.states[3] == j.args[2] and i.self != self.driver
                          and (i.self == owner if owner else i.actor not in used)), None)
            if heads:
                used.add(heads.actor)
            there = heads and next((i for i in self.rec.inside if i.kind == 'actor' and i.actor == heads.actor
                                    and i.qpc >= heads.qpc and i.states[0] == j.args[2]), None)
            if there is None:
                raise SystemExit(f'the bridge of {j.args[0]:08X} never goes off')
            found.append((there.qpc, _Bridge(there.frame, j.args[6])))
        return found

    def recorded(self, a: ts3rec.Anim) -> tuple:
        if a.clip is None:
            f = a.floats()
            return a.frame, None, a.args[2], (a.args[0], f[3], f[4], 0, False, False), False
        return a.frame, a.clip, a.args[2], jazzplay.asked(a), bool(a.clip_state[0x29])

    def run(self, choices: list[int], check: bool = True):
        """Replays with these choices. Raises NeedChoice when it needs one more, Diverged when a play differs."""
        used = iter(choices)
        self.asked = []
        self.kinds = []         # what each choice decided: the driver's chance and loads, or the replay's unknowns

        def choose(kind, weights):
            try:
                choice = next(used)
            except StopIteration:
                raise NeedChoice(weights) from None
            self.asked.append(weights)
            self.kinds.append(kind)
            return choice

        # How long a clip takes to load is not recorded: searched (LOAD_TICKS).
        d = drv.Driver(self.machine, self.clip_info, choose, lambda clip: LOAD_TICKS[choose('load', LOAD_WEIGHTS)],
                       has=lambda key: (key[0], key[2]) in self.lib.by_key)
        self.end = None
        # One sync registry for every object: a request may wait for a master on another object. The game tells
        # the waiting tracks after the animation step of all components: here after each run of steps.
        sync = sq.SyncRegistry()
        tracks = {o: sq.Tracks(sim=sim, sync=sync) for o, sim in self.sims.items()}
        stepped = False
        owner = lambda a: struct.unpack_from('<Q', a.raw, OWNER_ID_AT)[0]
        actor, live = None, {}
        want = [self.recorded(a) for a in self.ours]
        made = []

        def alive() -> dict:
            return {k: c for t in tracks.values() for k, c in drv.live(t).items()}

        def watch():
            for ident, c in alive().items():
                if isinstance(c, drv.Watched):
                    live.setdefault(ident, c)

        def sweep():
            """A clip the tracks dropped tells its watcher at once (a play NOW cuts it, 4077 in the fridge)."""
            gone = alive()
            for ident, c in list(live.items()):
                if ident not in gone:
                    del live[ident]
                    if not c.over:
                        c.over = True
                        c.watcher.ended(c)

        if self.initial:
            current, loop, after, wait = self.initial
            actor = d.bind(self.actor_name, tracks[self.obj])
            actor.current = d.states[current]
            actor.loop = d.states[loop] if loop else None
            actor.next = d.states[after] if after else None
            actor.last_public = actor.current if actor.current.public else None
            actor.wait = wait
            # What it loaded before is unknown: taken as all of its clips. Its parameters are unknown: searched.
            d.ready_at = {c.clip: 0 for c in self.machine.chunks if c.kind == 'Play'}
            d.unknown = set(d.params)
            for name, value in self.ages.items():
                if name in d.params:
                    d.set_param(name, value)
            # Its track may still play the clip it played before: searched, with whether it may be cut. A loop state
            # plays again once its track has LONG frames left (FUN_00800150), so at its first turn that clip has that
            # much left (the face of the third Sim of the hug: queued at 3732, still waiting when cut at 3747; Samuel's
            # idle in `20261204-102424_hug` cuts it at 46257). 0: none, 1: not to be cut, 2: may be cut.
            held = 1 + choose('held', [1.0, 0.5]) if self.old else choose('held', [1.0, 1.0, 0.5])
            # Whether it came into its loop state from elsewhere and has played nothing since (+0x73) is not recorded
            # in older files: searched. A Play node then cuts what plays instead of waiting for it (Samuel's idle in
            # `20261204-102424_hug`: 7C345E4E plays nothing, and e_idle_neutral_loop_2 starts at once at 46257).
            if self.initial_bytes is None:
                actor.left_loop = bool(choose('left loop', [3.0, 1.0]))
            else:
                actor.heading = bool(self.initial_bytes >> 16 & 0xFF)
                actor.left_loop = bool(self.initial_bytes >> 24 & 0xFF)
        def drain(frame: int, before: int | None = None):
            """Handles the events up to this tick, or only those the game logged before `before` in it."""
            nonlocal at, stepped, actor
            while at < len(self.events) and self.events[at][2].frame <= frame and (
                    before is None or self.events[at][0] < before):
                _, kind, e = self.events[at]
                at += 1
                if stepped and kind != 'step':
                    sync.flush()
                    watch()
                stepped = kind == 'step'
                if kind == 'step':
                    watch()
                    tracks[self.comps[e.comp]].update(e.dt)
                    sweep()
                elif kind == 'anim':
                    t = tracks[owner(e)]
                    if e.kind == 'play':
                        # A master the driver played is known by the address the game gave its controller.
                        made_by = {self.ours[i].controller: c for i, c in enumerate(d.sent[:len(self.ours)])}
                        f = e.floats()
                        t.play(e.args[0], e.args[2], controller(e), f[3], f[4], interruptible=bool(e.args[5]),
                               sync=made_by.get(e.args[6], e.args[6] or None), wait=e.args[7] == 1,
                               hold=bool(e.args[8]))
                    else:
                        t.stop(None if e.kind == 'stop_all' else e.args[0])
                    sweep()
                elif kind == 'wait':
                    if actor is not None and not d.sent:     # only the clips from before: none of ours yet
                        if e.wait == drv.FREE:
                            d.set_wait(actor, drv.FREE)
                        else:
                            actor.wait = e.wait
                elif kind == 'bridge':
                    if d.actor(e.actor) is not None:
                        d.unbridge(d.actor(e.actor))
                elif e.name == 'SetActor':
                    o = e.args[2] | e.args[3] << 32
                    if d.actor(e.args[1]) is None:
                        bound = d.bind(e.args[1], tracks[o], self.sims[o])
                        if o == self.obj and actor is None:
                            actor = bound
                        elif o != self.obj and choose('held', [1.0, 1.0]):
                            # An object is stepped only while it animates: its last clip, over and not to be cut,
                            # may still sit on its track from before the recording. Unknown, so searched.
                            tracks[o].play(self.machine.priority, sq.NOW, sq.Clip(None, 0.0), 0.0, sq.UNSET)
                elif e.name == 'SetParam':
                    d.set_param(e.args[1], e.args[2])
                elif e.name == 'SetParamString':
                    d.set_param_string(e.args[1], e.strings[0])
                elif e.name == 'EnterState' and d.actor(e.args[1]) is not None:
                    d.enter_state(d.actor(e.args[1]), e.args[2])
                elif e.name == 'RequestState' and d.actor(e.args[1]) is not None:
                    d.request_state(d.actor(e.args[1]), e.args[2], e.args[3])
                watch()

        at, frame = 0, self.events[0][2].frame
        first_frame = frame
        self.forced = []
        while frame <= self.last:
            if self.initial and held and frame == self.initial_frame and not self.old:
                tracks[self.obj].play(self.machine.priority, sq.NOW, sq.Clip(None, F(drv.LONG) * drv.TICK), 0.0,
                                      sq.UNSET, interruptible=held == 2)
            for at_frame, duration, time in self.old if self.initial and held else ():
                if frame == max(at_frame, first_frame):
                    c = sq.Clip(None, duration)
                    c.local = c.elapsed = time
                    tracks[self.obj].play(self.machine.priority, sq.NOW, c, self.old_blend, self.old_blend,
                                          interruptible=held == 2)
            if frame in self.first_update:
                drain(frame, self.first_update[frame])
            pushed = []
            if frame in self.game_updates and not d.scheduled:
                d.scheduled = True
                self.forced.append(frame)
                # An actor with no clip of ours yet plays what it played before the replay: the events of that clip
                # turn it when the game did.
                for a in d.actors:
                    if not a.watcher.entries and frame >= self.first and frame in self.game_turns.get(a.name, ()):
                        a.scheduled = True
                        pushed.append(a)
            d.tick(frame)
            # Updates from outside the machine may also come in a tick the driver updates anyway: as many more as the
            # game made in this tick (two at 46295 for an idle of `20261204-102424_hug`). They turn the actors the
            # model has scheduled, not those it turns only because the game did (two at 3684 for the idle of the
            # hug's Samuel, one turn).
            while frame >= self.first and sum(
                    1 for f, what, _ in d.log if f == frame and what == 'update') < self.update_counts[frame]:
                if not self.forced or self.forced[-1] != frame:
                    self.forced.append(frame)
                pushed = [a for a in pushed if a.scheduled]
                for a in pushed:
                    a.scheduled = False
                d.scheduled = True
                d.tick(frame)
                for a in pushed:
                    a.scheduled = True
            sweep()
            watch()
            drain(frame)
            if stepped:
                sync.flush()
                watch()
                stepped = False
            made = [made_play(f, what, x) for f, what, x in d.log if what in ('play', 'stop')]
            if self.end is None and actor is not None and frame >= self.last_ask and finished(actor) and any(
                    what == 'turn' for _, what, _ in d.log):
                self.end = frame
            if check:
                upto = [w for w in want if w[0] <= frame and (self.end is None or w[0] <= self.end)]
                if not same(made, upto):
                    raise Diverged(frame)
            frame += 1
        return d, made, want


def adult(key: tuple | None, clips: set) -> tuple | None:
    """The clip of `clips` whose age variant (jazz.age_variant) `key` is, else `key`."""
    if key is None or not key[2] >> 63:
        return key
    masks = set(jazz.AGE_MASKS.values())
    for mask in (x << 8 | y for x in masks for y in masks):
        k = key[0], key[1], (key[2] ^ mask << 48) & ~(1 << 63)
        if mask and k in clips:
            return k
    return key


def made_play(frame: int, what: str, x) -> tuple:
    """A play of the driver's log as Replay.recorded gives the game's: a Stop node's has no clip."""
    if what == 'stop':
        priority, blend_in, mode = x
        return frame, None, mode, (priority, blend_in, -1.0, 0, False, False), False
    r, mode = x
    return frame, r.clip, mode, (r.priority, r.blend_in, r.blend_out, r.loops, r.interruptible, r.hold), r.mirrored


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


def same_turns(replay: Replay, d: drv.Driver) -> bool:
    """The ticks and states of every actor's turns, not the waits (a clip from before the recording may change
    those)."""
    return replay.driver is None or all([t[:2] for t in m] == [t[:2] for t in g] for _, m, g in turns(replay, d))


def other_turns(replay: Replay, choices: list[int], limit: int = 200) -> list[int]:
    """A random outcome may only pick the next state, and a clip held from before the recording only the waits,
    with no play to tell. When the turns differ, each choice of the sequence, the last first, is changed to each
    other outcome (what follows taken as before, or the likeliest if more is asked): the first change that keeps the
    plays and gives the game's turns wins, else the first that gives their ticks and states."""
    d, _, _ = replay.run(choices)
    if all(m == g for _, m, g in turns(replay, d)):
        return choices
    best = choices if same_turns(replay, d) else None
    asked, tried = list(replay.asked), 0
    for i in reversed(range(len(choices))):
        for alt, w in enumerate(asked[i]):
            if alt == choices[i] or w <= 0:
                continue
            tried += 1
            if tried > limit:
                return best or choices
            prefix = choices[:i] + [alt] + choices[i + 1:]
            while True:
                try:
                    d, _, _ = replay.run(prefix)
                    break
                except NeedChoice as need:
                    prefix.append(max(range(len(need.weights)), key=need.weights.__getitem__))
                except (Diverged, IndexError, RecursionError):  # the old choices may not fit; a clip of no length may never end
                    d = None
                    break
            if d is not None and all(m == g for _, m, g in turns(replay, d)):
                print('turns chose', prefix)
                return prefix
            if d is not None and best is None and same_turns(replay, d):
                best = prefix
    return best or choices


def search(replay: Replay, limit: int = 100000) -> list[int] | None:
    """The likeliest sequences first (cost: minus the log of their chance), so that an outcome that leads back to
    its own Random node is not followed for ever."""
    replay.best = (-1, [])
    heap, tried = [(0.0, [])], 0
    while heap:
        cost, prefix = heapq.heappop(heap)
        tried += 1
        if tried > limit:
            raise SystemExit(f'no choices found in {limit} runs')
        try:
            replay.run(prefix)
            print('runs', tried)
            for _ in range(3):      # one change at a time: a held clip and a next state take two rounds
                better = other_turns(replay, prefix)
                if better == prefix:
                    break
                prefix = better
            return prefix
        except Diverged as e:
            if e.args[0] > replay.best[0]:
                replay.best = (e.args[0], prefix)
        except NeedChoice as need:
            total = sum(need.weights)
            for i, w in enumerate(need.weights):
                if w > 0:
                    heapq.heappush(heap, (cost - math.log(w / total), prefix + [i]))
    print('runs', tried)
    return None


def turns(replay: Replay, d: drv.Driver) -> list[tuple]:
    """(label, the model's, the game's) turns of each actor: tick, states at entry, wait."""
    end = replay.end if replay.end is not None else replay.last
    hashes = lambda t: tuple(0 if s is None else s.name for s in t)
    compared = []
    for name, actor in replay.game_actor.items():
        game_turns = [(i.frame, tuple(i.states), i.wait[0]) for i in replay.rec.inside
                      if i.kind == 'actor' and i.actor == actor and i.frame is not None and replay.first <= i.frame <= end]
        my_turns = [(f, hashes(x[:4]), x[4]) for f, what, x in d.log if what == 'turn' and replay.first <= f <= end
                    and x[5] == name]
        label = 'turns' if name == replay.actor_name else f'turns of {name:08X}'
        compared.append((label, my_turns, game_turns))
    return compared


def inner(replay: Replay, d: drv.Driver) -> int:
    """Version 8: the actor's turns and the driver's updates against the game's. Returns the differences."""
    if replay.driver is None:
        return 0
    me = replay.driver
    print('driver updates from outside the machine:', ' '.join(map(str, replay.forced)) or 'none')
    end = replay.end if replay.end is not None else replay.last
    game_updates = [i.frame for i in replay.rec.inside
                    if i.kind == 'driver' and i.self == me and i.frame is not None and replay.first <= i.frame <= end]
    compared = turns(replay, d)
    my_updates = [f for f, what, _ in d.log if what == 'update' and replay.first <= f <= end]
    differences = 0
    for label, mine, game in compared + [('updates', my_updates, game_updates)]:
        equal = mine == game
        differences += not equal
        print(label, len(mine), 'equal' if equal else f'DIFFERENT from the game, {len(game)}')
        if not equal:
            k = next((k for k, (a, b) in enumerate(zip(mine, game)) if a != b), min(len(mine), len(game)))
            for a, b in list(zip(mine + [None] * 3, game + [None] * 3))[max(0, k - 2):k + 3]:
                print('   engine', a, '  game', b)
    return differences


def main() -> int:
    if len(sys.argv) not in (4, 5):
        print(__doc__)
        return 2
    rec = ts3rec.read(sys.argv[1])
    replay = Replay(rec, *(int(a, 16) for a in sys.argv[2:]))
    name = timeline.Namer()
    label = lambda key: 'reset' if key is None else name(struct.pack('<IIQ', *key))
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
            show = lambda x: '-' if x is None else f'{x[0]} mode {x[2]} {label(x[1])}'
            print(f'{show(m):60} {show(w)}' + ('' if m and w and same([m], [w]) else '   <<'))
        for f, what, x in d.log:
            if what != 'update' and frame - 40 <= f <= frame + 2:
                print(f, what, (x[1], label(x[0].clip)) if what == 'play' else x)
        return 1
    d, made, want = replay.run(choices, check=False)
    after = [w for w in want if replay.end is not None and w[0] > replay.end]
    want = [w for w in want if w not in after]
    print('choices', choices)
    # Without what only the replay had to guess (clips from before the recording), the choices a scene's driver
    # makes (tools/scene.py "choices").
    print('driver choices', [c for c, kind in zip(choices, replay.kinds) if kind not in REPLAY_ONLY])
    for m in made:
        print(f'{m[0]} mode {m[2]} {label(m[1])}' + (' mirrored' if m[4] else ''))
    print('plays', len(made), 'equal' if same(made, want) else 'DIFFERENT')
    differences = inner(replay, d)
    if after:
        print(f'after the actor left the machine at frame {replay.end}, not compared:',
              ', '.join(f'{w[0]} {label(w[1])}' for w in after))
    return 0 if same(made, want) and not differences else 1


if __name__ == '__main__':
    sys.exit(main())
