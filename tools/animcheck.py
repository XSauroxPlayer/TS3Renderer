"""Looks for the defects of a scene tools/scene.py played: where each Sim's body goes inside an object, its hands
inside its own body, its feet under the floor or sliding on it. The poses are the engine's, so what is measured is
what the game shows (blends, IK onto the object's slots, the object's own clip), not the clip alone.

    python tools/animcheck.py <scene.npz> [--start tick] [--json out.json] [--min 0.5] [--pop 15] [--every 1]

Per Sim and body region (fingers, hand, forearm, upper arm, torso, head, hair, thigh, calf, foot, by side), it prints
for each kind of defect the ticks it lasts (over --min cm, 2 cm for a slide, --pop cm for a pop), the worst value
and when, the first and last tick. --start gives ticks counted from that tick (the tick the clip starts on: tools/scene.py prints it).
--json writes every tick's values.

Kinds:
  object  how deep the body is inside an object's mesh (cm), from the nearest face and its normal, kept only where
          the winding number says the point is inside or the body's surface crosses a face there; also the object's
          surface inside the body (a thin rim or plate through an arm). Hands and fingers inside an object are
          sometimes meant (into a sack, a drawer).
  self    hand, finger and forearm skin inside the Sim's own torso, head or legs (cm, under 5 cm).
  floor   feet and legs under the floor the Sim stands on (cm).
  slide   how far the part of a foot touching the floor moves along it during one contact (cm, added up). The
          game's own feet slide too: in examples/hug.json up to 46 cm over a contact, in steps of up to 8 cm a tick;
          compare with a game clip of the same kind before calling it a defect.
  pop     a jump: how far the body's skin moves off the line through where it was the tick before and will be the
          tick after (cm, the second difference of its position). The game's own motion stays under 15: in
          examples/hug.json at most 12 (the fingers of a quick gesture), 8.5 for the head, 6 for a foot. The
          first ticks of a scene are left out (the Sims are born there, from their rest pose).

The rules for open and thin meshes are the ones TheSims3AspirationSystem's animation audit learned on the converted
TS2 objects (one vertex alone behind an open face is not the body inside: a region counts from its fourth deepest
vertex; soft hair is told apart by its shader). Sims are drawn from their outfits' meshes (engine/mesh.py),
objects from their models (engine/objmesh.py): no fat/fit morphs, no geometry states.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine import mesh, objmesh, pkg, pose  # noqa: E402
from engine import rig as rigmod  # noqa: E402

NEAR = 0.15             # metres: body vertices nearer than this to an object's face samples are tested exactly
SELF_NEAR = 0.05
SLIP_NOISE = 0.0015     # metres per tick: smaller moves are the clip's quantization, not a slide
CONTACT_Y = 0.012       # metres: a foot vertex under this height touches the floor
SAMPLE_GAP = 0.025      # metres between sample points on the object's faces
K_TRIS = 24
ROBUST_K = 4            # a region counts as inside when at least this many of its vertices are: its K-th deepest
IN_BODY_NEAR = 0.08     # metres: object samples farther than this from every body vertex are outside the body
ELBOW_CLEAR = 0.10      # metres: forearm skin this close to the elbow touches the upper arm or side by nature
KINDS = ('object', 'self', 'floor', 'slide', 'pop')
BORN = 3                # ticks at a scene's start left out of the pops


def region_of(name: str) -> str:
    """The body region of a bone of the Sim's rig, by its name."""
    core = name[3:-2] if name.startswith('b__') and name.endswith('__') else name
    side = ''
    if core[:2] in ('L_', 'R_'):
        side, core = core[0], core[2:]
    for key, label in (('Thumb', 'fingers'), ('Index', 'fingers'), ('Mid', 'fingers'), ('Ring', 'fingers'),
                       ('Pinky', 'fingers'), ('Hand', 'hand'), ('Forearm', 'forearm'), ('Wrist', 'forearm'),
                       ('UpperArm', 'upperarm'), ('Bicep', 'upperarm'), ('ShoulderTwist', 'upperarm'),
                       ('Clavicle', 'torso'), ('Thigh', 'thigh'), ('Calf', 'calf'), ('Foot', 'foot'), ('Toe', 'foot'),
                       ('Pelvis', 'torso'), ('Spine', 'torso'), ('Neck', 'head'), ('Head', 'head'),
                       ('ROOT', 'torso'), ('skirt', 'thigh')):
        if core.startswith(key):
            return (side + ' ' + label).strip()
    if any(k in core for k in ('Lip', 'Mouth', 'Brow', 'Eye', 'Cheek', 'Nose', 'Jaw', 'Tongue', 'Ear', 'Chin', 'Lid',
                               'Nostril', 'Squint', 'Teeth')):
        return 'head'
    return 'torso'


