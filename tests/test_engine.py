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


def test_clip_decodes_the_game_formats():
    q = struct.pack('<4H', 0, 0, 0, 4095)                         # four 12-bit values: (0, 0, 0, 1)
    packed = struct.pack('<I', 1023 | (511 << 10) | (0 << 20))    # three 10-bit values
    data = make_clip([
        (0xAA, clipmod.ORIENTATION, 0x14, 0.0, 1.0, [(0, 0, q), (10, 0x81, struct.pack('<4H', 4095, 0, 0, 0))]),
        (0xBB, clipmod.POSITION, 0x12, 0.5, 2.0, [(3, 0b0010, packed)]),
        (0xCC, clipmod.POSITION, 0x0B, 0.25, 1.0, []),            # constant 0: the offset alone
        (0xDD, clipmod.SCALE, 0x0D, 0.0, 3.0, []),                # constant 1: the scale alone
        (0xEE, clipmod.ORIENTATION, 0x11, 0.0, 1.0, []),          # constant identity
        (0xFF, clipmod.ORIENTATION, 0x14, 0.0, 1.0, [(0, 0x24, q), (1, 0x48, q), (2, 0x10, q)]),
        (0x88, clipmod.POSITION, 0x03, 0.5, 2.0, [(0, 0b0010, struct.pack('<3H', 0, 1, 2))]),   # indexed floats
        (0x99, clipmod.POSITION, 0x01, 0.0, 1.0, [(0, 0, bytes(6))]),       # a format not decoded
    ], floats=(1.5, -2.0, 0.25))
    c = clipmod.read(data)
    assert (c.name, c.source, c.actor, c.frame_count) == ('clip_name', 'source.blend', 'x', 11)
    assert abs(c.duration - 10 / 30) < 1e-6
    assert set(c.tracks) == {0x88, 0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0xFF}
    assert c.skipped == [(0x99, clipmod.POSITION, 0x01)]
    # Format 3: each component an indexed float times its sign (bit 1 flips the second), then scale and offset.
    assert c.tracks[0x88][clipmod.POSITION].values[0, :3].tolist() == [3.5, 4.5, 1.0]
    rot = c.tracks[0xAA][clipmod.ORIENTATION]
    assert rot.values.dtype == np.float32
    assert list(rot.frames) == [0, 10] and list(rot.no_blend) == [False, True]
    np.testing.assert_allclose(rot.values, [[0, 0, 0, 1], [-1, 0, 0, 0]], atol=1e-7)
    np.testing.assert_allclose(c.tracks[0xBB][clipmod.POSITION].values[0, :3],
                               [2.5, -511 / 1023 * 2 + 0.5, 0.5], rtol=1e-6)
    assert c.tracks[0xCC][clipmod.POSITION].values.tolist() == [[0.25] * 4]
    assert c.tracks[0xDD][clipmod.SCALE].values.tolist() == [[3.0] * 4]
    assert c.tracks[0xEE][clipmod.ORIENTATION].values.tolist() == [[0, 0, 0, 1]]
    assert c.tracks[0xFF][clipmod.ORIENTATION].values.tolist() == [[1, 1, -1, 1], [0, 0, 0, -1], [0, 0, 0, 0]]


def test_frame_and_alpha_round_every_step_to_float32():
    step = np.float32(1 / 30)
    assert pose.frame_and_alpha(0.0, step) == (0, 0)
    frame, alpha = pose.frame_and_alpha(np.float32(0.25), step)
    assert frame == 7 and isinstance(alpha, np.float32) and abs(alpha - 0.5) < 1e-5
    assert pose.frame_and_alpha(np.float32(-0.001), step)[1] == 0


