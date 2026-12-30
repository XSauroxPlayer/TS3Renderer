"""tools/clipfix.py despike_object: a key of an object's bone off its turn for a frame (a counter-rotation keyed
halfway across the 360 degree wrap) is smoothed; a fast steady spin and a turn that stays are left alone."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))
import clipfix  # noqa: E402
from engine import clip as cm  # noqa: E402


def about_z(degrees):
    h = np.radians(np.asarray(degrees, float)) / 2
    z = np.zeros_like(h)
    return np.stack([z, z, np.sin(h), np.cos(h)], axis=1).astype(np.float32)            # x y z w


def clip_of(degrees, frames=None):
    frames = np.arange(len(degrees)) if frames is None else np.asarray(frames)
    c = cm.Clip.__new__(cm.Clip)
    c.tracks = {0x1234: {cm.ORIENTATION: cm.Curve(cm.ORIENTATION, frames, about_z(degrees), None)}}
    return c


def chain_rig(names, hashes):
    """A rig of bones each hanging from the one before, 10 cm apart along y."""
    from engine import rig as rigmod
    n = len(names)
    pos = np.zeros((n, 3), np.float32)
    pos[1:, 1] = 0.1
    rot = np.tile(np.array([0, 0, 0, 1], np.float32), (n, 1))
    return rigmod.Rig(list(names), list(range(-1, n - 1)), list(hashes), pos, rot, np.ones((n, 3), np.float32))


def angles(c):
    q = c.tracks[0x1234][cm.ORIENTATION].values
    return np.degrees(np.unwrap(2 * np.arctan2(q[:, 2], q[:, 3])))


def test_key_across_the_wrap_is_smoothed():
    # the counterfeiting machine's handle: -244.3, -39.8, 100.4 (= -259.6) where -252 belongs
    c = clip_of([-229.0, -236.6, -244.3, -39.8, 100.4, 93.2, 86.0])
    changed, lines, spans = clipfix.despike_object(c)
    assert spans == [(2, 4)] and len(changed) == 1 and 'frame 3' in lines[0]
    a = angles(c)
    assert abs(((a[3] - a[2]) + 180) % 360 - 180) < 10          # now on the turn: about -252


def test_fast_steady_spin_is_left():
    c = clip_of([0, 170, 340, 150, 320, 130])                     # 170 degrees a frame, every frame
    assert clipfix.despike_object(c)[0] == {}


def test_turn_that_stays_is_left():
    c = clip_of([0, 2, 4, 120, 122, 124])
    assert clipfix.despike_object(c)[0] == {}


def test_sparse_keys_are_left():
    c = clip_of([0, 2, 179, 4, 6], frames=[0, 1, 5, 12, 13])     # a flip over frames (food turned over)
    assert clipfix.despike_object(c)[0] == {}


def test_a_turn_that_stays_is_spread_and_the_motion_around_it_kept(monkeypatch):
    rig = chain_rig(['b__R_Hand__'], [0x1234])
    # the hand stands still (its speed decides whether the turn is a throw's)
    monkeypatch.setattr(clipfix.ikfix, '_poses', lambda rig, c: (None, [[[0.0] * 12] for _ in range(14)]))
    # a hand turning 1 degree a frame, then 170 degrees at once at frame 6, then 1 a frame again
    deg = [0, 1, 2, 3, 4, 5, 175, 176, 177, 178, 179, 180, 181, 182]
    c = clip_of(deg)
    c.frame_duration, c.frame_count = 1 / 30, len(deg)
    changed, lines = clipfix.spread_turns(rig, c)
    a = angles(c)
    steps = np.abs(np.diff(a))
    assert len(changed) == 1 and 'frame 6' in lines[0]
    assert steps.max() <= clipfix.SPREAD and abs(a[-1] - 182) < 1e-3 and abs(a[0]) < 1e-3
    assert abs(a[1] - 1) < 1e-3                      # outside the window as before


def test_a_turn_of_a_fast_bone_is_kept(monkeypatch):
    from engine import rig as rigmod
    rig = rigmod.Rig.__new__(rigmod.Rig)
    rig.names, rig.hashes = ['b__R_Hand__'], [0x1234]
    # the hand moving 20 cm a frame: a throw
    monkeypatch.setattr(clipfix.ikfix, '_poses', lambda rig, c: (None, [[[0.2 * f] + [0.0] * 11] for f in range(14)]))
    c = clip_of([0, 1, 2, 3, 4, 5, 175, 176, 177, 178, 179, 180, 181, 182])
    assert clipfix.spread_turns(rig, c) == ({}, [])


def leg_clip(thigh, calf, foot):
    c = cm.Clip.__new__(cm.Clip)
    frames = np.arange(len(thigh))
    c.tracks = {h: {cm.ORIENTATION: cm.Curve(cm.ORIENTATION, frames, about_z(d), None)}
                for h, d in ((1, thigh), (2, calf), (3, foot))}
    c.frame_duration, c.frame_count = 1 / 30, len(thigh)
    return c


LEG = ['b__R_Thigh__', 'b__R_Calf__', 'b__R_Foot__']
STILL = [0, 1, 2, 3, 4, 5, 5, 5, 5, 5, 5, 5, 5, 5]


def test_a_thigh_and_a_foot_turning_against_each_other_are_spread_together(monkeypatch):
    rig = chain_rig(LEG, [1, 2, 3])
    monkeypatch.setattr(clipfix.ikfix, '_poses', lambda rig, c: (None, [[[0.0] * 12] * 3 for _ in range(14)]))
    # the thigh turns 150 degrees at frame 6, the foot 150 back: the foot stays still in the world
    c = leg_clip([d + 150 * (f >= 6) for f, d in enumerate(STILL)], [0] * 14, [-150 * (f >= 6) for f in range(14)])
    changed, lines = clipfix.spread_turns(rig, c)
    assert len(changed) == 2 and all('frame 6' in line for line in lines)


def test_a_spread_that_turns_a_bone_below_faster_is_undone(monkeypatch):
    rig = chain_rig(LEG, [1, 2, 3])
    # the calf moves 20 cm a frame, so its turn is kept: spreading the thigh and the foot around it would turn the
    # foot, still in the world before, by the calf's 100 degrees in one frame (Castaway's fightee_start, frame 43)
    monkeypatch.setattr(clipfix.ikfix, '_poses', lambda rig, c: (None, [[[0.0] * 12, [0.2 * f] + [0.0] * 11, [0.0] * 12]
                                                                        for f in range(14)]))
    c = leg_clip([d + 150 * (f >= 6) for f, d in enumerate(STILL)], [100 * (f >= 6) for f in range(14)],
                 [-250 * (f >= 6) for f in range(14)])
    assert clipfix.spread_turns(rig, c) == ({}, [])


def test_a_fast_bone_swung_by_the_bone_above_is_spread_with_it(monkeypatch):
    rig = chain_rig(LEG, [1, 2, 3])
    # the calf moves 20 cm a frame because the thigh turns on the same frame: left out, it would turn in the
    # model by its 100 degrees in one frame (hotTub_cuddler_makeout_reject, frame 32); all three are spread
    monkeypatch.setattr(clipfix.ikfix, '_poses', lambda rig, c: (None, [[[0.0] * 12, [0.2 * f] + [0.0] * 11, [0.0] * 12]
                                                                        for f in range(14)]))
    c = leg_clip([d - 100 * (f >= 6) for f, d in enumerate(STILL)], [100 * (f >= 6) for f in range(14)],
                 [-100 * (f >= 6) for f in range(14)])
    changed, lines = clipfix.spread_turns(rig, c)
    assert {track for track, _ in changed} == {1, 2, 3} and len(lines) == 3
    assert clipfix._world_turns(rig, c, [0, 1, 2], 0, 13).max() < clipfix.SPREAD


def test_a_loop_whose_first_frames_hold_another_pose_takes_the_pose_it_closes_on(monkeypatch):
    from engine import rig as rigmod
    rig = rigmod.Rig.__new__(rigmod.Rig)
    rig.names = list(clipfix.STRAY_ENDS)
    rig.hashes = [0x1234, 1, 2, 3, 4]
    # the right hand (index 1 of the ends) 60 cm off in frames 0 and 1; frames 2.. move 1 cm a frame and come back
    xs = [0.6, 0.6] + [0.01 * min(f - 2, 12 - f) for f in range(2, 13)]
    monkeypatch.setattr(clipfix.ikfix, '_poses', lambda rig, c: (None, [[[0.0] * 12, [x] + [0.0] * 11, *([[0.0] * 12] * 3)]
                                                                        for x in xs]))
    c = clip_of([30, 30] + [0] * 11)
    c.frame_count = 13
    changed, lines = clipfix.stray_start(rig, c)
    assert len(changed) == 1 and 'frames 0-1 took frame 2' in lines[0]
    assert np.allclose(angles(c)[:3], 0.0)


def test_a_loop_that_closes_on_its_first_frame_is_left(monkeypatch):
    from engine import rig as rigmod
    rig = rigmod.Rig.__new__(rigmod.Rig)
    rig.names, rig.hashes = list(clipfix.STRAY_ENDS), [0x1234, 1, 2, 3, 4]
    xs = [0.01 * min(f, 12 - f) for f in range(13)]
    monkeypatch.setattr(clipfix.ikfix, '_poses', lambda rig, c: (None, [[[0.0] * 12, [x] + [0.0] * 11, *([[0.0] * 12] * 3)]
                                                                        for x in xs]))
    c = clip_of([0] * 13)
    c.frame_count = 13
    assert clipfix.stray_start(rig, c) == ({}, [])


def test_a_turn_of_an_arm_that_holds_an_object_is_kept(monkeypatch):
    from types import SimpleNamespace
    rig = chain_rig(['b__R_Hand__'], [0x1234])
    rig.chains = [SimpleNamespace(bones=[]), SimpleNamespace(bones=[0])]
    monkeypatch.setattr(clipfix.ikfix, '_poses', lambda rig, c: (None, [[[0.0] * 12] for _ in range(14)]))
    c = clip_of([0, 1, 2, 3, 4, 5, 175, 176, 177, 178, 179, 180, 181, 182])
    c.frame_duration, c.frame_count = 1 / 30, 14
    # the right hand on the object's crank: its grip changes with the target
    assert clipfix.spread_turns(rig, c, [[], [(0, 'object', 'slot_crank_ik')]]) == ({}, [])
    assert clipfix.spread_turns(rig, c, [[], [(0, 'x', 'b__ROOT__')]])[1]


def test_a_wobble_is_smoothed_and_the_motion_around_it_kept():
    from engine import rig as rigmod
    rig = rigmod.Rig.__new__(rigmod.Rig)
    rig.names, rig.hashes = ['b__R_UpperArm__'], [0x1234]
    # turning 5 degrees a frame, with a roll of +20, -60, +30 at frames 6-8 (reNuYuSenso_getOut's upper arm)
    deg = [0, 5, 10, 15, 20, 25, 50, -5, 30, 45, 50, 55]
    c = clip_of(deg)
    changed, lines = clipfix.smooth_wobbles(rig, c)
    a = angles(c)
    assert len(changed) == 1 and 'wobble smoothed' in lines[0]
    assert np.abs(np.diff(a)).max() < 20 and abs(a[0]) < 1e-3 and abs(a[-1] - 55) < 1e-3


def test_a_steady_fast_turn_is_not_a_wobble():
    from engine import rig as rigmod
    rig = rigmod.Rig.__new__(rigmod.Rig)
    rig.names, rig.hashes = ['b__R_UpperArm__'], [0x1234]
    assert clipfix.smooth_wobbles(rig, clip_of([0, 50, 100, 150, 200, 250, 300, 350]))[0] == {}


def test_a_wobble_that_steadies_the_hand_is_left_alone(monkeypatch):
    from engine import rig as rigmod
    rig = rigmod.Rig.__new__(rigmod.Rig)
    rig.names, rig.hashes = ['b__R_Forearm__', 'b__R_Hand__'], [0x1234, 0x5678]
    deg = [0, 5, 10, 15, 20, 25, 50, -5, 30, 45, 50, 55]
    # flourSackBaby_rock: the hand turns the other way and keeps a steady path; smoothed alone, the hand jumps
    monkeypatch.setattr(clipfix, '_jerk', lambda rig, c, bone, f0, f1: 1.0 if angles(c)[7] < 0 else 9.0)
    c = clip_of(deg)
    assert clipfix.smooth_wobbles(rig, c) == ({}, [])
    assert np.allclose(angles(c), deg, atol=1e-3)
    monkeypatch.setattr(clipfix, '_jerk', lambda rig, c, bone, f0, f1: 9.0 if angles(c)[7] < 0 else 1.0)
    assert clipfix.smooth_wobbles(rig, clip_of(deg))[1]


def test_an_arm_wobble_is_left_to_the_ik_only_where_the_object_weighs_in_full(monkeypatch):
    from types import SimpleNamespace
    from engine import rig as rigmod
    rig = rigmod.Rig.__new__(rigmod.Rig)
    rig.names, rig.hashes = ['b__R_UpperArm__', 'info'], [0x1234, 0x5678]
    rig.chains = [SimpleNamespace(bones=[], info=[]), SimpleNamespace(bones=[0], info=[1])]
    deg = [0, 5, 10, 15, 20, 25, 50, -5, 30, 45, 50, 55]
    table = [[], [(0, 'object', 'slot_handle_ik')]]
    for weight, smoothed in ((1.0, False), (0.35, True)):     # reNuYuSenso_succeed: the target ramping out
        local = np.zeros((2, 3))
        local[1, 2] = weight
        monkeypatch.setattr(clipfix.ikfix, '_poses', lambda rig, c, at=None: ([local] * 12, None))
        assert bool(clipfix.smooth_wobbles(rig, clip_of(deg), table)[1]) == smoothed
