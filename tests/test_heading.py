import math

import numpy as np

from engine import heading
from engine import rig as rigmod
from engine.f32 import F


def make_rig():
    names = ['b__ROOT__', 'b__Spine0__', 'b__Neck__']
    rot = np.tile([0.0, 0, 0, 1], (3, 1))
    return rigmod.Rig(names, [-1, 0, 1], [0] * 3, np.zeros((3, 3)), rot, np.ones((3, 3)), [])


def rest(rig):
    local = np.zeros((3, 12), np.float32)
    local[:, 4:8], local[:, 8:11] = rig.rot, rig.scale
    return local


def test_wrap_brings_an_angle_into_minus_pi_to_pi():
    assert heading.wrap(0.25) == F(0.25) * heading.INV_TWO_PI * heading.TWO_PI
    assert abs(float(heading.wrap(2 * math.pi + 1.0)) - 1.0) < 1e-6
    assert abs(float(heading.wrap(4.0)) - (4.0 - 2 * math.pi)) < 1e-6
    assert abs(float(heading.wrap(-4.0)) - (2 * math.pi - 4.0)) < 1e-6


def test_angle_is_held_to_a_quarter_turn_and_approached_in_a_tenth_of_a_second():
    assert heading.angle(3.0, heading.LIMIT, 1.0) == heading.LIMIT
    assert heading.angle(1.0, 0.0, 0.01) == F(0.01) / heading.TIME * (heading.LIMIT * F(2.0)) + F(0.0)
    assert heading.angle(-1.0, 0.0, 10.0) == heading.held(heading.wrap(-1.0), heading.LIMIT)


def test_evaluate_turns_neck_and_spine_only_when_active_and_in_a_turning_mode():
    rig = make_rig()
    local = rest(rig)
    out, a = heading.evaluate(rig, local, 0x100, 1.0, 1.0, 0.02, active=False)
    assert out is local and a is None
    out, a = heading.evaluate(rig, local, 0x800, 0.5, 0.5, 0.02)
    np.testing.assert_array_equal(out, local)
    out, a = heading.evaluate(rig, local, 0x100, 0.5, 0.5, 0.02)
    assert abs(float(a) - 0.5) < 1e-6
    np.testing.assert_array_equal(out[0], local[0])
    np.testing.assert_allclose(out[2, 4:8], [0, math.sin(0.165), 0, math.cos(0.165)], atol=1e-6)
    np.testing.assert_allclose(out[1, 4:8], [0, math.sin(0.0825), 0, math.cos(0.0825)], atol=1e-6)
