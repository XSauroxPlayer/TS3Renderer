"""Names for the hashes of the Jazz state machines: states, actors, parameters and their values, machines. The game
keeps only FNV hashes; the names are found among the strings of its script assemblies (the S3SA resources of the
installed game's Game/Bin packages, which s3pi's ScriptResource layout and cipher open), and among the words of the
machines' own clip patterns. Nothing of the game goes into the repo: the table is written to out/jazznames.tsv.

    python tools/jazznames.py [out.tsv]

A line is `hash<TAB>name<TAB>what`: 8 hex digits for a 32-bit hash (FNV32 of the lower-case name), 16 for a machine
(FNV64). Parameters of an actor are named `x:Age`, `y:Age`... A hash two names share keeps the first found.
`engine.names.name(hash)` reads the table back.
"""
from __future__ import annotations

import glob
import os
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine import jazz, pkg  # noqa: E402

S3SA = 0x073FAA07
OUT = Path(__file__).resolve().parent.parent / 'out' / 'jazznames.tsv'
ACTORS = ('x', 'y', 'z', 'w')


def decrypt(data: bytes) -> bytes | None:
    """The assembly of an S3SA resource: u8 version, u32 length + UTF-16 game version, u32, 64-byte checksum, u16
    block count, 8 bytes per block, then the 512-byte blocks the table does not mark as empty, each byte XORed with
    the table byte a running seed picks. None for a layout this does not know."""
    at = 1
    n = struct.unpack_from('<I', data, at)[0]
    at += 4 + 2 * n + 4 + 64
    if at + 2 > len(data):
        return None
    count = struct.unpack_from('<H', data, at)[0]
    table = data[at + 2:at + 2 + 8 * count]
    body = data[at + 2 + 8 * count:]
    if not table:
        return None
    seed = sum(struct.unpack_from(f'<{count}Q', table)) & 0xFFFFFFFFFFFFFFFF
    seed &= len(table) - 1
    out, r = bytearray(), 0
    for i in range(0, len(table), 8):
        block = bytearray(512)
        if not table[i] & 1:
            block[:] = body[r:r + 512]
            r += 512
            for j in range(512):
                v = block[j]
                block[j] ^= table[seed]
                seed = (seed + v) % len(table)
        out += block
    return bytes(out) if out[:2] == b'MZ' else None


def heap_strings(assembly: bytes) -> set[str]:
    """The #Strings (identifiers) and #US (string literals) heaps of a .NET assembly."""
    words: set[str] = set()
    i = assembly.find(b'BSJB')
    if i < 0:
        return words
    at = i + 16 + struct.unpack_from('<I', assembly, i + 12)[0] + 2     # metadata root: version text, flags
    streams = struct.unpack_from('<H', assembly, at)[0]
    at += 2
    for _ in range(streams):
        off, size = struct.unpack_from('<II', assembly, at)
        end = assembly.index(b'\0', at + 8)
        name = assembly[at + 8:end].decode('ascii')
        at = (end + 4) & ~3                                 # the name is padded to 4 bytes
        heap = assembly[i + off:i + off + size]
        if name == '#Strings':
            words.update(s.decode('utf-8', 'replace') for s in heap.split(b'\0') if s)
        elif name == '#US':
            p = 1
            while p < len(heap):
                b = heap[p]
                if not b & 0x80:
                    n, p = b, p + 1
                elif b & 0xC0 == 0x80:
                    n, p = (b & 0x3F) << 8 | heap[p + 1], p + 2
                else:
                    n, p = (b & 0x1F) << 24 | heap[p + 1] << 16 | heap[p + 2] << 8 | heap[p + 3], p + 4
                if n > 1:
                    words.add(heap[p:p + n - 1].decode('utf-16-le', 'replace'))
                p += n
    return words


