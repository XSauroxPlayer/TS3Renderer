"""A Sim's body shape: the additive buffer the game adds to every pose of the Sim (FUN_005d7c10).

Two steps, both in SSE float32, operation by operation:

1. Slot deltas (FUN_005d45f0), per outfit part: the part's CASP names five BONDs (normal, then the four body
   shapes: the slots 0x14..0x24 of the part, weights at +0x2D8..+0x2E4 of the builder). For each bone of the rig,
   in rig order, `acc = (bond.pos - rest.pos) * weight + acc` over the BONDs that hold the bone: the normal one with
   weight `1 - (((a + b) + d') + c)`, the others only if their weight is above 0, d' = min(1 - a, d). The part's
   delta replaces the one kept so far only if longer: `(z*z + y*y) + x*x`, strictly greater. So for each bone the
   longest delta of all parts wins (the shoes' toe slot, the trousers' knee).
2. Face modifiers (the outfit's blends, FACE resources): each gives the BONDs of the Sim's age and gender (through
   a VPXY) and its amount; per bone, `pos += bond.pos * w`, `quat += bond.quat * w`, `scale += bond.scale * w`
   in list order, quaternion and scale starting at 0.

Measured without the outfits (tools/bodyshape.py searches parts and weights) on three Sims, an adult, an elder
and a child wearing a mod's part: the slot step gives every bone but the face's bit for bit; the face step fits the
rest to 5e-8 with amounts that are mostly n/256.
"""
from __future__ import annotations

import functools
import struct
from dataclasses import dataclass

import numpy as np

from . import pkg
from . import rig as rigmod

BOND, CASP, FACE, VPXY = 0x0355E0A6, 0x034AEECB, 0x0358B08A, 0x736884F1
PET_FACE = 0x93D84841     # a pet's face modifier (Pets): the same layout as FACE
ADULT, MALE, FEMALE = 0x20, 0x1000, 0x2000
AGE_MASK, GENDER_MASK, SPECIES_MASK = 0x7F, 0x3000, 0xF00
HUMAN = 0x100           # species is a field, not bits: human 1, horse 2, cat 3, dog 4, little dog 5 (<< 8)

F = np.float32
ONE = F(1)
ZERO = F(0)


@dataclass
class Delta:
    pos: np.ndarray     # (3,) float32
    scale: np.ndarray   # (3,)
    quat: np.ndarray    # (4,) x, y, z, w


def read_bond(data: bytes) -> dict[int, Delta]:
    """{bone name hash: delta} of a BOND (RCOL with one chunk: u32 version, u32 count, then per bone u32 hash,
    3 floats offset, 3 floats scale, 4 floats quaternion)."""
    n_ext, n_int = struct.unpack_from('<2I', data, 12)
    at = 20 + 16 * (n_ext + n_int)
    chunk, _size = struct.unpack_from('<2I', data, at)
    count = struct.unpack_from('<I', data, chunk + 4)[0]
    out = {}
    for k in range(count):
        h, *v = struct.unpack_from('<I10f', data, chunk + 8 + 44 * k)
        out[h] = Delta(F(v[0:3]), F(v[3:6]), F(v[6:10]))
    return out


def _seven_bit_end(data: bytes, at: int) -> int:
    length = shift = 0
    while True:
        b = data[at]
        at += 1
        length |= (b & 0x7F) << shift
        shift += 7
        if not b & 0x80:
            return at + length


Key = tuple[int, int]        # (group, instance): a resource's key without its type


def casp_bonds(data: bytes) -> list[Key | None]:
    """The BOND keys of a CASP, in its bone-delta list order (normal, then the four shapes); None for a reference
    without a type (2052 EA parts have only those)."""
    offset = struct.unpack_from('<I', data, 4)[0]
    refs_at = 8 + offset
    refs = [struct.unpack_from('<QII', data, refs_at + 1 + 16 * k) for k in range(data[refs_at])]
    at = 8
    for _ in range(struct.unpack_from('<I', data, at)[0]):      # presets: u32 length, UTF-16 text, u32
        at += 4 + 2 * struct.unpack_from('<I', data, at + 4)[0] + 4
    at += 4
    at = _seven_bit_end(data, at)                               # name
    at += 4 + 1 + 16                                            # sort priority, a byte, type, flags, ages, category
    at += 6 + 4                                                 # naked, parent, four blend infos; a u32
    at += 1 + data[at]                                          # VPXY indices
    lods = data[at]
    at += 1
    for _ in range(lods):                                       # LOD infos: level, texture, assets of 12 bytes
        at += 1 + 4
        at += 1 + 12 * data[at]
    for _ in range(4):                                          # diffuse, specular, diffuse 2, specular 2
        at += 1 + data[at]
    deltas = list(data[at + 1:at + 1 + data[at]])
    return [(refs[i][1], refs[i][0]) if refs[i][2] == BOND else None for i in deltas]


