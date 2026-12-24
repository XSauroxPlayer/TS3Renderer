"""Checks the Jazz state machines of packages (a mod's, or a converter's output) against EA's layout, with no game.

    python tools/jazzcheck.py <package or folder> ... [--out <folder>] [--no-props]

Each machine is read with engine/jazz.py, which reads every chunk to its exact end as the game's own 0x02D5DF13
resources are laid out (every machine of the game, and the 349 of 74 mod packages installed here, 2026-12-17). A
machine it cannot read is reported. One mistake is mended: a Play node's clip pattern written without the zero unit
after its characters (s3py's writer, and TS2to3ConversionTools' before 2026-12-17). EA writes that unit (all 602
even-length patterns of JazzData.package); odd lengths hide its absence in the padding, even ones (`{Clip}`) end the
pattern 4 bytes early. With the Love Tub of TheSims3AspirationSystem the game crashed in its Jazz code
(ACCESS_VIOLATION at 0x007f74e3) when the seat machine played. With --out, a copy of each package with such machines
mended is written there.

Props: a Prop node makes the object its key names (an OBJD/OBJK instance and group) and gives it to an actor of the
machine, the prop the Sim's clip holds. When no package has that object (the mod's own, the installed mods, the
game's products), the game makes nothing and the clip plays with an empty hand. Of the 540 objects that 1314 machines
of the game and the mods installed here make (2026-12-24), five were missing: store and expansion objects not
installed here, and a third-party mod's prop left out of its download. Pass --no-props to skip this (reading
every installed package's index takes about 30 s).
"""
from __future__ import annotations

import argparse
import functools
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from engine import jazz, pkg  # noqa: E402
import clipcheck  # noqa: E402

PLAY = 0x02EEDB5F
OBJD, OBJK = 0x319E4F1D, 0x02DC343F     # the catalog object and the object key: either makes an object


def _mend_play(c: bytes) -> bytes:
    """A Play chunk with its two patterns written again with their zero units (when they have characters)."""
    slots = struct.unpack_from('<I', c, 40)[0]
    suffixes = struct.unpack_from('<I', c, 56 + 16 * slots)[0]
    at = 56 + 16 * slots + 4 + 8 * suffixes + 4 + 16
    out = bytearray(c[:at])
    for _ in range(2):                          # the clip pattern, then the additive clip's
        n = struct.unpack_from('<I', c, at)[0]
        text = c[at + 4:at + 4 + 2 * n]
        written = 4 + 2 * n + (-(4 + 2 * n) % 4)                    # as s3py writes it
        new = struct.pack('<I', n) + text + (b'\0\0' if n else b'')
        out += new + b'\0' * (-len(new) % 4)
        at += written
    return bytes(out + c[at:])


def mend(data: bytes) -> bytes:
    """The machine with every Play chunk's patterns given their zero units; the chunk table follows the new sizes."""
    _version, _public, _external, delayed, count = struct.unpack_from('<5I', data, 0)
    kinds = [struct.unpack_from('<QII', data, 20 + 16 * i)[1] for i in range(count)]
    table_at = 20 + 16 * count + 16 * delayed
    table = [struct.unpack_from('<II', data, table_at + 8 * i) for i in range(count)]
    body_at = min(at for at, _ in table)
    head, body = bytearray(data[:body_at]), bytearray()
    for i, (kind, (at, size)) in enumerate(zip(kinds, table)):
        chunk = data[at:at + size]
        if kind == PLAY:
            chunk = _mend_play(chunk)
        struct.pack_into('<II', head, table_at + 8 * i, body_at + len(body), len(chunk))
        body += chunk + b'\0' * (-len(chunk) % 4)
    return bytes(head + body)