# ---- geometry ----
def point_tri(p, a, b, c):
    """The closest points on triangles (a, b, c: (..., 3)) to points p, and their distances (Ericson)."""
    ab, ac, ap = b - a, c - a, p - a
    d1, d2 = (ab * ap).sum(-1), (ac * ap).sum(-1)
    bp = p - b
    d3, d4 = (ab * bp).sum(-1), (ac * bp).sum(-1)
    cp = p - c
    d5, d6 = (ab * cp).sum(-1), (ac * cp).sum(-1)
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
    denom = va + vb + vc
    denom = np.where(denom == 0, 1e-12, denom)
    q = a + ab * (vb / denom)[..., None] + ac * (vc / denom)[..., None]

    def seg(x, y):
        xy = y - x
        t = np.clip(((p - x) * xy).sum(-1) / np.maximum((xy * xy).sum(-1), 1e-12), 0, 1)
        return x + xy * t[..., None]
    inside = (va >= 0) & (vb >= 0) & (vc >= 0)
    cands = np.stack([seg(a, b), seg(b, c), seg(c, a)])
    pick = np.linalg.norm(p - cands, axis=-1).argmin(axis=0)
    edge = np.take_along_axis(cands, pick[None, ..., None], axis=0)[0]
    closest = np.where(inside[..., None], q, edge)
    return closest, np.linalg.norm(p - closest, axis=-1)


def winding_inside(points, a0, b0, c0):
    """Whether each point is inside the triangles' surface by its generalized winding number (> 0.5)."""
    out = np.zeros(len(points), bool)
    for k in range(0, len(points), 16):
        p = points[k:k + 16, None, :]
        a, b, c = a0[None] - p, b0[None] - p, c0[None] - p
        la, lb, lc = (np.linalg.norm(x, axis=2) for x in (a, b, c))
        num = np.einsum('pij,pij->pi', a, np.cross(b, c))
        den = (la * lb * lc + np.einsum('pij,pij->pi', a, b) * lc + np.einsum('pij,pij->pi', a, c) * lb
               + np.einsum('pij,pij->pi', b, c) * la)
        out[k:k + 16] = np.abs(np.arctan2(num, den).sum(axis=1) / (2.0 * np.pi)) > 0.5
    return out


def segment_hits(p, q, a, b, c) -> bool:
    """Whether the segment p-q crosses any of the triangles (Moller-Trumbore)."""
    d = q - p
    e1, e2 = b - a, c - a
    h = np.cross(d, e2)
    det = (e1 * h).sum(-1)
    ok = np.abs(det) > 1e-12
    inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
    s = p - a
    u = (s * h).sum(-1) * inv
    qv = np.cross(s, e1)
    v = (d * qv).sum(-1) * inv
    t = (e2 * qv).sum(-1) * inv
    return bool((ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t >= 0) & (t <= 1)).any())


def face_samples(a, b, c):
    """Points on every face no farther than SAMPLE_GAP apart (a barycentric grid), and the face of each."""
    edge = np.max(np.linalg.norm(np.stack([b - a, c - b, a - c]), axis=2), axis=0)
    steps = np.clip(np.ceil(edge / SAMPLE_GAP).astype(int), 1, 60)
    pts, own = [a, b, c, (a + b + c) / 3], [np.arange(len(a))] * 4
    for n in sorted(set(steps[steps > 1])):
        ids = np.where(steps == n)[0]
        for i in range(n + 1):
            for j in range(n + 1 - i):
                pts.append(a[ids] + (b[ids] - a[ids]) * (i / n) + (c[ids] - a[ids]) * (j / n))
                own.append(ids)
    return np.vstack(pts), np.concatenate(own)


class Surface:
    """A posed mesh to measure against: its faces, their normals, and a tree of points sampled on them."""

    def __init__(self, v: np.ndarray, faces: np.ndarray):
        self.a, self.b, self.c = v[faces[:, 0]], v[faces[:, 1]], v[faces[:, 2]]
        self.normals = np.cross(self.b - self.a, self.c - self.a)
        samples, self.owner = face_samples(self.a, self.b, self.c)
        self.tree = cKDTree(samples)
        self.lo, self.hi = v.min(0) - NEAR, v.max(0) + NEAR


