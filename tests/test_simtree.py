import struct

from engine import sequence as sq
from engine import simtree, tree
from engine.f32 import F

KEY, MASK = (0x6B20C4F3, 0, 0x1234), (0x033260E3, 0, 0x99)


def types(n: tree.Node) -> list[int]:
    out = []
    while True:
        out.append(n.type)
        if n.type == tree.MIXER or not n.children:
            return out
        n = n.children[0]


def test_clip_node():
    out = sq.Out('clip', F(0.25), key=KEY, time=F(0.5), step=F(1 / 30), mirrored=True, mask=MASK)
    n = simtree.node(out, lambda o: [[(7, -1, 0)]])
    assert n.type == tree.CLIP and n.weight == 0.25
    assert n.body['flags'] == tree.KEY | tree.MASK_KEY | tree.MIRRORED
    assert n.body['key'] == struct.pack('<IIQ', *KEY) and n.body['key2'] == struct.pack('<IIQ', *MASK)
    assert n.body['ik'] == [[(7, 0xFFFFFFFF, 0)]]
    plain = simtree.node(sq.Out('clip', key=KEY), lambda o: None)
    assert plain.body['flags'] == tree.KEY and plain.body['key2'] is None and plain.body['ik'] == simtree.NO_IK


def test_mixer_and_chains():
    layers = {6000: sq.Out('reset'), 15000: sq.Out('blend', children=[sq.Out('clip', key=KEY), sq.Out('reset')])}
    m = simtree.mixer(layers, lambda o: None)
    assert m.priorities == [15000, 6000] and [c.type for c in m.children] == [tree.BLEND, tree.RESET]
    sim = simtree.wrap(simtree.SIM, m, simtree.Chain(own=5, look_target=9, look_slot=107))
    assert types(sim) == [tree.IK_ROOT, tree.LOOK_AT, tree.IK_INNER, tree.ADDITIVE, tree.MIXER]
    assert sim.children[0].body[0x40] == 9 and sim.children[0].body[0x48] == 107
    pet = simtree.wrap(simtree.PET, m, simtree.Chain(own=5, species=0x300))
    assert types(pet) == [tree.IK_ROOT, tree.LOOK_AT, tree.PET_PASS, tree.ROOT_BIND, tree.IK_INNER, tree.ADDITIVE,
                          tree.BREATHING, tree.MIXER]
    breathing = pet
    while breathing.type != tree.BREATHING:
        breathing = breathing.children[0]
    assert breathing.body[0x34] == 0x320
    assert simtree.wrap(simtree.OBJECT, m, simtree.Chain()) is m
