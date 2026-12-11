"""Stick-figure viewer for .ts3rec recordings and for the scenes tools/scene.py plays (.npz): every object drawn as its
bones in world space.

    python tools/view.py <file.ts3rec | scene.npz> [--out sheet.png] [--frames 8] [--objects 0x3EDAFC90,...]
                         [--video out.mp4]

The sheet has one row per object, framed on it (a 2.4 m box; nearby objects show too), with N frames evenly spread over
the recording; --top adds a view from above under each row. The video (ffmpeg on PATH) frames the first object. World space: bone model matrix @ object world matrix (row vectors, translation in row 3, y up).
Shown in a right-handed z-up view as (x, z, y), which keeps the game's handedness (the game is left-handed).
"""
from __future__ import annotations

import argparse
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

import ts3rec  # noqa: E402

COLORS = ['tab:blue', 'tab:orange', 'tab:green', 'tab:red', 'tab:purple', 'tab:brown', 'tab:pink', 'tab:olive']


def world_bones(p: ts3rec.Pose) -> np.ndarray:
    """(n, 3) bone positions in world space."""
    return p.matrices[:, 3, :3] @ p.world[:3, :3] + p.world[3, :3]


class Track:
    """One object's bone positions (n, 3) in world space on a common time axis (seconds from the start)."""

    def __init__(self, label: str, t: np.ndarray, positions: list[np.ndarray], parents: list[int]):
        self.label, self.t, self.positions, self.parents = label, t, positions, parents

    def at(self, t: float) -> np.ndarray:
        return self.positions[int(np.abs(self.t - t).argmin())]


def tracks(rec: ts3rec.Recording, only: set[int] | None) -> list[Track]:
    tied = ts3rec.identify(rec)
    out = []
    for obj, poses in sorted(ts3rec.poses_by_object(rec).items()):
        if not obj or (only and obj not in only):
            continue
        name = tied[obj].name if obj in tied else ''
        rig = rec.rigs.get(poses[0].rig)
        out.append(Track(f'0x{obj:08X} {name}'.strip(),
                         np.array([(p.qpc - rec.marks[0][0]) / rec.qpc_frequency for p in poses]),
                         [world_bones(p) for p in poses],
                         rig.parents if rig else [-1] * poses[0].matrices.shape[0]))
    return out


def scene_tracks(path: str) -> list[Track]:
    """The objects of a scene tools/scene.py played: a tick is 1/30 s."""
    z = np.load(path)
    out = []
    for key in z.files:
        if key.endswith('.matrices'):
            name = key[:-len('.matrices')]
            m, w = z[key], z[f'{name}.world']
            out.append(Track(name, np.arange(len(m)) / 30, [b[:, 3, :3] @ w[:3, :3] + w[3, :3] for b in m],
                             list(z[f'{name}.parents'])))
    return out


def draw(ax, trs: list[Track], t: float, center: np.ndarray, half: float, elev: float, azim: float) -> None:
    for k, tr in enumerate(trs):
        b = tr.at(t) - center
        for i, par in enumerate(tr.parents):
            if par >= 0:
                ax.plot([b[i, 0], b[par, 0]], [b[i, 2], b[par, 2]], [b[i, 1], b[par, 1]], color=COLORS[k % 8], lw=0.8)
    ax.set_xlim(-half, half); ax.set_ylim(-half, half); ax.set_zlim(-0.1, 2 * half - 0.1)
    ax.set_box_aspect((1, 1, 1))
    ax.view_init(elev=elev, azim=azim)
    ax.set_xticks([]); ax.set_yticks([]); ax.set_zticks([])


HALF = 1.2


def frame_on(tr: Track) -> np.ndarray:
    """Box center for an object: middle of its bones over the recording, floor at its lowest bone."""
    pts = np.concatenate(tr.positions[::10])
    lo, hi = pts.min(0), pts.max(0)
    return np.array([(lo[0] + hi[0]) / 2, lo[1], (lo[2] + hi[2]) / 2])


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('rec')
    ap.add_argument('--out', default='')
    ap.add_argument('--frames', type=int, default=8)
    ap.add_argument('--objects', default='')
    ap.add_argument('--video', default='')
    ap.add_argument('--top', action='store_true')
    a = ap.parse_args(argv[1:])
    only = {int(x, 16) for x in a.objects.split(',')} if a.objects else None
    trs = scene_tracks(a.rec) if a.rec.endswith('.npz') else tracks(ts3rec.read(a.rec), only)
    if not trs:
        print('no objects to draw')
        return 1
    end = max(tr.t[-1] for tr in trs)
    if a.out:
        times = np.linspace(0, end, a.frames)
        views = ((12, -60), (89, -90)) if a.top else ((12, -60),)
        rows = len(trs) * len(views)
        fig = plt.figure(figsize=(2.2 * a.frames, 2.4 * rows + 0.6))
        for k, tr in enumerate(trs):
            center = frame_on(tr)
            for v, (elev, azim) in enumerate(views):
                r = k * len(views) + v
                for c, t in enumerate(times):
                    ax = fig.add_subplot(rows, a.frames, r * a.frames + c + 1, projection='3d')
                    draw(ax, trs, t, center, HALF, elev, azim)
                    ax.set_title(f'{tr.label}  {t:.2f} s' if c == 0 and v == 0 else f'{t:.2f} s', fontsize=7)
        fig.legend(handles=[plt.Line2D([], [], color=COLORS[k % 8], label=tr.label) for k, tr in enumerate(trs)],
                   loc='lower center', ncol=min(4, len(trs)), fontsize=7)
        fig.savefig(a.out, dpi=110)
        print(f'sheet: {a.out}')
    if a.video:
        from matplotlib.animation import FFMpegWriter
        fig = plt.figure(figsize=(6, 6))
        ax = fig.add_subplot(projection='3d')
        writer = FFMpegWriter(fps=30)
        center = frame_on(trs[0])
        with writer.saving(fig, a.video, dpi=100):
            for t in np.arange(0, end, 1 / 30):
                ax.cla()
                draw(ax, trs, t, center, HALF, 12, -60 + 20 * t)
                ax.set_title(f'{t:.2f} s', fontsize=9)
                writer.grab_frame()
        print(f'video: {a.video}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
