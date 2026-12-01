"""The float32 pieces of the game's arithmetic that plain IEEE operations do not give.

The game normalises with the SSE approximations rsqrtps and rcpps followed by Newton steps. Their results are not
correctly rounded and come from the processor's own tables, so the only faithful source is the instruction itself:
two tiny functions assembled in memory (x86-64, Windows calling convention aside: one float in and out in xmm0
holds on every x86-64 ABI). Elsewhere the exact value stands in, which is close but not bit-equal.
"""
from __future__ import annotations

import ctypes
import mmap
import platform
import sys

import numpy as np

F = np.float32


def _assemble(code: bytes):
    if sys.platform == 'win32':
        k32 = ctypes.windll.kernel32
        k32.VirtualAlloc.restype = ctypes.c_void_p
        k32.VirtualAlloc.argtypes = (ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_uint32)
        address = k32.VirtualAlloc(None, len(code), 0x3000, 0x40)     # commit + reserve, execute + read + write
        ctypes.memmove(address, code, len(code))
    else:
        page = mmap.mmap(-1, mmap.PAGESIZE, prot=mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC)
        page.write(code)
        _pages.append(page)
        address = ctypes.addressof(ctypes.c_char.from_buffer(page))
    return ctypes.CFUNCTYPE(ctypes.c_float, ctypes.c_float)(address)


_pages: list = []
NATIVE = platform.machine().lower() in ('amd64', 'x86_64') and ctypes.sizeof(ctypes.c_void_p) == 8
if NATIVE:
    _rsqrt = _assemble(b'\xF3\x0F\x52\xC0\xC3')     # rsqrtss xmm0, xmm0; ret
    _rcp = _assemble(b'\xF3\x0F\x53\xC0\xC3')       # rcpss xmm0, xmm0; ret


def rsqrt(v) -> np.float32:
    """rsqrtps on one lane: about 12 bits of 1/sqrt(v)."""
    return F(_rsqrt(float(v))) if NATIVE else F(1.0) / np.sqrt(F(v))


def rcp(v) -> np.float32:
    """rcpps on one lane: about 12 bits of 1/v."""
    return F(_rcp(float(v))) if NATIVE else F(1.0) / F(v)
