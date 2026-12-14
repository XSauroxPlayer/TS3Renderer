"""Checks what the selftest host saw in the recorder's background mode (native/recorder/selftest, "background"),
run by tools/build-recorder.ps1."""
import os

import numpy as np
import pytest
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR = os.path.join(ROOT, 'out', 'native', 'selftest_bg')


@pytest.fixture(scope='module')
def seen():
    path = os.path.join(DIR, 'background_selftest.txt')
    if not os.path.exists(path):
        pytest.skip('no background selftest: run tools/build-recorder.ps1')
    with open(path, encoding='ascii') as f:
        return [line.strip() for line in f if line.strip()]


def test_the_window_never_became_active(seen):
    assert 'foreground_ours 0' in seen
    assert 'fake_foreground 1' in seen          # while the game asks, it is in the foreground
    assert 'activateapp 1' in seen and 'activateapp 0' not in seen


def test_only_the_tests_input_arrives(seen):
    moves = [line for line in seen if line.startswith('move')]
    assert 'move 3 4' not in moves              # the "person's" mouse
    assert moves[:2] == ['move 100 50', 'move 200 100']
    assert 'ldown 200 100 cursor 200 100 async 1' in seen
    assert seen.index('ldown 200 100 cursor 200 100 async 1') < seen.index('lup 200 100')
    assert 'keydown 17 ctrl 1' in seen and 'keydown 67 ctrl 1' in seen
    chars = [int(line.split()[1]) for line in seen if line.startswith('char')]
    assert chars == [3, ord('H'), ord('i'), ord('!')]   # Ctrl+C translated as typed, then the text


def test_shot_is_the_back_buffer():
    path = os.path.join(DIR, 'bgshot.bmp')
    if not os.path.exists(path):
        pytest.skip('no background selftest: run tools/build-recorder.ps1')
    im = np.asarray(Image.open(path).convert('RGB'))
    assert im.shape == (360, 640, 3)
    assert (im == (0x33, 0x66, 0x99)).all()