def behind(points: np.ndarray, s: Surface, near: float = NEAR) -> np.ndarray:
    """Per point: how far behind the nearest face of `s` (against its normal) it is, 0 when in front or far."""
    depth = np.zeros(len(points))
    box = np.where((points >= s.lo).all(1) & (points <= s.hi).all(1))[0]
    if not len(box):
        return depth
    d0, nn = s.tree.query(points[box], k=K_TRIS, distance_upper_bound=near)
    ok = np.isfinite(d0[:, 0])
    cand, nn = box[ok], nn[ok]
    if not len(cand):
        return depth
    fid = s.owner[np.minimum(nn, len(s.owner) - 1)]
    p = points[cand][:, None, :]
    closest, dist = point_tri(p, s.a[fid], s.b[fid], s.c[fid])
    dist = np.where(np.isfinite(d0[ok]), dist, np.inf)
    best = dist.min(axis=1)
    nearest = dist <= best[:, None] + 1e-4
    sides = np.where(nearest, ((p - closest) * s.normals[fid]).sum(-1), -np.inf)
    inside = sides.max(axis=1) < 0
    depth[cand[inside]] = best[inside]
    return depth


# ---- a Sim's body ----
class Body:
    """A Sim's meshes bound to its rig, with each vertex's region and its neighbours."""

    def __init__(self, rig: rigmod.Rig, parts: list[int]):
        lib = mesh.library()
        geoms = [g for part in parts for g in lib.part(int(part))]
        self.mesh = mesh.bind(rig, geoms)
        self.rest = pose.matrices(rig, pose.rest(rig))
        top = self.mesh.bones[np.arange(len(self.mesh.bones)), self.mesh.weights.argmax(axis=1)]
        self.regions = np.array([region_of(rig.names[j]) for j in top], dtype=object)
        hair = np.concatenate([np.full(len(g.positions), g.shader == mesh.SIM_HAIR) for g in geoms])
        self.regions[hair] = 'hair'
        self.regions = self.regions.astype(str)
        self.faces = self.mesh.faces
        self.skin_faces = self.faces[(self.regions[self.faces] != 'hair').all(axis=1)]
        self.forearms = {s: rig.bone_index(f'b__{s}_Forearm__') for s in 'LR'}
        edges = np.unique(np.sort(np.vstack([self.faces[:, [0, 1]], self.faces[:, [1, 2]], self.faces[:, [0, 2]]]),
                                  axis=1), axis=0)
        self.neighbours: list[list[int]] = [[] for _ in range(len(self.mesh.positions))]
        for i, j in edges:
            self.neighbours[i].append(int(j))
            self.neighbours[j].append(int(i))

    def vertices(self, model: np.ndarray, world: np.ndarray) -> np.ndarray:
        local = mesh.skin(self.mesh, self.rest, model)
        return local @ world[:3, :3] + world[3, :3]

    def is_(self, *labels: str) -> np.ndarray:
        return np.isin(self.regions, labels)


def crossing_confirmed(v, body: Body, flagged, wind, s: Surface) -> np.ndarray:
    """Per body vertex: whether a vertex behind the nearest object face is really inside: the winding number says
    so (closed parts), or the flagged vertices around it reach a body edge that cuts an object face. A vertex behind
    an open face (struts, plates, a glass dome) with no cut skin is the sign test failing, not the body inside."""
    fset = set(int(i) for i in flagged)
    seeds = set(int(i) for i in flagged[wind])
    for i in fset - seeds:
        for j in body.neighbours[i]:
            if j in fset:
                continue
            p, q = v[i], v[j]
            near = s.tree.query_ball_point((p + q) / 2, np.linalg.norm(q - p) / 2 + SAMPLE_GAP)
            if near:
                f = np.unique(s.owner[near])
                if segment_hits(p, q, s.a[f], s.b[f], s.c[f]):
                    seeds.add(i)
                    break
    ok = np.zeros(len(v), bool)
    stack = list(seeds)
    while stack:                            # the flagged vertices joined to a confirmed one
        i = stack.pop()
        if ok[i]:
            continue
        ok[i] = True
        stack.extend(j for j in body.neighbours[i] if j in fset and not ok[j])
    return ok


