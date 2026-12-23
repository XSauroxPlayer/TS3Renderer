"""An object's mesh: OBJK (or VPXY) -> MODL -> its most detailed MLOD -> VRTF, VBUF, IBUF and SKIN, skinned by the
object's bone matrices. For looking at a scene and measuring how close a Sim comes to an object, not a copy of the
game's renderer: no materials, no geometry states, shadow meshes left out.

Formats (s3pi's MLOD, VRTF, VBUF, IBUF, SKIN wrappers; TS4to3ConversionTools/ts3lib/ts3prop.py):
- RCOL: version, public chunk count, unused, external and internal key counts, internal then external keys
  (instance, type, group), then per internal chunk its offset and size. A chunk reference is (kind << 28) | index,
  1-based: kind 0 a public chunk, 1 a private one (after the public ones), 2 and 3 an external resource.
- MODL: bounds, then per level of detail (reference, flags, level id, min and max distance); version 0x102 and
  later add extra bounds and a fade distance before the levels.
- MLOD: per mesh a length, then 12 u32 (name, MATD, VRTF, VBUF, IBUF, flags, stream offset, start vertex,
  start index, min vertex, vertex count, triangle count), its box, SKIN reference and joint hashes, ...
- VRTF: stride and elements (usage, usage index, format, offset); positions as short4 x/w, y/w, z/w (format 7)
  or float3 (2); bone indices ubyte4 (4) into the mesh's joints; weights as a D3DCOLOR (5: bytes B, G, R, A, so
  the first weight is byte 2).
- IBUF: flags 1 delta coded, 2 32-bit indices.
"""
from __future__ import annotations

import functools
import struct
from dataclasses import dataclass

import numpy as np

from . import pkg

OBJK, VPXY, MODL, MLOD, RSLT = 0x02DC343F, 0x736884F1, 0x01661233, 0x01D10F34, 0xD3044521
VRTF, VBUF, IBUF, SKIN = 0x01D0E723, 0x01D0E6FB, 0x01D0E70F, 0x01D0E76B
POSITION, BONES, WEIGHTS = 0, 3, 4
D3DCOLOR = [2, 1, 0, 3]             # byte of each weight in a D3DCOLOR
TYPES = (OBJK, VPXY, MODL, MLOD)


@dataclass
class Rcol:
    pub: int
    internal: list[tuple[int, int, int]]        # (type, group, instance)
    external: list[tuple[int, int, int]]
    chunks: list[bytes]

    def chunk(self, ref: int) -> bytes | tuple[int, int, int] | None:
        """A chunk by reference, or the key of the external resource it names; None for no reference."""
        kind, index = ref >> 28, ref & 0x0FFFFFFF
        if index == 0:
            return None
        if kind == 0:
            return self.chunks[index - 1]
        if kind == 1:
            return self.chunks[self.pub + index - 1]
        return self.external[index - 1]


def read_rcol(data: bytes) -> Rcol:
    _version, pub, _unused, n_ext, n_int = struct.unpack_from('<5I', data, 0)
    keys = []
    at = 20
    for _ in range(n_int + n_ext):
        instance, rtype, group = struct.unpack_from('<QII', data, at)
        keys.append((rtype, group, instance))
        at += 16
    chunks = []
    for k in range(n_int):
        offset, size = struct.unpack_from('<II', data, at + 8 * k)
        chunks.append(data[offset:offset + size])
    return Rcol(pub, keys[:n_int], keys[n_int:], chunks)


@dataclass
class Model:
    """An object's mesh in its rig's rest pose."""
    positions: np.ndarray       # (v, 3)
    faces: np.ndarray           # (f, 3)
    bones: np.ndarray           # (v, 4) bone name hashes (FNV32), 0 for none
    weights: np.ndarray         # (v, 4)


def objk_vpxy(data: bytes) -> tuple[int, int, int] | None:
    """The VPXY an OBJK names (its `modelKey`): the key list is at the end, a u32 count then (type, group,
    instance) each."""
    keys_at = 8 + struct.unpack_from('<I', data, 4)[0]
    count = struct.unpack_from('<I', data, keys_at)[0]
    keys = [struct.unpack_from('<IIQ', data, keys_at + 4 + 16 * k) for k in range(count)]
    return next(((t, g, i) for t, g, i in keys if t == VPXY), None)


