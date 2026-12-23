"""How a Sim sits on a seat, from a recording made into an npz by tools/rec2npz.py: does it float over the cushion,
sink into it, sit half off it, or rest its arms inside the armrests? For chairs, sofas, stools and benches from
mods (converted or new meshes on the game's seating scripts), whose slots and mesh may not agree.

    python tools/seatcheck.py <recording.npz> [--from <seconds>] [--every <n>] [--json <file>] [--rows]

A draw counts as seated when at least 20 points of the lower half of the Sim's torso and thighs have one of the
object's upward faces (what one sits on) within 15 cm straight under or over them. Over the last third of the seated
draws (the Sim settled):
- gap: the median height of those points over the seat's upward faces (cm; how far the Sim floats);
- cover: the share of the lower torso and thigh points with the surface within 8 cm (low: half off the seat);
- sink: how deep the torso and thighs go inside the object (cm, tools/animcheck.py's object depth): a cushion
  higher than the seating clips expect;
- arms: how deep the arms and hands go inside the object (cm).

Limits: floats over 6 cm, sinks over 10 cm, half off under 0.10, arms over 3 cm; past one the line says what is
wrong and the exit code is 1 (2: the object's mesh could not be read). Measured in game (2026-12-22): 6 of the game's
seats (chairs, sofa, loveseat, stool, dining chair) gap +1.6..+2.9 cm, cover 0.16..0.30, sink 3.0..7.1 cm, arms 0;
128 mod seats (Castaway, Medieval, third-party CC) gap -0.8..+5.1 cm, cover 0.13..0.42, sink 0..7.7 cm, arms up to
3.0 cm, none past a limit. The same recordings with the seat moved: 10 cm down reads floats 10.5 (a chair) and 6.3
(a sofa), 8 cm up sinks 10.6 and 11.8, 6 cm up sinks 9.0 (not caught) and 10.1; 5 cm either way is not caught.
`--rows` prints every seated draw.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import animcheck as ac  # noqa: E402

NEAR = 0.08                 # m: a surface this close under or over a point holds it (cover)
REACH = 0.15                # m: how far a seat is looked for under or over a point (gap)
UPWARD = 0.5                # a face is part of the seat when its normal is this close to straight up (cos)
MIN_POINTS = 20             # points held for a draw to count as seated
GAP_MAX = 6.0
SINK_MAX = 10.0
COVER_MIN = 0.10
ARMS_MAX = 3.0
SEAT = ('torso', 'L thigh', 'R thigh')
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


def faults(gap_cm: float, cover: float, sink_cm: float, arms_cm: float) -> list[str]:
    """What is wrong with a settled seated pose, by the limits of the game's own seats."""
    out = []
    if gap_cm > GAP_MAX:
        out.append(f'floats {gap_cm:.1f} cm over the seat')
    if sink_cm > SINK_MAX:
        out.append(f'sinks {sink_cm:.1f} cm into the seat')
    if cover < COVER_MIN:
        out.append(f'half off the seat (cover {cover:.2f})')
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


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('npz')
    ap.add_argument('--from', dest='start', type=float, default=0.0)
    ap.add_argument('--every', type=int, default=3)
    ap.add_argument('--json')
    ap.add_argument('--rows', action='store_true')
    a = ap.parse_args(argv[1:])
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
    if a.json:
        path = Path(a.json)
        report = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        report[name] = result
        path.write_text(json.dumps(report, indent=1), encoding='utf-8')
    return 0 if result is not None and not result['faults'] else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv))
