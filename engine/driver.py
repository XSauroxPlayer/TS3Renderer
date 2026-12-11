"""The Jazz state machine driver (StateMachineDriver, TS3W.exe 1.67): when an actor moves from state to state and when
the decision graphs of those states play their clips, tick by tick.

One simulation tick runs, on one thread: the scheduled drivers (`Driver.tick`, the manager's FUN_007fd0c0), the
animation step (the actors' tracks, whose clips tell the actors' watchers how far they are), then the scripts
(`set_param`, `enter_state`, `request_state`). A driver update (FUN_008040d0) gives every flagged actor a turn
(FUN_00803500); a turn moves the actor one state along its path (FUN_007fc950) and runs that state's graph. A driver
asked again while it updates runs again in the same tick, up to 10 updates.

An actor waits at +0x6C: FREE, QUEUED (its clip asked), STARTED, STARTED_INTERRUPTIBLE, CLOSING (almost over),
ABORTED. It moves only when FREE or ABORTED. Its clips set the state through its watcher (vtable 0x1021380):
`started` on a clip's first update, `progress` on later updates near its end, `ended` when it is over.

What the game decides by chance (Random nodes, the choice among paths) and how long a clip takes to load are not
computed: `choose(kind, weights)` returns the index of the outcome and `load_ticks(clip)` the ticks a load takes (0
for a clip the game already holds). A parameter in `unknown` (set before anyone watched) is chosen the same way the
first time a graph reads it."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Callable

from . import jazz
from . import sequence as sq
from .f32 import F

TICK = F(1.0 / 30)              # DAT_00fc2b9c
LONG, NEAR_TARGET, NEAR = 60, 16, 35    # frames: the animation manager's +0x3C, +0x40 and +0x44 (DAT_011d9d40)
MAX_UPDATES = 10                # FUN_007fd000
FREE, QUEUED, STARTED, STARTED_INTERRUPTIBLE, CLOSING, ABORTED = 0, 1, 2, 3, 7, -1
JOINING, BRIDGED, PAUSED = 4, 5, 6  # waits in a JOIN state for the others, for a bridge (request flag 0x20), paused
BUSY = (QUEUED, STARTED, STARTED_INTERRUPTIBLE, CLOSING)
# Request flags (actor +0x20).
ABORT, INTERRUPT, SHORTEST, BRIDGE_WAIT, WAITS_FOR_END, AGAIN, REENTER, INTERRUPT_IF_BUSY = \
    1, 2, 4, 0x20, 0x40, 0x80, 0x100, 0x800
NO_FLAGS = WAITS_FOR_END        # what a reached target leaves
SYNC_BITS = 0x60                # Play flags: unless both are set the play goes through the synchronization group
SYNC_MASTER, SYNC_SLAVE = 0x20, 0x40    # ... as its master unless it has one already, as a slave
MACHINE_SYNC = 1                # machine flag (+0x3C bit 0): plays for the other actors are slaves of the group
MACHINE_HOLDS = 8               # machine flag: every clip holds its last pose (FUN_007f8dc0)
MACHINE_MOVES = 4               # machine flag: a clip that moves its object is not waited for to its very end
# Path modes (FUN_007fc080): through public states and public explicit ones, through public states, through neither.
ANY, PUBLIC_PASS, PRIVATE = 0, 1, 2


class State:
    """A state as the driver holds it (FUN_007fd650 turns the resource flags into these bytes)."""

    def __init__(self, chunk: SimpleNamespace):
        f = chunk.flags
        self.chunk, self.name, self.graph = chunk, chunk.name, chunk.graph
        join = bool(f & jazz.JOIN)
        hold = bool(f & (jazz.ONE_SHOT | jazz.ONE_SHOT_HOLD))
        self.public = bool(f & (jazz.PUBLIC | jazz.ENTRY | jazz.EXIT | jazz.LOOP) or hold) and not join  # +0x4F
        self.loop = bool(f & jazz.LOOP) and not hold and not join                                         # +0x50
        self.one_shot = bool(f & jazz.ONE_SHOT) and not join                                              # +0x53
        self.one_shot_hold = bool(f & jazz.ONE_SHOT_HOLD) and not join                                    # +0x54
        self.explicit = bool(f & jazz.EXPLICIT)                                                           # +0x4E
        self.synchronized = bool(f & jazz.SYNCHRONIZED) and not join                                      # +0x4C
        self.join = join                                                                                  # +0x4D
        self.transitions: list[State] = []

    def __repr__(self) -> str:
        return f'{self.name:08X}'


def paths(start: State, target: State, mode: int, exclude=()) -> list[list[State]]:
    """FUN_007fc080: every path from `start` to `target` along the transitions, in transition order, without passing
    a state twice; a path ends where it first reaches the target. Public states are passed in modes ANY and
    PUBLIC_PASS, explicit ones only if private (PUBLIC_PASS) or in mode ANY."""
    found: list[list[State]] = []
    may_public, may_public_explicit = mode in (ANY, PUBLIC_PASS), mode == ANY

    def walk(state: State, path: list[State], visited: set[int]) -> None:
        if path and state.name == target.name:
            found.append(list(path))
            return
        visited.add(id(state))
        for t in state.transitions:
            if t in exclude or t is state:
                continue
            if t.name != target.name:
                if not (may_public or not t.public):
                    continue
                if t.explicit and not (may_public_explicit if t.public else may_public):
                    continue
                if id(t) in visited:
                    continue
            path.append(t)
            walk(t, path, visited)
            path.pop()
            visited.discard(id(t))

    walk(start, [], set())
    return found


@dataclass
class Entry:
    """A clip in the watcher's list (0x18 bytes, made by FUN_007f6360): +0xD whether it plays on the actor's own
    object at the machine's priority, +0xF whether its last needed event has fired; whether it is over."""
    own: bool = False
    fired: bool = True
    ended: bool = False


