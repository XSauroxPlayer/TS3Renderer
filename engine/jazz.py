"""Jazz state machines (S_SM 0x02D5DF13): the resource read into states and decision graphs.

A machine is a set of chunks that point at each other: the machine, its actors and parameters, its states, and for
each state a decision graph whose nodes choose and play clips. Every chunk is read to its exact end, so a layout that
does not hold fails instead of giving wrong data. Names are stored as FNV-1 32 hashes of the lower-case name
(pkg.fnv32). The layouts are the public ones (Sims 3 wiki, s3pi), checked here on every machine of the game."""
from __future__ import annotations

import re
import struct
from types import SimpleNamespace

from . import pkg

STATE_MACHINE = 0x02D5DF13
KINDS = {0x02D5DF13: 'S_SM', 0x02EEDAFE: 'S_St', 0x02EEDB18: 'S_DG', 0x02EEDB2F: 'S_AD', 0x02EEDB46: 'S_PD',
         0x02EEDB5F: 'Play', 0x02EEDB70: 'Rand', 0x02EEDB92: 'SoPn', 0x02EEDBA5: 'SoDn', 0x02EEEBDC: 'SNSN',
         0x02EEEBDD: 'Prop', 0x02EEEBDE: 'AcOp', 0x0344D438: 'Stop'}
# State flags.
PUBLIC, ENTRY, EXIT, LOOP, ONE_SHOT, ONE_SHOT_HOLD, SYNCHRONIZED, JOIN, EXPLICIT = (1 << i for i in range(9))
END = 0xDEADBEEF        # closes the lists of a chunk
# Play flags the request reads (FUN_007f8dc0).
AT_END, LOOPS, OWN_PRIORITY, INTERRUPTIBLE, BLEND_OUT, HOLD_POSE = 1, 2, 4, 0x80, 0x100, 0x8000
FLAGS_IN_NODE = 0x104   # Play version from which LOOPS is the node's and not the clip's
SET_MIRROR = 1          # actor operation: the actor's clips are mirrored while the operand is not 0
PATTERN = 0x02D5DF12    # low word of the clip instance of a Play node whose clip its pattern names
BOTH_AGES = 0x800       # Play flag: the clip's variant follows the ages of both x and y (FUN_007f5b30, not modelled)

# Age variants of a clip (FUN_007f5b30, FUN_00579b50): the machine parameters x:Age, x:Species, y:Age, y:Species hold
# FNV32 hashes; an age's mask goes into the instance's top byte (the node's actor) and second byte, and any mask sets
# the top bit (FUN_00579bd0, the masks of SimsModdingKnowledge sources/simswiki/0x6b20c4f3.md).
X_AGE, X_SPECIES, Y_AGE, Y_SPECIES = 0x1DC85DFC, 0xC141335B, 0x7C3E1811, 0x22E379C2
ACTOR_Y = 0x050C5D66
ADULT, CHILD = 0xA4135FF7, 0xFFF75A95
AGE_MASKS = {ADULT: 0, 0x5BF9CDE9: 1, 0x9F4202B7: 2, CHILD: 3, 0xC62C1B35: 4, 0x9994B2AE: 5, 0x3A256B2B: 6,
             0x260A22B4: 8, 0x435695E1: 9, 0x126D9995: 0xA, 0x2410DB06: 0xD, 0x76ECBD50: 0xE, 0x17E230A1: 0x10,
             0x85B7E893: 0x11, 0x940E366E: 0x12, 0xCBAFD7FD: 0x13}
# FUN_007f5a90: a pet's age is its species' (young one, grown one); others are as they are.
_SPECIES_AGES = {0x20953C2D: (0x435695E1, 0x260A22B4), 0x94BF68A1: (0x435695E1, 0x126D9995),
                 0x3A97A3BB: (0x76ECBD50, 0x2410DB06), 0xE5C44E60: (0x85B7E893, 0x17E230A1),
                 0x75D5B2B9: (0x940E366E, 0x940E366E), 0x06F93328: (0xCBAFD7FD, 0xCBAFD7FD)}


class _Stream:
    def __init__(self, data: bytes):
        self.data, self.at = data, 0

    def take(self, fmt: str):
        values = struct.unpack_from('<' + fmt, self.data, self.at)
        self.at += struct.calcsize('<' + fmt)
        return values[0] if len(values) == 1 else values

    def u32(self) -> int:
        return self.take('I')

    def f32(self) -> float:
        return self.take('f')

    def key(self) -> tuple[int, int, int]:
        """(type, group, instance); stored as instance, type, group."""
        instance, kind, group = self.take('QII')
        return kind, group, instance

    def expect(self, *values: int) -> None:
        for value in values:
            got = self.u32()
            if got != value:
                raise ValueError(f'{got:#x} at {self.at - 4:#x}, not {value:#x}')

    def tag(self, text: bytes) -> None:
        if self.data[self.at:self.at + len(text)] != text:
            raise ValueError(f'{self.data[self.at:self.at + len(text)]!r} at {self.at:#x}, not {text!r}')
        self.at += len(text)

    def refs(self) -> list[int]:
        return [self.u32() for _ in range(self.u32())]

    def text(self) -> str:
        """Count of UTF-16 units, the units, a zero unit when there are any, padding to four bytes."""
        n = self.u32()
        s = self.data[self.at:self.at + 2 * n].decode('utf-16-le')
        self.at = (self.at + 2 * n + (2 if n else 0) + 3) & ~3
        return s


