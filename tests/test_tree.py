import struct

import pytest

from engine import tree


def node(kind, weight, body=b'', children=()):
    return struct.pack('<If', kind, weight) + body + struct.pack('<I', len(children)) + b''.join(children)


def record(root, flags=9):
    body = struct.pack('<I', flags) + root
    return struct.pack('<I', len(body)) + body


def test_reads_a_mixer_with_its_layers_and_a_clip():
    key = struct.pack('<IIQ', 0x6B20C4F3, 0, 0x1122334455667788)
    chains = bytes([1, 0]) + struct.pack('<QII', 7, 214, 0) + bytes([1]) + struct.pack('<QII', 0, 0, 0) * 2
    clip = node(tree.CLIP, 0.25, bytes([tree.KEY | tree.MIRRORED]) + key + struct.pack('<ff', 1.5, 0.0) + chains)
    mixer = struct.pack('<IfI', tree.MIXER, 1.0, 2) + struct.pack('<I', 17500) + node(tree.RESET, 1.0) \
        + struct.pack('<I', 10000) + node(tree.BLEND, 1.0, children=[clip, clip]) + struct.pack('<I', 0)
    root = tree.read(record(node(tree.IK_ROOT, 1.0, struct.pack('<BBf', 1, 0, 0.75), [mixer])))
    assert root.type == tree.IK_ROOT and root.body == {0x28: 1, 0x29: 0, 0x24: 0.75}
    layers = root.children[0]
    assert layers.priorities == [17500, 10000] and [c.type for c in layers.children] == [tree.RESET, tree.BLEND]
    got = layers.children[1].children[1]
    assert got.weight == 0.25 and got.body['key'] == key and got.body['key2'] is None
    assert got.body['time'] == 1.5 and got.body['flags'] & tree.MIRRORED
    assert got.body['ik'] == [[(7, 214, 0)], [(0, 0, 0), (0, 0, 0)]]
    assert [n.type for n in root.walk()] == [tree.IK_ROOT, tree.MIXER, tree.RESET, tree.BLEND, tree.CLIP, tree.CLIP]


def test_a_record_without_a_tree_and_bad_records():
    assert tree.read(b'') is None
    assert tree.read(struct.pack('<II', 4, 8)) is None
    with pytest.raises(NotImplementedError):
        tree.read(record(node(0x12345678, 1.0)))
    with pytest.raises(ValueError):
        tree.read(record(node(tree.RESET, 1.0) + bytes(1)))
