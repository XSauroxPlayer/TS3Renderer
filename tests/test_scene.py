import numpy as np

from engine import pose, poser, scene, simtree
from engine import rig as rigmod

NAMES = ['b__ROOT__', 'b__Spine1__', 'b__Neck__', 'b__Head__', 'b__EyeArea__']


def make_rig() -> rigmod.Rig:
    n = len(NAMES)
    return rigmod.Rig(list(NAMES), [-1, 0, 1, 2, 3], list(range(1, n + 1)), np.tile([0.0, 0.2, 0.0], (n, 1)),
                      np.tile([0.0, 0, 0, 1], (n, 1)), np.ones((n, 3)), [], [0x20] * n)


def test_still_scene():
    """A Sim and an object with no driver: each tick both draw their rest pose."""
    assets = poser.Assets()
    assets.rigs[0x10] = make_rig()
    s = scene.Scene(assets=assets)
    world = np.eye(4, dtype=np.float32)
    world[3, :3] = (1, 2, 3)
    s.add(1, 0x10, simtree.SIM, world)
    s.add(2, 0x10, simtree.OBJECT)
    for _ in range(3):
        s.tick()
        drawn = s.draw()
    rest = pose.matrices(make_rig(), pose.rest(make_rig()))
    assert np.allclose(drawn[2], rest) and np.allclose(drawn[1], rest)
    root, flags = s.things[1].trees[s.frame]
    assert flags & poser.CACHED                          # names no other object
    assert s.slots.resolve(1, 1)[0][3, 0] == 1           # the slots follow the last draw
