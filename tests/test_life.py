"""The calls that give a scene's Sim its idle and face drivers, the replayed choices, a scene's recorded steps, the
birth plays of old recordings and the inputs a scene takes from before it starts (no game data)."""
import os
import struct
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import scene as scenetool  # noqa: E402
import ts3rec  # noqa: E402
from engine import poser, scene, simtree  # noqa: E402
from engine import sequence as sq  # noqa: E402
from test_scene import make_rig  # noqa: E402


def test_life_calls():
    """A child girl: the birth idle first, both drivers with her age and sex, the idle asked for standing_idle two
    ticks later, and the mood's face when asked."""
    spec = {'objects': [{'name': 'G', 'kind': 'sim', 'rig': 'auRig', 'outfit': {'age_gender': '0x2104'},
                         'life': {'mood': 'FacialHappy', 'idle_choices': [5, 1]}}],
            'drivers': [{'name': 'social', 'machine': '0x559FB38B089A635E'}],
            'script': [{'tick': 0, 'do': 'set_actor', 'driver': 'social', 'actor': 'x', 'object': 'G'}]}
    out = scenetool.expand(spec)
    assert [d['name'] for d in out['drivers']] == ['G.idle', 'G.face', 'social']
    assert out['drivers'][0]['choices'] == [5, 1] and out['drivers'][1]['choices'] is None
    calls = out['script']
    assert calls[0] == {'tick': 0, 'do': 'play', 'object': 'G', 'clip': 'a_idle_neutral_loop_1', 'mode': 'now',
                        'speed': 1.0, 'age': 'Child'}
    params = {(c['driver'], c['param']): c['value'] for c in calls if c['do'] == 'set_param'}
    assert params[('G.idle', 'x:Age')] == params[('G.face', 'x:Age')] == 'Child'
    assert params[('G.idle', 'x:Sex')] == 'Female' and params[('G.idle', 'HighLOD')] == 'No'
    asks = [(c['tick'], c['driver'], c['state'], c['flags']) for c in calls if c['do'] == 'request_state']
    assert asks == [(2, 'G.idle', 'standing_idle', 0x1C0), (2, 'G.face', 'FacialHappy', 0x46)]
    assert calls[-1]['driver'] == 'social'          # the scene's own calls come after the Sim's birth
    assert scenetool.expand({'objects': [{'name': 'O', 'kind': 'object'}]})['objects'][0]['name'] == 'O'


def test_replayed_choices():
    """Choices given to a driver come in order, chance and loads alike (a load's choice indexes LOAD_TICKS), then
    the fallback's chance and one-tick loads."""
    choose, load = scene.replay([2, 1, 0], lambda kind, weights: len(weights))
    assert choose('random', [1.0]) == 2
    assert load((0, 0, 1)) == scene.LOAD_TICKS[1] == 0
    assert choose('path', [1.0]) == 0
    assert choose('random', [1.0, 1.0, 1.0]) == 3 and load((0, 0, 1)) == 1


class Counter(sq.Reset):
    """A controller that plays for ever and counts the time it is given; its node resets the pose."""

    def __init__(self):
        self.time = 0.0

    def update(self, dt):
        self.time += float(dt)

    def remaining(self):
        return sq.FOREVER

    left = remaining


def test_recorded_steps():
    """A frame's recorded steps replace the one step of a tick: none, or several."""
    assets = poser.Assets()
    assets.rigs[0x10] = make_rig()
    s = scene.Scene(assets=assets)
    s.add(1, 0x10, simtree.OBJECT)
    c = Counter()
    s.things[1].tracks.play(10000, sq.NOW, c, 0.0, 0.0)
    s.tick({1: []})
    assert c.time == 0
    s.tick({1: [1 / 30, 0.3333]})
    assert np.isclose(c.time, 1 / 30 + 0.3333)
    s.tick()
    assert np.isclose(c.time, 2 / 30 + 0.3333)


def anim(owner: int, vtable: int, clip=None, mode: int = 2, kind: str = 'play') -> ts3rec.Anim:
    raw = bytearray(0x80)
    struct.pack_into('<Q', raw, ts3rec.OWNER_ID_AT, owner)
    return ts3rec.Anim(0, 0, 1, kind, 0, (10000, 0, mode, 0, 0, 1, 0, 0, 1), 0, vtable, clip, bytes(0x30),
                       bytes(raw))


def test_mark_births():
    """Only an object's first play, of the time-scaling controller, now, without its inner clip, is a birth."""
    rec = ts3rec.Recording(0, 1)
    rec.anims = [anim(7, ts3rec.SCALED_VTABLE), anim(7, ts3rec.SCALED_VTABLE),
                 anim(8, ts3rec.SCALED_VTABLE, clip=(1, 0, 2)), anim(9, 0xFC2BB0), anim(10, ts3rec.SCALED_VTABLE, mode=0)]
    ts3rec.mark_births(rec)
    assert [a.birth for a in rec.anims] == [True, False, False, False, False]


def test_scene_inputs_from_before():
    """What a scene takes from before it starts: a cut draws the next tree alone, carried states reach the poser,
    an unseen object keeps its slots, a still object is only placed."""
    assets = poser.Assets()
    assets.rigs[0x10] = make_rig()
    s = scene.Scene(assets=assets)
    s.add(1, 0x10, simtree.OBJECT)
    s.cut(1)
    s.tick()
    assert s.things[1].trees[1][1] & poser.ALONE
    s.tick()
    assert not s.things[1].trees[2][1] & poser.ALONE

    s.carry(1, {poser.IK_WEIGHT: 0.5}, [1, 2, 3, 1, 0, 0.1, 0.2, 0.3])
    incoming = s.things[1].poser.incoming
    assert incoming.float(poser.IK_WEIGHT) == np.float32(0.5) and incoming.look.target == (1, 2, 3)
    assert incoming.look.roll == np.float32(0.3)

    s.draw(objects=[1])
    s.things[1].world = s.things[1].world.copy()
    s.things[1].world[3, 0] = 5
    s.draw(objects=[1], unseen=frozenset([1]))
    assert s.slots.resolve(1, 0)[0][3, 0] == 0          # not drawn: where its last draw left it
    s.draw(objects=[1])
    assert s.slots.resolve(1, 0)[0][3, 0] == 5

    world = np.eye(4, dtype=np.float32)
    world[3, :3] = (7, 0, 0)
    s.place(9, world, np.array([[0, 0, 0, 1], [1, 2, 1, 1]], np.float32))
    assert s.slots.resolve(9, 0)[0][3, 0] == 7 and 9 in s.boxes
    assert 9 not in s.things
