import pytest

from engine import rig as rigmod


def test_granny_rig_is_named():
    with pytest.raises(ValueError, match='Granny 2'):
        rigmod.read(rigmod.GRANNY + bytes(64))