def vpxy_bonds(data: bytes) -> list[Key]:
    """The BOND keys a VPXY refers to (its key table: u32 count, then type, group, instance u64)."""
    n_ext, n_int = struct.unpack_from('<2I', data, 12)
    at = 20 + 16 * (n_ext + n_int)
    chunk = struct.unpack_from('<I', data, at)[0]
    keys = chunk + 12 + struct.unpack_from("<I", data, chunk + 8)[0]     # offset counted after its own field
    count = struct.unpack_from('<I', data, keys)[0]
    out = []
    for k in range(count):
        t, group, inst = struct.unpack_from('<IIQ', data, keys + 4 + 16 * k)
        if t == BOND:
            out.append((group, inst))
    return out


def face_vpxys(data: bytes, age_gender: int) -> list[Key]:
    """The VPXY keys a FACE modifier (version 8) gives a Sim of these age and gender flags: its bone entries
    whose flags hold the Sim's age and gender."""
    version, offset = struct.unpack_from('<2I', data, 0)
    keys_at = 8 + offset
    keys = [struct.unpack_from('<IIQ', data, keys_at + 4 + 16 * k)
            for k in range(struct.unpack_from('<I', data, keys_at)[0])]
    at = _seven_bit_end(data, 12) + 4 + (16 if version == 8 else 0)
    out = []
    entries = struct.unpack_from('<I', data, at)[0]
    at += 4
    for _ in range(entries):                                    # region flags, geometries, bones
        geoms = struct.unpack_from('<I', data, at + 4)[0]
        at += 8 + 12 * geoms
        bones = struct.unpack_from('<I', data, at)[0]
        for k in range(bones):
            flags, _amount, index = struct.unpack_from('<IfI', data, at + 4 + 12 * k)
            if flags & age_gender & AGE_MASK and flags & age_gender & GENDER_MASK \
                    and ((flags & SPECIES_MASK) or HUMAN) == age_gender & SPECIES_MASK:
                out.append((keys[index][1], keys[index][2]))
        at += 4 + 12 * bones
    return out


class Library:
    """BOND, CASP, FACE and VPXY resources of the installed game and its mods (a mod's key wins, as in game: the
    Sims wear custom parts)."""

    def __init__(self, paths: list[str] | None = None) -> None:
        if paths is None:
            paths = pkg.mod_packages() + pkg.game_packages()
        self.lib = pkg.Library(paths, types=(BOND, CASP, FACE, PET_FACE, VPXY))

    def get(self, rtype: int, key: Key | int) -> bytes | None:
        """A resource by (group, instance); a bare instance takes the first package's copy. The group matters: a
        pack can hold another resource under the same type and instance (Pets: group 0x48000000)."""
        if isinstance(key, int):
            return self.lib.get(rtype, key)
        group, instance = key
        for e in self.lib.all.get((rtype, instance), ()):
            if e.group == group:
                return pkg.read(e)
        return None

    @functools.cache
    def bond(self, key: Key) -> dict[int, Delta] | None:
        data = self.get(BOND, key)
        return read_bond(data) if data else None

    def part(self, casp: Key | int) -> list[dict[int, Delta] | None]:
        """The five BONDs of a CASP (None where it has none)."""
        data = self.get(CASP, casp)
        if not data:
            raise KeyError(f'CASP {casp} not installed')
        return [self.bond(b) if b is not None else None for b in casp_bonds(data)]

    def face(self, face: Key | int, age_gender: int) -> bytes | None:
        """A FACE (or a pet's PET_FACE) modifier. A bare instance, as older recordings have it, takes the copy that
        has entries for these flags: the packs hold one per species group under the same instance."""
        if not isinstance(face, int):
            return self.get(FACE, face) or self.get(PET_FACE, face)
        copies = self.lib.all.get((FACE, face), []) + self.lib.all.get((PET_FACE, face), [])
        datas = [pkg.read(e) for e in copies]
        return next((d for d in datas if face_vpxys(d, age_gender)), datas[0] if datas else None)

    def modifier(self, face: Key | int, age_gender: int) -> list[dict[int, Delta]]:
        """The BONDs a FACE modifier gives a Sim of these flags."""
        data = self.face(face, age_gender)
        if not data:
            raise KeyError(f'FACE {face} not installed')
        out = []
        for v in face_vpxys(data, age_gender):
            vp = self.get(VPXY, v)
            for b in vpxy_bonds(vp) if vp else ():
                bond = self.bond(b)
                if bond is not None:
                    out.append(bond)
        return out


