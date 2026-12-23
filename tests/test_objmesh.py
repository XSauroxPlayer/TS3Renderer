import struct

import numpy as np

from engine import objmesh, pkg, pose
from engine import rig as rigmod


def make_rig() -> rigmod.Rig:
    names = ['root', 'lid']
    return rigmod.Rig(names, [-1, 0], [pkg.fnv32(n) for n in names], np.array([[0.0, 0, 0], [0, 1, 0]]),
                      np.tile([0.0, 0, 0, 1], (2, 1)), np.ones((2, 3)), [], [0x20, 0x20])


def make_mlod() -> bytes:
    """An RCOL holding an MLOD with one mesh: VRTF (short4 position, ubyte4 bones, D3DCOLOR weights), VBUF,
    delta-coded IBUF and SKIN, as the converted objects carry them."""
    vertices = [((0, 0, 0), (0, 0, 0, 0), (255, 0, 0, 0)), ((0, 1, 0), (1, 0, 0, 0), (255, 0, 0, 0)),
                ((1, 1, 0), (1, 0, 0, 0), (128, 127, 0, 0))]
    w = 16384                                   # positions are short4 x/w, y/w, z/w
    vbuf = b'VBUF' + struct.pack('<3I', 0x101, 0, 0)
    for p, bones, weights in vertices:
        vbuf += struct.pack('<4h', *(int(c * w) for c in p), w) + bytes(bones)
        vbuf += bytes([weights[2], weights[1], weights[0], weights[3]])   # D3DCOLOR: B, G, R, A
    vrtf = b'VRTF' + struct.pack('<4I', 3, 16, 3, 0) + bytes([0, 0, 7, 0, 3, 0, 4, 8, 4, 0, 5, 12])
    ibuf = b'IBUF' + struct.pack('<3I', 2, 1, 0) + struct.pack('<3H', 0, 1, 1)     # delta coded 0, 1, 2
    skin = b'SKIN' + struct.pack('<2I', 1, 2) + struct.pack('<2I', pkg.fnv32('root'), pkg.fnv32('lid'))
    skin += np.zeros(24, '<f4').tobytes()
    mesh = struct.pack('<12I', 0, 0, 0x10000001, 0x10000002, 0x10000003, 0, 0, 0, 0, 0, 3, 1)
    mesh += struct.pack('<6f', 0, 0, 0, 1, 1, 0) + struct.pack('<II', 0x10000004, 0) + struct.pack('<II', 0, 0)
    mlod = b'MLOD' + struct.pack('<II', 0x202, 1) + struct.pack('<I', len(mesh)) + mesh
    chunks = [mlod, vrtf, vbuf, ibuf, skin]
    head = struct.pack('<5I', 3, 1, 0, 0, len(chunks))
    head += b''.join(struct.pack('<QII', k, t, 0) for k, t in enumerate(
        (objmesh.MLOD, objmesh.VRTF, objmesh.VBUF, objmesh.IBUF, objmesh.SKIN)))
    at = len(head) + 8 * len(chunks)
    table = b''
    for c in chunks:
        table += struct.pack('<II', at, len(c))
        at += len(c)
    return head + table + b''.join(chunks)


def test_mlod_mesh_and_skin():
    r = objmesh.read_rcol(make_mlod())
    (positions, faces, bones, weights), = objmesh._mlod_meshes(r, r.chunks[0], None)
    assert np.allclose(positions, [[0, 0, 0], [0, 1, 0], [1, 1, 0]])
    assert faces.tolist() == [[0, 1, 2]]
    assert bones[:, 0].tolist() == [pkg.fnv32('root'), pkg.fnv32('lid'), pkg.fnv32('lid')]
    assert weights[2, 1] == np.float32(127 / 255) and bones[2, 1] == pkg.fnv32('root')
    model = objmesh.Model(positions, faces, bones, weights)
    rig = make_rig()
    rest = pose.matrices(rig, pose.rest(rig))
    assert np.allclose(objmesh.skin(model, rig.names, rest, rest), positions, atol=1e-6)
    moved = pose.rest(rig).copy()
    moved[1, 0:3] = [0.0, 1.0, 1.0]             # the lid 1 forward: its vertices follow by their weight
    posed = objmesh.skin(model, rig.names, rest, pose.matrices(rig, moved))
    assert np.allclose(posed[:, 2], [0.0, 1.0, 128 / 255], atol=1e-5)


def test_a_mesh_without_a_skin_moves_with_the_root():
    rig = make_rig()
    rest = pose.matrices(rig, pose.rest(rig))
    rigid = objmesh.Model(np.array([[0.0, 0, 0], [1, 0, 0]]), np.zeros((0, 3), int), np.zeros((2, 4), np.int64),
                          np.array([[1.0, 0, 0, 0]] * 2))
    placed = rest.copy()
    placed[:, 3, :3] += [10.0, 0, 5]            # the whole object placed in the world (rec2npz bakes it in)
    assert np.allclose(objmesh.skin(rigid, rig.names, rest, placed), [[10, 0, 5], [11, 0, 5]])


def test_objk_vpxy():
    keys = struct.pack('<I', 1) + struct.pack('<IIQ', objmesh.VPXY, 1, 0x1234)
    data = struct.pack('<II', 7, 4) + b'\0' * 4 + keys
    assert objmesh.objk_vpxy(data) == (objmesh.VPXY, 1, 0x1234)
