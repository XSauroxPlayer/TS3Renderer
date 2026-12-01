"""The IK node on synthetic rigs (no game resources in the repo)."""
import os
import struct
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import f32, ik, pkg  # noqa: E402
from engine import rig as rigmod  # noqa: E402

SELF = 77
UNIT = (0.0, 0.0, 0.0, 1.0)


def make_rig(parents, chains):
    n = len(parents)
    rot = np.tile(np.array(UNIT), (n, 1))
    return rigmod.Rig([f'b{i}' for i in range(n)], list(parents), [0] * n, np.zeros((n, 3)), rot, np.ones((n, 3)),
                      chains)


def chain(bones, span, pole=-1):
    return rigmod.IkChain(list(bones), [-1] * 11, pole, -1, -1, span)


def pose(positions):
    local = np.zeros((len(positions), 12), np.float32)
    local[:, 0:3] = positions
    local[:, 7] = 1
    local[:, 8:11] = 1
    return local


def request(pos, quat=UNIT, object_id=0, slot=-1, weight=1.0):
    target = ik.Target(np.array(quat, float), np.array(pos, float), object_id, slot, weight)
    return ik.Request(weight, [ik.Group([target], np.zeros(3), np.array(UNIT), weight, weight)])


def model_of(rig, local):
    frames = [[ik.F(v) for v in row] for row in local]
    model = [None] * len(frames)
    ik.rebuild(rig, frames, model, range(len(frames)))
    return np.array(model, np.float32)


def test_rig_reader_chains_and_computed_span():
    names = [('root', -1), ('upper', 0), ('lower', 1), ('end', 2), ('finger', 3), ('other', 0)]
    body = struct.pack('<III', 4, 2, len(names))
    for name, parent in names:
        body += struct.pack('<3f4f3f', 0, 0, 0, 0, 0, 0, 1, 1, 1, 1)
        body += struct.pack('<I', len(name)) + name.encode()
        body += struct.pack('<iiII', 0, parent, pkg.fnv32(name), 0)
    body += struct.pack('<I', 4) + b'skel' + struct.pack('<i', 2)
    body += struct.pack('<i3i', 3, 1, 2, 3) + struct.pack('<15i', *([-1] * 10), 5, 5, -1, -1, 0)
    body += struct.pack('<i1i', 1, 0) + struct.pack('<15i', *([-1] * 14), 3)
    limb, root = rigmod.read(body).chains
    assert limb.bones == [1, 2, 3] and limb.pole == 5 and limb.info[10] == 5
    assert limb.span == 3                       # no count in the file: up to the last bone under the first, finger
    assert root.bones == [0] and root.span == 3  # a count in the file stands


def test_rsqrt_and_rcp_are_the_processor_approximations():
    for v in (0.25, 1.0, 3.0, 1234.5):
        assert isinstance(f32.rsqrt(ik.F(v)), np.float32)
        assert abs(float(f32.rsqrt(ik.F(v))) * np.sqrt(v) - 1) < 4e-4
        assert abs(float(f32.rcp(ik.F(v))) * v - 1) < 4e-4


def test_target_frame_gates_and_world_target():
    model = model_of(make_rig([-1], []), pose([(0, 0, 0)]))
    pos, quat = ik.target_frame(request((1, 2, 3), (0, 0, 2, 0)), SELF, model)
    np.testing.assert_array_equal(pos, (1, 2, 3))
    np.testing.assert_allclose(quat, (0, 0, 1, 0), atol=2e-7)
    assert ik.target_frame(ik.Request(0.0), SELF, model) is None
    assert ik.target_frame(request((1, 2, 3), weight=2.0 ** -16), SELF, model) is None


def test_target_frame_on_a_slot_takes_the_slot_position_and_both_rotations():
    rig = make_rig([-1, 0], [])
    local = pose([(0, 0, 0), (1, 2, 3)])
    s = np.sqrt(0.5)
    local[1, 4:8] = (0, 0, s, s)
    pos, quat = ik.target_frame(request((9, 9, 9), (0, 0, s, s), SELF, 1), SELF, model_of(rig, local))
    np.testing.assert_array_equal(pos, (1, 2, 3))             # the target's own position is not used
    np.testing.assert_allclose(quat, (0, 0, 1, 0), atol=2e-7)


def test_foreign_frame_is_the_slot_seen_from_the_sim():
    eye = np.eye(4, dtype=np.float32)
    sim, obj, slot = eye.copy(), eye.copy(), eye.copy()
    sim[3, 0:3], obj[3, 0:3], slot[3, 0:3] = (1, 0, 0), (5, 2, 0), (0, 0, 3)
    quat, pos = ik.foreign_frame(sim, obj, slot, tuple(ik.F(v) for v in UNIT))
    np.testing.assert_array_equal(pos, (4, 2, 3))
    np.testing.assert_allclose(quat, UNIT, atol=2e-7)
    sim[0, 0:3], sim[2, 0:3] = (0, 0, -1), (1, 0, 0)        # the Sim turned a quarter about the second axis
    quat, pos = ik.foreign_frame(sim, obj, slot, tuple(ik.F(v) for v in UNIT))
    np.testing.assert_allclose(pos @ sim[0:3, 0:3], (4, 2, 3), atol=1e-6)


