"""Prints a Jazz state machine: python tools/jazz.py <instance hex or machine name> [state hash hex]"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from engine import clip as clipmod  # noqa: E402
from engine import jazz, pkg  # noqa: E402

FLAGS = ('Public', 'Entry', 'Exit', 'Loop', 'OneShot', 'OneShotHold', 'Synchronized', 'Join', 'Explicit')


def clip_name(key: tuple[int, int, int]) -> str:
    data = pkg.game().get(key[0], key[2]) if key[0] == pkg.CLIP else None
    return clipmod.read(data).name if data else f'{key[0]:08X}:{key[2]:016X}'


def flags(value: int) -> str:
    return '|'.join(n for i, n in enumerate(FLAGS) if value >> i & 1) + (f'|{value >> 9 << 9:#x}' if value >> 9 else '')


def actor(a) -> str:
    return f'{a.name:08X}' if a else '-'


def show(node, depth: int, seen: set[int]) -> None:
    pad = '    ' * depth
    if node is None or isinstance(node, tuple):
        print(f'{pad}{node}')
        return
    k = node.kind
    if k == 'Play':
        text = (f'Play {clip_name(node.clip)} actor={actor(node.actor)} flags={node.flags:#x} priority={node.priority} '
                f'blend={node.blend_in:g}/{node.blend_out:g} speed={node.speed:g} timing={node.timing_priority}')
        if node.mask[2]:
            text += f' mask={node.mask[2]:016X}'
        if node.additive[2]:
            text += f' additive={clip_name(node.additive)}'
        if node.pattern or node.additive_pattern:
            text += f' pattern={node.pattern!r}/{node.additive_pattern!r}'
        text += ''.join(f' slot({a},{b},{c:08X},{d:08X})' for a, b, c, d in node.slots)
        text += ''.join(f' suffix({a:08X},{b:08X})' for a, b in node.suffixes)
    elif k == 'Stop':
        text = (f'Stop actor={actor(node.actor)} flags={node.flags:#x} priority={node.priority} '
                f'blend={node.blend_in:g}/{node.blend_out:g}')
    elif k == 'SNSN':
        text = f'Next state {node.state.name:08X}'
    elif k == 'Prop':
        text = f'Prop actor={actor(node.actor)} {node.prop[0]:08X}:{node.prop[2]:016X}'
    elif k == 'AcOp':
        text = f'Actor operation target={actor(node.target)} op={node.operation} operand={node.operand}'
    elif k == 'Rand':
        text = f'Random flags={node.flags:#x}'
    elif k == 'SoPn':
        text = f'Select on parameter {node.parameter.name:08X}'
    else:
        text = 'Select on destination'
    again = id(node) in seen
    print(f'{pad}{text}' + (' (above)' if again else ''))
    if again:
        return
    seen.add(id(node))
    for value, targets in getattr(node, 'cases', []):
        print(f'{pad}  = {value:08X}')
        for t in targets:
            show(t, depth + 1, seen)
    for weight, targets in getattr(node, 'outcomes', []):
        print(f'{pad}  weight {weight:g}')
        for t in targets:
            show(t, depth + 1, seen)
    for t in getattr(node, 'next', []):
        show(t, depth + 1, seen)


def main(argv: list[str]) -> int:
    try:
        instance = int(argv[1], 16)
    except ValueError:
        instance = pkg.fnv64(argv[1])
    data = pkg.jazz().get(pkg.STATE_MACHINE, instance)
    if data is None:
        print('no such machine')
        return 1
    m = jazz.read(data)
    only = int(argv[2], 16) if len(argv) > 2 else None
    print(f'machine {m.name:08X} flags={m.flags:#x} priority={m.priority} awareness={m.awareness}')
    print('actors', ' '.join(f'{a.name:08X}' for a in m.actors))
    print('parameters', ' '.join(f'{p.name:08X}={p.default:08X}' for p in m.parameters))
    for st in m.states:
        if only not in (None, st.name):
            continue
        print(f'state {st.name:08X} {flags(st.flags)} awareness={st.awareness} -> '
              + ' '.join(f'{t.name:08X}' for t in st.transitions))
        seen: set[int] = set()
        for name in ('children', 'parents'):
            print(f'  {name}')
            for child in (getattr(st.graph, name) if st.graph else []):
                show(child, 1, seen)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
