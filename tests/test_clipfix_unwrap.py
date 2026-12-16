"""tools/clipfix.py _unwrap: a twist kept in -90..90 is turned on past 90; other big steps are left alone."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))
import clipfix  # noqa: E402


def about_y(degrees):
    h = np.radians(np.asarray(degrees, float)) / 2
    return np.stack([np.zeros_like(h), np.sin(h), np.zeros_like(h), np.cos(h)], axis=1)


def twist(q):
    return [(np.degrees(2 * np.arctan2(v[1], v[3])) + 180) % 360 - 180 for v in q]


def test_wrapped_twist_turns_on():
    real = np.array([80, 85, 95, 100, 104, 106, 103, 97, 88, 80])
    kept = np.where(real > 90, real - 180, real)         # what the source kept: 80, 85, -85, -80, ..., -83, 88, 80
    q = about_y(kept)
    keys = clipfix._unwrap(q)
    assert keys == [2, 8]
    assert np.allclose(np.unwrap(np.radians(twist(q))), np.radians(real), atol=1e-6)


def test_big_step_away_from_the_edge_is_left():
    q = about_y([0, 10, 170, 175])                       # 160 degrees, but not from near +90 to near -90
    before = q.copy()
    assert clipfix._unwrap(q) == []
    assert np.array_equal(q, before)


def test_flip_for_a_key_is_left_to_the_spike_rule():
    q = about_y([80, 85, -85, 88, 86])                   # out for one key and back: a flip, not a twist going on
    before = q.copy()
    assert clipfix._unwrap(q) == []
    assert np.array_equal(q, before)