class Watched(sq.Clip):
    """A clip a Play node started. Its update (ClipController, FUN_00569250) tells the actor's watcher: `started`
    before the first advance, `progress` unless a clip that ends has more than NEAR frames left of this turn,
    `ended` once nothing is left. `progress` says whether the clip's last needed event (`need`, its time; flag 4 of
    the event, FUN_005801e0) has fired in this turn of the clip (FUN_00568de0); a clip that ends fires them all.
    Without one it counts as fired."""

    def __init__(self, ident: int, watcher: Watcher, key, duration, loops: int, mirrored: bool, mask, moves: bool,
                 interruptible: bool, need=None):
        super().__init__(key, duration, loops, mirrored, mask, moves=moves)
        self.ident, self.watcher, self.interruptible, self.need = ident, watcher, interruptible, need
        self.started = self.over = False

    def fired(self) -> bool:
        return self.need is None or self.remaining() < sq.ZERO or self.local >= self.need

    def update(self, dt) -> None:
        if self.over:
            # The watcher stops listening when told the clip ended (0x805A10); a clip of no length still on its
            # track, the source of a Stop's fade, tells nothing more (a_expressions_smile4_x at 46692 in
            # `20261204-102424_hug`).
            super().update(dt)
            return
        if not self.started:
            self.started = True
            self.watcher.started(self)
        super().update(dt)
        if not (self.loops != 0 and self.left() > F(NEAR) * TICK):
            self.watcher.progress(self, self.fired())
        if self.remaining() < sq.ZERO and not self.over:
            self.over = True
            self.watcher.ended(self)


class Watcher:
    """What an actor's clips tell it (vtable 0x1021380): +0x14 the clip it waits for, +0x1C whether it waits for that
    clip's end (the request's WAITS_FOR_END), and its list of clips."""

    def __init__(self, driver: Driver, actor: Actor):
        self.driver, self.actor = driver, actor
        self.watched: int | None = None
        self.waits_for_end = False
        self.entries: dict[int, Entry] = {}

    def pending(self) -> bool:
        """FUN_00804fb0: a clip of the actor's own track is still listed, or the clip it waits for."""
        return any(e.own for e in self.entries.values()) or self.watched in self.entries

    def started(self, clip: Watched) -> None:
        """0x805120."""
        a = self.actor
        if clip.ident != self.watched or a.wait not in BUSY:
            return
        if not self.waits_for_end and a.target is not None:
            self.driver.set_wait(a, FREE)
        elif clip.interruptible:
            self.driver.set_wait(a, STARTED_INTERRUPTIBLE)
            if self.waits_for_end:
                self.done(self.watched)
        else:
            self.driver.set_wait(a, STARTED)

    def progress(self, clip: Watched, fired: bool) -> None:
        """0x805250: CLOSING once the clip it waits for has less left than NEAR_TARGET frames (NEAR if it does not
        wait for the end; 0 for a clip that moves its object, unless the machine says otherwise), then FREE."""
        a, d = self.actor, self.driver
        if clip.ident in self.entries:
            self.entries[clip.ident].fired = fired
        unfired = any(not e.fired for e in self.entries.values())
        if (self.watched in (clip.ident, None) and a.wait != CLOSING
                and (self.waits_for_end or a.wait in BUSY) and fired):
            if not d.machine.flags & MACHINE_MOVES and clip.moves:
                threshold = sq.ZERO
            else:
                threshold = F(NEAR_TARGET if self.waits_for_end else NEAR) * TICK
            if (clip.interruptible and a.target is not None) or threshold > clip.left():
                d.set_wait(a, CLOSING)
        if not unfired and a.wait == CLOSING:
            if self.waits_for_end and self.watched is not None:
                self.done(self.watched)
            elif a.wait in BUSY:
                d.set_wait(a, FREE)

    def done(self, ident: int) -> None:
        """FUN_00804fe0: the clip it waits for is done (AnimationDoneEvent)."""
        a, d = self.actor, self.driver
        e = self.entries.get(ident)
        if e is not None and e.ended:
            if a.wait in BUSY:
                d.set_wait(a, FREE)
            return
        if e is not None:
            e.ended = True
        if a.wait in BUSY:
            d.set_wait(a, FREE)
        if a.target is None:
            self.waits_for_end = False

    def ended(self, clip: Watched) -> None:
        """0x805A10: the clip is over or gone."""
        a = self.actor
        if clip.ident == self.watched and self.waits_for_end:
            self.done(clip.ident)
        self.entries.pop(clip.ident, None)
        if self.watched in (clip.ident, None):
            self.watched = None
            if a.wait in BUSY:
                self.driver.set_wait(a, FREE)


