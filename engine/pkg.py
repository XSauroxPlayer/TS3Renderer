"""Game resources by key, read from the installed .package files (DBPF 2.0). Nothing from the game is copied into
the repo. Adapted from TheSimsMedievalGraphics/lib/ts3pkg.py and dbpf1.py (index reader, RefPack decompression).

Lookup order: the base game's DeltaBuild packages override its FullBuild ones, and an expansion's packages come after
the base game's (the game loads them in that order; a key found earlier wins here, which is right as long as no
expansion overrides a base-game animation resource: checked with Library.owners when it matters).
"""
from __future__ import annotations

import functools
import glob
import os
import struct
from collections.abc import Callable
from dataclasses import dataclass

BASE = 'The Sims 3'


def _installed_root() -> str:
    r"""The folder holding "The Sims 3" and its packs: TS3_ROOT, else the parent of the base game's install folder
    from the registry (HKLM\SOFTWARE\WOW6432Node\Sims\The Sims 3, "Install Dir"), else the default EA folder."""
    if os.environ.get('TS3_ROOT'):
        return os.environ['TS3_ROOT']
    try:
        import winreg
        for view in (r'SOFTWARE\WOW6432Node\Sims\The Sims 3', r'SOFTWARE\Sims\The Sims 3'):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, view) as key:
                    return os.path.dirname(os.path.normpath(winreg.QueryValueEx(key, 'Install Dir')[0]))
            except OSError:
                continue
    except ImportError:             # not Windows: set TS3_ROOT
        pass
    return r'C:\Program Files (x86)\Electronic Arts'


GAME_ROOT = _installed_root()
USER_ROOT = os.environ.get('TS3_USER', os.path.join(os.path.expanduser('~'), 'Documents', 'Electronic Arts', BASE))

CLIP = 0x6B20C4F3
RIG = 0x8EAF13DE
TRACK_MASK = 0x033260E3
STATE_MACHINE = 0x02D5DF13


@dataclass(frozen=True)
class Entry:
    path: str
    type: int
    group: int
    instance: int
    offset: int
    size: int
    compressed: bool


def read_index(path: str) -> list[Entry]:
    with open(path, 'rb') as f:
        head = f.read(96)
        if head[:4] != b'DBPF':
            return []
        count = struct.unpack_from('<I', head, 36)[0]
        size = struct.unpack_from('<I', head, 44)[0]
        f.seek(struct.unpack_from('<I', head, 64)[0])
        data = f.read(size)
    flags = struct.unpack_from('<I', data, 0)[0]
    p = 4
    const = {}
    for bit, name in enumerate(('type', 'group', 'ihi')):
        if flags & (1 << bit):
            const[name] = struct.unpack_from('<I', data, p)[0]
            p += 4
    out = []
    for _ in range(count):
        e = {}
        for name in ('type', 'group', 'ihi'):
            if name in const:
                e[name] = const[name]
            else:
                e[name] = struct.unpack_from('<I', data, p)[0]
                p += 4
        ilo, offset, file_size, _mem_size = struct.unpack_from('<IIII', data, p)
        compression = struct.unpack_from('<H', data, p + 16)[0]
        p += 20
        out.append(Entry(path, e['type'], e['group'], (e['ihi'] << 32) | ilo, offset, file_size & 0x7FFFFFFF,
                         compression == 0xFFFF))
    return out