def _next(s: _Stream, c: SimpleNamespace) -> None:
    c.next = s.refs()
    s.tag(b'/DGN')


def _animation(s: _Stream, c: SimpleNamespace) -> None:
    """What Play and Stop share: how the clip enters the actor's tree."""
    c.flags, c.priority = s.u32(), s.u32()
    s.expect(0)
    c.blend_in, c.blend_out = s.f32(), s.f32()
    s.expect(0)
    c.speed, c.actor, c.timing_priority = s.f32(), s.u32(), s.u32()
    s.expect(0x10, 0, 0, 0, 0, 0, END)
    _next(s, c)


def _chunk(kind: str, data: bytes) -> SimpleNamespace:
    s = _Stream(data)
    c = SimpleNamespace(kind=kind)
    s.tag(kind.encode())
    c.version = s.u32()
    if kind == 'S_SM':
        c.name, c.actors, c.parameters, c.states = s.u32(), s.refs(), s.refs(), s.refs()
        c.namespaces = [s.take('III') for _ in range(s.u32())]
        s.expect(END)
        c.flags, c.priority, c.awareness = s.u32(), s.take('i'), s.take('i')
        s.expect(0, 0, 0, 0)
    elif kind == 'S_St':
        c.name, c.flags, c.graph, c.transitions, c.awareness = s.u32(), s.u32(), s.u32(), s.refs(), s.u32()
    elif kind == 'S_DG':
        s.expect(0)
        c.children, c.parents = s.refs(), s.refs()
        s.expect(END)
    elif kind == 'S_AD':
        c.name = s.u32()
        s.expect(0)
    elif kind == 'S_PD':
        c.name, c.default = s.u32(), s.u32()
    elif kind == 'Play':
        c.clip, c.mask = s.key(), s.key()
        n = s.u32()
        s.expect(0, 0, 0)
        c.slots = [s.take('IIII') for _ in range(n)]           # chain, slot, actor hash, slot hash
        c.suffixes = [s.take('II') for _ in range(s.u32())]    # actor hash, parameter hash
        s.expect(END)
        c.additive = s.key()
        c.pattern, c.additive_pattern = s.text(), s.text()
        s.expect(END)
        _animation(s, c)
    elif kind == 'Stop':
        _animation(s, c)
    elif kind == 'Rand':
        c.outcomes = [(s.f32(), s.refs()) for _ in range(s.u32())]
        s.expect(END)
        c.flags = s.u32()
        s.tag(b'/DGN')
    elif kind in ('SoPn', 'SoDn'):
        if kind == 'SoPn':
            c.parameter = s.u32()
        c.cases = [(s.u32(), s.refs()) for _ in range(s.u32())]   # value hash (SoDn: state), where to go
        s.expect(END)
        s.tag(b'/DGN')
    elif kind == 'SNSN':
        c.state = s.u32()
        s.tag(b'/DGN')
    elif kind == 'Prop':
        c.actor, c.parameter, c.prop = s.u32(), s.u32(), s.key()
        s.expect(0, 0, 0, 0)
        _next(s, c)
    elif kind == 'AcOp':
        c.target, c.operation, c.operand = s.u32(), s.u32(), s.u32()
        s.expect(0, 0, 0)
        _next(s, c)
    if s.at != len(data):
        raise ValueError(f'{kind}: {s.at} of {len(data)} bytes read')
    return c


def clip_key(play: SimpleNamespace, strings: dict[int, str]) -> tuple | None:
    """The clip a Play node asks for (FUN_007f83c0), with the machine's string parameters by name hash. A node whose
    clip instance ends in PATTERN names its clip by its pattern, every `{Name}` (a trailing `?` makes it optional)
    replaced by the string parameter Name (FUN_00800d20). None when that leaves no name. Not here: the search among
    the age variants of a clip, which an adult's clip does not need."""
    if play.clip[2] & 0xFFFFFFFF != PATTERN:
        return play.clip
    name = re.sub(r'\{([^{}]*)\}', lambda m: strings.get(pkg.fnv32(m.group(1).rstrip('?')), ''), play.pattern)
    return (pkg.CLIP, 0, pkg.clip_instance(name)) if name else None


def age_mask(age: int | None, species: int | None) -> int:
    """FUN_007f5a90 then FUN_00579b50: an unknown age has no mask."""
    young, grown = _SPECIES_AGES.get(species, (None, None))
    if young is not None:
        age = young if age == CHILD else grown
    return AGE_MASKS.get(age, 0)


