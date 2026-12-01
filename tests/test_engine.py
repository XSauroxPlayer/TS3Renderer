"""Engine pieces on synthetic data (no game resources in the repo)."""
import os
import struct
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import clip as clipmod  # noqa: E402
from engine import pkg, pose  # noqa: E402
from engine import rig as rigmod  # noqa: E402


def make_clip(curves, frame_duration=1 / 30, frames=11, floats=()):
    """curves: (track, kind, data_type, offset, scale, keys) with keys = [(frame, signs, payload bytes)]."""
    head = bytearray(64)
    block = bytearray(b'_pilC3S_') + bytearray(40)
    struct.pack_into('<IIfHHII', block, 8, 0, 0, frame_duration, frames, 0, len(curves), len(floats))
    table_at = len(block)
    block += bytearray(20 * len(curves))
    frame_at = len(block)
    block += struct.pack('<%df' % len(floats), *floats)
    for k, (track, kind, dtype, offset, scale, keys) in enumerate(curves):
        key_at = len(block)
        for frame, signs, payload in keys:
            block += struct.pack('<HH', frame, signs) + payload
        struct.pack_into('<IIffHBB', block, table_at + 20 * k, key_at, track, offset, scale, len(keys), dtype, kind)
    name_at = len(block)
    block += b'clip_name\0source.blend\0'
    struct.pack_into('<IIII', block, 8 + 24, table_at, frame_at, name_at, name_at + 10)
    actor_at = len(head) + len(block)
    data = bytes(head) + bytes(block) + b'x\0'
    data = bytearray(data)
    struct.pack_into('<I', data, 20, actor_at - 20)
    return bytes(data)


def test_clip_decodes_every_layout():
    q = struct.pack('<4H', 0, 0, 0, 4095)                         # vec4 12-bit: (0, 0, 0, 1)
    packed = struct.pack('<I', 1023 | (511 << 10) | (0 << 20))    # vec3 10-bit
    data = make_clip([
        (0xAA, clipmod.ORIENTATION, 4, 0.0, 1.0, [(0, 0, q), (10, 0b0001, struct.pack('<4H', 4095, 0, 0, 0))]),
        (0xBB, clipmod.POSITION, 2, 0.5, 2.0, [(3, 0b0010, packed)]),
        (0xCC, clipmod.POSITION, 3, 0.0, 1.0, [(0, 0b0100, struct.pack('<3H', 2, 1, 0))]),
        (0xDD, clipmod.POSITION, 4, 0.0, 1.0, []),                # no keys: skipped
    ], floats=(1.5, -2.0, 0.25))
    c = clipmod.read(data)
    assert (c.name, c.source, c.actor, c.frame_count) == ('clip_name', 'source.blend', 'x', 11)
    assert abs(c.duration - 10 / 30) < 1e-6
    assert set(c.tracks) == {0xAA, 0xBB, 0xCC}
    rot = c.tracks[0xAA][clipmod.ORIENTATION]
    assert list(rot.frames) == [0, 10]
    np.testing.assert_allclose(rot.values, [[0, 0, 0, 1], [-1, 0, 0, 0]])
    np.testing.assert_allclose(c.tracks[0xBB][clipmod.POSITION].values[0],
                               [2.5, -511 / 1023 * 2 + 0.5, 0.5], rtol=1e-6)
    np.testing.assert_allclose(c.tracks[0xCC][clipmod.POSITION].values[0], [0.25, -2.0, -1.5])


def test_sample_curve_holds_missing_frames_and_blends_the_last_one():
    # The game (clip node output, recorded at exact clip times): a frame without a key repeats the key before it.
    c = clipmod.Curve(clipmod.POSITION, np.array([0, 10]), np.array([[0.0, 0, 0], [10.0, 0, 0]]))
    np.testing.assert_allclose(pose.sample_curve(c, 2.5), [0, 0, 0])
    np.testing.assert_allclose(pose.sample_curve(c, 9), [0, 0, 0])
    np.testing.assert_allclose(pose.sample_curve(c, 9.25), [2.5, 0, 0])
    np.testing.assert_allclose(pose.sample_curve(c, 2.5, 'linear'), [2.5, 0, 0])
    np.testing.assert_allclose(pose.sample_curve(c, 2.5, 'step'), [0, 0, 0])
    np.testing.assert_allclose(pose.sample_curve(c, -1), [0, 0, 0])
    np.testing.assert_allclose(pose.sample_curve(c, 20), [10, 0, 0])


def test_sample_curve_quaternions_short_arc_and_unit_length():
    s = np.sqrt(0.5)
    q = clipmod.Curve(clipmod.ORIENTATION, np.array([0, 1, 5]),
                      np.array([[0, 0, 0, 1.0], [0, -s, 0, -s], [0, 0, 0, 0.5]]))
    mid = pose.sample_curve(q, 0.5)                               # -q2 is q2: interpolate on the short arc
    np.testing.assert_allclose(np.linalg.norm(mid), 1)
    np.testing.assert_allclose(abs(mid), [0, np.sin(np.pi / 8), 0, np.cos(np.pi / 8)], atol=1e-9)
    np.testing.assert_allclose(pose.sample_curve(q, 3), [0, -s, 0, -s])     # held
    np.testing.assert_allclose(pose.sample_curve(q, 5), [0, 0, 0, 1])       # keys are normalised too


