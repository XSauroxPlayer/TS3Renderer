"""engine/jazz.py on a machine built here: one actor, one state, one Play node."""
import struct

import pytest

from engine import jazz, pkg

END = 0xDEADBEEF
PRIVATE = 0x10000000


def u32(*values: int) -> bytes:
    return struct.pack(f'<{len(values)}I', *values)


def key(kind: int, instance: int) -> bytes:
    return struct.pack('<QII', instance, kind, 0)


def machine(play_tail: bytes = b'') -> bytes:
    name = 'a_x'.encode('utf-16-le')
    play = (b'Play' + u32(0x105) + key(0x6B20C4F3, 0x1234) + key(0, 0) + u32(1, 0, 0, 0) + u32(2, 3, 0xAA, 0xBB)
            + u32(1, 0xAA, 0xCC, END) + key(0, 0) + u32(3) + name + b'\0\0' + u32(0) + u32(END)
            + u32(0x83, 10000, 0) + struct.pack('<ff', 0.4, 0.0) + u32(0) + struct.pack('<f', 1.0)
            + u32(PRIVATE | 1, 10000, 0x10, 0, 0, 0, 0, 0, END) + u32(0) + b'/DGN' + play_tail)
    chunks = [(0x02D5DF13, b'S_SM' + u32(0x202, 0x111, 1, PRIVATE | 1, 0, 1, PRIVATE | 2, 0, END, 1)
               + struct.pack('<ii', 10000, 4) + u32(0, 0, 0, 0)),
              (0x02EEDB2F, b'S_AD' + u32(0x100, 0xAA, 0)),
              (0x02EEDAFE, b'S_St' + u32(0x101, 0x222, jazz.PUBLIC | jazz.LOOP, PRIVATE | 3, 0, 6)),
              (0x02EEDB18, b'S_DG' + u32(0x101, 0, 1, PRIVATE | 4, 0, END)),
              (0x02EEDB5F, play)]
    head = u32(3, 1, 0, 0, len(chunks)) + b''.join(key(kind, 0) for kind, _ in chunks)
    at = len(head) + 8 * len(chunks)
    body = b''
    for _, data in chunks:
        head += u32(at + len(body), len(data))
        body += data
    return head + body


def test_machine():
    m = jazz.read(machine())
    assert (m.name, m.priority, m.awareness) == (0x111, 10000, 4)
    actor, = m.actors
    state, = m.states
    assert actor.name == 0xAA and state.name == 0x222 and state.flags == jazz.PUBLIC | jazz.LOOP
    play, = state.graph.children
    assert play.clip == (0x6B20C4F3, 0, 0x1234) and play.actor is actor and play.pattern == 'a_x'
    assert play.slots == [(2, 3, 0xAA, 0xBB)] and play.suffixes == [(0xAA, 0xCC)]
    assert (play.flags, play.priority, play.blend_in, play.speed) == (0x83, 10000, pytest.approx(0.4), 1.0)
    assert play.next == []


def test_unread_bytes_fail():
    with pytest.raises(ValueError):
        jazz.read(machine(b'\0\0\0\0'))


def test_request_of_a_play_node():
    play, = jazz.read(machine()).states[0].graph.children       # flags 0x83: at end, loops, interruptible
    r = jazz.request(play, mirrored=True)
    assert (r.priority, r.clip, r.mask, r.mirrored) == (10000, play.clip, None, True)
    assert (r.loops, r.interruptible, r.hold) == (0, True, True)
    assert r.blend_in == play.blend_in and r.blend_out == -1.0  # the time out needs its flag
    play.flags, play.priority, play.blend_in, play.blend_out = jazz.OWN_PRIORITY | jazz.BLEND_OUT, 17500, 0.0, 0.5
    r = jazz.request(play)
    assert (r.priority, r.blend_in, r.blend_out, r.loops, r.interruptible, r.hold) == (17500, -1.0, 0.5, 1, False, False)
    assert jazz.request(play, sim=False).hold is False
    play.version = 0x103
    with pytest.raises(NotImplementedError):
        jazz.request(play)


def test_a_pattern_names_the_clip_from_a_string_parameter():
    play, = jazz.read(machine()).states[0].graph.children
    assert jazz.clip_key(play, {}) == play.clip
    play.clip, play.pattern = (0, 0, 0x6B20C4F3 << 32 | jazz.PATTERN), '{AnimationName}'
    name = pkg.fnv32('AnimationName')
    assert jazz.clip_key(play, {name: 'a_idle_neutral_loop_1'}) == (pkg.CLIP, 0, 0x3D7F317DED703364)
    assert jazz.clip_key(play, {}) is None
    play.pattern = 'a_{Style?}_x'
    assert jazz.clip_key(play, {}) == (pkg.CLIP, 0, pkg.clip_instance('a__x'))
