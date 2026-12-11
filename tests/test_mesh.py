import struct

import numpy as np

from engine import mesh, pkg, pose
from engine import rig as rigmod


def make_rig() -> rigmod.Rig:
    names = ['b__ROOT__', 'b__Arm__']
    return rigmod.Rig(names, [-1, 0], [pkg.fnv32(n) for n in names], np.array([[0.0, 0, 0], [0, 1, 0]]),
                      np.tile([0.0, 0, 0, 1], (2, 1)), np.ones((2, 3)), [], [0, 0])


def make_geom() -> bytes:
    """An RCOL with one GEOM chunk: three vertices (position, bones, weights), one triangle, two bones."""
    vertices = [((0, 0, 0), (0, 0, 0, 0), (1, 0, 0, 0)), ((0, 2, 0), (1, 0, 0, 0), (1, 0, 0, 0)),
                ((1, 2, 0), (1, 0, 0, 0), (1, 0, 0, 0))]
    body = struct.pack('<4I', 0, 0, len(vertices), 3)
    body += struct.pack('<IIB', mesh.POSITION, 1, 12) + struct.pack('<IIB', mesh.BONES, 4, 4)
    body += struct.pack('<IIB', mesh.WEIGHTS, 1, 16)
    for p, b, w in vertices:
        body += struct.pack('<3f', *p) + bytes(b) + struct.pack('<4f', *w)
    body += struct.pack('<IBI', 1, 2, 3) + struct.pack('<3H', 0, 1, 2)
    body += struct.pack('<II', 0, 2) + struct.pack('<2I', pkg.fnv32('b__root__'), pkg.fnv32('b__arm__'))
    chunk = b'GEOM' + struct.pack('<3I', 5, len(body) + 4, 4) + struct.pack('<I', 0) + body + struct.pack('<I', 0)
    head = struct.pack('<5I', 3, 1, 0, 0, 1) + struct.pack('<IIQ', mesh.GEOM, 0, 1)
    at = len(head) + 8
    return head + struct.pack('<2I', at, len(chunk)) + chunk


def test_read_bind_skin():
    g = mesh.read_geom(make_geom())
    assert g.positions.shape == (3, 3) and g.faces.tolist() == [[0, 1, 2]]
    rig = make_rig()
    m = mesh.bind(rig, [g])
    assert m.bones[:, 0].tolist() == [0, 1, 1]
    rest = pose.matrices(rig, pose.rest(rig))
    assert np.allclose(mesh.skin(m, rest, rest), g.positions, atol=1e-6)
    local = pose.rest(rig).copy()
    local[1, 4:8] = (0, 0, np.sin(np.pi / 4), np.cos(np.pi / 4))     # the arm turned a quarter about z
    moved = mesh.skin(m, rest, pose.matrices(rig, local))
    assert np.allclose(moved[0], (0, 0, 0), atol=1e-6)             # on the root: stays
    assert np.allclose(moved[1], (-1, 1, 0), atol=1e-5)            # one above the arm's pivot: turned down
