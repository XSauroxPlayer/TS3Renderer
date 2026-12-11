"""engine/driver.py on machines built here: paths, when plays leave, what the watcher waits for."""
from types import SimpleNamespace as NS

from engine import driver as drv
from engine import jazz, pkg
from engine import sequence as sq
from engine.f32 import F

CLIP = 0x6B20C4F3


def play(instance: int, flags: int = jazz.AT_END, nxt=(), actor=None) -> NS:
    return NS(kind='Play', version=0x105, flags=flags, priority=10000, clip=(CLIP, 0, instance), mask=(0, 0, 0),
              blend_in=0.0, blend_out=0.0, next=list(nxt), actor=actor)


def state(name: int, flags: int = 0, roots=()) -> NS:
    graph = NS(children=list(roots), parents=list(roots)) if roots else None
    return NS(name=name, flags=flags, graph=graph, transitions=[])


def machine(states: list[NS], links: dict[int, list[int]]) -> NS:
    by = {s.name: s for s in states}
    for a, bs in links.items():
        by[a].transitions = [by[b] for b in bs]
    return NS(states=states, parameters=[], priority=10000, flags=1)


def run(m: NS, frames: int, script=None, choose=lambda kind, w: 0, durations=None, moves=(), needs=None):
    """Ticks a driver with one Sim actor; script(frame, driver, actor) runs in the script phase."""
    durations, needs = durations or {}, needs or {}
    info = lambda key: (F(durations.get(key[2], 1.0)), key[2] in moves, needs.get(key[2]))
    d = drv.Driver(m, info, choose)
    tracks = sq.Tracks()
    a = d.bind(0x50C5D67, tracks)
    for frame in range(frames):
        d.tick(frame)
        tracks.update(F(1 / 30))
        if script:
            script(frame, d, a)
    return d, a


def plays(d) -> list[tuple[int, int, int]]:
    return [(f, x[0].clip[2], x[1]) for f, what, x in d.log if what == 'play']


def test_paths_follow_the_transitions_and_skip_public_explicit_states():
    s = {n: drv.State(state(n, f)) for n, f in
         [(1, 0), (2, 0), (3, jazz.PUBLIC | jazz.EXPLICIT), (4, jazz.PUBLIC), (5, 0)]}
    for a, bs in {1: [2, 3, 4], 2: [5], 3: [5], 4: [5]}.items():
        s[a].transitions = [s[b] for b in bs]
    names = lambda ps: [[x.name for x in p] for p in ps]
    assert names(drv.paths(s[1], s[5], drv.PUBLIC_PASS)) == [[2, 5], [4, 5]]
    assert names(drv.paths(s[1], s[5], drv.ANY)) == [[2, 5], [3, 5], [4, 5]]
    assert names(drv.paths(s[1], s[5], drv.PRIVATE)) == [[2, 5]]
    assert names(drv.paths(s[1], s[5], drv.PUBLIC_PASS, exclude=(s[2],))) == [[4, 5]]


def test_private_paths_are_preferred_and_the_rest_is_chance():
    m = machine([state(1), state(2), state(3, jazz.PUBLIC), state(4), state(9, jazz.PUBLIC)],
                {1: [2, 3, 4], 2: [9], 3: [9], 4: [9]})
    asked = []
    d = drv.Driver(m, None, lambda kind, w: asked.append((kind, len(w))) or 1)
    assert d.next_hop(d.states[1], d.states[9], drv.WAITS_FOR_END, drv.PUBLIC_PASS).name == 4
    assert asked == [('path', 2)]       # 2 and 4: the path through public 3 is left out


def test_a_clip_not_loaded_plays_the_tick_after_the_turn():
    m = machine([state(1, jazz.ENTRY | jazz.PUBLIC), state(2, jazz.PUBLIC, [play(0xA)])], {1: [2]})

    def script(frame, d, a):
        if frame == 3:
            d.enter_state(a, 1)
            d.request_state(a, 2, drv.WAITS_FOR_END)
    d, a = run(m, 8, script)
    turns = [(f, x[0] and x[0].name) for f, what, x in d.log if what == 'turn']
    assert turns[:2] == [(4, None), (4, 1)]     # into the entry state, then on to 2 in the same tick
    assert plays(d) == [(5, 0xA, sq.QUEUE)]     # an empty track may not be cut: queued (it starts at once)


