"""A Sim's meshes: the GEOMs of its outfit parts (CASP, then VPXY, then GEOM), skinned by the bone matrices.

For looking at a pose, not a copy of the game's renderer: no morphs (fat, fit, thin, pregnant), no textures, and
the skin is the plain linear blend of `vertex @ inverse(rest model) @ posed model` over a vertex's four bones.
"""
from __future__ import annotations

import functools
import struct
from dataclasses import dataclass

import numpy as np

from . import bodyshape, pkg
from . import rig as rigmod

GEOM = 0x015A1849
SIM_HAIR = 0x84FD7152       # FNV32 of SimHair
POSITION, NORMAL, UV, BONES, WEIGHTS = 1, 2, 3, 4, 5


def _chunk(data: bytes) -> int:
    """Where the first chunk of an RCOL resource starts."""
    n_ext, n_int = struct.unpack_from('<2I', data, 12)
    return struct.unpack_from('<I', data, 20 + 16 * (n_ext + n_int))[0]


def _table(data: bytes, chunk: int) -> list[tuple[int, int, int]]:
    """The chunk's key table (type, group, instance): an offset counted after its own field, then a size."""
    offset, size = struct.unpack_from('<2I', data, chunk + 8)
    if not size:
        return []
    at = chunk + 12 + offset
    return [struct.unpack_from('<IIQ', data, at + 4 + 16 * k) for k in range(struct.unpack_from('<I', data, at)[0])]


def vpxy_lods(data: bytes) -> dict[int, list[tuple[int, int, int]]]:
    """A VPXY's level-of-detail entries: level, then the (type, group, instance) of its meshes."""
    chunk = _chunk(data)
    keys = _table(data, chunk)
    entries = data[chunk + 16]
    at = chunk + 17
    out: dict[int, list] = {}
    for _ in range(entries):
        kind = data[at]
        at += 1
        if kind == 0:
            level, count = data[at], data[at + 1]
            out[level] = [keys[i] for i in struct.unpack_from(f'<{count}I', data, at + 2)]
            at += 2 + 4 * count
        else:
            at += 4
    return out


def casp_vpxys(data: bytes) -> list[int]:
    """The VPXY instances of a CASP (its geometry by age, usually one)."""
    offset = struct.unpack_from('<I', data, 4)[0]
    refs_at = 8 + offset
    refs = [struct.unpack_from('<QII', data, refs_at + 1 + 16 * k) for k in range(data[refs_at])]
    at = 8
    for _ in range(struct.unpack_from('<I', data, at)[0]):      # presets: u32 length, UTF-16 text, u32
        at += 4 + 2 * struct.unpack_from('<I', data, at + 4)[0] + 4
    at = bodyshape._seven_bit_end(data, at + 4)                 # name
    at += 4 + 1 + 16 + 6 + 4
    return [refs[i][0] for i in data[at + 1:at + 1 + data[at]] if refs[i][2] == bodyshape.VPXY]


@dataclass
class Geom:
    positions: np.ndarray   # (v, 3) in the rig's rest pose
    normals: np.ndarray     # (v, 3)
    faces: np.ndarray       # (f, 3) vertex indices
    bones: np.ndarray       # (v, 4) indices into `hashes`
    weights: np.ndarray     # (v, 4)
    hashes: list[int]       # bone name hashes (FNV32 of the lower-case name)
    shader: int = 0         # its embedded shader's hash (SIM_HAIR: hair, lashes, brows), 0 without one


