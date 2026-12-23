"""How a Sim sits on a seat: does it float over the cushion, sink into it, sit half off it, or rest its arms inside
the armrests? For chairs, sofas, stools and benches from mods (converted or new meshes on the game's seating
scripts), whose seat bones and mesh may not agree. Two ways:

    python tools/seatcheck.py --package <mod.package>... [--objd <OBJK instance>...] [--json <file>] [--rows]
    python tools/seatcheck.py <recording.npz> [--from <seconds>] [--every <n>] [--json <file>] [--rows]

Offline (--package, no game run): every seat of the packages (an OBJK whose script class is a chair, sofa, stool or
bench) and each of its seat bones (sit_template, sit_template_01..) with every settled loop the game plays there
(a dining chair the upright a2o_sitTemplate_sit_loopBreathe, a living chair, sofa or loveseat that one and five
a2o_chairLiving_sit_*_loop_x, a barstool a_barStool_idle_breathe_x): the loop's first frame, the body shape of an
adult male in base game clothes added, the clip's IK solved as the game does (engine/ik.py) with its targets on the
Sim's own bones and on the seat's bones at rest (_IKtarget_sitTemplate_butt...), the Sim standing on the seat bone.
Against the 122 recorded seats below (the posture each recording ended in, the seat bone the Sim used) it gives the
game's numbers: gap within 0.1 cm and sink within 0.2 cm for 9 in 10, cover within 0.02. Not covered: a lounge
chair (its loop stands on the chair's root), a seat the get-in moves (a barstool pulled out reads at rest; one
Medieval stool 2.6 cm off). A class outside the game's Seating namespace (a mod's own, or the game's novelty seats) is
measured with the living loops and marked: its script may play other clips (TS3Medieval's interrogation chair does).

Recorded (an npz of tools/rec2npz.py): a draw counts as seated when at least 20 points of the lower half of the Sim's
torso and thighs have one of the object's upward faces within 15 cm straight under or over them; the result is the
median over the last third of the seated draws (the Sim settled).

The measures, both ways:
- gap: the median height of those points over the seat's upward faces (cm; how far the Sim floats);
- cover: the share of the lower torso and thigh points with the surface within 8 cm (low: half off the seat, or
  floating over it);
- sink: how deep the torso and thighs go inside the object (cm, tools/animcheck.py's object depth): a cushion
  higher than the seating clips expect;
- arms: how deep the arms and hands go inside the object (cm).

Limits: floats over 7 cm, sinks over 10 cm, cover under 0.07, arms over 6 cm, each just past the game's own seats:
offline, 205 of the base game's and the installed packs' seats in all their postures (1530 seat poses, 2026-12-23)
read gap -1.1..+6.3 cm (benches with slats and the Generations doily seats 4.4..6.3, cover 0.08..0.11), cover
0.08..0.48, sink 0..8.9 cm, arms 0..5.5 cm (the crossed-leg and wide-knee loops into the armrests of the game's own
chairs and sofas, up to 4.8 cm; the lifeguard chair 5.5). Past a limit the line says what is wrong and the exit code
is 1 (recorded: 2 when the object's mesh could not be read). In game (2026-12-22): 6 of the game's seats gap
+1.6..+2.9 cm, cover 0.16..0.30, sink 3.0..7.1 cm, arms 0; 128 mod seats (Castaway, Medieval, third-party CC) gap
-0.8..+5.1 cm, cover 0.13..0.42, sink 0..7.7 cm, arms up to 3.0 cm. Not read: 44 pack seats whose rig is a Granny 2
file (engine/rig.py), and store objects whose mesh positions do not decode.

How far off a seat must be: offline, with every posture, a chair or sofa moved 8 cm down floats 10 cm and 8 cm up
sinks 12 cm, 5 cm up sinks past 10 in some postures; 5 cm down (gap 5.5, cover 0.07..0.08) and 3 cm are within what
the game's own seats do, and a dining chair is caught only 8 cm down (cover 0.05). In game the same chair moved 10 cm
down read gap 10.5, a sofa 6.3. `--rows` prints every seated draw or seat pose.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import animcheck as ac  # noqa: E402
from engine import bodyshape, ik, iktargets, objmesh, pkg, pose  # noqa: E402
from engine import clip as cm  # noqa: E402
from engine import rig as rigmod  # noqa: E402
from engine.f32 import F  # noqa: E402

NEAR = 0.08                 # m: a surface this close under or over a point holds it (cover)
REACH = 0.15                # m: how far a seat is looked for under or over a point (gap)
UPWARD = 0.5                # a face is part of the seat when its normal is this close to straight up (cos)
MIN_POINTS = 20             # points held for a draw to count as seated
GAP_MAX = 7.0
SINK_MAX = 10.0
COVER_MIN = 0.07
ARMS_MAX = 6.0
SEAT = ('torso', 'L thigh', 'R thigh')
SEAT_CLASS = re.compile(r'Seating|Chair|Sofa|Loveseat|Stool|Bench|Couch', re.I)
ARMS = tuple(f'{s} {k}' for s in 'LR' for k in ('forearm', 'hand', 'fingers', 'upperarm'))


def vertical(points: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    """Per point (n, 3): the height of the nearest face (a, b, c: (f, 3) corners) straight above or below it,
    nan where no face is."""
    out = np.full(len(points), np.nan)
    best = np.full(len(points), np.inf)
    for i in range(0, len(a), 2000):
        A, B, C = a[i:i + 2000], b[i:i + 2000], c[i:i + 2000]
        e1, e2 = (B - A)[:, [0, 2]], (C - A)[:, [0, 2]]
        det = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
        ok = np.abs(det) > 1e-10
        A, B, C, e1, e2, det = A[ok], B[ok], C[ok], e1[ok], e2[ok], det[ok]
        d = points[:, None, [0, 2]] - A[None, :, [0, 2]]
        u = (d[..., 0] * e2[:, 1] - d[..., 1] * e2[:, 0]) / det
        v = (e1[:, 0] * d[..., 1] - e1[:, 1] * d[..., 0]) / det
        inside = (u >= 0) & (v >= 0) & (u + v <= 1)
        y = A[:, 1] + u * (B - A)[:, 1] + v * (C - A)[:, 1]
        dist = np.where(inside, np.abs(points[:, None, 1] - y), np.inf)
        j = dist.argmin(1)
        nearest = dist[np.arange(len(points)), j]
        take = nearest < best
        best[take] = nearest[take]
        out[take] = y[np.arange(len(points)), j][take]
    return out


def seated(points: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray) -> dict | None:
    """Gap (cm) and cover (share with a face within NEAR) of the lower half of points (the torso and thighs), or
    None when fewer than MIN_POINTS have a face within REACH. The gap is the median over the points within NEAR when
    MIN_POINTS are, else over those within REACH: a Sim floating over the seat."""
    low = points[points[:, 1] < np.median(points[:, 1])]
    normal = np.cross(b - a, c - a)
    up = normal[:, 1] > UPWARD * np.linalg.norm(normal, axis=1)     # what one sits on, not under or beside it
    y = vertical(low, a[up], b[up], c[up])
    gap = low[:, 1] - y
    far = np.abs(np.nan_to_num(gap, nan=np.inf))
    held, reached = far < NEAR, far < REACH
    if reached.sum() < MIN_POINTS:
        return None
    # the points that rest on the seat when enough do (farther ones are the thighs past its edge), else the reached
    use = held if held.sum() >= MIN_POINTS else reached
    return {'gap_cm': float(np.median(gap[use])) * 100, 'cover': float(held.mean())}


# The game's settled seated loops, by the seat's script class (what the recordings of 2026-12-22 ended in): a dining
# chair keeps the upright loop, a living chair, sofa or loveseat goes on to one of the others at random.
DINING = ('a2o_sitTemplate_sit_loopBreathe',)
LIVING = DINING + tuple(f'a2o_chairLiving_sit_{p}_loop_x'
                        for p in ('breathe', 'crossedLeg_tight', 'crossedLeg_back', 'crossedLeg_front', 'keesWide'))
BARSTOOL = ('a_barStool_idle_breathe_x',)
SLOT = 'sit_template'       # the seat's bone a seated Sim stands on (one per seat: sit_template_01.. on a sofa)
# An adult male in the base game's clothes, with the body shape of the Sim the limits were measured on.
OUTFIT = bodyshape.Outfit(0, 0x1120, (0.0, 0.52734375, 0.3359375, 0.0),
                          [0xD3D753ED27934064, 0x9DD7BE73BC241C3E, 0xFDD2D2898A00BE24, 0xFB7DEC181FA624CE,
                           0x04C2965A57D88E84, 0xDB96EDF045B620DD, 0x113326A037C20275, 0x132C1C36DEF539CE,
                           0x80EE9E30E54BEECA], [])
SIM_ID, SEAT_ID = 1, 2
SEATING = 'Sims3.Gameplay.Objects.Seating.'     # the game's seat classes, which play these loops
OBJK_CLASS = re.compile(rb'Sims3\.Gameplay\.Objects\.[A-Za-z0-9_.+]+')


def postures(cls: str) -> tuple[str, ...]:
    """The seated loops a seat of this script class plays."""
    c = cls.lower()
    if c.rsplit('.', 1)[-1].startswith('chairlounge'):
        return ()               # a lounge chair's loop stands the Sim on the chair's root, not on a seat bone
    return BARSTOOL if 'barstool' in c else DINING if 'dining' in c else LIVING


class Sitter:
    """The Sim the offline check seats: its rig, body, body shape, and the seated loops read so far."""

    def __init__(self, outfit: bodyshape.Outfit = OUTFIT):
        self.rig = rigmod.read(pkg.game().get(pkg.RIG, pkg.fnv64('auRig')))
        self.body = ac.Body(self.rig, list(outfit.parts))
        self.shape = bodyshape.build(bodyshape.Library(), self.rig, outfit)
        self.clips: dict[str, tuple] = {}

    def clip(self, name: str) -> tuple:
        if name not in self.clips:
            data = pkg.game().get(pkg.CLIP, pkg.clip_instance(name))
            self.clips[name] = (cm.read(data), cm.ik_table(data))
        return self.clips[name]

    def sit(self, name: str, seat_names: list[str], slot: int, seat_model: np.ndarray) -> tuple:
        """(the Sim's model matrices, its world matrix) seated on the seat bone `slot` of a seat at rest (model:
        its bones' model matrices) playing the loop `name`, as the game poses it: the clip sampled, the body shape
        added, the IK targets of its table on the Sim's own bones and on the seat's (with the seat's suffix: the
        targets of sit_template_02 are _IKtarget_sitTemplate_butt_02...), the root chain solved, then the limbs."""
        clip, table = self.clip(name)
        suffix = seat_names[slot][len(SLOT):]
        index = {n.lower(): i for i, n in enumerate(seat_names)}
        records = [[(SIM_ID, self.rig.names.index(bone), n) if actor == 'x' else
                    (SEAT_ID, index.get((bone + suffix).lower(), index.get(bone.lower(), -1)), n)
                    for n, actor, bone in chain] for chain in table]
        local = pose.sample(self.rig, clip, F(0.0))
        requests = iktargets.clip_table(iktargets.clip_groups(self.rig, local, records, SIM_ID, self.shape))
        local = pose.add_deltas(local, self.shape)
        world = seat_model[slot].astype(np.float32)
        eye = np.eye(4, dtype=np.float32)

        def resolve(object_id, bone):
            return (eye, seat_model[bone].astype(np.float32)) if object_id == SEAT_ID and bone >= 0 else None

        for inner in (True, False):
            local = ik.evaluate(self.rig, local, requests, SIM_ID, inner, resolve, world.ravel())
        return pose.matrices(self.rig, local), world.astype(np.float64)


def fit(objd: int, cls: str, sitter: Sitter) -> list[dict]:
    """Every seat bone of a seat at rest with every loop its class plays: gap, cover, sink, arms and faults; a
    seat with no sit_template bone gives []."""
    lib = objmesh.library()
    rig = rigmod.read(pkg.game().get(pkg.RIG, lib.rig(objd)))
    slots = [i for i, n in enumerate(rig.names) if n.lower().startswith(SLOT)]
    if not slots or not postures(cls):
        return []
    model = lib.model(objd)
    rest = pose.matrices(rig, pose.rest(rig)).astype(np.float64)
    s = ac.Surface(objmesh.skin(model, rig.names, rest, rest), model.faces)
    body = sitter.body
    seat, arms = body.is_(*SEAT), body.is_(*ARMS)
    out = []
    for i in slots:
        for name in postures(cls):
            m, world = sitter.sit(name, rig.names, i, rest)
            v = body.vertices(m, world)
            found = seated(v[seat], s.a, s.b, s.c) or {'gap_cm': float('nan'), 'cover': 0.0}
            depth = ac.object_depths(v, body, s)
            row = {'slot': rig.names[i], 'posture': name, **found, 'sink_cm': ac.robust(depth[seat]) * 100,
                   'arms_cm': ac.robust(depth[arms]) * 100}
            row['faults'] = (['not on the seat (no seat face within 15 cm of the body)'] if np.isnan(row['gap_cm'])
                             else faults(row['gap_cm'], row['cover'], row['sink_cm'], row['arms_cm']))
            out.append(row)
    return out


def seats(package: str) -> list[tuple[int, str]]:
    """(OBJK instance, script class) of the package's objects whose class is a seat the game's sit clips serve."""
    out = []
    for e in pkg.read_index(package):
        if e.type == objmesh.OBJK:
            m = OBJK_CLASS.search(pkg.read(e))
            if m and SEAT_CLASS.search(m.group().decode()):
                out.append((e.instance, m.group().decode()))
    return out


def faults(gap_cm: float, cover: float, sink_cm: float, arms_cm: float) -> list[str]:
    """What is wrong with a settled seated pose, by the limits of the game's own seats."""
    out = []
    if gap_cm > GAP_MAX:
        out.append(f'floats {gap_cm:.1f} cm over the seat')
    if sink_cm > SINK_MAX:
        out.append(f'sinks {sink_cm:.1f} cm into the seat')
    if cover < COVER_MIN:
        out.append(f'barely on the seat (cover {cover:.2f}: half off it, or floating over it)')
    if arms_cm > ARMS_MAX:
        out.append(f'arms inside the object ({arms_cm:.1f} cm)')
    return out


def check(z, start: float = 0.0, every: int = 3) -> tuple[dict | None, list[dict]]:
    """(the settled result, every seated draw) of an npz of tools/rec2npz.py."""
    sim, obj = ac.Thing(z, 'sim'), ac.Thing(z, 'object')
    secs = z['seconds']
    seat, arms = sim.body.is_(*SEAT), sim.body.is_(*ARMS)
    rows = []
    for t in range(len(secs)):
        if secs[t] < start or t % every:
            continue
        v = sim.body.vertices(sim.matrices[t], sim.world)
        s = obj.surface(t, {})
        found = seated(v[seat], s.a, s.b, s.c)
        if found is None:
            continue
        depth = ac.object_depths(v, sim.body, s)
        found['sink_cm'] = ac.robust(depth[seat]) * 100
        found['arms_cm'] = ac.robust(depth[arms]) * 100
        found['t'] = float(secs[t])
        rows.append(found)
    if not rows:
        return None, rows
    last = rows[-max(1, len(rows) // 3):]
    result = {k: float(np.median([r[k] for r in last])) for k in ('gap_cm', 'cover', 'sink_cm', 'arms_cm')}
    result['draws'] = len(rows)
    result['faults'] = faults(result['gap_cm'], result['cover'], result['sink_cm'], result['arms_cm'])
    return result, rows


def recorded(a) -> int:
    name = Path(a.npz).name
    try:
        result, rows = check(np.load(a.npz), a.start, a.every)
    except ValueError as e:              # a mesh whose positions do not decode (a store object's): nothing to measure
        print(f'{name}: the object\'s mesh could not be read ({e})')
        return 2
    if a.rows:
        for r in rows:
            print(f"  {r['t']:6.2f}s gap {r['gap_cm']:+5.1f} cm cover {r['cover']:.2f} sink {r['sink_cm']:4.1f} cm"
                  f" arms {r['arms_cm']:4.1f} cm")
    if result is None:
        print(f'{name}: the Sim never sat on the object')
    else:
        print(f"{name}: gap {result['gap_cm']:+.1f} cm, cover {result['cover']:.2f}, sink {result['sink_cm']:.1f} cm,"
              f" arms {result['arms_cm']:.1f} cm"
              f" ({result['draws']} seated draws): {'; '.join(result['faults']) or 'fine'}")
    save(a.json, {name: result})
    return 0 if result is not None and not result['faults'] else 1


def offline(a) -> int:
    pkg.use(a.package)
    sitter = Sitter()
    wanted = {int(x, 16) for x in a.objd}
    report, bad = {}, 0
    for path in a.package:
        for objd, cls in seats(path):
            if wanted and objd not in wanted:
                continue
            name = f'{Path(path).name} {objd:016X} {cls.rsplit(".", 1)[-1]}'
            try:
                rows = fit(objd, cls, sitter)
            except Exception as e:      # no mesh, one whose positions do not decode, a rig or clip it cannot read
                print(f'{name}: could not be checked ({type(e).__name__}: {e})')
                continue
            if not rows:
                print(f'{name}: not checked (no sit_template bone, or a lounge chair)')
                continue
            report[name] = rows
            if a.rows:
                for r in rows:
                    print(f"  {r['slot']} {r['posture']}: gap {r['gap_cm']:+5.1f} cm cover {r['cover']:.2f} sink "
                          f"{r['sink_cm']:4.1f} cm arms {r['arms_cm']:4.1f} cm {'; '.join(r['faults'])}")
            wrong = [f"{r['slot']} {r['posture']}: {'; '.join(r['faults'])}" for r in rows if r['faults']]
            bad += bool(wrong)
            span = lambda k: (f"{min(r[k] for r in rows):+.1f}..{max(r[k] for r in rows):+.1f}"
                              if all(np.isfinite(r[k]) for r in rows) else 'off')
            own = '' if cls.startswith(SEATING) else (' (not one of the game\'s Seating classes: its script may play '
                                                      'its own clips instead of these loops)')
            print(f"{name}: {len(rows)} seat poses, gap {span('gap_cm')} cm, cover "
                  f"{min(r['cover'] for r in rows):.2f}.., sink ..{max(r['sink_cm'] for r in rows):.1f} cm, arms "
                  f"..{max(r['arms_cm'] for r in rows):.1f} cm: {' | '.join(wrong) or 'fine'}{own}")
    save(a.json, report)
    return 1 if bad else 0


def save(path: str | None, results: dict) -> None:
    if path:
        p = Path(path)
        report = json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}
        report.update(results)
        p.write_text(json.dumps(report, indent=1), encoding='utf-8')


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('npz', nargs='?')
    ap.add_argument('--package', nargs='+', default=[])
    ap.add_argument('--objd', nargs='+', default=[])
    ap.add_argument('--from', dest='start', type=float, default=0.0)
    ap.add_argument('--every', type=int, default=3)
    ap.add_argument('--json')
    ap.add_argument('--rows', action='store_true')
    a = ap.parse_args(argv[1:])
    if bool(a.npz) == bool(a.package):
        ap.error('give a recording npz or --package')
    return offline(a) if a.package else recorded(a)


if __name__ == '__main__':
    sys.exit(main(sys.argv))
