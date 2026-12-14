"""Checks the .ts3rec written by the selftest host (native/recorder/selftest), run by tools/build-recorder.ps1."""
import glob
import os
import sys

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import ts3rec  # noqa: E402

SELFTEST_DIR = os.path.join(ROOT, 'out', 'native', 'selftest')


def newest(label):
    # in recs: the folder output.txt names (tools/build-recorder.ps1 writes it, as install-recorder.ps1 in the game)
    files = sorted(glob.glob(os.path.join(SELFTEST_DIR, 'recs', f'*_{label}.ts3rec')), key=os.path.getmtime)
    if not files:
        pytest.skip('no selftest recording: run tools/build-recorder.ps1')
    return ts3rec.read(files[-1])


@pytest.fixture(scope='module')
def rec():
    return newest('selftest')


def test_header_and_marks(rec):
    assert rec.exe_stamp == 0x52D872DA
    assert rec.qpc_frequency > 0
    assert [t for _, t in rec.marks] == ['start 30.000 s selftest', 'obj 1 <x> &', 'stop.txt']


def test_poses_follow_the_calls(rec):
    # The update before record.txt is not recorded; two updates, then one bare build call.
    assert [p.sim_frame for p in rec.poses] == [7, 8, None]
    assert [p.seq for p in rec.poses] == [0, 1, 2]
    assert [p.update for p in rec.poses] == [None, None, None] and rec.trees == [] and rec.nodes == []
    assert [p.interp for p in rec.poses] == [0.25, 0.5, 0.0]
    for p, seed in zip(rec.poses, (7000.25, 8000.5, -1.0)):
        assert p.matrices.shape == (3, 4, 4)
        np.testing.assert_array_equal(p.matrices.ravel(), np.float32(seed) + np.arange(48, dtype=np.float32))


def test_identity_and_world(rec):
    p0, p1, bare = rec.poses
    assert p0.obj == p1.obj != 0 and bare.obj == 0
    assert p0.obj_id == 0x5566778811223344
    assert p0.comp_id == 0x01020304AABBCCDD
    expected = np.eye(4, dtype=np.float32)
    expected[3, :3] = (1, 2, 3)
    np.testing.assert_array_equal(p0.world, expected)
    np.testing.assert_array_equal(bare.world, np.zeros((4, 4), np.float32))


def test_rig_and_object_dumped_once(rec):
    assert len(rec.rigs) == 1 and len(rec.objs) == 1
    rig = rec.rigs[rec.poses[0].rig]
    assert [e[0] for e in rig.entries] == [1, 2, 3] and all(len(e) == 0x70 for e in rig.entries)
    assert rig.names == ['b__ROOT__', 'bone_one', '']
    obj = rec.objs[rec.poses[0].obj]
    assert obj.comp == rec.poses[0].comp
    assert obj.comp_head[0x80:0x84] == np.float32(1).tobytes()


def test_probe_file_drives_a_whole_recording():
    probe = newest('probe')
    assert [t for _, t in probe.marks] == ['start 30.000 s probe', 'hello', 'probe stop']
    assert probe.poses == []


def test_traced_object_has_its_trees_and_nodes():
    rec = newest('trace')
    assert [t for _, t in rec.marks] == ['start 30.000 s trace', 'trace 0A0B0C0D0E0F1011', 'stop.txt']
    (tree,) = rec.trees
    assert (tree.sim_frame, tree.interp, tree.update) == (9, 0.75, 0)
    assert tree.cur == bytes([8, 0, 0, 0]) + bytes(range(0x44, 0x4C))
    assert tree.prev == bytes([100, 0, 0, 0]) + bytes(range(0x84, 0x90))
    (pose,) = rec.poses
    assert pose.obj == tree.obj and pose.update == 0
    child, parent = rec.nodes                  # written on return: the child first
    assert (child.enter, child.depth, parent.enter, parent.depth) == (1, 1, 0, 0)
    assert child.update == parent.update == 0 and child.obj == parent.obj == tree.obj
    assert child.node != parent.node and child.vtable == parent.vtable != 0
    for node, value in ((child, 200.0), (parent, 100.0)):
        assert np.frombuffer(node.raw, '<f4', 1, 4)[0] == value      # node memory from before the call
        assert len(node.raw) == 0x400 and node.ctx[0] == 0x66 and node.pose_tail[0] == 0x77
        assert len(node.ctx) == len(node.ctx_before) == 0x200 and node.ctx[-1] == 2
        np.testing.assert_array_equal(node.local.ravel(), np.float32(value) + np.arange(24, dtype=np.float32))
    assert (child.ctx_before[-1], parent.ctx_before[-1]) == (1, 0)
    # One additive buffer for both nodes; the IK table with its only group on chain 2.
    (additive,) = rec.additives
    assert child.additive == parent.additive == additive.index == 0 and additive.update == 0
    np.testing.assert_array_equal(additive.local.ravel(), 0.5 * np.arange(24, dtype=np.float32))
    assert [len(c.groups) for c in parent.ik] == [0, 0, 1, 0, 0, 0] and parent.ik[2].total == 0.75
    (group,) = parent.ik[2].groups
    assert group.weight == 0.25 and group.ids == [0x1122334455667788] and group.slots == [-1]
    assert group.targets.shape == (1, 16) and group.targets[0, 0] == 9.0
    assert rec.targets == [] and rec.globals == {}
