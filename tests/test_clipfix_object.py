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
    from engine import rig as rigmod
    rig = rigmod.Rig.__new__(rigmod.Rig)
    rig.names, rig.hashes = ['b__R_Hand__'], [0x1234]
    # the hand stands still (its speed decides whether the turn is a throw's)
    monkeypatch.setattr(clipfix.ikfix, '_poses', lambda rig, c: (None, [[[0.0] * 12] for _ in range(14)]))
    # a hand turning 1 degree a frame, then 170 degrees at once at frame 6, then 1 a frame again
    deg = [0, 1, 2, 3, 4, 5, 175, 176, 177, 178, 179, 180, 181, 182]
    c = clip_of(deg)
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


def test_a_target_that_never_weighs_gives_its_place_up():
    # Info bones 5 and 6: the first never weighs (Open for Business's shopping bag on the thigh), the second does
    locals_ = [np.zeros((8, 8)) for _ in range(3)]
    locals_[1][6, 2] = 0.5
    targets = [(0, 'x', 'b__L_ThighTarget_slot'), (1, 'x', 'b__L_Hand_slot'), (12, 'x', 'beyond')]
    assert clipfix.ikfix.live(targets, [5, 6], locals_) == targets[1:]
