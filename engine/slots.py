"""Where an IK or look-at target on another object is (TS3W.exe 1.67): the object's world matrix and the matrix of the
slot the target names, as the pose node asks the object's component for them (`comp->vt[0x2C](slot, out)`).

A target's slot is a bone index of the object's rig (a Sim's `b__Glasses_slot` is 0x6B of the adult rig, a sofa's
`sit_template_01` its bone 3), and the slot's matrix is that bone's model-space matrix in the object's current pose:
the one the object's last draw built (RenderState::BuildWorldMatrices), so for an object updated later in the same
frame it is the pose of the frame before. An object the game does not draw (out of view) keeps the slots of its last
draw while it animates: the fridge of `20261202-092529_fridge` is drawn once, and Pablo's hand reaches for the handle
of the shut door while it opens. An object that never animates is drawn in its rig's rest pose. The routing
and containment slots of the object's RSLT resource are not involved. Checked to the bit by `tools/slots.py` on
every recorded target: Sims (hugs, sit), the computer and its chair while it moves, the fridge, a sofa at rest.
"""
from __future__ import annotations

from typing import Callable

import numpy as np

from . import pose
from . import rig as rigmod

# (object id, slot) -> (object world matrix, slot model matrix), or None when the object is not in the scene.
Resolver = Callable[[int, int], 'tuple[np.ndarray, np.ndarray] | None']


def rest_matrices(rig: rigmod.Rig) -> np.ndarray:
    """(n, 4, 4) float32: the model matrices of an object that does not animate."""
    return pose.matrices(rig, pose.rest(rig))


def slot_matrix(model: np.ndarray, slot: int) -> np.ndarray | None:
    """The slot's (4, 4) model matrix in an object's pose, or None when the rig has no such bone (the component
    answers false)."""
    return model[slot] if 0 <= slot < len(model) else None


class Scene:
    """The objects a pose node may aim at: each one's world matrix and current model matrices, as the game's
    components hold them between draws."""

    def __init__(self) -> None:
        self.objects: dict[int, tuple[np.ndarray, np.ndarray]] = {}

    def drawn(self, object_id: int, world: np.ndarray, model: np.ndarray) -> None:
        """The object was drawn with this pose: what its slots are from now on."""
        self.objects[object_id] = (np.asarray(world, np.float32), np.asarray(model, np.float32))

    def resolve(self, object_id: int, slot: int) -> tuple[np.ndarray, np.ndarray] | None:
        found = self.objects.get(object_id)
        if found is None:
            return None
        matrix = slot_matrix(found[1], slot)
        return None if matrix is None else (found[0], matrix)