def object_in_body(v, body: Body, s: Surface) -> np.ndarray:
    """Per body vertex: how deep the object's surface samples lie inside the body (skin and clothes, not hair)
    under it: a thin object part (a rim, a strut, a plate) cuts the skin with no body vertex behind any face."""
    out = np.zeros(len(v))
    pts = s.tree.data
    lo, hi = v.min(0) - IN_BODY_NEAR, v.max(0) + IN_BODY_NEAR
    pts = pts[(pts >= lo).all(1) & (pts <= hi).all(1)]
    if not len(pts):
        return out
    used = np.unique(body.skin_faces)
    d = cKDTree(v[used]).query(pts, distance_upper_bound=IN_BODY_NEAR)[0]
    pts = pts[np.isfinite(d)]
    if not len(pts):
        return out
    f = body.skin_faces
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    _d, ti = cKDTree((a + b + c) / 3).query(pts, k=8)
    closest, dist = point_tri(pts[:, None, :], a[ti], b[ti], c[ti])
    j = dist.argmin(axis=1)
    r = np.arange(len(pts))
    t = ti[r, j]
    under = ((pts - closest[r, j]) * np.cross(b[t] - a[t], c[t] - a[t])).sum(-1) < 0
    if not under.any():
        return out
    pts, depth, t = pts[under], dist[r, j][under], t[under]
    inside = winding_inside(pts, a, b, c)
    corner = f[t[inside]]                   # the depth goes to the nearest corner of the face it is under
    k = np.linalg.norm(v[corner] - pts[inside][:, None, :], axis=2).argmin(axis=1)
    np.maximum.at(out, corner[np.arange(len(corner)), k], depth[inside])
    return out


def object_depths(v, body: Body, s: Surface) -> np.ndarray:
    """Per body vertex: its depth inside the object (metres, 0 outside)."""
    depth = behind(v, s)
    flagged = np.where(depth > 0)[0]
    if len(flagged):
        wind = winding_inside(v[flagged], s.a, s.b, s.c)
        depth = np.where(crossing_confirmed(v, body, flagged, wind, s), depth, 0.0)
    return np.maximum(depth, object_in_body(v, body, s))


def self_depths(v, body: Body, model: np.ndarray, world: np.ndarray) -> np.ndarray:
    """Per body vertex: how far hand, finger and distal forearm skin goes inside the Sim's own torso, head or legs."""
    arm = body.is_(*[f'{s} {k}' for s in 'LR' for k in ('hand', 'fingers')])
    for s in 'LR':
        elbow = model[body.forearms[s], 3, :3] @ world[:3, :3] + world[3, :3]
        arm |= (body.regions == f'{s} forearm') & (np.linalg.norm(v - elbow, axis=1) > ELBOW_CLEAR)
    other = body.is_('torso', 'head', *[f'{s} {k}' for s in 'LR' for k in ('thigh', 'calf')])
    faces = body.faces[other[body.faces].all(axis=1)]
    out = np.zeros(len(v))
    ai = np.where(arm)[0]
    d = behind(v[ai], Surface(v, faces))
    out[ai] = np.where(d < SELF_NEAR, d, 0.0)
    return out


def robust(depths: np.ndarray) -> float:
    """The K-th largest depth: one vertex alone behind a thin or open face is the sign test failing."""
    d = depths[depths > 0]
    return float(np.sort(d)[-ROBUST_K]) if len(d) >= ROBUST_K else 0.0


# ---- the scene ----
class Thing:
    def __init__(self, z, name: str):
        self.name = name
        self.matrices = z[f'{name}.matrices']
        self.world = z[f'{name}.world'].astype(np.float64)
        rig = rigmod.read(pkg.game().get(pkg.RIG, int(z[f'{name}.rig'])))
        self.body = Body(rig, list(z[f'{name}.parts'])) if f'{name}.parts' in z.files else None
        self.model = objmesh.library().model(int(z[f'{name}.model'])) if f'{name}.model' in z.files else None
        if self.model is not None:
            self.names = rig.names
            self.rest = pose.matrices(rig, pose.rest(rig))

    def surface(self, tick: int, cache: dict) -> Surface:
        """The object's posed mesh at a tick, built again only when its pose changed."""
        m = self.matrices[tick]
        key = (self.name, m.tobytes())
        if key not in cache:
            cache.clear()
            local = objmesh.skin(self.model, self.names, self.rest, m)
            cache[key] = Surface(local @ self.world[:3, :3] + self.world[3, :3], self.model.faces)
        return cache[key]