def test_quat_rows_is_a_row_vector_rotation():
    s = np.sqrt(0.5)
    r = pose.quat_rows(np.array([0, s, 0, s]))                    # 90 degrees about +Y
    np.testing.assert_allclose(np.array([1.0, 0, 0]) @ r, [0, 0, -1], atol=1e-12)
    np.testing.assert_allclose(np.array([0, 0, 1.0]) @ r, [1, 0, 0], atol=1e-12)


def test_model_matrices_chain_parent_after_local():
    s = np.sqrt(0.5)
    rig = rigmod.Rig(['root', 'a', 'b'], [-1, 0, 1], [1, 2, 3],
                     np.array([[0, 1.0, 0], [0, 0, 1.0], [0, 0, 1.0]]),
                     np.array([[0, s, 0, s], [0, 0, 0, 1.0], [0, 0, 0, 1.0]]), np.ones((3, 3)))
    m = pose.model_matrices(rig, rig.pos, rig.rot)
    np.testing.assert_allclose(m[1, 3, :3], [1, 1, 0], atol=1e-12)    # child offset turned by the root's rotation
    np.testing.assert_allclose(m[2, 3, :3], [2, 1, 0], atol=1e-12)


def test_model_matrices_scale_rows_and_is_inherited():
    rig = rigmod.Rig(['root', 'a'], [-1, 0], [1, 2], np.array([[0, 1.0, 0], [0, 0, 1.0]]),
                     np.array([[0, 0, 0, 1.0], [0, 0, 0, 1.0]]), np.ones((2, 3)))
    m = pose.model_matrices(rig, rig.pos, rig.rot, np.array([[2.0, 3, 4], [1, 1, 1]]))
    np.testing.assert_allclose(m[0, :3, :3], np.diag([2.0, 3, 4]), atol=1e-12)
    np.testing.assert_allclose(m[0, 3, :3], [0, 1, 0], atol=1e-12)    # its own position is not scaled
    np.testing.assert_allclose(m[1, 3, :3], [0, 1, 4], atol=1e-12)    # the child's offset is
    np.testing.assert_allclose(m[1, :3, :3], np.diag([2.0, 3, 4]), atol=1e-12)


def test_rig_reader_and_hashes():
    body = struct.pack('<III', 4, 2, 2)
    for name, parent in (('b__ROOT__', -1), ('b__Pelvis__', 0)):
        body += struct.pack('<3f4f3f', 0, 1, 0, 0, 0, 0, 1, 1, 1, 1)
        body += struct.pack('<I', len(name)) + name.encode()
        body += struct.pack('<iiII', 0, parent, pkg.fnv32(name), 0)
    body += struct.pack('<I', 2) + b'sk' + struct.pack('<i', 0)   # skeleton name, no IK chains
    r = rigmod.read(body)
    assert r.names == ['b__ROOT__', 'b__Pelvis__'] and r.parents == [-1, 0]
    assert r.index('b__Pelvis__') == 1 and r.hashes[1] == pkg.fnv32('b__Pelvis__')
    np.testing.assert_allclose(r.rot[0], [0, 0, 0, 1])


def test_add_deltas_sums_and_normalises_the_quaternion():
    local = np.zeros((3, 12), np.float32)
    local[:, 7] = 1                                   # identity quaternions
    local[:, 8:11] = 1
    delta = np.zeros((3, 12), np.float32)
    delta[0, 0:3] = (1, 2, 3)
    delta[0, 8:11] = (0.5, 0, 0)
    delta[1, 4:8] = (1, 0, 0, 0)                      # sum (1, 0, 0, 1): normalised
    delta[2, 7] = -1                                  # sum zero: left as is
    out = pose.add_deltas(local, delta)
    np.testing.assert_array_equal(out[0, 0:3], (1, 2, 3))
    np.testing.assert_array_equal(out[0, 8:11], (1.5, 1, 1))
    np.testing.assert_allclose(out[1, 4:8], np.array([1, 0, 0, 1]) / np.sqrt(2), rtol=1e-6)
    np.testing.assert_array_equal(out[2, 4:8], (0, 0, 0, 0))
    np.testing.assert_array_equal(local[0, 0:3], (0, 0, 0))   # input untouched


def test_float32_matrices_agree_with_the_float64_ones():
    rng = np.random.default_rng(3)
    n = 5
    local = np.zeros((n, 12), np.float32)
    local[:, 0:3] = rng.normal(size=(n, 3))
    q = rng.normal(size=(n, 4))
    local[:, 4:8] = q / np.linalg.norm(q, axis=1)[:, None]
    local[:, 8:11] = rng.uniform(0.5, 2, size=(n, 3))
    rig = rigmod.Rig([str(i) for i in range(n)], [-1, 0, 1, 1, 3], [0] * n, np.zeros((n, 3)), np.zeros((n, 4)),
                     np.ones((n, 3)), [])
    exact = pose.matrices(rig, local)
    assert exact.dtype == np.float32
    loose = pose.model_matrices(rig, local[:, 0:3].astype(float), local[:, 4:8].astype(float), local[:, 8:11])
    assert np.abs(exact - loose).max() < 1e-5