def test_a_requested_path_is_loaded_before_the_turn():
    m = machine([state(1, jazz.ENTRY | jazz.PUBLIC), state(2, 0, [play(0xA)]), state(3, jazz.PUBLIC, [play(0xB)])],
                {1: [2], 2: [3]})

    def script(frame, d, a):
        if frame == 0:
            d.enter_state(a, 1)
        if frame == 3:
            d.request_state(a, 3, drv.WAITS_FOR_END)
    d, _ = run(m, 120, script, durations={0xA: 1.0, 0xB: 1.0})
    # Both clips are on the requested path: preloaded, neither waits for its load. A starts at frame 4 (queued on
    # the empty track, one update of 0, then one of 1/30 per tick); 14 float32 steps leave it less than 16 frames,
    # so it is CLOSING then FREE at frame 17 and B leaves with the turn of frame 18, queued behind A.
    assert plays(d) == [(4, 0xA, sq.QUEUE), (18, 0xB, sq.QUEUE)]


def test_a_turn_does_not_wait_for_a_preload_but_its_play_does():
    # The carry machine at 4132: the request preloads the clip (two ticks here); the turn of the next tick enters
    # the state and its Play waits for the preload, not for a load of its own.
    m = machine([state(1, jazz.ENTRY | jazz.PUBLIC), state(2, jazz.PUBLIC, [play(0xA)])], {1: [2]})

    def script(frame, d, a):
        if frame == 0:
            d.load_ticks = lambda key: 1
            d.enter_state(a, 1)
        if frame == 3:
            d.load_ticks = lambda key: 2
            d.request_state(a, 2, drv.WAITS_FOR_END)
    d, _ = run(m, 8, script)
    turns = [(f, x[0] and x[0].name) for f, what, x in d.log if what == 'turn']
    assert (4, 1) in turns and plays(d) == [(5, 0xA, sq.QUEUE)]


def test_the_watcher_waits_for_the_end_of_a_clip_that_moves_its_object():
    m = machine([state(1, jazz.ENTRY | jazz.PUBLIC), state(2, 0, [play(0xA)]), state(3, jazz.PUBLIC, [play(0xB)])],
                {1: [2], 2: [3]})

    def script(frame, d, a):
        if frame == 0:
            d.enter_state(a, 1)
        if frame == 3:
            d.request_state(a, 3, drv.WAITS_FOR_END)
            d.load((CLIP, 0, 0xB))
    d, _ = run(m, 120, script, moves={0xA})
    # 30 float32 steps of 1/30 pass 1.0: FREE at frame 33, the turn and B at frame 34.
    assert plays(d)[1][:2] == (34, 0xB)


def test_a_loop_state_without_target_waits_a_tick_and_queues_at_end():
    loop_play = play(0xB)
    m = machine([state(1, jazz.ENTRY | jazz.PUBLIC), state(2, jazz.PUBLIC | jazz.LOOP, [loop_play])], {1: [2]})

    def script(frame, d, a):
        if frame == 0:
            d.enter_state(a, 1)
            d.request_state(a, 2, drv.WAITS_FOR_END)
            d.load((CLIP, 0, 0xB))
    d, a = run(m, 200, script, durations={0xB: 1.0})
    assert a.loop is d.states[2]
    flagged = [f for f, what, x in d.log if what == 'update']
    assert flagged[:4] == [1, 1, 1, 2]   # the update after entering the loop state only puts off to the next tick
    assert [p[2] for p in plays(d)][1:] and all(p[2] == sq.QUEUE for p in plays(d)[1:])


def test_an_interrupting_request_cuts_what_plays():
    m = machine([state(1, jazz.ENTRY | jazz.PUBLIC), state(2, jazz.PUBLIC | jazz.LOOP, [play(0xB, jazz.AT_END
                                                                                              | jazz.LOOPS)]),
                 state(3, 0, [play(0xC)]), state(4, jazz.PUBLIC)], {1: [2], 2: [3], 3: [4]})

    def script(frame, d, a):
        if frame == 0:
            d.enter_state(a, 1)
            d.request_state(a, 2, drv.WAITS_FOR_END)
            for k in (0xB, 0xC):
                d.load((CLIP, 0, k))
        if frame == 50:
            d.request_state(a, 4, drv.WAITS_FOR_END | drv.ABORT | drv.INTERRUPT_IF_BUSY)
    d, _ = run(m, 60, script)
    assert plays(d)[-1] == (51, 0xC, sq.NOW)


