"""What the scripts asked Jazz for and what the simulation built, frame by frame, for one object of a .ts3rec file
(format 6 or 7): python tools/jazzlog.py <file.ts3rec> <object id hex> [first frame] [last frame] [-a] [-e]

A Jazz line is `frame at entry [frame at return] call arguments`; a tree line is the object's pose tree of that
simulation frame in one line (layers in braces with their priority, clip as name@time*weight). Tree lines are
printed when the shape (nodes and clips, not times and weights) changes, all of them with -a. The event filter
calls, many and without effect on the poses, are printed with -e only.

Format 7 adds what reached the object's animation tracks, `frame > request`: play (priority, mode 0 = after what is
queued, 1 = next, 2 = now, blend in and out in seconds, the other arguments, the clip and its state), the stops, the
requests made straight to a track's sequence (`seq_*`), and `frame steps` when the frame's steps are not one of
1/30 s."""
from __future__ import annotations

import collections
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import timeline
import ts3rec
from engine import tree

SHORT = {tree.IK: 'IK', tree.IK_ROOT: 'IKr', tree.IK_INNER: 'IKi', tree.LOOK_AT: 'Look', tree.ADDITIVE: 'Add',
         tree.MIXER: 'Mix', tree.HEADING: 'Head', tree.BLEND: 'Blend', tree.LEAVING: 'Leaving', tree.RESET: 'Reset'}
ID_ARGS = {'AcquireDriver': 0, 'AcquireDriverNoYield': 0, 'SetActor': 2, 'StopAllAnimation': 0,
           'SetClipInterruptible': 0, 'SetRig': 0}       # where the call's object id starts


def line(node: tree.Node, name: timeline.Namer, values: bool) -> str:
    weight = f'*{node.weight:.4f}' if values and node.weight != 1.0 else ''
    if node.type == tree.CLIP:
        b = node.body
        text = name(b['key']) + (f'@{b["time"]:.4f}' if values else '')
        if b['flags'] & tree.MIRRORED:
            text += '~'
        return text + (f'[{name(b["key2"])}]' if b['key2'] else '') + weight
    kids = [(f'{node.priorities[i]}:' if node.priorities else '') + line(c, name, values)
            for i, c in enumerate(node.children)]
    return SHORT.get(node.type, f'{node.type:08X}') + weight + ('{' if node.priorities else '(') + ' '.join(kids) \
        + ('}' if node.priorities else ')')


def requests(rec: ts3rec.Recording, obj: int) -> tuple[dict[int, list[str]], dict[int, list[float]]]:
    """(the animation requests for the object, the steps of its component), by frame."""
    def owner_id(a: ts3rec.Anim) -> int:
        return struct.unpack_from('<Q', a.raw, 0x38)[0]

    name = timeline.Namer()
    out, steps = collections.defaultdict(list), collections.defaultdict(list)
    sequences, comps, inside = set(), set(), {}
    for a in rec.anims:         # a component request reaches a sequence right away, on the same thread
        if not a.kind.startswith('seq'):
            inside[a.thread] = a
            if owner_id(a) == obj:
                comps.add(a.self)
        elif (p := inside.pop(a.thread, None)) is not None and p.kind == 'play' and owner_id(p) == obj:
            sequences.add(a.self)
    inside = {}
    for a in rec.anims:
        frame = a.frame if a.frame is not None else -1
        clip = ''
        if a.clip:
            time, total, _start, length, loops, done = struct.unpack_from('<4fII', a.clip_state, 0xC)
            clip = f' {name(struct.pack('<IIQ', *a.clip))} t={time:.4f} length={length:.4f} loops={loops}'
        if not a.kind.startswith('seq'):
            inside[a.thread] = a
            if owner_id(a) != obj:
                continue
            if a.kind == 'play':
                f = a.floats()
                out[frame].append(f'play {a.args[0]} mode {a.args[2]} in {f[3]:.4f} out {f[4]:.4f} '
                                  + ' '.join(f'{x:X}' for x in a.args[5:]) + clip)
            else:
                out[frame].append(a.kind + ''.join(f' {x}' for x in a.args))
        elif a.self in sequences:
            if (p := inside.pop(a.thread, None)) is not None and p.kind == 'play':
                continue        # the play line says it all
            f = a.floats()
            priority, = struct.unpack_from('<I', a.raw, 0x68)
            out[frame].append(f'{a.kind} {priority}' + (f' in {f[1]:.4f} out {f[2]:.4f} ' + ' '.join(
                f'{x:X}' for x in a.args[3:]) + clip if a.args else ''))
    for step in rec.steps:
        if step.comp in comps:
            steps[step.frame if step.frame is not None else -1].append(step.dt)
    return out, steps


def drivers(rec: ts3rec.Recording, obj: int) -> set[int]:
    """The drivers that were given the object as an actor."""
    return {j.args[0] for j in rec.jazz if j.name == 'SetActor' and j.args[3] << 32 | j.args[2] == obj}


def main(argv: list[str]) -> int:
    everything, filters = '-a' in argv, '-e' in argv
    argv = [a for a in argv if a not in ('-a', '-e')]
    rec = ts3rec.read(argv[1])
    obj = int(argv[2], 16)
    first = int(argv[3]) if len(argv) > 3 else 0
    last = int(argv[4]) if len(argv) > 4 else 1 << 32
    mine = drivers(rec, obj)
    calls = collections.defaultdict(list)
    for j in rec.jazz:
        if j.name == 'UpdateEventFilter' and not filters:
            continue
        at = ID_ARGS.get(j.name)
        about = j.args[at + 1] << 32 | j.args[at] if at is not None else None
        if about == obj or (j.name not in ('AcquireDriver', 'AcquireDriverNoYield', 'StopAllAnimation',
                                           'SetClipInterruptible', 'SetRig') and j.args[0] in mine):
            calls[j.frame if j.frame is not None else -1].append(j)
    # A tree is recorded under the drawing side's object; the one whose clips name the object in their IK targets.
    trees = collections.defaultdict(dict)
    for (who, frame), node in timeline.frames(rec).items():
        trees[who][frame] = node
    owner = next((who for who, by_frame in trees.items() for node in by_frame.values() if node
                  for n in node.walk() if n.type == tree.CLIP and any(t[0] == obj for c in n.body['ik'] for t in c)),
                 None)
    by_frame = trees.get(owner, {})
    name = timeline.Namer()
    before = None
    asked, steps = requests(rec, obj)
    for frame in sorted(set(by_frame) | set(calls) | set(asked)):
        if not first <= frame <= last:
            continue
        for j in calls.get(frame, []):
            print(f'{frame} [{j.frame_exit}] {j.name} ' + ' '.join(f'{a:08X}' for a in j.args)
                  + (f' {j.strings}' if j.strings else '') + f' -> {j.result:08X}')
        for text in asked.get(frame, []):
            print(f'{frame} > {text}')
        if steps and [round(dt * 30, 3) for dt in steps.get(frame, [])] != [1.0]:
            print(f'{frame} steps ' + ' '.join(f'{dt:.4f}' for dt in steps.get(frame, [])))
        node = by_frame.get(frame)
        if frame in by_frame:
            shape = line(node, name, False) if node else 'no tree'
            if everything or shape != before:
                print(f'{frame}   = ' + (line(node, name, True) if node else 'no tree'))
            before = shape
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