def copy_package(src: str, dst: str, replace: dict[tuple[int, int, int], bytes],
                 keep: Callable[[tuple[int, int, int]], bool] | None = None) -> None:
    """A copy of a package with the resources of `replace` ({(type, group, instance): data}) in place of its own,
    written uncompressed; every other resource is copied as it is stored (compressed or not). With `keep`, only the
    resources whose (type, group, instance) it accepts (a mod's clips alone, for a test)."""
    with open(src, 'rb') as f:
        whole = f.read()
    count, size, at = (struct.unpack_from('<I', whole, o)[0] for o in (36, 44, 64))
    index = whole[at:at + size]
    flags = struct.unpack_from('<I', index, 0)[0]
    p = 4
    const = {}
    for bit, name in enumerate(('type', 'group', 'ihi')):
        if flags & (1 << bit):
            const[name] = struct.unpack_from('<I', index, p)[0]
            p += 4
    body, rows = bytearray(b'\0' * 96), []
    for _ in range(count):
        e = {}
        for name in ('type', 'group', 'ihi'):
            e[name] = const[name] if name in const else struct.unpack_from('<I', index, p)[0]
            p += 0 if name in const else 4
        ilo, offset, file_size, mem_size = struct.unpack_from('<IIII', index, p)
        compression, committed = struct.unpack_from('<HH', index, p + 16)
        p += 20
        key = (e['type'], e['group'], (e['ihi'] << 32) | ilo)
        if keep is not None and not keep(key):
            continue
        if key in replace:
            raw = replace[key]
            mem_size, compression = len(raw), 0
        else:
            raw = whole[offset:offset + (file_size & 0x7FFFFFFF)]
        rows.append(struct.pack('<IIIIIIIHH', e['type'], e['group'], e['ihi'], ilo, len(body),
                                len(raw) | 0x80000000, mem_size, compression, committed))
        body += raw
    index_at = len(body)
    body += struct.pack('<I', 0) + b''.join(rows)
    head = bytearray(96)
    head[0:4] = b'DBPF'
    struct.pack_into('<II', head, 4, 2, 0)
    struct.pack_into('<I', head, 36, len(rows))
    struct.pack_into('<I', head, 44, len(body) - index_at)
    struct.pack_into('<I', head, 60, 3)
    struct.pack_into('<I', head, 64, index_at)
    body[0:96] = head
    with open(dst, 'wb') as f:
        f.write(body)


def refpack(data: bytes) -> bytes:
    """RefPack (QFS) decompression; TS3 streams start with the 0x10FB header, no size prefix."""
    pos = 0
    if data[0] & 0x80:   # 4-byte sizes
        size = int.from_bytes(data[2:6], 'big')
        pos = 6
    else:
        size = int.from_bytes(data[2:5], 'big')
        pos = 5
    out = bytearray()
    n = len(data)
    while pos < n:
        c0 = data[pos]
        if c0 < 0x80:
            c1 = data[pos + 1]
            pos += 2
            plain, copy, off = c0 & 3, ((c0 & 0x1C) >> 2) + 3, ((c0 & 0x60) << 3) + c1 + 1
        elif c0 < 0xC0:
            c1, c2 = data[pos + 1], data[pos + 2]
            pos += 3
            plain, copy, off = (c1 >> 6) & 3, (c0 & 0x3F) + 4, ((c1 & 0x3F) << 8) + c2 + 1
        elif c0 < 0xE0:
            c1, c2, c3 = data[pos + 1], data[pos + 2], data[pos + 3]
            pos += 4
            plain, copy, off = c0 & 3, ((c0 & 0x0C) << 6) + c3 + 5, ((c0 & 0x10) << 12) + (c1 << 8) + c2 + 1
        elif c0 < 0xFC:
            plain, copy, off = ((c0 & 0x1F) << 2) + 4, 0, 0
            pos += 1
        else:
            plain, copy, off = c0 & 3, 0, 0
            pos += 1
        out += data[pos:pos + plain]
        pos += plain
        for _ in range(copy):
            out.append(out[-off])
        if c0 >= 0xFC:
            break
    return bytes(out[:size])


def read(entry: Entry) -> bytes:
    with open(entry.path, 'rb') as f:
        f.seek(entry.offset)
        raw = f.read(entry.size)
    return refpack(raw) if entry.compressed else raw