def age_variant(key: tuple, mask: int) -> tuple:
    """The instance of a one-actor clip's variant for an age mask (FUN_00579b90, FUN_00579bd0)."""
    return (key[0], key[1], key[2] ^ mask << 56 | 1 << 63) if mask else key


def age_variants(play: SimpleNamespace, key: tuple, params: dict[int, int]) -> list[tuple]:
    """The clips FUN_007f83c0 tries in turn until the game has one (FUN_007f5b30): the variant for the age of the
    node's actor (y for actor 050C5D66, x otherwise), then the adult clip. Seen in `20261204-102424_hug`: the elder
    Samuel plays e_idle_neutral_loop_3, and a_soc_idle_neutral_handSwinging_x, which has no elder variant. Not here:
    a clip of both actors' ages (BOTH_AGES), a pet's further tries, the second round in another group."""
    if play.flags & BOTH_AGES:
        return [key]
    y = play.actor is not None and play.actor.name == ACTOR_Y
    age, species = (params.get(Y_AGE), params.get(Y_SPECIES)) if y else (params.get(X_AGE), params.get(X_SPECIES))
    tries = [age_variant(key, age_mask(age, species)), key]
    return tries[1:] if tries[0] == key else tries


def request(play: SimpleNamespace, mirrored: bool = False, priority: int = 10000, sim: bool = True,
            holds: bool = False) -> SimpleNamespace:
    """What a Play node asks of its actor's animation tracks (FUN_007f8dc0), as engine/sequence.py takes it.
    `mirrored` is the actor's state (SET_MIRROR), `priority` the machine's, `sim` whether the actor is a Sim: on a
    Sim's main track every clip holds its last pose, and so does every clip of a machine with flag 8 (`holds`, the
    carry machine). Blend times of 0 count as not given, and the time out is read
    only with BLEND_OUT. Not here: the play mode, which also depends on what the actor is playing."""
    if play.version < FLAGS_IN_NODE:
        raise NotImplementedError('a Play node that takes its loop flag from the clip')
    f = play.flags
    track = play.priority if f & OWN_PRIORITY else priority
    return SimpleNamespace(
        priority=track, clip=play.clip, mask=play.mask if play.mask[2] else None, mirrored=mirrored,
        blend_in=play.blend_in or -1.0, blend_out=(play.blend_out or -1.0) if f & BLEND_OUT else -1.0,
        loops=0 if f & LOOPS else 1, interruptible=bool(f & INTERRUPTIBLE),
        hold=holds or bool(f & HOLD_POSE) or (sim and track == 10000))


# Fields that hold references to other chunks, and how they are nested.
_ONE = {'S_St': ('graph',), 'SNSN': ('state',), 'SoPn': ('parameter',), 'Prop': ('actor', 'parameter'),
        'Play': ('actor',), 'Stop': ('actor',), 'AcOp': ('target',)}
_MANY = {'S_SM': ('actors', 'parameters', 'states'), 'S_St': ('transitions',), 'S_DG': ('children', 'parents')}


def read(data: bytes) -> SimpleNamespace:
    """The machine chunk, with every reference replaced by the chunk it points at (None for the null one, a
    (type, group, instance) key for a resource outside the file). `chunks` holds all of them in file order."""
    s = _Stream(data)
    _version, n_public, n_external, n_delayed, n_chunks = s.take('IIIII')
    if n_external:
        raise ValueError('references to other resources in the header')
    kinds = [s.key()[0] for _ in range(n_chunks)]
    outside = [s.key() for _ in range(n_delayed)]
    chunks = []
    for kind in kinds:
        at, size = s.take('II')
        if kind not in KINDS:
            raise ValueError(f'chunk type {kind:08X}')
        chunks.append(_chunk(KINDS[kind], data[at:at + size]))

    def resolve(ref: int):
        where, i = ref >> 28, (ref & 0x0FFFFFFF) - 1
        if i < 0:
            return None
        if where == 3:
            return outside[i]
        if where in (0, 1):
            return chunks[i + (n_public if where else 0)]
        raise ValueError(f'reference {ref:08X}')

    for c in chunks:
        for name in _ONE.get(c.kind, ()):
            setattr(c, name, resolve(getattr(c, name)))
        for name in _MANY.get(c.kind, ()):
            setattr(c, name, [resolve(r) for r in getattr(c, name)])
        if hasattr(c, 'next'):
            c.next = [resolve(r) for r in c.next]
        if c.kind == 'Rand':
            c.outcomes = [(weight, [resolve(r) for r in refs]) for weight, refs in c.outcomes]
        if c.kind in ('SoPn', 'SoDn'):
            c.cases = [(value, [resolve(r) for r in refs]) for value, refs in c.cases]
    machines = [c for c in chunks if c.kind == 'S_SM']
    if len(machines) != 1:
        raise ValueError(f'{len(machines)} machines in one resource')
    machines[0].chunks = chunks
    return machines[0]