def test_sample_curve_holds_missing_frames_and_blends_the_last_one():
    # The game: a frame without a key repeats the key before it; only the frame before a key blends into it.
    f = np.float32
    c = clipmod.Curve(clipmod.POSITION, np.array([0, 10]), np.array([[0.0, 0, 0, 0], [10.0, 0, 0, 0]], f))
    assert pose.sample_curve(c, 2, f(0.5)).tolist() == [0, 0, 0, 0]
    assert pose.sample_curve(c, 9, f(0)).tolist() == [0, 0, 0, 0]
    assert pose.sample_curve(c, 9, f(0.25)).tolist() == [2.5, 0, 0, 0]
    assert pose.sample_curve(c, 20, f(0.5)).tolist() == [10, 0, 0, 0]
    c.no_blend = np.array([False, True])                           # a key that takes no blend: a step
    assert pose.sample_curve(c, 9, f(0.25)).tolist() == [0, 0, 0, 0]
    assert pose.sample_curve(c, 10, f(0)).tolist() == [10, 0, 0, 0]


def test_sample_curve_quaternions_short_arc_and_unit_length():
    s = np.sqrt(0.5)
    q = clipmod.Curve(clipmod.ORIENTATION, np.array([0, 1, 5, 6]),
                      np.array([[0, 0, 0, 1.0], [0, -s, 0, -s], [0, 0, 0, 0.5], [0, 0, 0, 0]], np.float32))
    mid = pose.sample_curve(q, 0, np.float32(0.5))                # -q2 is q2: interpolate on the short arc
    assert mid.dtype == np.float32
    np.testing.assert_allclose(np.linalg.norm(mid), 1, atol=1e-6)
    np.testing.assert_allclose(abs(mid), [0, np.sin(np.pi / 8), 0, np.cos(np.pi / 8)], atol=1e-6)
    np.testing.assert_allclose(pose.sample_curve(q, 3, np.float32(0.5)), [0, -s, 0, -s], atol=1e-7)    # held
    np.testing.assert_allclose(pose.sample_curve(q, 5, np.float32(0)), [0, 0, 0, 1])    # keys are normalised too
    assert pose.sample_curve(q, 6, np.float32(0)).tolist() == [0, 0, 0, 1]              # a null key: identity


def test_sample_keeps_the_rest_pose_where_the_clip_has_no_curve():
    rig = rigmod.Rig(['a', 'b'], [-1, 0], [0xAA, 0xBB], np.ones((2, 3)), np.tile([0.0, 0, 0, 1], (2, 1)),
                     np.ones((2, 3)), [], [0x22, 0x22])
    clip = clipmod.Clip('c', '', '', 1 / 30, 2)
    clip.tracks[0xBB] = {clipmod.POSITION: clipmod.Curve(clipmod.POSITION, np.array([0, 1]),
                                                         np.array([[0, 0, 0, 0], [4, 0, 0, 0]], np.float32))}
    local = pose.sample(rig, clip, np.float32(0.5 / 30))
    assert local.dtype == np.float32 and local.shape == (2, 12)
    assert local[0].tolist() == [1, 1, 1, 0, 0, 0, 0, 1, 1, 1, 1, 0]
    assert abs(local[1, 0] - 2) < 1e-5 and local[1, 4:8].tolist() == [0, 0, 0, 1]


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


def test_mirror_exchanges_the_sides_and_reflects_positions_and_rotations():
    rot = np.array([[0.1, 0.2, 0.3, 0.9], [1.0, 2, 3, 4], [5.0, 6, 7, 8]])
    rig = rigmod.Rig(['root', 'R', 'L'], [-1, 0, 0], [1, 2, 3], np.array([[1.0, 2, 3], [4, 5, 6], [7, 8, 9]]), rot,
                     np.ones((3, 3)), [], [0x23, 0x3A, 0x22], [0, 2, 1])
    local = pose.mirror(rig, pose.rest(rig))
    np.testing.assert_array_equal(local[:, 0:3], [[-1, 2, 3], [4, 5, 6], [7, 8, 9]])    # sides keep their positions
    np.testing.assert_array_equal(local[:, 4:8], np.array([[-0.1, 0.2, 0.3, -0.9], [-5, 6, 7, -8], [-1, 2, 3, -4]],
                                                          np.float32))
    np.testing.assert_array_equal(pose.mirror(rig, local.copy())[:, 4:8], pose.rest(rig)[:, 4:8])


