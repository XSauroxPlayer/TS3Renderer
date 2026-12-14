"""Draws the Sims of a scene tools/scene.py played with their outfits' meshes, skinned by the scene's bone matrices.

    python tools/meshview.py <scene.npz> [--out sheet.png] [--frames 6] [--video out.mp4] [--azim -60] [--elev 12]

Objects with an outfit or an "objd" in the scene are drawn as meshes (most detailed level, flat shading, no textures and
no fat/fit morphs), the others as sticks. A tick is 1/30 s. The camera looks at the middle of the Sims from the
given azimuth and elevation (degrees; azimuth 0 looks along the game's +z).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.collections import LineCollection, PolyCollection  # noqa: E402
import numpy as np  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine import mesh, objmesh, pkg, pose  # noqa: E402
from engine import rig as rigmod  # noqa: E402

TINTS = [(0.55, 0.65, 0.85), (0.9, 0.65, 0.45), (0.6, 0.8, 0.55), (0.85, 0.55, 0.6)]
LIGHT = np.array([0.4, 0.8, -0.45])


class Thing:
    def __init__(self, z, name: str):
        self.name = name
        self.matrices, self.world = z[f'{name}.matrices'], z[f'{name}.world'].astype(np.float64)
        self.parents = list(z[f'{name}.parents'])
        self.mesh = self.model = None
        if f'{name}.parts' in z.files or f'{name}.model' in z.files:
            rig = rigmod.read(pkg.game().get(pkg.RIG, int(z[f'{name}.rig'])))
            self.names = rig.names
            self.rest = pose.matrices(rig, pose.rest(rig))
        if f'{name}.parts' in z.files:
            lib = mesh.library()
            self.mesh = mesh.bind(rig, [g for part in z[f'{name}.parts'] for g in lib.part(int(part))])
        elif f'{name}.model' in z.files:
            self.model = objmesh.library().model(int(z[f'{name}.model']))
            self.mesh = self.model

    def vertices(self, tick: int) -> np.ndarray:
        """World positions of the mesh's vertices, or of the bones without a mesh."""
        m = self.matrices[tick]
        if self.model is not None:
            local = objmesh.skin(self.model, self.names, self.rest, m)
        else:
            local = mesh.skin(self.mesh, self.rest, m) if self.mesh else m[:, 3, :3]
        return local @ self.world[:3, :3] + self.world[3, :3]


def camera(azim: float, elev: float) -> np.ndarray:
    """(3, 3) rows: right, up, forward (into the screen) of a camera turned by azimuth about y, then tilted."""
    a, e = np.radians(azim), np.radians(elev)
    forward = np.array([np.sin(a) * np.cos(e), -np.sin(e), np.cos(a) * np.cos(e)])
    right = np.cross([0.0, 1.0, 0.0], forward)
    right /= np.linalg.norm(right)
    return np.stack([right, np.cross(forward, right), forward])


def draw(ax, things: list[Thing], tick: int, centre: np.ndarray, cam: np.ndarray, half: float) -> None:
    polys, colours, depths = [], [], []
    lines = []
    for k, t in enumerate(things):
        v = (t.vertices(tick) - centre) @ cam.T                 # camera space: x right, y up, z depth
        if t.mesh is None:
            lines += [((v[i, 0], v[i, 1]), (v[p, 0], v[p, 1])) for i, p in enumerate(t.parents) if p >= 0]
            continue
        tri = v[t.mesh.faces]                                   # (f, 3, 3)
        n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
        shade = 0.35 + 0.65 * np.abs(n @ (LIGHT / np.linalg.norm(LIGHT)))
        polys.append(tri[:, :, :2])
        colours.append(shade[:, None] * np.array(TINTS[k % len(TINTS)]))
        depths.append(tri[:, :, 2].mean(1))
    if polys:
        p, c, d = np.concatenate(polys), np.concatenate(colours), np.concatenate(depths)
        order = np.argsort(-d)                                  # far first
        ax.add_collection(PolyCollection(p[order], facecolors=c[order], edgecolors='none', antialiaseds=False))
    if lines:
        ax.add_collection(LineCollection(lines, colors='0.3', linewidths=0.8))
    ax.set_xlim(-half, half)
    ax.set_ylim(-0.15 * half, 1.85 * half)
    ax.set_aspect('equal')
    ax.set_xticks([])
    ax.set_yticks([])


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('scene')
    ap.add_argument('--out', default='')
    ap.add_argument('--frames', type=int, default=6)
    ap.add_argument('--video', default='')
    ap.add_argument('--azim', type=float, default=-60)
    ap.add_argument('--elev', type=float, default=12)
    a = ap.parse_args(argv[1:])
    z = np.load(a.scene)
    if 'packages' in z.files and len(z['packages']):
        pkg.use([str(p) for p in z['packages']])
    things = [Thing(z, key[:-len('.matrices')]) for key in z.files if key.endswith('.matrices')]
    ticks = min(len(t.matrices) for t in things)
    feet = np.array([t.vertices(0).min(0) for t in things]).min(0)
    centre = np.array([t.world[3, :3] for t in things]).mean(0)
    centre[1] = feet[1]
    cam = camera(a.azim, a.elev)
    half = 1.1
    if not (a.out or a.video):
        a.out = str(Path(a.scene).with_suffix('.png'))
    if a.out:
        picks = np.linspace(0, ticks - 1, a.frames).round().astype(int)
        fig, axes = plt.subplots(1, a.frames, figsize=(2.6 * a.frames, 3.2))
        for ax, tick in zip(np.atleast_1d(axes), picks):
            draw(ax, things, tick, centre, cam, half)
            ax.set_title(f'tick {tick}  ({tick / 30:.2f} s)', fontsize=8)
        fig.tight_layout()
        fig.savefig(a.out, dpi=110)
        print(f'sheet: {a.out}')
    if a.video:
        from matplotlib.animation import FFMpegWriter
        fig, ax = plt.subplots(figsize=(5, 5))
        writer = FFMpegWriter(fps=30)
        with writer.saving(fig, a.video, dpi=100):
            for tick in range(ticks):
                ax.cla()
                draw(ax, things, tick, centre, cam, half)
                ax.set_title(f'tick {tick}', fontsize=9)
                writer.grab_frame()
        print(f'video: {a.video}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
