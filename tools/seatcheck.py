"""How a Sim sits on a seat: does it float over the cushion, sink into it, sit half off it, or rest its arms inside
the armrests? For chairs, sofas, stools and benches from mods (converted or new meshes on the game's seating
scripts), whose seat bones and mesh may not agree; and for a mod's own clips of a seated Sim. Three ways:

    python tools/seatcheck.py --package <mod.package>... [--objd <OBJK instance>...] [--json <file>] [--rows]
    python tools/seatcheck.py --clips --package <mod.package>... [--json <file>] [--rows]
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

Clips (--clips --package, no game run): the packages' adult Sim clips that may play on a Sim seated on a chair, sofa
or stool (seatcheck.may_sit: an IK table on the sit bones of an actor named for a seat, diningChair, sitTemplate,
barStool...; or on the Sim alone and a seated word in the name; not a get in or out, which start or end standing
elsewhere), each package's own copy, posed the same way at 8 times from first to last frame on five base game seats
(dining chairs 364 and 598, living chairs 365 and 506, sofa 53B's middle seat; a clip named for a dining chair only
on those, for a living chair, sofa, couch or loveseat only on those, for a barstool on barstool 3EA). A pose counts
when the thighs point 45 degrees or more from straight down (about 85 in the game's seated loops) and the body is on
the seat; per seat the medians over those poses. A clip named seated or sitting whose Sim keeps straight legs at
every time stands in the seat: an upper body clip of another game (TS2's seated overlays) made into a whole body
clip. Clips that never sit are left out (a standing Sim cleaning a toilet has the toilet's sit_template in its
table). The game's own (2026-12-24): 476 such clips on their seats (1819 seat rows) read gap +0.3..+5.2 cm, cover
0.10.., sink ..9.1 cm, arms ..5.0 cm, but for the snack bowl's seated eat, arms 6-10 cm into the living chairs'
armrests. A clip named for a seat the game's chairs and sofa do not stand for (seatcheck.own_seat: a word of its name
or an actor of its IK table naming a booth, throne, lifeguard chair, rocket bench...) is tried on that seat instead:
up to three objects of the given packages and the installed mods whose script class shares its words
(chairInterrogation: TsmInterrogationChair), on their sit_template bones, or on the object's origin when it has none;
with no such object it is listed as not checked. Of the game's 476 only the 4 lifeguard chair ones are its own seat's.
TS3Medieval (2026-12-24): its interrogation chair's 27 clips on the chair read gap +0.2..+5.2 cm, all fine but one
pose on one of three chairs (cover 0.06); its 18 throne loops and talks on the thrones +2.0..+3.8 cm, fine (as in game). Open for Business: 44 of its 60 such clips are its booth's (not installed
here); of the rest, the seated toasts' listen sequences put the arms 6-10 cm into the armrests, like the snack bowl.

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
import functools
import json
import re
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import animcheck as ac  # noqa: E402
import clipfix  # noqa: E402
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
SEAT_CLASS = re.compile(r'Seating|Chair|Sofa|Loveseat|Stool|(?<!work)Bench|Couch', re.I)   # a workbench is no seat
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

    def load(self, name: str, data: bytes) -> None:
        """Poses `name` from this resource from now on (a package's own copy, not the one the game finds first)."""
        self.clips[name] = (cm.read(data), cm.ik_table(data))

    def clip(self, name: str) -> tuple:
        if name not in self.clips:
            data = pkg.game().get(pkg.CLIP, pkg.clip_instance(name))
            self.clips[name] = (cm.read(data), cm.ik_table(data))
        return self.clips[name]

    def sit(self, name: str, seat_names: list[str], slot: int, seat_model: np.ndarray, t: float = 0.0) -> tuple:
        """(the Sim's model matrices, its world matrix) seated on the seat bone `slot` of a seat at rest (model:
        its bones' model matrices) playing the clip `name` at `t` seconds, as the game poses it: the clip sampled, the body shape
        added, the IK targets of its table on the Sim's own bones and on the seat's (with the seat's suffix: the
        targets of sit_template_02 are _IKtarget_sitTemplate_butt_02...), the root chain solved, then the limbs."""
        clip, table = self.clip(name)
        suffix = seat_names[slot][len(SLOT):] if seat_names[slot].lower().startswith(SLOT) else ''
        index = {n.lower(): i for i, n in enumerate(seat_names)}
        records = [[(SIM_ID, self.rig.names.index(bone), n) if actor == 'x' else
                    (SEAT_ID, index.get((bone + suffix).lower(), index.get(bone.lower(), -1)), n)
                    for n, actor, bone in chain] for chain in table]
        local = pose.sample(self.rig, clip, F(t))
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


# --clips: a mod's own clips for a seated Sim, tried on base game seats: two dining chairs, two living chairs, a
# sofa's middle seat; a clip named for a barstool on a barstool.
DINING_SEATS = ((0x364, 'sit_template'), (0x598, 'sit_template'))
LIVING_SEATS = ((0x365, 'sit_template'), (0x506, 'sit_template'), (0x53B, 'sit_template_02'))
STOOLS = ((0x3EA, 'sit_template'),)
SEATED_NAME = re.compile(r'seated|sitting|_sit|sit_|chair|sofa|couch|loveseat|stool|bench|throne', re.I)
SEAT_ACTOR = re.compile(r'chair|sofa|couch|loveseat|stool|bench|throne|sit|seat', re.I)
TRANSITION = re.compile(r'get_?in|get_?out|sit_?down|stand_?up', re.I)     # they start or end standing elsewhere
SEAT_BONES = ('sit_template', '_iktarget_sittemplate')   # the seat bone, its butt and hand targets
PELVIS = pkg.fnv32('b__pelvis__')
CLIP_STEPS = 8              # poses per clip and seat, first to last frame
THIGH_SEATED = 45.0         # degrees from straight down: a thigh nearer the vertical is a standing Sim's
SAYS_SEATED = re.compile(r'seated|sitting', re.I)
SEAT_WORD = re.compile(r'chair|sofa|couch|loveseat|stool|bench|throne', re.I)
# Seats the base game seats stand for: a clip named for one of them, or for none, is tried on them.
COMMON_SEAT = re.compile(r'dining|dinning|living|sofa|couch|loveseat|barstool|^(chairs?|chair[xyzw]|stool|bench)$', re.I)


def may_sit(name: str, table: list, tracks) -> bool:
    """An adult Sim's clip (clipfix.actor 'a', b__Pelvis__ among its tracks: not the object's half of an a2o pair)
    that may be played on a Sim seated on a chair, sofa or stool, not a get in or out: its IK table (clip.ik_table)
    on the Sim itself and on nothing but the sit bones of an actor named for a seat (diningChair, sitTemplate,
    barStool...; not hotTub, poolBar, a roller coaster's cart), or on the Sim alone with a seated word in the name
    (seated or sitting when the a2o_ object is not a seat: a book read sitting, not a lemonade stand's own seat)."""
    if clipfix.actor(name) != 'a' or PELVIS not in tracks or TRANSITION.search(name):
        return False
    others = {(actor, bone.lower()) for chain in table for _, actor, bone in chain if actor != 'x'}
    if others:
        return all(SEAT_ACTOR.search(actor) and bone.startswith(SEAT_BONES) for actor, bone in others)
    prop = re.search(r'(?:^|_)a2o_([A-Za-z0-9]+)', name)
    if prop and not SEAT_ACTOR.search(prop[1]):
        return bool(SAYS_SEATED.search(name))
    return bool(SEATED_NAME.search(name))


def seated_clips(package: str) -> list[tuple[str, bytes]]:
    """(name, resource) of the package's clips that may_sit, by name; the ones that never put the Sim on a chair are
    dropped later (clip_fit). The resource is the package's own: another package may hold a clip of the same name."""
    out = {}
    for e in pkg.read_index(package):
        if e.type != pkg.CLIP:
            continue
        data = pkg.read(e)
        try:
            c = cm.read(data)
        except Exception:       # a clip this reader does not decode: clipcheck.py says so
            continue
        if may_sit(c.name, cm.ik_table(data), c.tracks):
            out.setdefault(c.name, data)
    return sorted(out.items())


def thigh_angle(rig: rigmod.Rig, model: np.ndarray) -> float:
    """How far the thighs point from straight down (degrees, the mean of both; model matrices, rows): about 85 for
    the game's seated loops, under 10 for a standing Sim."""
    out = []
    for side in 'LR':
        thigh, calf = (rig.names.index(f'b__{side}_{b}__') for b in ('Thigh', 'Calf'))
        d = model[calf][3, :3] - model[thigh][3, :3]
        out.append(np.degrees(np.arccos(np.clip(-d[1] / np.linalg.norm(d), -1.0, 1.0))))
    return float(np.mean(out))


def own_seat(name: str, table: list) -> str | None:
    """The seat a clip is made for when the game's chairs and sofa do not stand for it: a word of its name or an
    actor of its IK table that names a seat other than a dining or living chair, sofa, loveseat, stool or bench
    (Open for Business's chairBooth, a throne, a rocket bench). None for a common seat, or for none."""
    words = re.split(r'_', name) + [actor for chain in table for _, actor, _ in chain if actor != 'x']
    for word in words:
        if SEAT_WORD.search(word) and not COMMON_SEAT.search(word):
            return word
    return None


def _words(text: str) -> set[str]:
    """The lower-case words of a camel-case or underscored name: TsmInterrogationChair -> tsm, interrogation, chair."""
    return {w.lower() for w in re.findall(r'[A-Z]?[a-z]+|[A-Z]+(?![a-z])|[0-9]+', text)}


@functools.lru_cache(maxsize=1)
def mod_objects() -> tuple[tuple[int, str], ...]:
    """(OBJK instance, script class) of every object of the packages given to pkg.use and the installed mods."""
    out = []
    for path in pkg.mod_packages():
        try:
            for e in pkg.read_index(path):
                if e.type == objmesh.OBJK:
                    m = OBJK_CLASS.search(pkg.read(e))
                    if m:
                        out.append((e.instance, m.group().decode()))
        except (OSError, ValueError):
            continue
    return tuple(out)


def seat_objects(seat: str, objects=None, most: int = 3) -> list[tuple[int, str]]:
    """Up to `most` objects whose script class shares the words of a clip's own seat (chairInterrogation:
    TsmInterrogationChair; throne: TsmThrone), the seat word among them, most shared first: all of them when the
    seat is one word, two otherwise (tinkerRocketBench: RocketBench, not TinkerHandRocket)."""
    want = _words(seat)
    need, seat_words = min(2, len(want)), {w for w in want if SEAT_WORD.search(w)}
    found = []
    for o, c in mod_objects() if objects is None else objects:
        shared = want & _words(c.rsplit('.', 1)[-1])
        if len(shared) >= need and seat_words <= shared:
            found.append((-len(shared), o, c))
    return [(o, c) for _, o, c in sorted(found, key=lambda f: f[0])[:most]]


def seats_for(name: str) -> tuple:
    """The base game seats a clip is tried on, by its name: a barstool's (or a bar's), a dining chair's, a living chair's or sofa's,
    else every chair and the sofa."""
    low = name.lower()
    if 'barstool' in low or re.search(r'(^|_)bar(_|$)', low):     # at a bar: on its stools
        return STOOLS
    if 'dining' in low:
        return DINING_SEATS
    if re.search(r'living|sofa|couch|loveseat', low):
        return LIVING_SEATS
    return DINING_SEATS + LIVING_SEATS


def clip_fit(name: str, sitter: Sitter, steps: int = CLIP_STEPS, seats_: list | None = None) -> list[dict]:
    """The clip on each of its seats ((OBJK instance, seat bone); default its base game seats, seats_for), at
    `steps` times: per seat the
    median gap, cover, sink and arms over the times the Sim sits on the seat (thighs THIGH_SEATED or more from
    straight down, the body on the seat), and how many they are. A clip named seated or sitting whose Sim stands with
    straight legs at every time gets a row with the fault that it stands in the seat (an upper body clip of another
    game, played on the whole body; the game's own clips with a seat bone in the table and straight legs clean a
    toilet or mend a chair). [] otherwise: not a seated clip."""
    clip, _ = sitter.clip(name)
    lib = objmesh.library()
    body = sitter.body
    seat_points, arms = body.is_(*SEAT), body.is_(*ARMS)
    out = []
    for objd, bone in seats_for(name) if seats_ is None else seats_:
        rig = rigmod.read(pkg.game().get(pkg.RIG, lib.rig(objd)))
        model = lib.model(objd)
        rest = pose.matrices(rig, pose.rest(rig)).astype(np.float64)
        s = ac.Surface(objmesh.skin(model, rig.names, rest, rest), model.faces)
        found, standing = [], 0
        for t in np.linspace(0.0, clip.duration, steps):
            m, world = sitter.sit(name, rig.names, rig.names.index(bone), rest, float(t))
            if thigh_angle(sitter.rig, m) < THIGH_SEATED:
                standing += 1
                continue
            v = body.vertices(m, world)
            f = seated(v[seat_points], s.a, s.b, s.c)
            if f:
                depth = ac.object_depths(v, body, s)
                found.append((f['gap_cm'], f['cover'], ac.robust(depth[seat_points]) * 100,
                              ac.robust(depth[arms]) * 100))
        if found:
            gap, cover, sink, arm = (float(np.median(c)) for c in zip(*found))
            out.append({'seat': f'{objd:X} {bone}', 'on_seat': f'{len(found)}/{steps}', 'gap_cm': gap,
                        'cover': cover, 'sink_cm': sink, 'arms_cm': arm, 'faults': faults(gap, cover, sink, arm)})
        elif standing == steps and SAYS_SEATED.search(name):
            out.append({'seat': f'{objd:X} {bone}', 'on_seat': f'0/{steps}', 'gap_cm': float('nan'), 'cover': 0.0,
                        'sink_cm': float('nan'), 'arms_cm': float('nan'),
                        'faults': ['stands in the seat (straight legs at every time: an upper body clip played on '
                                   'the whole body)']})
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


def seat_results(path: str, sitter: Sitter, wanted: set[int] = frozenset()) -> list[dict]:
    """Per seat of the package (all, or the OBJK instances `wanted`): {'name', 'rows', 'line', 'faulted', 'error'},
    `line` the summary the command prints."""
    out = []
    for objd, cls in seats(path):
        if wanted and objd not in wanted:
            continue
        name = f'{Path(path).name} {objd:016X} {cls.rsplit(".", 1)[-1]}'
        item = {'name': name, 'rows': [], 'faulted': False, 'error': False}
        out.append(item)
        try:
            rows = fit(objd, cls, sitter)
        except Exception as e:      # no mesh, one whose positions do not decode, a rig or clip it cannot read
            item.update(line=f'{name}: could not be checked ({type(e).__name__}: {e})', error=True)
            continue
        if not rows:
            item['line'] = f'{name}: not checked (no sit_template bone, or a lounge chair)'
            continue
        wrong = [f"{r['slot']} {r['posture']}: {'; '.join(r['faults'])}" for r in rows if r['faults']]
        span = lambda k: (f"{min(r[k] for r in rows):+.1f}..{max(r[k] for r in rows):+.1f}"
                          if all(np.isfinite(r[k]) for r in rows) else 'off')
        own = '' if cls.startswith(SEATING) else (' (not one of the game\'s Seating classes: its script may play '
                                                  'its own clips instead of these loops)')
        item.update(rows=rows, faulted=bool(wrong),
                    line=f"{name}: {len(rows)} seat poses, gap {span('gap_cm')} cm, cover "
                         f"{min(r['cover'] for r in rows):.2f}.., sink ..{max(r['sink_cm'] for r in rows):.1f} cm, "
                         f"arms ..{max(r['arms_cm'] for r in rows):.1f} cm: {' | '.join(wrong) or 'fine'}{own}")
    return out


def offline(a) -> int:
    pkg.use(a.package)
    sitter = Sitter()
    wanted = {int(x, 16) for x in a.objd}
    report, bad = {}, 0
    for path in a.package:
        for item in seat_results(path, sitter, wanted):
            if item['rows']:
                report[item['name']] = item['rows']
            if a.rows:
                for r in item['rows']:
                    print(f"  {r['slot']} {r['posture']}: gap {r['gap_cm']:+5.1f} cm cover {r['cover']:.2f} sink "
                          f"{r['sink_cm']:4.1f} cm arms {r['arms_cm']:4.1f} cm {'; '.join(r['faults'])}")
            bad += item['faulted']
            print(item['line'])
    save(a.json, report)
    return 1 if bad else 0


def grouped(rows: list[dict]) -> list[str]:
    """The faults of a clip's seat rows, one line per kind: its numbers as a range, the seats it is on."""
    kinds: dict[str, tuple[list[float], list[str]]] = {}
    for r in rows:
        for f in r['faults']:
            text = f.split(' (')[0] if f.startswith('stands') else f
            number = re.search(r'\d+\.\d+', text)
            kind = re.sub(r'\d+\.\d+', '{}', text, count=1)
            kinds.setdefault(kind, ([], []))
            if number:
                kinds[kind][0].append(number.group())
            kinds[kind][1].append(r['seat'].split()[0])
    out = []
    for kind, (numbers, seats_) in kinds.items():
        if numbers:
            lo, hi = min(numbers, key=float), max(numbers, key=float)
            kind = kind.format(lo if lo == hi else f'{lo}..{hi}')
        out.append(f"{kind} ({'every seat' if len(seats_) == len(rows) else 'seats ' + ', '.join(seats_)})")
    return out


def _seat_bones(objd: int) -> list[str]:
    """The sit_template bones of an object's rig, else its root bone (an object's own seat with no sit_template,
    such as TS3Medieval's thrones, seats the Sim on the object's origin); [] when its rig cannot be read."""
    try:
        rig = rigmod.read(pkg.game().get(pkg.RIG, objmesh.library().rig(objd)))
    except Exception:  # noqa: BLE001 - no rig, or a Granny 2 one
        return []
    return [n for n in rig.names if n.lower().startswith(SLOT)] or rig.names[:1]


def clip_results(path: str, sitter: Sitter) -> list[dict]:
    """Per clip of the package that may play on a seated Sim and sits on some seat: {'name', 'rows', 'line',
    'faulted', 'error'}, `line` the summary the command prints."""
    out = []
    for name, data in seated_clips(path):
        seat = own_seat(name, cm.ik_table(data))
        on = None
        if seat:
            objects = seat_objects(seat)
            on = [(o, bone) for o, _ in objects for bone in _seat_bones(o)]
            if not on:
                out.append({'name': name, 'rows': [], 'faulted': False, 'error': False,
                            'line': f'{name}: not checked (made for its own seat, {seat}, and no installed or given '
                                    'object whose rig reads is that seat)'})
                continue
        try:
            sitter.load(name, data)
            rows = clip_fit(name, sitter, seats_=on)
        except Exception as e:      # a clip or seat this reader does not decode
            out.append({'name': name, 'rows': [], 'faulted': False, 'error': True,
                        'line': f'{name}: could not be checked ({type(e).__name__}: {e})'})
            continue
        if not rows:
            if seat:
                out.append({'name': name, 'rows': [], 'faulted': False, 'error': False,
                            'line': f'{name}: never seated on its own seat ({seat}): not a seated clip there'})
            continue                # never on a chair: not a seated clip
        wrong = grouped(rows)
        sat = [r for r in rows if np.isfinite(r['gap_cm'])]
        span = lambda k: f"{min(r[k] for r in sat):+.1f}..{max(r[k] for r in sat):+.1f}"
        measured = (f"gap {span('gap_cm')} cm, cover {min(r['cover'] for r in sat):.2f}.., sink "
                    f"..{max(r['sink_cm'] for r in sat):.1f} cm, arms ..{max(r['arms_cm'] for r in sat):.1f} cm"
                    if sat else 'never seated')
        where = f' on its own seat ({seat})' if seat else ''
        out.append({'name': name, 'rows': rows, 'faulted': bool(wrong), 'error': False,
                    'line': f"{name}: {len(rows)} seats{where}, {measured}: {' | '.join(wrong) or 'fine'}"})
    return out


def clips(a) -> int:
    pkg.use(a.package)
    sitter = Sitter()
    report, bad = {}, 0
    for path in a.package:
        for item in clip_results(path, sitter):
            if item['rows']:
                report[item['name']] = item['rows']
            if a.rows:
                for r in item['rows']:
                    print(f"  {r['seat']} (on it {r['on_seat']}): gap {r['gap_cm']:+5.1f} cm cover {r['cover']:.2f} "
                          f"sink {r['sink_cm']:4.1f} cm arms {r['arms_cm']:4.1f} cm {'; '.join(r['faults'])}")
            bad += item['faulted']
            print(item['line'])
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
    ap.add_argument('--clips', action='store_true')
    ap.add_argument('--from', dest='start', type=float, default=0.0)
    ap.add_argument('--every', type=int, default=3)
    ap.add_argument('--json')
    ap.add_argument('--rows', action='store_true')
    a = ap.parse_args(argv[1:])
    if bool(a.npz) == bool(a.package):
        ap.error('give a recording npz or --package')
    if a.clips and not a.package:
        ap.error('--clips goes with --package')
    return (clips if a.clips else offline)(a) if a.package else recorded(a)


if __name__ == '__main__':
    sys.exit(main(sys.argv))
