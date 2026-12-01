"""The mixer node on a synthetic rig (no game resources in the repo)."""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import mixer  # noqa: E402
from engine import rig as rigmod  # noqa: E402

NAMES = ['root', 'spine', 'head', 'hand_slot']
FLAGS = [0x23, 0x22, 0x22, 0x42]


def make_rig():
    n = len(NAMES)
    rot = np.tile(np.array((0.0, 0.0, 0.0, 1.0)), (n, 1))
    return rigmod.Rig(list(NAMES), [-1, 0, 1, 1], [0] * n, np.full((n, 3), 9.0), rot, np.ones((n, 3)), [], list(FLAGS))


def pose(x, angle):
    local = np.zeros((len(NAMES), 12), np.float32)
    local[:, 0] = x
    local[:, 4] = np.sin(angle / 2)
    local[:, 7] = np.cos(angle / 2)
    local[:, 8:11] = 1
    return local


def test_one_layer_passes_through_and_slots_take_the_rest_pose():
    out = mixer.evaluate(make_rig(), [(pose(2, 0.4), 1.0, None)])
    assert out.dtype == np.float32
    assert np.allclose(out[:3], pose(2, 0.4)[:3], atol=1e-6)
    assert out[3, 0:3].tolist() == [9, 9, 9] and out[3, 4:8].tolist() == [0, 0, 0, 1]


def test_a_masked_layer_leaves_the_rest_of_the_weight_to_the_next():
    face = np.array([0, 0, 1, 1], np.float32)
    out = mixer.evaluate(make_rig(), [(pose(4, 0.0), 0.5, face), (pose(0, 0.0), 1.0, None), (pose(100, 0.0), 1.0, None)])
    assert out[:3, 0].tolist() == [0, 0, 2]            # head: half of each; the third layer is never read


def test_bones_with_too_little_weight_take_the_rest_pose():
    out = mixer.evaluate(make_rig(), [(pose(4, 0.0), 0.004, np.ones(4, np.float32)), (pose(0, 0.0), 0.0, None)])
    assert (out[:, 0] == 9).all()


def test_opposite_quaternions_add_the_short_way():
    b = pose(0, 0.2)
    b[:, 4:8] *= -1
    out = mixer.evaluate(make_rig(), [(pose(0, 0.0), 0.5, np.ones(4, np.float32)), (b, 1.0, None)])
    q = out[0, 4:8]
    assert abs(float(np.linalg.norm(q)) - 1) < 1e-6
    assert abs(2 * np.arctan2(abs(q[0]), abs(q[3])) - 0.1) < 1e-6
