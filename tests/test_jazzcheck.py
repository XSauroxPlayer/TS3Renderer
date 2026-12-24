"""tools/jazzcheck.py: a Play chunk written with s3py's pattern layout (no zero unit) gets EA's."""
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))
import jazzcheck  # noqa: E402

END = struct.pack('<I', 0xDEADBEEF)


def play(patterns):
    head = b'Play' + struct.pack('<I', 0x105) + b'\0' * 32 + struct.pack('<5I', 0, 0, 0, 0, 0) + END + b'\0' * 16
    return head + b''.join(patterns) + END + b'tail'


def s3py(text):
    data = struct.pack('<i', len(text)) + text.encode('utf-16-le')
    return data + b'\0' * (-len(data) % 4)


def ea(text):
    data = struct.pack('<i', len(text)) + text.encode('utf-16-le') + (b'\0\0' if text else b'')
    return data + b'\0' * (-len(data) % 4)


def test_an_even_pattern_gets_its_zero_unit_and_padding():
    assert jazzcheck._mend_play(play([s3py('{Clip}'), s3py('')])) == play([ea('{Clip}'), ea('')])


def test_an_odd_pattern_keeps_its_bytes():
    chunk = play([s3py('{ClipX}'), s3py('')])
    assert jazzcheck._mend_play(chunk) == chunk == play([ea('{ClipX}'), ea('')])


def test_a_prop_no_package_has_is_listed(monkeypatch):
    from types import SimpleNamespace as NS
    from engine import jazz, pkg
    entries = [NS(type=jazz.STATE_MACHINE, group=0, instance=0xAB), NS(type=jazzcheck.OBJD, group=0, instance=5),
               NS(type=pkg.CLIP, group=0, instance=9)]
    clip = b'\0' * 20 + struct.pack('<I', 8) + b'\0' * 4 + b'ultrasound\0'
    props = [NS(kind='Prop', actor=NS(name=pkg.fnv32('ultrasound')), prop=(0x139F7591, 0, 7)),   # nowhere
             NS(kind='Prop', actor=NS(name=1), prop=(0x139F7591, 0, 5)),                         # the package's own
             NS(kind='Prop', actor=NS(name=2), prop=(0x139F7591, 0x48000000, 6)),                # installed
             NS(kind='Prop', actor=None, prop=(0, 0, 0)),                                        # names none
             NS(kind='Prop', actor=NS(name=3), prop=(0x139F7591, 0x48000000, 8))]                # a product's
    monkeypatch.setattr(pkg, 'read_index', lambda path: entries)
    monkeypatch.setattr(pkg, 'read', lambda e: clip if e.type == pkg.CLIP else b'')
    monkeypatch.setattr(jazz, 'read', lambda data: NS(chunks=props))
    found = jazzcheck.missing_props('mod.package', frozenset({6}))
    assert found == [{'machine': '00000000000000AB', 'object': '00000000:0000000000000007', 'actor': 'ultrasound'},
                     {'machine': '00000000000000AB', 'object': '48000000:0000000000000008', 'actor': '00000003'}]
    assert 'a file of the mod left out' in jazzcheck.lines(found[0])[0]
    assert 'game product not installed' in jazzcheck.lines(found[1])[0]