def vpxy_keys(data: bytes) -> list[tuple[int, int, int]]:
    """The keys a VPXY chunk lists (its MODL, RIG, RSLT, footprint, ...)."""
    from .mesh import _chunk, _table
    return _table(data, _chunk(data))


def _mlod_meshes(r: Rcol, chunk: bytes, lib: 'Library') -> list[tuple]:
    """(positions, faces, bone hashes, weights) of each mesh of an MLOD chunk that has a vertex format."""
    assert chunk[:4] == b'MLOD', chunk[:4]
    _version, n = struct.unpack_from('<II', chunk, 4)
    at = 12
    out = []
    for _ in range(n):
        size = struct.unpack_from('<I', chunk, at)[0]
        (_name, _matd, vrtf, vbuf, ibuf, _flags, stream, start_vertex, start_index, _min_vertex, n_vertices,
         n_triangles) = struct.unpack_from('<12I', chunk, at + 4)
        skin, n_joints = struct.unpack_from('<II', chunk, at + 4 + 48 + 24)
        joints = list(struct.unpack_from(f'<{n_joints}I', chunk, at + 4 + 48 + 24 + 8))
        at += 4 + size
        fmt = r.chunk(vrtf)
        if not isinstance(fmt, bytes) or fmt[:4] != b'VRTF':
            continue                            # a shadow mesh: its own vertex format, no VRTF
        _tag, _ver, stride, count, ext = struct.unpack_from('<4sIIII', fmt, 0)
        if ext:
            elements = [struct.unpack_from('<4I', fmt, 20 + 16 * k) for k in range(count)]
        else:
            elements = [tuple(fmt[20 + 4 * k:24 + 4 * k]) for k in range(count)]
        vb, ib = r.chunk(vbuf), r.chunk(ibuf)
        raw = np.frombuffer(vb, np.uint8, n_vertices * stride, 16 + stream + start_vertex * stride)
        raw = raw.reshape(n_vertices, stride)
        positions = bones = None
        weights = np.zeros((n_vertices, 4), np.float32)
        for usage, _index, form, offset in elements:
            if usage == POSITION and form == 7:
                p = raw[:, offset:offset + 8].copy().view('<i2').astype(np.float64)
                positions = p[:, :3] / p[:, 3:4]
            elif usage == POSITION and form == 2:
                positions = raw[:, offset:offset + 12].copy().view('<f4').astype(np.float64)
            elif usage == BONES:
                bones = raw[:, offset:offset + 4].astype(np.int64)
            elif usage == WEIGHTS:
                weights = raw[:, offset:offset + 4][:, D3DCOLOR].astype(np.float32) / 255
        if positions is None:
            continue
        flags = struct.unpack_from('<I', ib, 8)[0]
        index = np.frombuffer(ib, '<u4' if flags & 2 else '<u2', offset=16).astype(np.int64)
        if flags & 1:
            index = np.cumsum(index) & (0xFFFFFFFF if flags & 2 else 0xFFFF)
        faces = index[start_index:start_index + 3 * n_triangles].reshape(-1, 3) - start_vertex
        skin_chunk = r.chunk(skin)
        names = joints
        if isinstance(skin_chunk, bytes) and skin_chunk[:4] == b'SKIN':
            k = struct.unpack_from('<I', skin_chunk, 8)[0]
            names = list(struct.unpack_from(f'<{k}I', skin_chunk, 12))
        lookup = np.array(names + [0], np.int64)
        if bones is None:                       # rigid: all on the first joint
            bones = np.zeros((n_vertices, 4), np.int64)
            weights = np.zeros((n_vertices, 4), np.float32)
            weights[:, 0] = 1
        hashes = lookup[np.clip(bones, 0, len(names))]
        out.append((positions.astype(np.float32), faces, np.where(weights > 0, hashes, 0), weights))
    return out


