import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))

import ikpull  # noqa: E402


def local(pos, quat):
    row = np.zeros(12, np.float32)
    row[0:3], row[4:8], row[8:11] = pos, quat, (1, 1, 1)
    return row


def test_positions_read_the_game_layout_position_pad_quaternion_scale():
    # a parent turned 90 degrees about Y moves its child's offset along X onto -Z (row vectors: v @ R)
    s = np.sqrt(0.5)
    pose = np.stack([local((0, 1, 0), (0, s, 0, s)), local((1, 0, 0), (0, 0, 0, 1))])
    p = ikpull.positions(pose, [-1, 0])
    assert np.allclose(p[0], (0, 1, 0))
    assert np.allclose(p[1], (0, 1, -1), atol=1e-6)


def test_children_are_the_next_depth_until_the_subtree_ends():
    class N:
        def __init__(self, depth):
            self.depth = depth
    nodes = [N(0), N(1), N(2), N(2), N(1), N(0)]
    assert ikpull.children(nodes, 0) == [1, 4]
    assert ikpull.children(nodes, 1) == [2, 3]