def slot_deltas(rig: rigmod.Rig, parts: list[list[dict[int, Delta] | None]],
                shape: tuple[float, float, float, float]) -> np.ndarray:
    """(n, 3) float32 position deltas of the outfit parts (FUN_005d45f0); `shape` the four body shape weights in
    the order of the CASP's BONDs 1..4."""
    a, b, c, d = (F(x) for x in shape)
    special = ONE - a if ONE - a < d else d
    normal = ONE - (((a + b) + special) + c)
    weights = [normal, a, b, c, special]
    rest = rig.pos.astype(F)
    out = np.zeros((len(rig.names), 3), F)
    for bonds in parts:
        acc = np.zeros_like(out)
        for s, (bond, w) in enumerate(zip(bonds, weights)):
            if bond is None or (s and not w > ZERO):
                continue
            pos, has = _on_rig(rig, bond, 'pos')
            acc = np.where(has[:, None], (pos - rest) * w + acc, acc)
        out = np.where((_length2(acc) > _length2(out))[:, None], acc, out)
    return out


def _length2(v: np.ndarray) -> np.ndarray:
    return (v[:, 2] * v[:, 2] + v[:, 1] * v[:, 1]) + v[:, 0] * v[:, 0]


def _on_rig(rig: rigmod.Rig, bond: dict[int, Delta], field: str) -> tuple[np.ndarray, np.ndarray]:
    """A BOND's field per rig bone (zero where it has none) and which bones it has."""
    size = 4 if field == 'quat' else 3
    values = np.zeros((len(rig.hashes), size), F)
    has = np.zeros(len(rig.hashes), bool)
    for i, h in enumerate(rig.hashes):
        if h in bond:
            values[i] = getattr(bond[h], field)
            has[i] = True
    return values, has


def buffer(rig: rigmod.Rig, slots: np.ndarray, modifiers: list[tuple[list[dict[int, Delta]], float]]) -> np.ndarray:
    """(n, 12) float32 additive buffer, laid out as a local pose (position, pad, quaternion, scale, pad): the slot
    deltas plus every modifier's BONDs times its amount, in list order (FUN_005d7c10)."""
    out = np.zeros((len(rig.names), 12), F)
    out[:, 0:3] = slots
    for bonds, amount in modifiers:
        w = F(amount)
        for bond in bonds:
            for field, at in (('pos', slice(0, 3)), ('quat', slice(4, 8)), ('scale', slice(8, 11))):
                values, has = _on_rig(rig, bond, field)
                out[:, at] = np.where(has[:, None], values * w + out[:, at], out[:, at])
    return out


@dataclass
class Outfit:
    """What the probe's "outfit" mark records of a Sim (SimOutfit and SimDescription)."""
    object_id: int
    age_gender: int                                 # CASAgeGenderFlags: age | gender | species
    shape: tuple[float, float, float, float]        # MorphWeightA..D
    parts: list[int]                                # CASP instances
    blends: list[tuple[int, float]]                 # (FACE instance, amount)


def _float(bits: str) -> float:
    return float(np.frombuffer(struct.pack('<I', int(bits, 16)), F)[0])


def parse_outfit(text: str) -> Outfit:
    """`outfit <id> <flags> <a> <b> <c> <d> parts <casp>,... blends <face>=<amount>,...`, floats as hex bits."""
    f = text.split(' ')
    parts = [int(x, 16) for x in f[8].split(',') if x] if len(f) > 8 else []
    blends = []
    for item in (f[10].split(',') if len(f) > 10 else []):
        if item:
            key, amount = item.split('=')
            blends.append((int(key, 16), _float(amount)))
    return Outfit(int(f[1], 16), int(f[2], 16), tuple(_float(x) for x in f[3:7]), parts, blends)


def build(lib: Library, rig: rigmod.Rig, outfit: Outfit) -> np.ndarray:
    """The Sim's additive buffer from its outfit: parts without BONDs and modifiers without BONDs for its age and
    gender add nothing."""
    parts = []
    for casp in outfit.parts:
        bonds = lib.part(casp)
        if any(bonds):
            parts.append((bonds + [None] * 5)[:5])
    slots = slot_deltas(rig, parts, outfit.shape)
    modifiers = [(lib.modifier(face, outfit.age_gender), amount) for face, amount in outfit.blends]
    return buffer(rig, slots, [(bonds, amount) for bonds, amount in modifiers if bonds])
