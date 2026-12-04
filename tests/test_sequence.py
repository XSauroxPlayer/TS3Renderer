"""engine/sequence.py on made-up clips: the rules read in the game, with the weights and times worked out here in
float32. The check against a recording is tools/sequence.py."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import sequence as sq  # noqa: E402
from engine.f32 import F  # noqa: E402

DT = F(1 / 30)
A, B, C = (1, 0, 0xA), (1, 0, 0xB), (1, 0, 0xC)


def run(seq, steps):
    for _ in range(steps):
        seq.update(DT)
    return seq.node()


def test_main_track_of_a_sim_starts_hard_from_nothing():
    seq = sq.Sequence(fades=False)
    seq.play(sq.QUEUE, sq.Clip(A, 2.0), 0.4, -1.0)
    n = seq.node()
    assert (n.kind, n.key, n.weight, n.time) == ('clip', A, sq.ONE, sq.ZERO)
    assert run(seq, 3).time == DT + DT + DT


def test_other_tracks_fade_in_from_nothing():
    seq = sq.Sequence()
    seq.play(sq.QUEUE, sq.Clip(A, 2.0), 0.4, -1.0)
    assert seq.node() is None                       # weight 0: nothing is written
    n = run(seq, 1)
    assert (n.kind, n.key) == ('clip', A) and n.weight == DT / F(0.4)
    n = run(seq, 1)
    assert n.weight == DT / F(0.4) + DT / F(0.4)
    assert run(seq, 20).weight == sq.ONE


def test_queued_clip_crossfades_at_the_end_of_the_current_one():
    seq = sq.Sequence(fades=False)
    a = sq.Clip(A, 1.0)
    seq.play(sq.QUEUE, a, 0.0, -1.0)
    seq.play(sq.QUEUE, sq.Clip(B, 1.0), 0.2, -1.0)
    left = None
    for _ in range(40):
        left = a.left()
        seq.update(DT)
        n = seq.node()
        if n.kind == 'blend':
            break
        assert n.key == A
    assert sq.ZERO < left <= F(0.2)                 # the blend is cut to what is left of the clip
    w = DT / left
    assert [(c.key, c.weight) for c in n.children] == [(A, sq.ONE - w), (B, w)]
    assert n.children[1].time == DT
    n = run(seq, 10)
    assert (n.kind, n.key, n.weight) == ('clip', B, sq.ONE)


def test_now_during_a_transition_blends_from_the_blend():
    seq = sq.Sequence(fades=False)
    seq.play(sq.NOW, sq.Clip(A, 5.0), 0.0, -1.0)
    seq.play(sq.NOW, sq.Clip(B, 5.0), 0.5, -1.0)
    run(seq, 2)
    seq.play(sq.NOW, sq.Clip(C, 5.0), 0.5, -1.0)
    n = run(seq, 1)
    inner, c = n.children
    w, v = DT / F(0.5), DT / F(0.5) + DT / F(0.5) + DT / F(0.5)
    assert (n.kind, inner.kind, c.key) == ('blend', 'blend', C)
    assert (inner.weight, c.weight) == (sq.ONE - w, w)
    assert [(x.key, x.weight) for x in inner.children] == [(A, sq.ONE - v), (B, v)]


def test_looping_clip_ends_its_turn_when_something_is_queued():
    seq = sq.Sequence(fades=False)
    a = sq.Clip(A, 0.5, loops=0)
    seq.play(sq.QUEUE, a, 0.0, -1.0)
    run(seq, 20)
    assert a.done == 1 and a.remaining() == sq.FOREVER
    seq.play(sq.QUEUE, sq.Clip(B, 1.0), 0.0, 0.0)
    run(seq, 1)
    assert a.loops == 2
    n = run(seq, 15)
    assert (n.kind, n.key) == ('clip', B)


def test_held_pose_stays_and_the_next_clip_replaces_it_without_a_blend():
    seq = sq.Sequence(fades=False)
    seq.play(sq.QUEUE, sq.Clip(A, 0.1), 0.0, -1.0, hold=True)
    n = run(seq, 10)
    assert n.kind == 'leaving' and n.children[0].key == A
    seq.play(sq.QUEUE, sq.Clip(B, 1.0), 0.4, -1.0)
    assert seq.node().kind == 'leaving'             # queued: the step takes it
    n = run(seq, 1)
    assert (n.kind, n.key, n.weight, n.time) == ('clip', B, sq.ONE, DT)     # no blend from a held pose


def test_next_drops_what_was_queued_and_stop_empties_the_track():
    seq = sq.Sequence(fades=False)
    seq.play(sq.QUEUE, sq.Clip(A, 1.0), 0.0, -1.0)
    seq.play(sq.QUEUE, sq.Clip(B, 1.0), 0.0, -1.0)
    seq.play(sq.NEXT, sq.Clip(C, 1.0), 0.0, -1.0)
    assert [i.controller.key for i in seq.queue] == [C]
    seq.stop()
    assert seq.idle() and seq.node() is None


def test_tracks_drop_the_idle_ones_and_a_moving_clip_writes_its_step():
    tracks = sq.Tracks()
    tracks.play(10000, sq.QUEUE, sq.Clip(A, 1.0), 0.0, -1.0)
    tracks.play(17500, sq.QUEUE, sq.Clip(B, 0.05), 0.0, -1.0)
    tracks.update(DT)
    assert {p: n.step for p, n in tracks.nodes().items()} == {10000: DT, 17500: DT}
    for _ in range(3):
        tracks.update(DT)
    assert list(tracks.tracks) == [10000]
    tracks.play(10000, sq.NOW, sq.Clip(C, 1.0, moves=True), 0.0, -1.0)
    tracks.update(DT)
    assert tracks.nodes()[10000].step == sq.ZERO    # the step has already written the tree


def test_a_request_waits_for_its_master_on_another_track_and_starts_with_it():
    # The fridge: the door's clip waits for the Sim's. The Sim's track still plays something, so its clip is queued;
    # it starts in the step (marking its master started) and does not advance in it. After the step of every
    # object the registry starts the door's clip, hard, cutting what its track holds. Both advance from the next
    # step on, together.
    sync = sq.SyncRegistry()
    sim, door = sq.Sequence(fades=False, sync=sync), sq.Sequence(fades=False, sync=sync)
    sim.play(sq.QUEUE, sq.Clip(C, 0.02), 0.0, -1.0)
    sim.update(DT)                                      # over, but still on the track until its next step
    door.play(sq.NOW, sq.Clip(C, 5.0), 0.0, -1.0)       # an old clip on the door
    master, slave = sq.Clip(A, 1.0), sq.Clip(B, 1.0)
    assert not sim.play(sq.QUEUE, master, 0.0, -1.0, sync=master)
    assert not door.play(sq.QUEUE, slave, 0.0, -1.0, sync=master, wait=True)
    assert door.queue[0].flags & (sq.SLAVE | sq.WAITS) == sq.SLAVE | sq.WAITS
    sim.update(DT)
    door.update(DT)
    assert sim.node().key == A and master.local == sq.ZERO      # started, not advanced
    assert door.node().key == C                                 # still waiting
    sync.flush()
    assert door.node().key == B and slave.local == sq.ZERO and not door.queue and not sync.entries
    sim.update(DT)
    door.update(DT)
    assert master.local == slave.local == DT


def test_a_master_that_starts_at_once_frees_nobody_and_a_wait_without_master_still_queues():
    sync = sq.SyncRegistry()
    seq = sq.Sequence(fades=False, sync=sync)
    a = sq.Clip(A, 1.0)
    assert seq.play(sq.QUEUE, a, 0.0, -1.0, sync=a)             # idle track: it starts, nothing is registered
    assert not sync.entries
    other = sq.Sequence(fades=False, sync=sync)
    assert not other.play(sq.QUEUE, sq.Clip(B, 1.0), 0.0, -1.0, wait=True)
    assert other.queue and not other.queue[0].flags & sq.WAITS
    other.update(DT)
    assert other.node().key == B                                # it plays at the next step


def test_a_master_that_goes_away_lets_its_slaves_play_in_turn():
    sync = sq.SyncRegistry()
    sim, door = sq.Sequence(fades=False, sync=sync), sq.Sequence(fades=False, sync=sync)
    sim.play(sq.NOW, sq.Clip(C, 5.0), 0.0, -1.0)
    door.play(sq.NOW, sq.Clip(C, 0.5), 0.0, -1.0)
    master = sq.Clip(A, 1.0)
    sim.play(sq.QUEUE, master, 0.0, -1.0, sync=master)
    door.play(sq.QUEUE, sq.Clip(B, 1.0), 0.0, -1.0, sync=master, wait=True)
    sim.play(sq.NEXT, sq.Clip(C, 1.0), 0.0, -1.0)              # drops the master
    sync.flush()
    assert not door.queue[0].flags & sq.WAITS and not sync.entries


def test_a_scaled_controller_advances_its_clip_by_the_speed_and_scales_its_times():
    clip = sq.Clip((1, 0, 2), 1.0)
    scaled = sq.Scaled(clip, 0.5)
    scaled.update(sq.F(0.25))
    assert clip.local == sq.F(0.125)
    assert scaled.remaining() == sq.F(sq.F(1.0 - 0.125) * sq.F(0.5)) == scaled.left()