def test_the_last_needed_event_is_the_latest_one_with_flag_4():
    def event(kind, time, flags, name):
        body = struct.pack('<2HIfffI', kind, 0xC1E4, 1, time, -1.0, -1.0, flags)
        text = name.encode() + b'\0'
        text += b'\0' * (-len(text) % 4)
        return body + struct.pack('<I', len(name)) + text
    events = event(3, 0.5, 3, 'foot_step') + event(4, 1.6, 7, 'sound') + event(4, 1.2, 7, 'sound') + \
        event(3, 2.1, 3, 'foot_step')
    data = bytearray(0x40)
    struct.pack_into('<I', data, 24, len(data) - 24)    # self-relative offset of the event block
    data += b'=CE=' + struct.pack('<4I', 0x103, 4, len(events) + 4, 4) + events
    assert abs(clipmod.last_needed_event(bytes(data)) - 1.6) < 1e-6
    struct.pack_into('<I', data, 24, 0)
    assert clipmod.last_needed_event(bytes(data)) is None


def test_a_clip_is_tried_first_in_the_age_variant_of_the_node_actor():
    from types import SimpleNamespace
    from engine import jazz
    key = (pkg.CLIP, 0, pkg.clip_instance('a_idle_neutral_loop_3'))
    elder, human = 0x3A256B2B, 0xE7B516CC
    x = SimpleNamespace(flags=1, actor=SimpleNamespace(name=0x050C5D67))
    # The elder Samuel of 20261204-102424_hug: the instance the game played, mask 6 in the top byte.
    assert jazz.age_variants(x, key, {jazz.X_AGE: elder, jazz.X_SPECIES: human}) == [
        (pkg.CLIP, 0, 0xBB7F317DED703366), key]
    assert jazz.age_variants(x, key, {jazz.X_AGE: jazz.ADULT, jazz.X_SPECIES: human}) == [key]
    y = SimpleNamespace(flags=1, actor=SimpleNamespace(name=jazz.ACTOR_Y))
    assert jazz.age_variants(y, key, {jazz.X_AGE: elder, jazz.Y_AGE: jazz.ADULT}) == [key]
    # A clip of two actors, node actor x: both ages, y adult, y at x's age, x adult, both adult.
    two = SimpleNamespace(flags=jazz.TWO_ACTORS, actor=SimpleNamespace(name=jazz.ACTOR_X))
    child = jazz.CHILD
    hug = (pkg.CLIP, 0, pkg.clip_instance('a2a_hug_x'))
    at = lambda x, y: jazz.age_variant(hug, x << 8 | y)
    params = {jazz.X_AGE: elder, jazz.X_SPECIES: human, jazz.Y_AGE: child, jazz.Y_SPECIES: human}
    assert jazz.age_variants(two, hug, params) == [at(6, 3), at(6, 0), at(6, 6), at(0, 3), hug]
    # Node actor y: x adult first, then x at y's age.
    two.actor.name = jazz.ACTOR_Y
    assert jazz.age_variants(two, hug, params) == [at(6, 3), at(0, 3), at(3, 3), at(6, 0), hug]
    # A pattern's name says it: `a2a_` is of two actors, `o_` an object's (x's age).
    play = SimpleNamespace(flags=0, actor=SimpleNamespace(name=jazz.ACTOR_Y))
    assert jazz.age_variants(play, hug, params, 'a2a_hug_x')[0] == at(6, 3)
    assert jazz.age_variants(play, hug, params, 'o_door_open') == [at(6, 0), hug]
    assert jazz.age_variants(play, hug, params, 'a_door_open') == [at(3, 0), hug]