def script_words(root: str = pkg.GAME_ROOT) -> set[str]:
    """The strings of every script assembly of the installed products (a pack may carry its own build of an
    assembly under the same instance)."""
    words: set[str] = set()
    seen: set[bytes] = set()
    for path in sorted(glob.glob(os.path.join(root, pkg.BASE + '*', 'Game', 'Bin', '*.package'))):
        for e in pkg.read_index(path):
            if e.type == S3SA:
                data = pkg.read(e)
                if data not in seen:
                    seen.add(data)
                    assembly = decrypt(data)
                    if assembly is not None:
                        words |= heap_strings(assembly)
    return words


def machine_hashes() -> tuple[dict[int, str], set[int]]:
    """Every 32-bit name hash the machines use, with what it names, and the machines' instances; the words of the
    clip patterns are added to the candidates by the caller."""
    what: dict[int, str] = {}
    machines: set[int] = set()
    lib = pkg.jazz()
    for (rtype, instance), entry in lib.by_key.items():
        if rtype != pkg.STATE_MACHINE:
            continue
        machines.add(instance)
        m = jazz.read(pkg.read(entry))
        what.setdefault(m.name, 'machine')
        for c in m.chunks:
            if c.kind == 'S_St':
                what.setdefault(c.name, 'state')
            elif c.kind == 'S_AD':
                what.setdefault(c.name, 'actor')
            elif c.kind == 'S_PD':
                what.setdefault(c.name, 'parameter')
                what.setdefault(c.default, 'value')
            elif c.kind == 'SoPn':           # its parameter is an S_PD chunk, named above
                for value, _ in c.cases:
                    what.setdefault(value, 'value')
            elif c.kind == 'Play':
                for _, _, actor, slot in c.slots:
                    what.setdefault(actor, 'actor')
                    what.setdefault(slot, 'slot')
                for actor, parameter in c.suffixes:
                    what.setdefault(actor, 'actor')
                    what.setdefault(parameter, 'parameter')
    what.pop(0, None)
    return what, machines


def pattern_words() -> set[str]:
    """The `{Name}` parameters and the plain words of every Play node's clip pattern."""
    words: set[str] = set()
    lib = pkg.jazz()
    for (rtype, _), entry in lib.by_key.items():
        if rtype == pkg.STATE_MACHINE:
            for c in jazz.read(pkg.read(entry)).chunks:
                if c.kind == 'Play':
                    for text in (c.pattern, c.additive_pattern):
                        words.update(re.findall(r'[A-Za-z0-9_:]+', text or ''))
    return words


def candidates(words: set[str]) -> set[str]:
    """The words as they are, their identifier parts, and each with an actor prefix."""
    out: set[str] = set()
    for w in words:
        w = w.strip()
        if not w or len(w) > 80 or not w.isascii():
            continue
        out.add(w)
        out.update(re.findall(r'[A-Za-z0-9_]+', w))
    out |= {f'{a}:{w}' for w in list(out) for a in ACTORS if ':' not in w}
    return out


def build() -> list[tuple[str, str, str]]:
    what, machines = machine_hashes()
    words = candidates(script_words() | pattern_words())
    rows, named = [], set()
    for w in sorted(words):
        h = pkg.fnv32(w)
        if h in what and h not in named:
            named.add(h)
            rows.append((f'{h:08X}', w, what[h]))
        h = pkg.fnv64(w)
        if h in machines and h not in named:
            named.add(h)
            rows.append((f'{h:016X}', w, 'machine'))
    return sorted(rows)


def main(argv: list[str]) -> int:
    out = Path(argv[1]) if len(argv) > 1 else OUT
    rows = build()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(''.join('\t'.join(r) + '\n' for r in rows), encoding='utf-8')
    what, machines = machine_hashes()
    named = {int(r[0], 16) for r in rows}
    for kind in ('state', 'parameter', 'value', 'actor', 'slot', 'machine'):
        total = [h for h, k in what.items() if k == kind] if kind != 'machine' else list(machines)
        print(f'{kind}: {sum(h in named for h in total)} of {len(total)} named')
    print(f'{len(rows)} names in {out}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
