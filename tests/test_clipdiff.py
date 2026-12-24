import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))

import clipdiff  # noqa: E402


def about_z(degrees):
    a = np.radians(degrees)
    return np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])


def test_jumps_finds_each_bones_worst_turn_and_step_and_their_frames():
    # bone 0 turns 10, 10, then 150 degrees (frame 3); bone 1 stays turned and moves 2 cm, then 30 (frame 2)
    rots = np.array([[about_z(a), about_z(45)] for a in (0, 10, 20, 170)])
    pos = np.array([[[0, 0, 0], [0, 0, 0]], [[0, 0, 0], [2, 0, 0]], [[0, 0, 0], [32, 0, 0]], [[0, 0, 0], [32, 0, 0]]],
                   float)
    turn, turn_frame, step, step_frame = clipdiff.jumps(rots, pos)
    assert np.allclose(turn, [150, 0], atol=1e-4)
    assert turn_frame[0] == 3
    assert np.allclose(step, [0, 30])
    assert step_frame[1] == 2


def test_jumps_of_a_one_frame_clip_are_nothing():
    turn, _tf, step, _sf = clipdiff.jumps(np.array([[about_z(0)]]), np.zeros((1, 1, 3)))
    assert turn.tolist() == [0] and step.tolist() == [0]


def worst(turn, step):
    return {'b__L_Hand__': {'turn': turn, 'turn_frame': 1, 'step': step, 'step_frame': 1},
            'b__Pelvis__': {'turn': 5.0, 'turn_frame': 1, 'step': 1.0, 'step_frame': 1}}


def test_verdict_reads_the_worst_bone_on_each_side_and_worse_wins():
    assert clipdiff.verdict(worst(154, 5), worst(63, 5), 15, 5) == 'better'
    assert clipdiff.verdict(worst(30, 5), worst(40, 9), 15, 5) == 'same'
    assert clipdiff.verdict(worst(43, 42), worst(89, 75), 15, 5) == 'worse'
    # a turn fixed while a hand now jumps 10 cm more: worse, it needs a look
    assert clipdiff.verdict(worst(154, 5), worst(63, 15), 15, 5) == 'worse'


def test_two_folders_of_loose_clips_are_one_pair(tmp_path):
    old, new = tmp_path / 'old', tmp_path / 'new'
    for d in (old, new):
        d.mkdir()
        (d / 'a2o_x.clip').write_bytes(b'not a clip')
    assert clipdiff.pairs(str(old), str(new)) == [(old, new)]
    assert clipdiff.sim_clips(old) == {}            # a file the clip reader refuses is not compared