def test_a_pet_takes_the_age_of_its_species_and_a_raccoon_the_adult_cats():
    from types import SimpleNamespace
    from engine import jazz
    key = (pkg.CLIP, 0, pkg.clip_instance('d_idle_sit_loop'))
    x = SimpleNamespace(flags=1, actor=SimpleNamespace(name=jazz.ACTOR_X))
    at = lambda mask: jazz.age_variant(key, mask << 8)
    # The script's age is the Sim's (Child, Adult); the species picks the pet's mask: puppy 9, adult dog 8.
    assert jazz.age_variants(x, key, {jazz.X_AGE: jazz.CHILD, jazz.X_SPECIES: jazz.DOG}) == [at(9), at(8)]
    assert jazz.age_variants(x, key, {jazz.X_AGE: jazz.ADULT, jazz.X_SPECIES: jazz.LITTLE_DOG}) == [at(0xA)]
    # A raccoon has one age, so its adult try is its own again; then the adult cat's.
    assert jazz.age_variants(x, key, {jazz.X_AGE: jazz.ADULT, jazz.X_SPECIES: jazz.RACCOON}) == [at(0x13), at(0xD)]


def test_a_target_slot_is_a_bone_of_the_object_in_its_current_pose():
    from engine import slots
    model = np.arange(3 * 16, dtype=np.float32).reshape(3, 4, 4)
    world = np.eye(4, dtype=np.float32)
    scene = slots.Scene()
    assert scene.resolve(7, 1) is None              # not in the scene: the target is skipped
    scene.drawn(7, world, model)
    got_world, got_slot = scene.resolve(7, 2)
    assert np.array_equal(got_world, world) and np.array_equal(got_slot, model[2])
    assert scene.resolve(7, 3) is None              # no such bone: the component answers false
    scene.drawn(7, world, model[::-1].copy())       # drawn again: the new pose counts
    assert np.array_equal(scene.resolve(7, 2)[1], model[0])


def test_a_clip_node_turns_its_records_into_ik_groups():
    from engine import iktargets
    from engine import rig as rigmod
    rig = rigmod.Rig(['a', 'L_Info1', 'L_Info2', 'off', 'info'], [-1, 0, 0, 0, 0], [0] * 5,
                     np.zeros((5, 3)), np.tile([0, 0, 0, 1], (5, 1)), np.ones((5, 3)),
                     [rigmod.IkChain([0], [1, 2] + [-1] * 9, -1, 4, 3, 1)])
    local = np.zeros((5, 12), np.float32)
    local[:, 7] = 1
    local[2, 2], local[2, 4:8] = 0.5, (0, 1, 0, 0)     # Info2: weight 0.5, its rotation is the target's
    local[3, 0:3] = (1, 2, 3)                           # slotOffset
    records = [[(7, 4, 0), (9, 5, 1), (0, -1, 0)]]      # the self record's Info1 weighs 0: dropped
    g = iktargets.clip_groups(rig, local, records, own=7)[0]
    assert [(t.object_id, t.slot, t.info, float(t.weight)) for t in g.targets] == [(9, 5, 2, 0.5)]
    assert list(g.targets[0].quat) == [0, 1, 0, 0] and list(g.offset_pos) == [1, 2, 3]
    assert g.mask == 4 and g.weight == 1 and g.weight_sum == np.float32(0.5)
    local[2, 2] = 0
    assert iktargets.clip_groups(rig, local, records, own=7) == {}     # no weight: no group


def test_the_mixer_weighs_a_layers_ik_groups_by_what_the_layers_before_left():
    from engine import ik, iktargets
    target = ik.Target(np.array([0, 0, 0, 1], np.float32), np.zeros(3, np.float32), 9, 5, np.float32(0.5), 2)
    group = ik.Group([target], np.zeros(3, np.float32), np.array([0, 0, 0, 1], np.float32), np.float32(1),
                     np.float32(0.5), 1)
    src = iktargets.clip_table({0: group})
    dst = iktargets.table()
    remaining = np.array([1, 0.5, 0.25], np.float32)
    iktargets.mix_in(dst, src, np.float32(0.5), remaining)
    g = dst[0].groups[0]
    assert g.weight == np.float32(0.25) and g.targets[0].weight == np.float32(0.0625)     # 0.5 at bone 1, 0.25 at 2
    assert g.weight_sum == g.targets[0].weight and dst[0].total == g.weight
    iktargets.mix_in(dst, src, np.float32(0.5), np.zeros(3, np.float32))    # nothing left: the group is dropped
    assert len(dst[0].groups) == 1
    blended = iktargets.table()
    iktargets.blend_in(blended, src, np.float32(0.25))      # a two-clip blend weighs only the group
    assert blended[0].groups[0].weight == np.float32(0.25) and blended[0].groups[0].targets[0].weight == 0.5


