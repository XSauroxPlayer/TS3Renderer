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
    assert math.isclose(abs(state.yaw), math.radians(65), abs_tol=1e-6)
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