def test_a_stop_node_fades_the_track_to_the_reset_pose_and_clears_the_interruption():
    stop = NS(kind='Stop', flags=jazz.AT_END, priority=10000, blend_in=0.1, next=[], actor=None)
    m = machine([state(1, jazz.ENTRY | jazz.PUBLIC), state(2, jazz.PUBLIC, [stop])], {1: [2]})
    m.priority = 17500

    def script(frame, d, a):
        if frame == 0:
            d.enter_state(a, 1)
        if frame == 3:
            a.interrupt = True
            d.request_state(a, 2, drv.WAITS_FOR_END)
    d, a = run(m, 6, script)
    assert [(f, x) for f, what, x in d.log if what == 'stop'] == [(4, (17500, F(0.1), sq.NOW))]  # the mark cuts
    assert not a.interrupt and a.wait == drv.FREE
    assert isinstance(a.tracks.tracks[17500].current.controller, sq.Reset)


def test_an_unknown_parameter_is_chosen_like_chance_and_a_pattern_names_the_clip():
    pattern = play(0, flags=0)
    pattern.clip, pattern.pattern = (0, 0, CLIP << 32 | jazz.PATTERN), '{AnimationName}'
    select = NS(kind='SoPn', parameter=NS(name=7), cases=[(0xA, [play(0xA, flags=0)]), (0xB, [pattern])])
    m = machine([state(1, jazz.ENTRY | jazz.PUBLIC), state(2, jazz.PUBLIC, [select])], {1: [2]})
    m.parameters = [NS(name=7, default=0xA)]
    asked = []

    def script(frame, d, a):
        if frame == 0:
            d.unknown = {7}
            d.set_param_string(pkg.fnv32('AnimationName'), 'a_idle_neutral_loop_1')
            d.enter_state(a, 1)
        if frame == 3:
            d.request_state(a, 2, drv.WAITS_FOR_END)
    d, _ = run(m, 8, script, choose=lambda kind, w: asked.append((kind, len(w))) or 1)
    assert asked == [('parameter', 3)] and d.params[7] == 0xB      # the two cases, or a value neither names
    assert plays(d) == [(5, 0x3D7F317DED703364, sq.NOW)]          # the pattern's clip, a tick to load


def test_the_graph_runs_breadth_first_and_a_synchronized_play_takes_no_unset_blend_in():
    # Roots: a Select leading to a Random, then a Play not loaded yet. Breadth first, the Play waits before the
    # Random (behind it in the queue) runs: the choice is made when the play leaves, a tick later.
    rand = NS(kind='Rand', outcomes=[(1.0, [NS(kind='SNSN', state=NS(name=1))])], flags=0)
    select = NS(kind='SoPn', parameter=NS(name=7), cases=[(None, [rand])])
    m = machine([state(1, jazz.ENTRY | jazz.PUBLIC), state(2, jazz.PUBLIC, [select, play(0xA, flags=0)])], {1: [2]})
    seen, frames = [], []

    def script(frame, d, a):
        seen[:] = [d]
        if frame == 3:
            d.enter_state(a, 2)     # no preload
    d, _ = run(m, 8, script, choose=lambda kind, w: frames.append(seen[0].frame) or 0)
    assert plays(d) == [(5, 0xA, sq.NOW)] and frames == [5]
    (req, _), = [x for _, what, x in d.log if what == 'play']
    assert req.blend_in == 0.0      # the node's 0 means unset (-1), which the synchronization group makes 0


