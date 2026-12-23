"""The look-at node on a synthetic rig (no game resources in the repo)."""
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import lookat  # noqa: E402
from engine import rig as rigmod  # noqa: E402
from engine.f32 import F  # noqa: E402

NAMES = ['b__Spine1__', 'b__Neck__', 'b__Head__', 'b__EyeArea__', 'b__LeftEye__', 'b__RightEye__']
PARENTS = [-1, 0, 1, 2, 2, 2]
POSITIONS = [(0, 1, 0), (0, 0.4, 0), (0, 0.1, 0), (0, 0.05, 0.1), (0.03, 0.05, 0.1), (-0.03, 0.05, 0.1)]
WORLD = np.eye(4, dtype=np.float32).ravel()
REST = lookat.State((0.0, 0.0, 0.0), F(0), F(0), F(0), F(0), F(0))
DT = 1 / 30


def make_rig():
    n = len(NAMES)
    rot = np.tile(np.array((0.0, 0.0, 0.0, 1.0)), (n, 1))
    return rigmod.Rig(list(NAMES), list(PARENTS), [0] * n, np.array(POSITIONS, float), rot, np.ones((n, 3)), [])


def pose():
    local = np.zeros((len(NAMES), 12), np.float32)
    local[:, 0:3] = POSITIONS
    local[:, 7] = 1
    local[:, 8:11] = 1
    return local


def aim_at(x, y, z):
    world = np.eye(4, dtype=np.float32)
    world[3, :3] = (x, y, z)
    return lookat.Aim(world, None)


def forward(rig, local, bone):
    frames = [[F(v) for v in row] for row in local]
    model = [None] * len(frames)
    lookat.rebuild(rig, frames, model, range(len(frames)))
    return np.array(lookat.rot(lookat.Z_AXIS, model[bone][4:8]), float), np.array(model[bone][0:3], float)


def run(rig, aim, updates, state=REST, offset=(1.0, 0.0, 0.0)):
    out = pose()
    for _ in range(updates):
        out, state = lookat.evaluate(rig, pose(), WORLD, state, DT, aim, offset)
    return out, state


def test_without_a_target_nothing_moves():
    out, state = run(make_rig(), None, 3)
    assert np.array_equal(out, pose())
    assert state.weight == 0


def test_weight_rises_in_half_a_second_and_falls_back():
    rig = make_rig()
    _, state = run(rig, aim_at(0, 1.5, 5), 1)
    assert state.weight == F(F(DT) / F(0.5))
    _, state = run(rig, aim_at(0, 1.5, 5), 30)
    assert state.weight == 1
    _, state = run(rig, None, 5, state)
    assert 0.6 < state.weight < 0.7
    assert state.target[2] == 5     # the target stays where it was while the weight fades


def test_head_and_eyes_turn_to_a_target_on_the_side():
    rig = make_rig()
    out, state = run(rig, aim_at(2, 1.55, 2), 90, offset=(0.0, 0.0, 0.0001))
    (head, _), (eye, eye_at) = forward(rig, out, 2), forward(rig, out, 4)
    assert head[0] > 0.5 and abs(head[1]) < 0.1        # the head yaws to the target's side, level
    assert math.isclose(abs(state.yaw), math.pi / 4, abs_tol=0.03)
    to_target = np.array((2, 1.55, 2.0001)) - eye_at
    assert float(eye @ to_target) / np.linalg.norm(to_target) > math.cos(math.radians(1))
    for bone in (0, 3):
        assert np.array_equal(out[bone], pose()[bone])


def test_yaw_and_eyes_stop_at_their_limits():
    rig = make_rig()
    out, state = run(rig, aim_at(5, 1.55, -5), 120, offset=(0.0, 0.0, 0.0001))
    # rsqrtss differs between processors (engine/f32.py): on some the head-to-spine deviation comes out at a few
    # 1e-4 radians instead of 0, and its fade takes as much off the yaw.
    assert math.isclose(abs(state.yaw), math.radians(65), abs_tol=1e-3)
    (head, _), (eye, _) = forward(rig, out, 2), forward(rig, out, 4)
    assert math.degrees(math.acos(min(1.0, float(head @ eye)))) <= 30.001


def test_smooth_moves_by_a_limited_step():
    assert lookat.smooth(F(0), F(1), F(0.1), F(0.5), F(2)) == F(F(0.1) / F(0.5)) * F(2)
    assert lookat.smooth(F(0), F(-1), F(0.1), F(0.5), F(2)) == -(F(F(0.1) / F(0.5)) * F(2))
    assert lookat.smooth(F(0.25), F(0.5), F(0.1), F(0.5), F(2)) == F(0.5)


def test_frame_of_and_invert_are_inverse():
    angle = 0.7
    m = np.eye(4, dtype=np.float32)
    m[0, 0], m[0, 2], m[2, 0], m[2, 2] = math.cos(angle), -math.sin(angle), math.sin(angle), math.cos(angle)
    m[3, :3] = (1, 2, 3)
    frame = lookat.frame_of([F(v) for v in m.ravel()])
    point = (F(0.3), F(-0.2), F(0.9))
    back = lookat.xform(lookat.xform(point, frame), lookat.invert(frame))
    assert np.allclose(np.array(back, float), np.array(point, float), atol=1e-6)
    assert np.allclose(np.array(lookat.xform(point, frame), float), np.array(point, float) @ m[:3, :3] + m[3, :3],
                       atol=1e-6)


