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