class Library:
    """OBJK, VPXY, MODL and MLOD resources of the given packages, the mods' and the game's (a mod's key wins)."""

    def __init__(self, paths: list[str] | None = None) -> None:
        self.lib = pkg.Library(paths if paths is not None else pkg.mod_packages() + pkg.game_packages(), types=TYPES)

    def get(self, key: tuple[int, int, int]) -> bytes | None:
        """A resource by its whole key (the MLODs of one object share type and instance and differ by group)."""
        for e in self.lib.all.get((key[0], key[2]), []):
            if e.group == key[1]:
                return pkg.read(e)
        return None

    def vpxy(self, instance: int) -> tuple[int, int, int] | None:
        """The VPXY of an object by its OBJK (or OBJD: the same instance) or VPXY instance."""
        objk = self.lib.get(OBJK, instance)
        if objk is not None:
            return objk_vpxy(objk)
        entries = self.lib.all.get((VPXY, instance))
        return (VPXY, entries[0].group, instance) if entries else None

    def keys(self, instance: int) -> list[tuple[int, int, int]]:
        """What the object's VPXY lists: its MODL, RIG, RSLT, ..."""
        key = self.vpxy(instance)
        data = self.get(key) if key else None
        if data is None:
            raise KeyError(f'no OBJK or VPXY {instance:016X}')
        return vpxy_keys(data)

    def rig(self, instance: int) -> int | None:
        return next((i for t, _g, i in self.keys(instance) if t == pkg.RIG), None)

    def model(self, instance: int) -> Model:
        """The object's most detailed level of detail (the lowest level id of its MODL)."""
        modl_key = next((k for k in self.keys(instance) if k[0] == MODL), None)
        data = self.get(modl_key) if modl_key else None
        if data is None:
            raise KeyError(f'object {instance:016X} has no MODL')
        r = read_rcol(data)
        modl = r.chunks[0]
        version, n_levels = struct.unpack_from('<II', modl, 4)
        at = 36
        if version >= 0x102:
            at += 4 + 24 * struct.unpack_from('<I', modl, at)[0] + 8
        levels = sorted((struct.unpack_from('<IIIff', modl, at + 20 * k) for k in range(n_levels)),
                        key=lambda level: level[2])
        found = r.chunk(levels[0][0])
        if isinstance(found, tuple):            # an external MLOD
            mlod_data = self.get(found)
            if mlod_data is None:
                raise KeyError(f'MLOD {found} not found')
            r = read_rcol(mlod_data)
            found = r.chunks[0]
        meshes = _mlod_meshes(r, found, self)
        if not meshes:
            raise KeyError(f'object {instance:016X}: no mesh with a vertex format')
        base = np.cumsum([0] + [len(m[0]) for m in meshes[:-1]])
        return Model(np.concatenate([m[0] for m in meshes]),
                     np.concatenate([m[1] + b for m, b in zip(meshes, base)]),
                     np.concatenate([m[2] for m in meshes]), np.concatenate([m[3] for m in meshes]))


@functools.lru_cache(maxsize=1)
def library() -> Library:
    return Library()


def skin(model: Model, names: list[str], rest: np.ndarray, posed: np.ndarray) -> np.ndarray:
    """(v, 3) vertex positions in the object's space: `names` the rig's bones, rest and posed its (n, 4, 4) model
    matrices (row vectors, as the game keeps them). A vertex on no bone of the rig (a mesh without a skin, all
    on bone 0) moves with the root, as the game draws a rigid mesh with its object: a recording's poses
    (tools/rec2npz.py) carry the object's place in the root."""
    index = {pkg.fnv32(n): i for i, n in enumerate(names)}
    m = np.linalg.inv(rest.astype(np.float64)) @ posed.astype(np.float64)
    bones = np.vectorize(lambda h: index.get(int(h), 0), otypes=[np.int64])(model.bones)
    v = np.concatenate([model.positions, np.ones((len(model.positions), 1))], axis=1)
    weights = model.weights.astype(np.float64)
    total = weights.sum(axis=1, keepdims=True)
    weights = np.where(total > 0, weights / np.where(total > 0, total, 1), np.array([1.0, 0, 0, 0]))
    out = np.zeros((len(v), 3))
    for k in range(4):
        out += weights[:, k:k + 1] * np.einsum('vi,vij->vj', v, m[bones[:, k]])[:, :3]
    return out