def test_a_clips_ik_table_names_actors_and_bones_the_simulation_turns_into_records():
    from engine import iktargets
    from engine import rig as rigmod
    from engine import pkg as pkgmod
    chair = rigmod.Rig(['root', '_IKtarget_sitTemplate_butt'], [-1, 0], [0, 0], np.zeros((2, 3)),
                       np.tile([0, 0, 0, 1], (2, 1)), np.ones((2, 3)))
    table = [[(0, 'x', 'missing'), (1, 'chair', '_IKtarget_sitTemplate_butt')], [(0, 'nobody', 'root')]]
    actors = {pkgmod.fnv32('x'): 5, pkgmod.fnv32('chair'): 9}
    assert iktargets.clip_records(table, actors, {9: chair}, 3) == [[(5, -1, 0), (9, 1, 1)], [(0, -1, 0)], []]


def test_body_shape_keeps_each_bones_longest_part_delta_and_adds_face_modifiers():
    from engine import bodyshape
    from engine import rig as rigmod
    rig = rigmod.Rig(['a', 'b'], [-1, 0], [11, 22], np.array([[0, 0, 0], [0, 1, 0]], np.float32),
                     np.tile([0, 0, 0, 1], (2, 1)), np.ones((2, 3)))

    def bond(**bones):
        return {h: bodyshape.Delta(np.float32(p), np.zeros(3, np.float32), np.float32(q)) for h, (p, q) in bones.items()}

    zero_q = [0, 0, 0, 0]
    # Part 1: normal and the second shape; shape weights (0, 0.5, 0, 0) give half of each.
    shirt = [bond(**{'11': ([0.2, 0, 0], zero_q)}), None, bond(**{'11': ([0.4, 0, 0], zero_q)}), None, None]
    shirt = [{int(k): v for k, v in b.items()} if b else None for b in shirt]
    # Part 2: a shorter delta on bone a (loses) and one on bone b, relative to its rest position, at the normal
    # weight only (the part has no shape BONDs: they add nothing).
    shoes = [{11: bodyshape.Delta(np.float32([0.1, 0, 0]), np.zeros(3, np.float32), np.zeros(4, np.float32)),
              22: bodyshape.Delta(np.float32([0, 1.5, 0]), np.zeros(3, np.float32), np.zeros(4, np.float32))}] + [None] * 4
    slots = bodyshape.slot_deltas(rig, [shirt, shoes], (0, 0.5, 0, 0))
    assert slots.tolist() == [[np.float32(0.2) * np.float32(0.5) + np.float32(0.4) * np.float32(0.5), 0, 0],
                              [0, 0.25, 0]]
    face = [{22: bodyshape.Delta(np.float32([0, 0, 0.1]), np.float32([0, 0, 0.5]), np.float32([0.1, 0, 0, 0.2]))}]
    out = bodyshape.buffer(rig, slots, [(face, -0.5)])
    assert out[1, 0:3].tolist() == [0, 0.25, np.float32(0.1) * np.float32(-0.5)]
    assert out[1, 4:8].tolist() == [np.float32(0.1) * np.float32(-0.5), 0, 0, np.float32(0.2) * np.float32(-0.5)]
    assert out[1, 8:11].tolist() == [0, 0, -0.25]