def test_smooth_follows_the_wish_at_five_per_second_within_half_and_one():
    assert ik.smooth(1.0, 1.0, 0.1) == 1.0
    assert ik.smooth(0.0, 1.0, 0.01) == ik.F(-0.05) + ik.F(1.0)
    assert ik.smooth(0.0, 0.5, 0.01) == 0.5
    assert ik.smooth(9.0, 0.9, 0.01) == ik.F(0.01) * ik.F(5.0) + ik.F(0.9)
    assert ik.smooth(9.0, 0.99, 1.0) == 1.0
    assert ik.smooth(0.75, 1.0, 1.0) == 0.75


def test_weigh_moves_a_leg_target_and_its_pole_and_scales_the_root():
    rig = make_rig([-1] * 5, [chain((i,), 1) for i in range(5)])
    rig.names[1] = ik.PELVIS
    model = model_of(rig, pose([(0, 0, 0), (0, 1, 2), (0, 0, 0), (0, 0, 0), (0, 0, 0)]))
    half, zero = ik.F(0.5), ik.F(0.0)
    pos, pole = ik.weigh(rig, 2, (ik.F(1), ik.F(3), ik.F(6)), (ik.F(7), ik.F(8), ik.F(9)), model, half, zero)
    assert pos == (1, 3, 4) and pole == (7, 8, 11)
    pos, pole = ik.weigh(rig, 3, (ik.F(1), ik.F(3), ik.F(6)), (ik.F(7), ik.F(8), ik.F(9)), model, half, half)
    assert pos == (1, 2.5, 4)
    pos, pole = ik.weigh(rig, 4, (ik.F(1), ik.F(3), ik.F(6)), (zero,) * 3, model, half, half)
    assert pos == (1, 3, 3) and pole == (0, 0, 0)
    pos, pole = ik.weigh(rig, 0, (ik.F(1), ik.F(3), ik.F(6)), (zero,) * 3, model, half, half)
    assert pos == (1, 3, 6)


def test_order_puts_a_chain_after_the_one_its_target_sits_under():
    rig = make_rig([-1, 0, 1, 2, 0, 4, 5], [chain((4, 5, 6), 2), chain((1, 2, 3), 2)])
    none = ik.Request(0.0)
    assert ik.order(rig, [none, none], SELF) == [1, 0]                        # by first bone
    assert ik.order(rig, [none, request((0, 0, 0), UNIT, SELF, 6)], SELF) == [0, 1]
    assert ik.order(rig, [none, request((0, 0, 0), UNIT, 5, 6)], SELF) == [1, 0]   # another object's slot


def test_one_bone_chain_moves_to_the_target_in_its_parent_frame():
    rig = make_rig([-1, 0, 1], [chain((1,), 1)])
    local = pose([(1, 0, 0), (0, 1, 0), (0, 0, 1)])
    s = np.sqrt(0.5)
    out = ik.evaluate(rig, local, [request((3, 5, 7), (0, 0, s, s))], SELF, True)
    np.testing.assert_array_equal(out[1, 0:3], (2, 5, 7))     # the parent sits at (1, 0, 0)
    np.testing.assert_allclose(out[1, 4:8], (0, 0, s, s), atol=2e-7)
    np.testing.assert_array_equal(out[[0, 2]], local[[0, 2]])
    np.testing.assert_array_equal(ik.evaluate(rig, local, [request((3, 5, 7))], SELF, False), local)


def test_limb_chain_reaches_the_target_and_takes_its_rotation():
    # root, upper, lower, end, pole: a leg hanging along -y with the knee pole in front (+z)
    rig = make_rig([-1, 0, 1, 2, 0], [chain((1, 2, 3), 2, pole=4)])
    local = pose([(0, 0, 0), (0, 2, 0), (0, -1, 0.1), (0, -1, -0.1), (0, 1, 1)])
    s = np.sqrt(0.5)
    out = ik.evaluate(rig, local, [request((0.5, 0.6, 0.3), (s, 0, 0, s))], SELF, False)
    model = model_of(rig, out)
    np.testing.assert_allclose(model[3, 0:3], (0.5, 0.6, 0.3), atol=2e-5)
    np.testing.assert_allclose(model[3, 4:8], (s, 0, 0, s), atol=1e-6)
    np.testing.assert_array_equal(out[:, 0:3], local[:, 0:3])  # only rotations change
    np.testing.assert_array_equal(out[[0, 4]], local[[0, 4]])