def test_a_play_for_another_actor_goes_to_its_tracks_and_is_not_waited_for():
    # The fridge machine: the Sim's graph also opens the fridge's door. The door clip goes to the fridge's tracks;
    # the Sim waits for its own clip only, but its watcher lists both. A node naming an unbound actor plays nothing.
    fridge, nobody = NS(name=0x8B5521B6), NS(name=0x9B35F2E5)
    roots = [play(0xA, flags=0), play(0xB, flags=0, actor=fridge), play(0xC, flags=0, actor=nobody)]
    m = machine([state(1, jazz.ENTRY | jazz.PUBLIC), state(2, jazz.PUBLIC, roots)], {1: [2]})
    door = sq.Tracks(sim=False)

    def script(frame, d, a):
        if frame == 1:
            d.bind(fridge.name, door, sim=False)
            d.enter_state(a, 2)
    d, a = run(m, 8, script)
    assert [x[0].clip[2] for _, what, x in d.log if what == 'play'] == [0xA, 0xB]
    assert {c.key[2] for c in drv.live(a.tracks).values() if isinstance(c, drv.Watched)} == {0xA}
    assert {c.key[2] for c in drv.live(door).values() if isinstance(c, drv.Watched)} == {0xB}
    assert len(a.watcher.entries) == 2 and a.watcher.watched == min(a.watcher.entries)


def test_the_plays_of_a_graph_leave_together_when_it_stops_and_the_door_waits_for_the_sim():
    # The Sim's play is the master of the synchronization group, the door's a slave. Both leave after the graph,
    # master first. The Sim's track still plays a clip that may not be cut, so the master queues and the door's
    # clip queues waiting for it. Only the Sim's own clip counts for the watcher's pending (+0xD).
    fridge = NS(name=0x8B5521B6)
    roots = [play(0xA), play(0xB, flags=0, actor=fridge)]
    m = machine([state(1, jazz.ENTRY | jazz.PUBLIC), state(2, jazz.PUBLIC, roots)], {1: [2]})
    door = []

    def script(frame, d, a):
        if frame == 1:
            door.append(sq.Tracks(sim=False, sync=a.tracks.sync))
            d.bind(fridge.name, door[0], sim=False)
            a.tracks.play(10000, sq.NOW, sq.Clip((CLIP, 0, 0xC), 5.0), 0.0, -1.0)
            d.load((CLIP, 0, 0xA))
            d.load((CLIP, 0, 0xB))
            d.enter_state(a, 2)
    d, a = run(m, 4, script)
    assert plays(d) == [(2, 0xA, sq.QUEUE), (2, 0xB, sq.QUEUE)]
    item = door[0].tracks[10000].queue[0]
    assert item.sync is a.tracks.tracks[10000].queue[0].controller and item.flags & sq.WAITS
    assert [e.own for e in a.watcher.entries.values()] == [True, False]


def test_a_master_that_starts_at_once_starts_its_slaves_now():
    fridge = NS(name=0x8B5521B6)
    roots = [play(0xA, flags=0), play(0xB, flags=0, actor=fridge)]
    m = machine([state(1, jazz.ENTRY | jazz.PUBLIC), state(2, jazz.PUBLIC, roots)], {1: [2]})

    def script(frame, d, a):
        if frame == 1:
            d.bind(fridge.name, sq.Tracks(sim=False, sync=a.tracks.sync), sim=False)
            d.load((CLIP, 0, 0xA))
            d.load((CLIP, 0, 0xB))
            d.enter_state(a, 2)
    d, _ = run(m, 4, script)
    assert plays(d) == [(2, 0xA, sq.NOW), (2, 0xB, sq.NOW)]


def hug(bridge_at: int):
    """The hug's social machine (559FB38B089A635E): x waits in the JOIN state for y, which waits for its bridge."""
    x, y = NS(name=0x50C5D67), NS(name=0x50C5D66)
    roots = [play(0xA, flags=1, actor=y), play(0xB, flags=1, actor=x)]
    m = machine([state(1, jazz.ENTRY | jazz.PUBLIC), state(2, jazz.JOIN),
                 state(3, jazz.PUBLIC | jazz.SYNCHRONIZED, roots)], {1: [2], 2: [3]})
    m.flags = 0
    other = []

    def script(frame, d, a):
        if frame == 1:
            other.append(d.bind(y.name, sq.Tracks(sync=a.tracks.sync)))
            d.load((CLIP, 0, 0xA))
            d.load((CLIP, 0, 0xB))
            d.enter_state(a, 1)
            d.enter_state(other[0], 1)
            d.request_state(a, 3, drv.WAITS_FOR_END)
            d.request_state(other[0], 3, drv.WAITS_FOR_END | drv.BRIDGE_WAIT | drv.INTERRUPT)
        if frame == bridge_at:
            d.unbridge(other[0])
    d, a = run(m, bridge_at + 3, script)
    return d, a, other[0]


