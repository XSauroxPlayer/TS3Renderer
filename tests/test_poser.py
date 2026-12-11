import numpy as np

from engine import ik, poser, tree
from engine import rig as rigmod
from engine.f32 import F


def make_rig() -> rigmod.Rig:
    rot = np.tile([0.0, 0, 0, 1], (2, 1))
    return rigmod.Rig(['root', 'a'], [-1, 0], [1, 2], np.array([[0, 0, 0], [0, 1.0, 0]]), rot, np.ones((2, 3)),
                      [], [0x20, 0x20])


def ctx(dt: float = 1 / 30) -> poser.Context:
    return poser.Context(np.eye(4, dtype=np.float32).ravel(), F(dt), 2)


def reset_tree(wish: float | None = None) -> tree.Node:
    """A reset, under an IK node holding `wish` when given."""
    node = tree.Node(tree.RESET, 1.0)
    if wish is None:
        return node
    return tree.Node(tree.IK_INNER, 1.0, {0x28: 1, 0x29: 0, 0x24: wish}, [node])


def frames(frame: int, flags: int, interp: float = 0.5, wish: float | None = None) -> poser.Frames:
    return poser.Frames(frame, reset_tree(wish), flags | tree.HAS_TREE, reset_tree(wish), flags | tree.HAS_TREE,
                        interp)


def test_cache_places():
    c = poser.Cache()
    a, b, d = (np.full(1, v, np.float32) for v in (1, 2, 3))
    c.keep(10, a)
    c.keep(11, b)
    assert c.find(10) is a and c.find(11) is b
    c.keep(12, d)                       # takes the place of the oldest frame, 10
    assert c.find(10) is None and c.find(12) is d
    assert c.find(14) is None           # 14 - 11 > 2: the place of 11 is emptied
    assert not c.holds(11) and c.holds(12)


def test_schedule():
    p = poser.Poser(poser.Assets(), make_rig(), 1)
    p.update(ctx(), frames(10, poser.CACHED))
    assert [f for f, _ in p.evaluated] == [9, 10]       # both missing: evaluated alone, older first
    p.update(ctx(), frames(10, poser.CACHED))
    assert p.evaluated == []                            # both from the cache
    p.update(ctx(), frames(11, poser.CACHED))
    assert [f for f, _ in p.evaluated] == [11]
    p.update(ctx(), frames(11, 0))
    assert [f for f, _ in p.evaluated] == [10, 11]      # not cached: both trees in the blend, every time
    p.update(ctx(), frames(12, poser.ALONE | poser.CACHED))
    assert [f for f, _ in p.evaluated] == [12]          # the newer tree alone
    c = ctx()
    c.dirty = True
    p.update(c, frames(12, poser.ALONE | poser.CACHED))
    assert [f for f, _ in p.evaluated] == [12]          # emptied cache: evaluated again


def test_states_chain():
    p = poser.Poser(poser.Assets(), make_rig(), 1)
    first = ik.smooth(1.5, F(0.0), F(1 / 30))
    p.update(ctx(), frames(10, poser.CACHED, wish=1.5))
    assert p.incoming.float(poser.IK_WEIGHT) == first   # the second tree read the same state in, left the same
    p.update(ctx(), frames(10, poser.CACHED, wish=1.5))     # cached frames only: the states stay
    assert p.incoming.float(poser.IK_WEIGHT) == first
    p.update(ctx(), frames(11, poser.CACHED, wish=1.5))
    assert p.incoming.float(poser.IK_WEIGHT) == ik.smooth(1.5, first, F(1 / 30))
    p.update(ctx(), frames(12, 0))      # trees without an IK node: the state left is none, read back as 0
    assert poser.IK_WEIGHT not in p.incoming.floats and p.incoming.float(poser.IK_WEIGHT) == 0