def check(path: str) -> tuple[list[dict], dict[tuple[int, int, int], bytes]]:
    """([{'machine': instance hex, 'problem': text, 'mended': bool}], {key: mended bytes}) of a package's machines
    that engine/jazz.py cannot read."""
    found, mended = [], {}
    for e in pkg.read_index(path):
        if e.type != jazz.STATE_MACHINE:
            continue
        data = pkg.read(e)
        try:
            jazz.read(data)
            continue
        except Exception as ex:
            problem = f'{type(ex).__name__}: {ex}'[:120]
        try:
            now = mend(data)
            jazz.read(now)
        except Exception:
            found.append({'machine': f'{e.instance:016X}', 'problem': problem, 'mended': False})
            continue
        mended[(e.type, e.group, e.instance)] = now
        found.append({'machine': f'{e.instance:016X}', 'problem': 'a clip pattern without its zero unit (s3py '
                      'layout): the chunk ends 4 bytes early', 'mended': True})
    return found, mended


@functools.lru_cache(maxsize=1)
def installed_objects() -> frozenset[int]:
    """Instances of every object (OBJD or OBJK) of the installed mods and of the game's products."""
    found = set()
    for path in pkg.mod_packages() + pkg.game_packages():
        try:
            found.update(e.instance for e in pkg.read_index(path) if e.type in (OBJD, OBJK))
        except (OSError, ValueError):
            continue
    return frozenset(found)


def _actor_names(index: list) -> dict[int, str]:
    """FNV32 hash -> name of the actors the package's clips animate."""
    names = {}
    for e in index:
        if e.type != pkg.CLIP:
            continue
        try:
            data = pkg.read(e)
            at = struct.unpack_from('<I', data, 20)[0]
            name = data[20 + at:data.index(b'\0', 20 + at)].decode('ascii') if at else ''
        except (ValueError, UnicodeDecodeError, struct.error):
            continue
        if name:
            names[pkg.fnv32(name)] = name
    return names


def missing_props(path: str, objects: frozenset[int]) -> list[dict]:
    """[{'machine', 'object', 'actor'}] of a package's Prop nodes whose object is in none of `objects` nor in the
    package itself: the game makes no prop for that actor."""
    index = pkg.read_index(path)
    own = {e.instance for e in index if e.type in (OBJD, OBJK)}
    found, names = [], None
    for e in index:
        if e.type != jazz.STATE_MACHINE:
            continue
        try:
            machine = jazz.read(pkg.read(e))
        except Exception:  # noqa: BLE001 - check() reports a machine it cannot read
            continue
        for c in machine.chunks:
            if c.kind != 'Prop' or not c.prop or not c.prop[2] or c.prop[2] in own or c.prop[2] in objects:
                continue
            names = _actor_names(index) if names is None else names
            actor = c.actor.name if c.actor else 0
            item = {'machine': f'{e.instance:016X}', 'object': f'{c.prop[1]:08X}:{c.prop[2]:016X}',
                    'actor': names.get(actor, f'{actor:08X}')}
            if item not in found:
                found.append(item)
    return found


def lines(item: dict) -> list[str]:
    if 'object' in item:
        why = ('a mod\'s own object: a file of the mod left out, or another mod it needs'
               if item['object'].startswith('00000000') else
               'an object of a game product not installed here (expansion, stuff or store pack)')
        return [f"prop: machine {item['machine']} makes object {item['object']} for actor {item['actor']}, which no "
                f'installed package has, so the clip plays without its prop: {why}']
    return [f"jazz: machine {item['machine']}: {item['problem']}"
            + (' (mended in the fixed copy)' if item['mended'] else ' (not mended: the game may misread it)')]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('paths', nargs='+')
    ap.add_argument('--out')
    ap.add_argument('--no-props', action='store_true')
    a = ap.parse_args(argv[1:])
    machines = bad = 0
    objects = frozenset() if a.no_props else installed_objects()
    for path in clipcheck.packages(a.paths):
        found, mended = check(str(path))
        if not a.no_props:
            found += missing_props(str(path), objects)
        machines += sum(1 for e in pkg.read_index(str(path)) if e.type == jazz.STATE_MACHINE)
        bad += len(found)
        if found:
            print(path.name)
            for item in found:
                print('  ' + lines(item)[0])
        if mended and a.out:
            Path(a.out).mkdir(parents=True, exist_ok=True)
            pkg.copy_package(str(path), str(Path(a.out) / path.name), mended)
    print(f'{machines} machines read, {bad} findings')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