def read_geom(data: bytes) -> Geom:
    chunk = _chunk(data)
    assert data[chunk:chunk + 4] == b'GEOM', data[chunk:chunk + 4]
    at = chunk + 16
    if struct.unpack_from('<I', data, chunk + 16)[0]:           # embedded shader: its size, then its parameters
        at += 4 + struct.unpack_from('<I', data, at + 4)[0]
    at += 4
    _merge, _sort, nv, nf = struct.unpack_from('<4I', data, at)
    at += 16
    formats = [struct.unpack_from('<IIB', data, at + 9 * k) for k in range(nf)]
    at += 9 * nf
    stride = sum(f[2] for f in formats)
    raw = np.frombuffer(data, np.uint8, nv * stride, at).reshape(nv, stride)
    at += nv * stride
    cols: dict[int, np.ndarray] = {}
    o = 0
    for usage, kind, size in formats:
        col = raw[:, o:o + size].copy()
        o += size
        if usage in cols:
            continue
        if usage == BONES or (usage == WEIGHTS and kind == 2):  # bytes (weights as bytes from 0 to 255)
            cols[usage] = col if usage == BONES else col.astype(np.float32) / 255
        else:
            cols[usage] = col.view('<f4').reshape(nv, size // 4)
    at += 4                                                     # one index group
    width = data[at]
    count = struct.unpack_from('<I', data, at + 1)[0]
    faces = np.frombuffer(data, '<u2' if width == 2 else '<u4', count, at + 5).astype(np.int64).reshape(-1, 3)
    at += 5 + count * width
    _skin, nb = struct.unpack_from('<2I', data, at)
    hashes = list(struct.unpack_from(f'<{nb}I', data, at + 8))
    zeros = np.zeros((nv, 4))
    return Geom(cols[POSITION][:, :3].astype(np.float32), cols.get(NORMAL, zeros)[:, :3].astype(np.float32), faces,
                cols.get(BONES, zeros).astype(np.int64), cols.get(WEIGHTS, zeros).astype(np.float32), hashes,
                struct.unpack_from('<I', data, chunk + 16)[0])


class Library:
    """CASP, VPXY and GEOM resources of the installed game and its mods (a mod's key wins)."""

    def __init__(self, paths: list[str] | None = None) -> None:
        self.lib = pkg.Library(paths if paths is not None else pkg.mod_packages() + pkg.game_packages(),
                               types=(bodyshape.CASP, bodyshape.VPXY, GEOM))

    def part(self, casp: int, lod: int | None = None) -> list[Geom]:
        """The GEOMs of an outfit part at its most detailed level (or `lod`); none for a part without a mesh."""
        data = self.lib.get(bodyshape.CASP, casp)
        if data is None:
            raise KeyError(f'CASP {casp:016X} not installed')
        out = []
        for vpxy in casp_vpxys(data):
            v = self.lib.get(bodyshape.VPXY, vpxy)
            lods = vpxy_lods(v) if v else {}
            if not lods:
                continue
            for t, _g, inst in lods[min(lods) if lod is None or lod not in lods else lod]:
                g = self.lib.get(t, inst) if t == GEOM else None
                if g is not None:
                    out.append(read_geom(g))
        return out


@functools.lru_cache(maxsize=1)
def library() -> Library:
    return Library()


@dataclass
class Mesh:
    """GEOMs bound to a rig: per vertex four rig bones and their weights."""
    positions: np.ndarray   # (v, 3)
    faces: np.ndarray       # (f, 3)
    bones: np.ndarray       # (v, 4) rig bone indices
    weights: np.ndarray     # (v, 4)


def bind(rig: rigmod.Rig, geoms: list[Geom]) -> Mesh:
    """One mesh of all the GEOMs, bones looked up in the rig by hash (bones the rig lacks weigh nothing)."""
    by_hash = {pkg.fnv32(n): i for i, n in enumerate(rig.names)}
    pos, faces, bones, weights = [], [], [], []
    base = 0
    for g in geoms:
        lookup = np.array([by_hash.get(h, -1) for h in g.hashes] or [-1])
        b = lookup[np.clip(g.bones, 0, len(lookup) - 1)]
        w = np.where(b >= 0, g.weights, 0)
        pos.append(g.positions)
        faces.append(g.faces + base)
        bones.append(np.maximum(b, 0))
        weights.append(w)
        base += len(g.positions)
    if not pos:
        return Mesh(np.zeros((0, 3), np.float32), np.zeros((0, 3), np.int64), np.zeros((0, 4), np.int64),
                    np.zeros((0, 4), np.float32))
    return Mesh(np.concatenate(pos), np.concatenate(faces), np.concatenate(bones), np.concatenate(weights))


def skin(mesh: Mesh, rest: np.ndarray, posed: np.ndarray) -> np.ndarray:
    """(v, 3) vertex positions in the object's space: rest and posed are the rig's (n, 4, 4) model matrices."""
    m = np.linalg.inv(rest.astype(np.float64)) @ posed.astype(np.float64)          # (n, 4, 4)
    v = np.concatenate([mesh.positions, np.ones((len(mesh.positions), 1))], axis=1)
    out = np.zeros((len(v), 3))
    for k in range(4):
        out += mesh.weights[:, k:k + 1] * np.einsum('vi,vij->vj', v, m[mesh.bones[:, k]])[:, :3]
    return out