def test_a_face_modifier_gives_the_entries_of_the_sims_species_age_and_gender():
    import struct
    from engine import bodyshape
    # FACE version 8: u32, 7-bit name (empty), 4 + 16 bytes, entries (region, geometries, bones), then the key table
    # at 8 + offset. Species is a field: 0 in the human entries, cat 0x300, dog 0x400, little dog 0x500.
    flags = [0x11020, 0x3320, 0x3420, 0x3520, 0x3404]
    body = struct.pack('<I', 0) + b'\x00' + bytes(20) + struct.pack('<3I', 1, 0, 0) + struct.pack('<I', len(flags))
    body += b''.join(struct.pack('<IfI', f, 1.0, k) for k, f in enumerate(flags))
    keys = struct.pack('<I', len(flags)) + b''.join(struct.pack('<IIQ', bodyshape.VPXY, 0x48000000, 100 + k)
                                                    for k in range(len(flags)))
    data = struct.pack('<2I', 8, len(body)) + body + keys
    assert bodyshape.face_vpxys(data, 0x1120) == [(0x48000000, 100)]       # human adult male
    assert bodyshape.face_vpxys(data, 0x1320) == [(0x48000000, 101)]       # cat adult male
    assert bodyshape.face_vpxys(data, 0x2420) == [(0x48000000, 102)]       # dog adult female
    assert bodyshape.face_vpxys(data, 0x1404) == [(0x48000000, 104)]       # puppy


def test_an_outfit_mark_gives_floats_bit_for_bit():
    from engine import bodyshape
    o = bodyshape.parse_outfit('outfit 00000000000000AB 1120 00000000 3F070000 3EAC0000 00000000 parts 1,2 '
                               'blends 94B75DE52A66F9BE=BF3A0000')
    assert (o.object_id, o.age_gender, o.parts) == (0xAB, 0x1120, [1, 2])
    assert o.shape == (0.0, 0.52734375, 0.3359375, 0.0)
    assert o.blends == [(0x94B75DE52A66F9BE, -0.7265625)]


def test_a_pets_root_bind_turns_by_the_poses_root_delta_unless_it_is_the_identity():
    from engine import pets
    from engine import rig as rigmod
    rig = rigmod.Rig(['b__ROOT__', 'b__ROOT_bind__'], [-1, 0], [1, 2], np.zeros((2, 3), np.float32),
                     np.tile([0, 0, 0, 1], (2, 1)), np.ones((2, 3)))
    local = np.zeros((2, 12), np.float32)
    local[:, 7] = 1
    identity = np.array([0, 0, 0, 1, 0, 0, 0, 0], np.float32)
    assert np.array_equal(pets.root_bind(rig, local, identity, True), local)
    half = np.float32(np.sqrt(0.5))
    delta = np.array([0, half, 0, half, 0.5, 0, 0, 0], np.float32)       # 90 degrees about y, then 0.5 along x
    out = pets.root_bind(rig, local, delta, True)
    assert out[1, 0:4].tolist() == [0.5, 0, 0, 0] and out[1, 4:8].tolist() == [0, half, 0, half]
    assert np.array_equal(out[0], local[0])
    assert np.array_equal(pets.root_bind(rig, local, delta, False), local)      # the context did not ask


def test_species_definitions_give_each_age_and_species_its_breathing():
    import struct
    from engine import pets

    def entry(flags, rig, clip, breath):
        floats = [0.0] * 15
        floats[7:10] = breath
        return (struct.pack('<I', flags) + bytes([len(rig)]) + rig.encode() + bytes([len(clip)]) + clip.encode()
                + struct.pack('<15f', *floats) + bytes(48))
    data = struct.pack('<2I', 7, 2) + entry(0x108, 'aurig', '', (0.08, 0.08, 1.0)) \
        + entry(0x320, 'acrig', 'ac_pose_neutral_x', (0.005, 0.004, 1.5))
    table = pets.species_breathing(data)
    assert table[0x320] == (np.float32(0.005), np.float32(0.004), np.float32(1.5))
    assert table[0x108] == (np.float32(0.08), np.float32(0.08), np.float32(1.0))
