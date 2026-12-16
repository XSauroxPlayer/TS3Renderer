"""engine/clipwrite.py and pkg.copy_package on synthetic resources: no game needed."""
import struct

import numpy as np

from engine import clip as cm, clipwrite, pkg


def _clip(name: str = 'a_test_x') -> bytes:
    """A small clip in the game's layout: one position curve of three keys, no IK, actor x, an event block."""
    names = name.encode() + b'\0' + b'test.ma\0'
    keys = b''.join(struct.pack('<HHI', f, 0, v | v << 10 | v << 20) for f, v in ((0, 0), (1, 512), (2, 1023)))
    n_curves = 1
    curve_at, name_at = 48, 48 + 20 * n_curves
    frames_at = name_at + len(names)
    head = b'_pilC3S_' + struct.pack('<IIfHHII', 2, 0, 1 / 30, 3, 27763, n_curves, 0)
    head += struct.pack('<4I', curve_at, frames_at, name_at, name_at + len(name) + 1)
    curve = struct.pack('<IIffHBB', frames_at, pkg.fnv32('b__pelvis__'), 0.0, 1.0, 3, 0x12, cm.POSITION)
    block = head + curve + names + keys
    out = bytearray(56)
    out += block
    out += b'~' * (-len(out) % 4)
    ik_at = len(out)
    out += struct.pack('<I', 0)
    actor_at = len(out)
    out += b'x\0~~'
    events_at = len(out)
    out += b'=CE=' + struct.pack('<4I', 3, 0, 4, 4)
    end_at = len(out)
    out += bytes(16)
    struct.pack_into('<3I', out, 0, 0x6B20C4F3, 0, len(block))
    struct.pack_into('<4I', out, 12, 56 - 12, ik_at - 16, actor_at - 20, events_at - 24)
    struct.pack_into('<I', out, 36, end_at - 36)
    return bytes(out)


def test_write_adds_curves_and_table_and_keeps_the_rest():
    data = _clip()
    pos = np.array([[0.1, 1.0, -0.2, 0], [0.12, 1.01, -0.21, 0], [0.15, 0.99, -0.25, 0]], np.float32)
    rot = np.array([[0, 0, 0, 1], [0.1, 0, 0, 0.995], [0.2, 0.05, 0, 0.978]], np.float32)
    w = pkg.fnv32('rootworld')
    table = [[], [], [(0, 'x', 'L_footWorld')], [(0, 'x', 'R_footWorld')], [(0, 'x', 'rootWorld')]]
    out = clipwrite.write(data, {(w, cm.POSITION): pos, (w, cm.ORIENTATION): rot}, table)
    before, after = cm.read(data), cm.read(out)
    old = before.tracks[pkg.fnv32('b__pelvis__')][cm.POSITION]
    new = after.tracks[pkg.fnv32('b__pelvis__')][cm.POSITION]
    assert np.array_equal(old.values, new.values) and after.name == before.name
    assert np.abs(after.tracks[w][cm.POSITION].values[:, :3] - pos[:, :3]).max() < 0.001
    assert np.abs(after.tracks[w][cm.ORIENTATION].values - rot).max() < 0.001
    assert cm.ik_table(out) == table
    actor = 20 + struct.unpack_from('<I', out, 20)[0]
    events = 24 + struct.unpack_from('<I', out, 24)[0]
    assert out[actor:actor + 2] == b'x\0' and out[events:events + 4] == b'=CE='
    assert 36 + struct.unpack_from('<I', out, 36)[0] == len(out) - 16


def test_write_replaces_a_curve_keeping_its_frames_and_flags():
    data = _clip()
    h = pkg.fnv32('b__pelvis__')
    curve = cm.Curve(cm.POSITION, np.array([0, 2]), np.array([[0, 0, 0, 0], [0.5, 0.5, 0.5, 0]], np.float32),
                     np.array([False, True]))
    after = cm.read(clipwrite.write(data, {(h, cm.POSITION): curve}, []))
    got = after.tracks[h][cm.POSITION]
    assert list(got.frames) == [0, 2] and list(got.no_blend) == [False, True]
    assert np.abs(got.values[:, :3] - curve.values[:, :3]).max() < 0.001


def test_write_sets_the_frame_count_and_keeps_the_keys():
    data = _clip()
    out = clipwrite.write(data, {}, [], frames=2)
    before, after = cm.read(data), cm.read(out)
    assert (before.frame_count, after.frame_count) == (3, 2)
    h = pkg.fnv32('b__pelvis__')
    assert np.array_equal(before.tracks[h][cm.POSITION].values, after.tracks[h][cm.POSITION].values)


def _package(path, resources):
    body, rows = bytearray(96), []
    for (t, g, i), raw in resources:
        rows.append(struct.pack('<IIIIIIIHH', t, g, i >> 32, i & 0xFFFFFFFF, len(body), len(raw) | 0x80000000,
                                len(raw), 0, 1))
        body += raw
    at = len(body)
    body += struct.pack('<I', 0) + b''.join(rows)
    body[0:4] = b'DBPF'
    struct.pack_into('<II', body, 4, 2, 0)
    struct.pack_into('<I', body, 36, len(resources))
    struct.pack_into('<I', body, 44, len(body) - at)
    struct.pack_into('<I', body, 60, 3)
    struct.pack_into('<I', body, 64, at)
    path.write_bytes(bytes(body))


def test_copy_package_replaces_only_what_is_given(tmp_path):
    src, dst = tmp_path / 'a.package', tmp_path / 'b.package'
    a, b = (pkg.CLIP, 0, 0x1234567890), (0x0333406C, 0, 0x42)
    _package(src, [(a, b'old clip'), (b, b'<xml/>')])
    pkg.copy_package(str(src), str(dst), {a: b'new clip bytes'})
    got = {(e.type, e.group, e.instance): pkg.read(e) for e in pkg.read_index(str(dst))}
    assert got == {a: b'new clip bytes', b: b'<xml/>'}