def game_packages(root: str = GAME_ROOT) -> list[str]:
    """Base game Delta, base game Full, then every other installed product's packages."""
    base = os.path.join(root, BASE, 'GameData', 'Shared', 'Packages')
    out = sorted(glob.glob(os.path.join(base, 'DeltaBuild*.package'))) + sorted(
        glob.glob(os.path.join(base, 'FullBuild*.package')))
    for product in sorted(glob.glob(os.path.join(root, BASE + ' *'))):
        packages = os.path.join(product, 'GameData', 'Shared', 'Packages')
        out += sorted(glob.glob(os.path.join(packages, 'DeltaBuild*.package'))) + sorted(
            glob.glob(os.path.join(packages, 'FullBuild*.package')))
    return out


class Library:
    """Resources of type `types` from a list of packages; the first package holding a key wins."""

    def __init__(self, packages: list[str], types: tuple[int, ...] = (CLIP, RIG)):
        self.by_key: dict[tuple[int, int], Entry] = {}
        self.all: dict[tuple[int, int], list[Entry]] = {}
        for path in packages:
            for e in read_index(path):
                if e.type in types:
                    self.all.setdefault((e.type, e.instance), []).append(e)
                    self.by_key.setdefault((e.type, e.instance), e)

    def get(self, rtype: int, instance: int) -> bytes | None:
        e = self.by_key.get((rtype, instance))
        return read(e) if e else None

    def owners(self, rtype: int, instance: int) -> list[str]:
        return [e.path for e in self.all.get((rtype, instance), [])]


# Packages read before the Mods folder: a mod's build not installed yet (`use`, or TS3_PACKAGES, paths separated by
# os.pathsep). A package that is also installed is read once, from here.
EXTRA: list[str] = [p for p in os.environ.get('TS3_PACKAGES', '').split(os.pathsep) if p]


def use(paths: list[str]) -> None:
    """Reads these packages first from now on, before the Mods folder: call it before the first resource is read."""
    EXTRA[:0] = [os.path.abspath(p) for p in paths if os.path.abspath(p) not in EXTRA]
    game.cache_clear()
    jazz.cache_clear()


def mod_packages(user: str = USER_ROOT) -> list[str]:
    """The packages given to `use`, then the player's own (Mods folder, overrides first): the game loads them
    before its own, so a clip a mod overrides is the one the game plays. An installed package with the same file
    name as one given to `use` is left out (the build under test stands in for it)."""
    mods = os.path.join(user, 'Mods')
    found = sorted(glob.glob(os.path.join(mods, '**', '*.package'), recursive=True))
    first = os.path.join(mods, 'Overrides') + os.sep
    given = {os.path.basename(p).lower() for p in EXTRA}
    found = [p for p in found if os.path.basename(p).lower() not in given]
    return list(EXTRA) + [p for p in found if p.startswith(first)] + [p for p in found if not p.startswith(first)]


@functools.lru_cache(maxsize=1)
def game() -> Library:
    return Library(mod_packages() + game_packages())


def jazz_packages(root: str = GAME_ROOT) -> list[str]:
    """The mods' packages (their own state machines, such as a converted object's copy of solo_generic), then
    JazzData.package of the base game and of every other installed product: where the game's machines and track
    masks are."""
    return mod_packages() + [os.path.join(root, BASE, 'Game', 'Bin', 'Jazz', 'JazzData.package')] + sorted(
        glob.glob(os.path.join(root, BASE + ' *', 'Game', 'Bin', 'Jazz', 'JazzData.package')))


@functools.lru_cache(maxsize=1)
def jazz() -> Library:
    return Library(jazz_packages(), (TRACK_MASK, STATE_MACHINE))


def fnv64(name: str) -> int:
    h = 0xCBF29CE484222325
    for c in name.lower().encode('ascii'):
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
        h ^= c
    return h


def fnv32(name: str) -> int:
    h = 0x811C9DC5
    for c in name.lower().encode('ascii'):
        h = (h * 0x01000193) & 0xFFFFFFFF
        h ^= c
    return h


def clip_instance(name: str) -> int:
    """Instance of an adult or object clip: FNV64 of the name with the top bit cleared (age variants differ, see
    SimsModdingKnowledge topics/clip-format.md)."""
    return fnv64(name) & 0x7FFFFFFFFFFFFFFF
