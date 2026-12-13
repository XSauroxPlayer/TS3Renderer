"""Names of Jazz hashes from the table tools/jazznames.py builds out of the installed game (out/jazznames.tsv): for
printing only, the engine never needs them. Without the table every hash prints as hex."""
from __future__ import annotations

import functools
from pathlib import Path

TABLE = Path(__file__).resolve().parent.parent / 'out' / 'jazznames.tsv'


@functools.lru_cache(maxsize=1)
def table() -> dict[int, str]:
    if not TABLE.exists():
        return {}
    out = {}
    for line in TABLE.read_text(encoding='utf-8').splitlines():
        h, name, _ = line.split('\t')
        out[int(h, 16)] = name
    return out


def name(h: int, wide: bool = False) -> str:
    """The name of a hash, or its hex (16 digits when `wide`, a machine's)."""
    return table().get(h) or (f'{h:016X}' if wide or h > 0xFFFFFFFF else f'{h:08X}')