@dataclass
class Actor:
    """The driver's view of one object (0xAC bytes)."""
    name: int
    tracks: sq.Tracks
    sim: bool = True
    current: State | None = None        # +0x10
    loop: State | None = None           # +0x18, the loop state it went into without a target
    next: State | None = None           # +0x1C
    target: State | None = None         # +0x24
    flags: int = NO_FLAGS               # +0x20, of the request it follows
    last_public: State | None = None    # +0x28
    wait: int = FREE                    # +0x6C
    scheduled: bool = False             # +0x0C, takes a turn at the next driver update
    entering: bool = False              # +0x68
    heading: bool = False               # +0x72, heads for a target from a loop
    left_loop: bool = False             # +0x73
    interrupt: bool = False             # the object's +0x24: its next play cuts what plays
    mirrored: bool = False
    requests: deque = field(default_factory=deque)      # +0x34..+0x44, (flags, target) after the current target
    watcher: Watcher | None = None
    bridges: list = field(default_factory=list)         # +0x58: Bridge, told when the actor is in their state


@dataclass
class Bridge:
    """What a RequestState with a bridge driver and actor leaves on the requesting actor (FUN_00767220, vtable
    0x1007DFC): once that actor is in `state` (FUN_00800640 -> 0x769320) it frees the bridged actor
    (`Driver.unbridge`, 0x7691E0). `release` is called with no argument."""
    state: int
    release: Callable[[], None]


