"""The two-children blend node on a synthetic rig (no game resources in the repo)."""
import os
import struct
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import blend  # noqa: E402
from engine import rig as rigmod  # noqa: E402

NAMES = ['root', 'spine', 'head', 'hand_slot']
FLAGS = [0x23, 0x22, 0x22, 0x42]


def make_rig():
    n = len(NAMES)
    rot = np.tile(np.array((0.0, 0.0, 0.0, 1.0)), (n, 1))
    return rigmod.Rig(list(NAMES), [-1, 0, 1, 1], [0] * n, np.zeros((n, 3)), rot, np.ones((n, 3)), [], list(FLAGS))


def pose(x, angle):
    local = np.zeros((len(NAMES), 12), np.float32)
    local[:, 0] = x
    local[:, 4] = np.sin(angle / 2)
    local[:, 7] = np.cos(angle / 2)
    local[:, 8:11] = 1
    return local


def test_slot_bones_are_not_written():
    out, rows = blend.evaluate(make_rig(), pose(0, 0.0), pose(1, 0.4), 0.25, None)
    assert rows.tolist() == [True, True, True, False]
    assert np.isnan(out[3]).all()
    assert np.allclose(out[:3, 0], 0.25)


def test_rotation_is_a_normalised_lerp():
    out, _ = blend.evaluate(make_rig(), pose(0, 0.0), pose(0, 1.0), 0.5, None)
    q = out[0, 4:8]
    assert abs(float(np.linalg.norm(q)) - 1) < 1e-6
    assert abs(2 * np.arctan2(q[0], q[3]) - 0.5) < 1e-6


def test_opposite_quaternions_take_the_short_way():
    b = pose(0, 0.2)
    b[:, 4:8] *= -1
    out, _ = blend.evaluate(make_rig(), pose(0, 0.0), b, 0.5, None)
    q = out[0, 4:8]
    assert abs(2 * np.arctan2(abs(q[0]), abs(q[3])) - 0.1) < 1e-6


def test_mask_decides_the_bones_and_the_rest_keeps_the_buffer():
    mask = np.array([0, 1, 1, 1], np.float32)
    old = np.full((4, 12), 7, np.float32)
    out, rows = blend.evaluate(make_rig(), pose(0, 0.0), pose(1, 0.0), 0.5, mask, old)
    assert rows.tolist() == [False, True, True, False]
    assert (out[0] == 7).all() and (out[3] == 7).all()
    assert np.allclose(out[1:3, 0], 0.5)


def test_merge_masks():
    assert blend.merge_masks(None, 0.5, None, 0.5, 3) is None
    face = np.array([0, 0, 1], np.float32)
    assert blend.merge_masks(face, 0.75, face, 0.25, 3).tolist() == [0, 0, 1]
    assert blend.merge_masks(face, 0.75, None, 0.25, 3).tolist() == [0.25, 0.25, 1]
    assert blend.merge_masks(np.zeros(3, np.float32), 0.5, face, 0.0, 3).tolist() == [0, 0, 0]
    assert blend.merge_masks(face, 1.0, face, 1.0, 3).tolist() == [0, 0, 1]


def test_read_mask_and_clip_mask():
    values = np.array([1, 0, 1], '<f4')
    chunk = b'TkMk' + struct.pack('<I', 0x201) + bytes(16) + bytes(36) + values.tobytes()
    data = bytes(0x24) + struct.pack('<II', 0x2C, len(chunk)) + chunk
    mask = blend.read_mask(data)
    assert mask.tolist() == [1, 0, 1]
    assert blend.clip_mask(mask, 5).tolist() == [1, 0, 1, 1, 1]
    assert blend.clip_mask(mask, 2).tolist() == [1, 0]


def test_frame_blend_is_a_short_arc_nlerp_on_every_bone():
    b = pose(1, 1.0)
    b[2, 4:8] *= -1
    out = blend.frame_blend(pose(0, 0.0), b, 0.5)
    assert np.allclose(out[:, 0], 0.5) and np.allclose(out[:, 8:11], 1)
    assert np.allclose(np.linalg.norm(out[:, 4:8], axis=1), 1, atol=1e-6)
    assert np.allclose(2 * np.arctan2(np.abs(out[:, 4]), np.abs(out[:, 7])), 0.5, atol=1e-6)
    assert (blend.frame_blend(pose(0, 0.3), b, 0.0)[:, :3] == 0).all()
