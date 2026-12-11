"""Runs tools/jazzwalk.py on every driver of tools/jazzcases.txt, in parallel, and prints one line per driver with
its plays, turns and updates (or the error). Needs the recordings in the TS3Rec folder.

    python tools/jazzbattery.py [--jobs 6] [filter]

`filter` keeps the lines that contain it (a recording name, an object, a machine).
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
RECORDINGS = Path.home() / 'Documents' / 'Electronic Arts' / 'The Sims 3' / 'TS3Rec'
KEEP = re.compile(r'^(plays|turns|updates)|Error|no sequence|no choices')


def run(case: list[str]) -> str:
    rec, *args = case
    try:
        p = subprocess.run([sys.executable, str(HERE / 'jazzwalk.py'), str(RECORDINGS / f'{rec}.ts3rec'), *args],
                           capture_output=True, text=True, timeout=3000)
        out = p.stdout + p.stderr
    except subprocess.TimeoutExpired:
        out = 'Error: timeout'
    return f'{" ".join(case)}: ' + ' | '.join(l.strip() for l in out.splitlines() if KEEP.search(l))


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('filter', nargs='?', default='')
    ap.add_argument('--jobs', type=int, default=max(1, (os.cpu_count() or 2) // 2))
    a = ap.parse_args(argv[1:])
    cases = [l.split() for l in (HERE / 'jazzcases.txt').read_text(encoding='utf-8').splitlines()
             if l.strip() and not l.startswith('#') and a.filter in l]
    bad = 0
    with ThreadPoolExecutor(a.jobs) as pool:
        for line in pool.map(run, cases):
            print(line, flush=True)
            bad += any(w in line.lower() for w in ('differ', 'error', 'no sequence', 'no choices'))
    print(f'{len(cases)} drivers, {bad} not equal')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