def test_without_slot_and_offset_the_target_is_three_quarters_up_the_bounding_box():
    rig = make_rig()
    aim = aim_at(2, 0, 2)
    aim.box = np.array([[-1, 0.2, -1, 0], [1, 2.0, 1, 0]], np.float32)
    _, state = run(rig, aim, 1, offset=(0.0, 0.0, 0.0))
    assert tuple(state.target) == (2, F(0.2) + (F(2.0) - F(0.2)) * F(0.75), 2)
    try:
        run(rig, aim_at(2, 0, 2), 1, offset=(0.0, 0.0, 0.0))
    except NotImplementedError:
        return
    raise AssertionError('a target without slot, offset and box went through')


def _quat(axis, angle):
    s = math.sin(angle / 2)
    return tuple(F(v) for v in (axis[0] * s, axis[1] * s, axis[2] * s, math.cos(angle / 2)))


def test_euler_takes_heading_attitude_and_bank_and_the_poles():
    bank, heading, attitude = lookat._euler(_quat((0, 1, 0), 0.5))
    assert abs(heading - 0.5) < 1e-6 and abs(attitude) < 1e-6 and abs(bank) < 1e-6
    bank, heading, attitude = lookat._euler(_quat((0, 0, 1), 0.3))
    assert abs(attitude - 0.3) < 1e-6 and abs(heading) < 1e-6
    bank, heading, attitude = lookat._euler(_quat((1, 0, 0), -0.2))
    assert abs(bank + 0.2) < 1e-6
    bank, heading, attitude = lookat._euler(_quat((0, 0, 1), math.pi / 2))     # past the pole's test
    assert attitude == lookat.HALF_PI and bank == 0


def test_wrap_fmod_brings_an_angle_into_minus_pi_to_pi():
    for a in (0.0, 1.0, -1.0, 4.0, -4.0, 7.0):
        r = float(lookat._wrap_fmod(F(a)))
        assert -math.pi <= r <= math.pi + 1e-6
        assert abs(math.remainder(r - a, 2 * math.pi)) < 1e-5


def test_within_holds_to_the_limits_around_the_own_pose_and_keeps_zero_inside():
    assert lookat._within(F(1.0), F(0.0), F(0.5), F(0.8)) == F(0.8)
    assert lookat._within(F(-1.0), F(0.0), F(0.5), F(0.8)) == F(-0.5)
    assert lookat._within(F(0.3), F(0.2), F(0.5), F(0.8)) == F(0.3)
    # The own pose already past the upper limit: the range shrinks to 0 above.
    assert lookat._within(F(0.3), F(1.0), F(0.5), F(0.8)) == F(0.0)


def test_arc_turns_one_unit_vector_onto_another():
    q = lookat._arc(lookat.X_AXIS, (F(0.0), F(0.0), F(1.0)))
    v = lookat.rot(lookat.X_AXIS, q)
    np.testing.assert_allclose(v, (0, 0, 1), atol=1e-6)
    q = lookat._arc(lookat.X_AXIS, (F(-1.0), F(0.0), F(0.0)))       # opposite: half a turn
    np.testing.assert_allclose(lookat.rot(lookat.X_AXIS, q), (-1, 0, 0), atol=1e-6)


PET_NAMES = ['b__Spine1__', 'b__Neck0__', 'b__Neck1__', 'b__Neck2__', 'b__Neck3__', 'b__Head__', 'b__LeftEye__',
             'b__RightEye__']
PET_PARENTS = [-1, 0, 1, 2, 3, 4, 5, 5]
PET_POSITIONS = [(0, 0.3, 0), (0.05, 0, 0), (0.05, 0, 0), (0.05, 0, 0), (0.05, 0, 0), (0.05, 0, 0),
                 (0.05, 0.03, 0.02), (0.05, 0.03, -0.02)]


def test_a_pet_turns_neck_and_head_towards_a_target_and_holds_the_yaw():
    n = len(PET_NAMES)
    rig = rigmod.Rig(list(PET_NAMES), list(PET_PARENTS), [0] * n, np.array(PET_POSITIONS, float),
                     np.tile(np.array((0.0, 0.0, 0.0, 1.0)), (n, 1)), np.ones((n, 3)), [])
    local = np.zeros((n, 12), np.float32)
    local[:, 0:3], local[:, 7], local[:, 8:11] = PET_POSITIONS, 1, 1
    state, out = REST, local
    for _ in range(60):     # two seconds: the weight and the smoothed angles settle
        aim = aim_at(0.3, 0.35, 1.0)
        out, state = lookat.evaluate(rig, local, WORLD, state, DT, lookat.Aim(aim.world, np.eye(4, dtype=np.float32)))
    assert state.weight == 1 and abs(state.deviation) < 1e-3     # 0 up to the processor's rsqrtss (engine/f32.py)
    # A target far to the side: the yaw stops at 70 degrees, a fifth of it on each neck bone and the head.
    assert abs(abs(float(state.yaw)) - math.radians(70)) < 1e-3
    for bone in range(1, 6):
        assert not np.array_equal(out[bone, 4:8], local[bone, 4:8])
    np.testing.assert_array_equal(out[0], local[0])