def measure(things: list[Thing], every: int = 1) -> dict:
    """{sim name: [{'tick', kind: {region: metres}}]} for every tick (or every `every`-th)."""
    sims = [t for t in things if t.body is not None]
    objects = [t for t in things if t.model is not None]
    ticks = min(len(t.matrices) for t in things)
    out = {}
    for sim in sims:
        body = sim.body
        labels = sorted(set(body.regions))
        floor = sim.world[3, 1]
        legs = body.is_(*[f'{s} {k}' for s in 'LR' for k in ('foot', 'calf')])
        feet = {s: np.where(body.regions == f'{s} foot')[0] for s in 'LR'}
        caches = {o.name: {} for o in objects}
        rows, before, slip = [], None, {s: 0.0 for s in 'LR'}
        pops: dict[int, dict[str, float]] = {}
        last: list[np.ndarray] = []
        for tick in range(ticks):
            v = body.vertices(sim.matrices[tick], sim.world)
            last = (last + [v])[-3:]
            if len(last) == 3 and tick - 1 >= BORN:
                jump = np.linalg.norm(last[2] - 2 * last[1] + last[0], axis=1)
                pops[tick - 1] = {lab: robust(jump[body.regions == lab]) for lab in labels}
            for s in 'LR':                  # a foot's floor contact moving along the floor, added up per contact
                if before is None or tick < BORN:
                    continue
                a, b = before[feet[s]], v[feet[s]]
                on = (a[:, 1] - floor < CONTACT_Y) & (b[:, 1] - floor < CONTACT_Y)
                if on.sum() >= 3:
                    step = float(np.median(np.hypot(b[on, 0] - a[on, 0], b[on, 2] - a[on, 2])))
                    slip[s] += step if step > SLIP_NOISE else 0.0
                else:
                    slip[s] = 0.0
            before = v
            if tick % every and tick != ticks - 1:
                continue
            row = {'tick': tick, 'object': {}, 'self': {}, 'floor': {}, 'slide': {}, 'pop': {}}
            depth = np.zeros(len(v))
            for o in objects:
                depth = np.maximum(depth, object_depths(v, body, o.surface(tick, caches[o.name])))
            selfd = self_depths(v, body, sim.matrices[tick], sim.world)
            for lab in labels:
                m = body.regions == lab
                row['object'][lab] = robust(depth[m])
                if lab[2:] in ('forearm', 'hand', 'fingers'):
                    row['self'][lab] = robust(selfd[m])
                low = m & legs
                row['floor'][lab] = float(max(0.0, floor - v[low, 1].min())) if low.any() else 0.0
            for s in 'LR':
                row['slide'][f'{s} foot'] = slip[s]
            rows.append(row)
        for row in rows:
            row['pop'] = pops.get(row['tick'], {})
        out[sim.name] = rows
    return out


def summarize(rows: list[dict], least: float, start: int, pop: float = 15.0) -> dict:
    """{kind: {region: {'ticks', 'worst' (cm), 'at', 'first', 'last'}}} of the values over the threshold."""
    out: dict = {}
    for row in rows:
        for kind in KINDS:
            threshold = {'slide': max(least, 2.0), 'pop': pop}.get(kind, least)
            for lab, value in row[kind].items():
                if value * 100 <= threshold:
                    continue
                tick = row['tick'] - start
                s = out.setdefault(kind, {}).setdefault(lab, {'ticks': 0, 'worst': 0.0, 'at': tick, 'first': tick,
                                                              'last': tick})
                s['ticks'] += 1
                s['last'] = tick
                if value * 100 > s['worst']:
                    s['worst'], s['at'] = round(value * 100, 1), tick
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('scene')
    ap.add_argument('--start', type=int, default=0, help='count ticks from this one')
    ap.add_argument('--json', default='')
    ap.add_argument('--min', type=float, default=0.5, help='cm under which nothing is reported')
    ap.add_argument('--pop', type=float, default=15.0, help='cm under which a jump is not reported')
    ap.add_argument('--every', type=int, default=1, help='measure every n-th tick')
    a = ap.parse_args(argv[1:])
    z = np.load(a.scene)
    if 'packages' in z.files and len(z['packages']):
        pkg.use([str(p) for p in z['packages']])
    things = [Thing(z, key[:-len('.matrices')]) for key in z.files if key.endswith('.matrices')]
    result = measure(things, a.every)
    for name, rows in result.items():
        summary = summarize(rows, a.min, a.start, a.pop)
        print(f'{name}: {len(rows)} ticks measured' + ('' if summary else ', nothing over the threshold'))
        for kind in KINDS:
            for lab, s in sorted(summary.get(kind, {}).items()):
                print(f'  {kind:6} {lab:12} {s["worst"]:5.1f} cm at {s["at"]:4}  {s["ticks"]:4} ticks '
                      f'({s["first"]}..{s["last"]})')
    if a.json:
        Path(a.json).write_text(json.dumps({'start': a.start, 'sims': result}), encoding='utf-8')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