class Driver:
    """One driver: a machine, its bound actors, its parameters. `log` collects (frame, what) for checks: 'turn'
    with the actor's states at entry and its wait, 'play' with the request."""

    def __init__(self, machine: SimpleNamespace, clip_info: Callable, choose: Callable,
                 load_ticks: Callable[[tuple], int] = lambda clip: 1, has: Callable[[tuple], bool] | None = None):
        self.machine, self.clip_info, self.choose, self.load_ticks = machine, clip_info, choose, load_ticks
        self.has = has      # whether the game has a clip, for the age variants; None: only the node's clip
        self.states = {c.name: State(c) for c in machine.states}
        for s in self.states.values():
            s.transitions = [self.states[t.name] for t in s.chunk.transitions]
        self.params = {p.name: p.default for p in machine.parameters}
        self.strings: dict[int, str] = {}       # string parameters (SetParamString), by name hash
        self.unknown: set[int] = set()          # parameters whose value nobody knows: chosen like chance when read
        self.actors: list[Actor] = []
        self.frame = 0
        self.ready_at: dict[tuple, int] = {}    # clip key -> frame from which it is loaded (the context's +0x64)
        self.preloads: dict[tuple, int] = {}    # the same for the preloads (+0xA8), which no turn waits for
        self.pending: list[tuple[Actor, State, list]] = []      # +0x11C, graph work waiting for clips
        self.scheduled = False                  # in the manager's list for the next tick
        self.agenda: list | None = None         # that list (the manager's +0x1C), shared by the drivers it updates
        self.updating = self.rerun = False      # the manager's +0x14 is this driver, its +0x18
        self.defer = False                      # +0x147
        self.ids = 0
        self.log: list[tuple[int, str, object]] = []
        self.sent: list = []                    # the controller of each 'play' and 'stop' in the log
        # The plays of the graph that runs wait until it stops (the context's +0xCC, +0xD0, +0xD4).
        self.master: tuple | None = None
        self.slaves: list[tuple] = []
        self.sequenced: list[tuple] = []
        self.has_master = False
        self.synced = False                     # +0x3C: the actors move together, as the main one (+0x40) does
        self.main: Actor | None = None

    # ---- scripts ----
    def bind(self, name: int, tracks: sq.Tracks, sim: bool = True) -> Actor:
        a = Actor(name, tracks, sim)
        a.watcher = Watcher(self, a)
        self.actors.append(a)
        self.actors.sort(key=lambda x: x.name)     # the game's order (hug: 0x50C5D66 before 0x50C5D67)
        return a

    def actor(self, name: int) -> Actor | None:
        return next((a for a in self.actors if a.name == name), None)

    def set_param(self, name: int, value: int) -> None:
        self.params[name] = value
        self.unknown.discard(name)

    def set_param_string(self, name: int, text: str) -> None:
        self.strings[name] = text

    def clip_key(self, node: SimpleNamespace) -> tuple:
        """The clip of a Play node with the parameters as they are now (FUN_007f8b40 to play, FUN_007f8cd0 to
        load)."""
        key = self.variant(node)
        if key is None:
            raise NotImplementedError('a Play whose pattern names no clip')
        return key

    def variant(self, node: SimpleNamespace) -> tuple | None:
        """The node's clip, or the first of its age variants the game has (FUN_007f83c0)."""
        key = jazz.clip_key(node, self.strings)
        if key is None or self.has is None:
            return key
        tries = jazz.age_variants(node, key, self.params, jazz.clip_name(node, self.strings))
        return next((k for k in tries if self.has(k)), key)

    def enter_state(self, actor: Actor, state: int) -> None:
        """FUN_00802950: entering a synchronized state makes the driver synchronized, the actor its main one."""
        s = self.states[state]
        if not s.synchronized:
            self.synced, self.main = False, None
        elif not self.synced:
            self.synced, self.main = True, actor
        self.request(actor, NO_FLAGS, s)
        actor.last_public = s
        self.set_next(actor, s)

    def request_state(self, actor: Actor, state: int, flags: int, bridge: Bridge | None = None) -> None:
        """FUN_008029e0 (RequestState): the first step of the path is set at once, and the clips of every state on
        every path there start loading. A bridge stays on the actor (FUN_00801150) unless the request is dropped
        before it."""
        target = self.states[state]
        if actor.current is None and actor.next is None:
            return
        if self.synced:
            raise NotImplementedError('a request to a synchronized driver')
        keep = (lambda: actor.bridges.append(bridge)) if bridge is not None else (lambda: None)
        if target is actor.loop and actor.target is None:
            keep()
            return
        if not flags & AGAIN and target is actor.target:
            keep()
            return
        if flags >> 12 or flags & 0x200:
            raise NotImplementedError('a request that names the track priority or runs the driver at once')
        start, at_once = actor.current, True
        if actor.loop is not None and actor.loop.explicit and actor.loop is not actor.current:
            start, at_once = actor.loop, False
        if start is None:
            start, at_once = actor.current or actor.next, True
        hop = None
        if start is not None:
            if not flags & REENTER and start is target:
                keep()
                self.check_bridges(actor)       # there already: the bridge is told now (FUN_00800640)
                self.preload(actor.current, actor.target)
                return
            hop = self.next_hop(start, target, flags, PUBLIC_PASS)
            if hop is None:
                return
        if flags & ABORT:
            actor.requests.clear()      # FUN_008005e0
            actor.target, actor.flags = None, NO_FLAGS
        keep()
        if flags & INTERRUPT_IF_BUSY:
            flags &= ~INTERRUPT_IF_BUSY
            if actor.wait in BUSY:
                flags |= INTERRUPT
        self.request(actor, flags, target)
        if at_once and actor.target is target and hop is not None:
            self.set_next(actor, hop)
            if actor.current is actor.loop:
                actor.loop = None
                self.touch(actor, False)
        self.preload(actor.current, actor.target)

    # ---- one tick ----
    def tick(self, frame: int) -> None:
        """The manager's turn for this driver (FUN_007fd0c0 -> FUN_007fd000)."""
        self.frame = frame
        if not self.scheduled:
            return
        self.scheduled = False
        self.updating = True
        for n in range(MAX_UPDATES):
            self.rerun = False
            self.update()
            if not self.rerun:
                break
        self.updating = False
        if self.rerun:
            self.enlist()

    def schedule(self, now: bool) -> None:
        """FUN_007fcf80 from the manager's update loop: asked while it updates, the driver runs again in the same
        tick, unless `now`, which in that loop means the next tick."""
        if self.updating and not now:
            self.rerun = True
        else:
            self.enlist()

    def enlist(self) -> None:
        """In the manager's list for the next tick, once: the manager updates the drivers in the order they joined
        it (FUN_007fcf80 appends, FUN_007fd0c0 copies the list, empties it and updates each)."""
        self.scheduled = True
        if self.agenda is not None and self not in self.agenda:
            self.agenda.append(self)

    def update(self) -> None:
        """FUN_008040d0."""
        self.log.append((self.frame, 'update', len(self.pending)))
        if self.defer:
            self.defer = False
            self.schedule(True)
            return
        if not self.pending and self.loaded():
            # FUN_008040d0: a synchronized driver turns its main actor only (the others follow it); if that ends the
            # synchronization the others turn too, and a JOIN that makes the driver synchronized stops the loop.
            main = self.main if self.synced else None
            if main is not None and main.scheduled:
                self.turn(main)
            if not self.synced and (main is None or not self.pending and self.loaded()):
                for a in self.actors:
                    if a is not main and a.scheduled:
                        self.turn(a)
                        if self.synced:
                            break
        else:
            self.schedule(True)
        if self.pending and self.loaded():
            self.resume()

    # ---- loading ----
    def load(self, key: tuple) -> None:
        """FUN_007f7ef0 (a Play node's clip): a clip still being preloaded is ready when that preload is."""
        if key not in self.ready_at:
            pre = self.preloads.get(key)
            self.ready_at[key] = max(pre, self.frame) if pre is not None else self.frame + self.load_ticks(key)

    def loaded(self, key: tuple | None = None) -> bool:
        """FUN_007f3f90 for the whole context (its +0x64 map: not the preloads), or one clip."""
        if key is not None:
            return key in self.ready_at and self.ready_at[key] <= self.frame
        return all(f <= self.frame for f in self.ready_at.values())

    def preload(self, start: State | None, target: State | None) -> None:
        """FUN_00802190: the clips of the graphs of every state on every path start loading (FUN_007f7e30, into
        the context's +0xA8 map): a turn does not wait for them, a Play of one waits until it is in (the carry
        machine's a_idle_JazzUtility, preloaded at 4132, plays at 4134 after the turn of 4133)."""
        if start is None or target is None:
            return
        for path in paths(start, target, PUBLIC_PASS):
            for s in path:
                for node in s.graph.children if s.graph else ():
                    if node.kind == 'Play':
                        key = self.variant(node)
                        if key is not None and key not in self.ready_at and key not in self.preloads:
                            self.preloads[key] = self.frame + self.load_ticks(key)

    # ---- the actor ----
    def touch(self, actor: Actor, flag: bool) -> None:
        """FUN_007ffd90 (the driver's +0x146 never clears)."""
        actor.scheduled = actor.scheduled or flag
        self.schedule(False)

    def set_next(self, actor: Actor, state: State | None) -> None:
        """FUN_008001f0."""
        if state is not actor.next:
            actor.next = state
            self.touch(actor, state is not None)

    def request(self, actor: Actor, flags: int, target: State) -> None:
        """FUN_008028e0: a request waits behind the current target."""
        if actor.target is None:
            self.set_target(actor, flags, target)
        else:
            actor.requests.append((flags, target))
            actor.scheduled = True
            self.schedule(False)

    def set_target(self, actor: Actor, flags: int, target: State | None) -> None:
        """FUN_00802690."""
        actor.flags, actor.target = flags, target
        self.touch(actor, target is not None)
        if flags & BRIDGE_WAIT:
            if actor.wait != JOINING:
                actor.wait = BRIDGED    # until its bridge frees it
        elif actor.wait == STARTED_INTERRUPTIBLE and (not actor.watcher.pending() or self.loop_may_move(actor)):
            actor.wait = FREE
            actor.watcher.watched = None
            actor.scheduled = True
            self.schedule(False)
        actor.watcher.waits_for_end = bool(flags & WAITS_FOR_END)
        if target is not None and not target.one_shot and not target.one_shot_hold:
            actor.last_public = target

    def reached(self, actor: Actor) -> None:
        """FUN_00802870: the next request, or none."""
        if actor.requests:
            self.set_target(actor, *actor.requests.popleft())
        else:
            actor.target, actor.flags = None, NO_FLAGS
        actor.heading = False

    def set_wait(self, actor: Actor, wait: int) -> bool:
        """FUN_008019d0. Freeing (or aborting) forgets the watched clip and gives the actor a turn."""
        w = actor.watcher
        if wait == FREE:
            if actor.wait > 0 and w.pending() and not self.loop_may_move(actor):
                return False
        elif wait > 0:
            if actor.wait == 4:
                return False
            if wait in (STARTED, STARTED_INTERRUPTIBLE, CLOSING) and not w.pending():
                return False
            actor.wait = wait
            return True
        actor.wait = wait
        w.watched = None
        actor.scheduled = True
        self.schedule(False)
        return True

    def loop_may_move(self, actor: Actor) -> bool:
        """FUN_00800150: in a loop state without a target, the actor waits while its track has more than LONG
        frames left."""
        if actor.loop is not None and actor.target is None:
            if actor.tracks.left(self.machine.priority) > F(LONG) * TICK:
                if not self.set_wait(actor, STARTED):
                    self.schedule(True)
                return False
        return True

    def may_move(self, actor: Actor) -> bool:
        """FUN_00801e30: an INTERRUPT request aborts the wait."""
        if actor.wait > 0 and actor.flags & INTERRUPT and actor.wait in BUSY:
            actor.wait = ABORTED
            actor.watcher.watched = None
            actor.scheduled = True
            self.schedule(False)
        if actor.wait > 0:
            return False
        if self.synced and actor.target is not None and not actor.target.synchronized:
            # Out of a synchronized driver only when every actor has somewhere to go and none waits.
            if any((a.current or a.next) and (a.target is None or a.wait in (BRIDGED, PAUSED)) for a in self.actors):
                return False
        if not actor.flags & INTERRUPT:
            return self.loop_may_move(actor)
        return True

    @staticmethod
    def reachable(start: State, goal: State, mode: int, exclude=()) -> bool:
        """Whether next_hop finds a state, without choosing among the paths."""
        return bool(paths(start, goal, mode, exclude)) or start.loop

    def next_hop(self, start: State, goal: State, flags: int, mode: int, exclude=()) -> State | None:
        """FUN_007fc950 -> FUN_007fc820: the first state of a path. Unless PRIVATE, paths through no public state
        but the goal are preferred. One path at random, or with SHORTEST one of the shortest at random. A loop
        state that reaches nothing stays where it is."""
        found = paths(start, goal, mode, exclude)
        if not found and start.loop:
            return start
        if mode != PRIVATE and len(found) > 1:
            private = [p for p in found if not any(s.public and s.name != goal.name for s in p)]
            found = private or found
        if not found:
            return None
        if len(found) > 1:
            if flags & SHORTEST:
                n = min(len(p) for p in found)
                found = [p for p in found if len(p) == n]
            found = [found[self.choose('path', [1.0] * len(found)) if len(found) > 1 else 0]]
        return found[0][0] if found[0] else start

    def turn(self, actor: Actor) -> None:
        """FUN_00803500."""
        self.log.append((self.frame, 'turn', (actor.current, actor.loop, actor.next, actor.target, actor.wait,
                                              actor.name)))
        if not self.may_move(actor):
            return
        if actor.flags & INTERRUPT:
            for a in self.actors if self.synced else [actor]:
                if a is actor or a.current or a.next:
                    a.interrupt = True
            actor.flags &= ~INTERRUPT
        actor.scheduled = False
        if actor.next is not None:
            if actor.next is not actor.current:
                actor.current = actor.next
                self.check_bridges(actor)
            actor.next = None
            self.touch(actor, False)
            actor.entering = True
        cur = actor.current
        if cur is None:
            return
        loop = actor.loop
        actor.heading = False
        if actor.target is not None and loop is not None and loop is not actor.target:
            actor.heading = True
            if not cur.loop and self.reachable(cur, actor.target, PUBLIC_PASS, exclude=(loop,)):
                actor.loop = None
                self.touch(actor, False)
                actor.heading = False
        if actor.entering:
            actor.entering = False
            if cur.loop and cur is not loop:
                actor.left_loop = True
            if cur is actor.target:
                one_shot = cur.one_shot
                together = self.synced and cur.synchronized
                self.reached(actor)
                if one_shot:
                    self.request(actor, NO_FLAGS, actor.last_public)
                if together:        # the others that headed there with it are there too
                    for a in self.actors:
                        if a is not actor and (a.current or a.next) and a.target is cur:
                            self.reached(a)
                            if one_shot:
                                self.request(a, NO_FLAGS, a.last_public)
            if cur.loop:
                if actor.target is None:
                    actor.loop = cur
                    self.touch(actor, True)
                    self.defer = True
                else:
                    actor.loop = None
                    self.touch(actor, False)
                    actor.heading = True
            if cur.public and cur is not actor.last_public and actor.last_public is not None:
                if not self.reachable(cur, actor.last_public, PUBLIC_PASS):
                    actor.last_public = cur
            self.run_graph(actor, cur)
            if actor.left_loop and (actor.wait in BUSY or actor.loop is None):
                actor.left_loop = False
        if actor.next is None:
            goal = actor.target
            if actor.loop is not None and (goal is None or cur is not actor.loop):
                goal = actor.loop
            if goal is not None:
                if not cur.loop and cur is goal and not actor.flags & (AGAIN | REENTER):
                    self.reached(actor)
                hop = self.next_hop(cur, goal, actor.flags, PRIVATE if actor.loop else PUBLIC_PASS)
                if hop is None:
                    if not self.pending and self.loaded():
                        self.reached(actor)
                else:
                    self.set_next(actor, hop)
        if self.synced:
            self.follow(actor)

    def follow(self, main: Actor) -> None:
        """FUN_008010b0: in a synchronized driver the other actors are where the main one is."""
        for a in self.actors:
            if a is main or not (a.current or a.next):
                continue
            if a.current is not main.current:
                a.current = main.current
                self.check_bridges(a)
            a.last_public = main.last_public
            if a.target is None or a.target is main.target:
                if a.next is not None:
                    a.next = None
                    self.touch(a, False)
                a.loop = None
                self.touch(a, False)

    # ---- bridges ----
    def check_bridges(self, actor: Actor) -> None:
        """FUN_00800640 -> 0x769320: the bridges of an actor in their state go off (a one-shot state hands them on
        to the state the actor goes back to)."""
        for b in list(actor.bridges):
            if actor.current is None or actor.current.name != b.state:
                continue
            if actor.current.one_shot and actor.last_public is not None:
                b.state = actor.last_public.name
                continue
            actor.bridges.remove(b)
            b.release()

    def unbridge(self, actor: Actor) -> None:
        """FUN_00801bd0: a bridge frees an actor that waits for it; one that does not wait yet loses the flag from
        its first queued request that has it."""
        if actor.wait == BRIDGED:
            if not (actor.wait > 0 and actor.watcher.pending() and not self.loop_may_move(actor)):
                actor.wait = FREE
                actor.watcher.watched = None
                actor.scheduled = True
                self.schedule(False)
            return
        for i, (flags, target) in enumerate(actor.requests):
            if flags & BRIDGE_WAIT:
                actor.requests[i] = (flags & ~BRIDGE_WAIT, target)
                return

    # ---- graphs ----
    def run_graph(self, actor: Actor, state: State) -> None:
        """Slot 1 of the driver (0x8022F0): the graph runs now, or waits in the pending list from the first Play
        whose clip is not loaded yet, with everything after it.

        A JOIN state waits for every actor: the first ones in wait (JOINING) and run its graph; when the last one
        arrives all are freed, the driver becomes synchronized with that one as its main actor, and no graph runs.
        A state that is not synchronized ends a synchronized driver."""
        if state.join:
            if all(a.current is state for a in self.actors if a.current or a.next):
                for a in self.actors:
                    if (a.current or a.next) and not (a.wait > 0 and a.watcher.pending()
                                                      and not self.loop_may_move(a)):
                        a.wait = FREE
                        a.watcher.watched = None
                        a.scheduled = True
                        self.schedule(False)
                self.synced, self.main = True, actor
                return
            if actor.wait != JOINING:
                actor.wait = JOINING
        elif self.synced and not state.synchronized:
            self.synced, self.main = False, None
        if state.graph is None:
            return
        left = self.run(actor, list(state.graph.parents))
        if left:
            self.pending.append((actor, state, left))
        else:
            self.graph_done(actor, state)

    def resume(self) -> None:
        """FUN_00802530."""
        still = []
        for actor, state, work in self.pending:
            left = self.run(actor, work)
            if left:
                still.append((actor, state, left))
            else:
                self.graph_done(actor, state)
        self.pending = still

    def graph_done(self, actor: Actor, state: State) -> None:
        """FUN_00801cf0: a public state's graph that leaves the actor free asks for another turn."""
        if state.public and actor.wait not in BUSY:
            self.touch(actor, True)

    def run(self, actor: Actor, work: list) -> list:
        """The graph's nodes, breadth first (FUN_007f4b50 takes them from the front of a queue at the actor's +0x7C;
        what a node leads to goes to the back), then the plays they asked for (FUN_007f45e0). Returns the work left
        when a Play waits for its clip."""
        left = self.run_nodes(actor, list(work))
        self.commit()
        return left

    def run_nodes(self, actor: Actor, work: list) -> list:
        while work:
            node = work.pop(0)
            if node is None:
                continue
            kind = node.kind
            if kind == 'Play':
                if self.node_actor(actor, node) is None:
                    work += node.next       # an unbound actor: its pattern names no clip, nothing to load or play
                    continue
                key = self.clip_key(node)
                if not self.loaded(key):
                    self.load(key)      # a clip the game already holds loads in no time and does not wait
                    if not self.loaded(key):
                        # The Plays already queued start loading too: the actors of a synchronized state (a social's
                        # x and y, parallel Plays of one graph) start their clips in the same tick in every recording.
                        for other in work:
                            if other is not None and other.kind == 'Play' and self.node_actor(actor, other):
                                self.load(self.clip_key(other))
                        return [node] + work
                self.play(actor, node)
                work += node.next
            elif kind == 'Stop':
                self.stop(actor, node)
                work += node.next
            elif kind == 'AcOp':
                if node.operation != jazz.SET_MIRROR:
                    raise NotImplementedError(f'actor operation {node.operation}')
                target = self.actor(node.target.name) if node.target else actor
                if target is not None:
                    target.mirrored = node.operand != 0
                work += node.next
            elif kind == 'Rand':
                weights = [w for w, _ in node.outcomes]
                work += node.outcomes[self.choose('random', weights)][1]
            elif kind == 'SoPn':
                name = node.parameter.name
                if name in self.unknown:
                    self.unknown.discard(name)
                    values = [v for v, _ in node.cases] + [None]     # None: a value no case names
                    self.params[name] = values[self.choose('parameter', [1.0] * len(values))]
                value = self.params.get(name)
                work += next((refs for v, refs in node.cases if v == value), [])
            elif kind == 'SNSN':
                # Inferred from the recordings: a next state does not turn an actor that heads for a target.
                if actor.target is None:
                    self.set_next(actor, self.states[node.state.name])
            else:
                raise NotImplementedError(f'graph node {kind}')
        return []

    def node_actor(self, actor: Actor, node: SimpleNamespace) -> Actor | None:
        """The actor a Play or Stop node names (the one whose graph runs if it names none); None if not bound."""
        return self.actor(node.actor.name) if node.actor else actor

    def play(self, actor: Actor, node: SimpleNamespace) -> None:
        """FUN_007f8dc0: in a loop state the clip waits for what plays only if the node says so (AT_END); elsewhere
        an interrupting request cuts what plays, and AT_END waits unless what the track will play last may be cut.
        A node may name another actor of the machine: the clip goes to that actor's tracks, and the actor whose
        graph runs watches it without waiting for it (seen in the fridge recording).

        The clip does not play yet: it joins one of two groups that play when the graph stops (`commit`). Unless the
        node has both SYNC_BITS, the synchronization group (FUN_007f3bd0): its first play is the master, the rest
        are its slaves, and in a machine with MACHINE_SYNC so is every play for another actor; a slave is queued
        and only the master is waited for. The others go to the sequenced group (FUN_007f3c20) as they are."""
        target = self.node_actor(actor, node)
        if target is None:
            return
        machine_sync = bool(self.machine.flags & MACHINE_SYNC)
        if node.actor is not None and target is not actor and not (machine_sync or self.synced):
            raise NotImplementedError('a play for another actor in a machine without flag 1')     # FUN_007f3da0
        bits = node.flags & SYNC_BITS
        grouped, slave = bits != SYNC_BITS, self.has_master
        if node.actor is not None and machine_sync and target is not actor:
            slave = True
        if bits == SYNC_MASTER:
            if not self.has_master:
                grouped, slave = True, False
        elif bits == SYNC_SLAVE:
            grouped, slave = True, True
        elif not grouped:
            slave = False
        elif self.synced and self.main is not None:
            slave = target.tracks is not self.main.tracks   # FUN_007f3b50: synchronized, the main actor's object is master
        req = jazz.request(node, target.mirrored, self.machine.priority, target.sim,
                           bool(self.machine.flags & MACHINE_HOLDS))
        req.clip = self.clip_key(node)
        if grouped and req.blend_in < 0:
            req.blend_in = 0.0      # the synchronization group takes no unset blend in
        queue = bool(node.flags & jazz.AT_END)
        if actor.loop is None or actor.heading or actor.left_loop:
            if target.interrupt:
                target.interrupt = False
                queue = False
            elif queue:
                queue = not target.tracks.interruptible(req.priority)
        mode = sq.QUEUE if queue else sq.NOW
        duration, moves, need = self.clip_info(req.clip)
        self.ids += 1
        clip = Watched(self.ids, actor.watcher, req.clip, duration, req.loops, req.mirrored, req.mask, moves,
                       req.interruptible, need)
        actor.watcher.entries[clip.ident] = Entry(own=req.priority == self.machine.priority and target is actor)
        if not ((machine_sync or self.synced) and (slave or bits == SYNC_BITS)):     # FUN_007f3d00
            self.set_wait(actor, QUEUED)
            actor.watcher.watched = clip.ident
        item = (target, req, mode, clip)
        if not grouped:
            self.sequenced.append(item)
        elif slave:
            self.slaves.append((target, req, sq.QUEUE, clip))
        else:
            self.has_master = True
            if self.master is None:
                self.master = item
            else:
                self.slaves.append(item)

    def commit(self) -> None:
        """FUN_007f45e0: the master plays first, as its own sync master (FUN_00582760). If it started at once its
        slaves start now; otherwise they queue and wait for it. Then the sequenced group (FUN_00582700)."""
        started, master = False, None
        if self.master is not None:
            target, req, mode, clip = self.master
            master = clip
            started = self.send(target, req, mode, clip, sync=clip)
        for target, req, mode, clip in self.slaves:
            if started:
                self.send(target, req, sq.NOW, clip)
            else:
                self.send(target, req, mode, clip, sync=master, wait=True)
        for target, req, mode, clip in self.sequenced:
            self.send(target, req, mode, clip)
        self.master, self.slaves, self.sequenced, self.has_master = None, [], [], False

    def send(self, target: Actor, req, mode: int, clip, sync=None, wait: bool = False) -> bool:
        if isinstance(clip, sq.Reset):
            self.log.append((self.frame, 'stop', (req.priority, F(req.blend_in), mode)))
        else:
            self.log.append((self.frame, 'play', (req, mode)))
        self.sent.append(clip)
        return target.tracks.play(req.priority, mode, clip, req.blend_in, req.blend_out, hold=req.hold,
                                  interruptible=req.interruptible, sync=sync, wait=wait)

    def stop(self, actor: Actor, node: SimpleNamespace) -> None:
        """0x7F6530: a Stop node fades its track to the reset pose, with its own blend in and no blend out. It waits
        for what plays only with AT_END and an object not marked by an interruption; the mark is cleared either way
        (FUN_007ffd50). The actor's wait does not change.

        Like a Play it leaves when the graph stops: unless the node has both SYNC_BITS it joins the synchronization
        group, as a slave if there is a master already or it is for another object (no machine flag or synchronized
        driver rule here), as the master otherwise; else the sequenced group (carry machine, 4121)."""
        target = self.node_actor(actor, node)
        if target is None:
            return
        if node.actor is not None and target is not actor and not (self.machine.flags & MACHINE_SYNC or self.synced):
            raise NotImplementedError('a stop for another actor in a machine without flag 1')     # FUN_007f3da0
        interrupted, target.interrupt = target.interrupt, False
        priority = node.priority if node.flags & jazz.OWN_PRIORITY else self.machine.priority
        mode = sq.QUEUE if node.flags & jazz.AT_END and not interrupted else sq.NOW
        req = SimpleNamespace(priority=priority, blend_in=node.blend_in, blend_out=sq.UNSET, hold=False,
                              interruptible=False)
        item = (target, req, mode, sq.Reset())
        if node.flags & SYNC_BITS == SYNC_BITS:
            self.sequenced.append(item)
        elif self.has_master or target.tracks is not actor.tracks:
            self.slaves.append((target, req, sq.QUEUE, item[3]))
        else:
            self.has_master = True
            if self.master is None:
                self.master = item
            else:
                self.slaves.append(item)


def live(tracks: sq.Tracks) -> dict:
    """The controllers the tracks still hold, by id."""
    found = {}
    todo = [c for track in tracks.tracks.values()
            for c in (track.previous.controller, track.current.controller, track.transition,
                      *(i.controller for i in track.queue))]
    while todo:     # transitions may nest deeply: no recursion
        c = todo.pop()
        if c is None or id(c) in found:
            continue
        found[id(c)] = c
        todo += [getattr(c, 'inner', None), getattr(c, 'source', None), getattr(c, 'target', None)]
    return found