def test_a_join_state_waits_for_the_actor_held_by_its_bridge():
    d, x, y = hug(bridge_at=20)
    assert plays(d) == [(21, 0xA, sq.NOW), (21, 0xB, sq.NOW)]     # y's clip first: it is the main actor
    assert d.synced and d.main is y
    assert x.current.name == y.current.name == 3
    turns = [(f, x[5] & 0xFF, x[0] and x[0].name, x[4]) for f, what, x in d.log if what == 'turn' and f <= 2]
    assert turns[-2:] == [(2, 0x66, 1, drv.BRIDGED), (2, 0x67, 2, drv.JOINING)]


def test_a_bridge_that_goes_off_before_the_wait_drops_the_flag_of_the_queued_request():
    d = drv.Driver(machine([state(1)], {}), None, lambda kind, w: 0)
    a = d.bind(0x50C5D66, sq.Tracks())
    a.requests.append((drv.BRIDGE_WAIT | drv.WAITS_FOR_END, d.states[1]))
    d.unbridge(a)
    assert list(a.requests) == [(drv.WAITS_FOR_END, d.states[1])]


def test_a_bridge_goes_off_when_the_requesting_actor_enters_the_state():
    m = machine([state(1, jazz.ENTRY | jazz.PUBLIC), state(2, jazz.PUBLIC)], {1: [2]})
    fired = []

    def script(frame, d, a):
        if frame == 1:
            d.enter_state(a, 1)
            d.request_state(a, 2, drv.WAITS_FOR_END, drv.Bridge(2, lambda: fired.append(d.frame)))
    d, a = run(m, 6, script)
    assert fired == [2] and a.bridges == []


def test_a_needed_event_holds_the_watcher_until_it_fires():
    # a_idleBlend_16frames_x and a_fridge_takeFoodOut_x: the watcher closes only once the clip's last needed event
    # (event flag 4) has fired in this turn of the clip, however little of the clip is left.
    m = machine([state(1, jazz.ENTRY | jazz.PUBLIC), state(2, 0, [play(0xA)]), state(3, jazz.PUBLIC, [play(0xB)])],
                {1: [2], 2: [3]})

    def script(frame, d, a):
        if frame == 0:
            d.enter_state(a, 1)
        if frame == 3:
            d.request_state(a, 3, drv.WAITS_FOR_END)
    durations = {0xA: 1.0, 0xB: 1.0}
    assert plays(run(m, 60, script, durations=durations)[0])[1][0] == 18
    assert plays(run(m, 60, script, durations=durations, needs={0xA: F(0.2)})[0])[1][0] == 18
    # A starts at frame 4; its event at 0.9 s fires at frame 31, and B leaves with that turn.
    assert plays(run(m, 60, script, durations=durations, needs={0xA: F(0.9)})[0])[1][0] == 31


def test_the_plays_queued_behind_one_that_waits_load_with_it():
    # The actors of a synchronized state start their clips in the same tick in every recorded social: when a Play
    # waits for its clip, the Plays already queued start loading too.
    fridge = NS(name=0x8B5521B6)
    roots = [play(0xA, flags=0), play(0xB, flags=0, actor=fridge)]
    m = machine([state(1, jazz.ENTRY | jazz.PUBLIC), state(2, jazz.PUBLIC, roots)], {1: [2]})

    def script(frame, d, a):
        if frame == 1:
            d.bind(fridge.name, sq.Tracks(sim=False, sync=a.tracks.sync), sim=False)
            d.enter_state(a, 2)
    d, a = run(m, 6, script)
    assert [(f, key) for f, key, _ in plays(d)] == [(3, 0xA), (3, 0xB)]


def test_the_manager_updates_drivers_in_the_order_they_were_scheduled():
    m = machine([state(1, jazz.ENTRY | jazz.PUBLIC)], {})
    agenda = []
    first, second = (drv.Driver(m, lambda key: (F(1), False, None), lambda kind, w: 0) for _ in range(2))
    first.agenda = second.agenda = agenda
    second.schedule(False)
    first.schedule(False)
    second.schedule(False)
    assert agenda == [second, first]
