"""Runs The Sims 3 in the background, for test runs on a PC someone is using (the recorder's background mode,
native/recorder/background.cpp): the game window stays behind the others and is never activated, the person's mouse
and keyboard never reach it, the game makes no sound, and the test drives it through the recorder's input.txt.

    python tools/bgrun.py start                 # starts the game (through the elevated helper of TS3PlayTestingTools)
    python tools/bgrun.py send "click 1712 912" "wait 500" "key 49"
    python tools/bgrun.py console "ts3r_rec 6 test"     # opens the cheat console, types the line, Enter
    python tools/bgrun.py shot menu [--width 1600]      # the game's back buffer as out/bg/menu.png
    python tools/bgrun.py log                   # the background lines of TS3Rec.log since start
    python tools/bgrun.py stop                  # ends the game without saving, puts the sound options back

Commands of send (coordinates in the game window's client area, as in the screenshots at full width):
move x y, click x y [hold ms], rclick x y, down vk, up vk, key vk, text <characters>, wait ms, shot name, quit.

Needs TS3Rec.asi installed (tools/install-recorder.ps1) and the elevated helper of TS3PlayTestingTools running
(tools/game-agent.ps1, a separate tool not published here; TS3PLAY_TOOLS names its folder, by default next to this
repository): TS3W.exe runs elevated. start mutes the game in Options.ini (sound effects, music, ambient,
voices; a copy goes to out/bg) and stop puts the file back. Should a game window ever take the foreground, the
recorder gives it back and ends the game itself.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'out' / 'bg'
GAME_DOCS = Path(os.path.expanduser('~')) / 'Documents' / 'Electronic Arts' / 'The Sims 3'
REC_DIR = Path(os.environ.get('TS3REC_DIR') or GAME_DOCS / 'TS3Rec')
OPTIONS = GAME_DOCS / 'Options.ini'
SEND = Path(os.environ.get('TS3PLAY_TOOLS', ROOT.parent / 'TS3PlayTestingTools')) / 'tools' / 'send-command.ps1'
MUTES = ('soundfxmute', 'musicmute', 'ambientmute', 'voicemute')
STATE = OUT / 'log_offset.txt'


def agent(command: str, timeout: int = 60) -> str:
    r = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(SEND),
                        '-Command', command, '-TimeoutSec', str(timeout)], capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f'elevated helper: {r.stderr.strip() or r.stdout.strip()}')
    return r.stdout.strip()


def game_running() -> bool:
    r = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq TS3W.exe', '/NH'], capture_output=True, text=True)
    return 'TS3W.exe' in r.stdout


def log_lines() -> list[str]:
    path = REC_DIR / 'TS3Rec.log'
    if not path.exists():
        return []
    start = int(STATE.read_text()) if STATE.exists() else 0
    with open(path, 'rb') as f:
        f.seek(start)
        return f.read().decode('utf-8', 'replace').splitlines()


def mute() -> None:
    backup = OUT / 'Options.ini'
    if backup.exists():
        raise SystemExit(f'{backup} is still there: a run did not end with stop (put it back by hand or run stop)')
    shutil.copy2(OPTIONS, backup)
    text = OPTIONS.read_text(encoding='utf-8', errors='surrogateescape')
    for key in MUTES:
        text = re.sub(rf'^({key}\s*=\s*)\d+', r'\g<1>1', text, flags=re.M)
    OPTIONS.write_text(text, encoding='utf-8', errors='surrogateescape')


def unmute() -> None:
    backup = OUT / 'Options.ini'
    if backup.exists():
        shutil.copy2(backup, OPTIONS)
        backup.unlink()
        print('sound options put back')


def send(lines: list[str]) -> None:
    path = REC_DIR / 'input.txt'
    for _ in range(100):               # the recorder takes the file every 100 ms
        if not path.exists():
            break
        time.sleep(0.1)
    else:
        raise SystemExit('input.txt was not taken: is the game running with the recorder?')
    tmp = path.with_suffix('.tmp')
    tmp.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    os.replace(tmp, path)


def start() -> None:
    if game_running():
        raise SystemExit('TS3W.exe is already running')
    OUT.mkdir(parents=True, exist_ok=True)
    REC_DIR.mkdir(parents=True, exist_ok=True)
    log = REC_DIR / 'TS3Rec.log'
    STATE.write_text(str(log.stat().st_size if log.exists() else 0))
    print(agent('"agent ok"', 20))
    mute()
    (REC_DIR / 'background.txt').write_text('', encoding='ascii')
    (REC_DIR / 'input.txt').unlink(missing_ok=True)
    print(agent('Start-Game'))
    for _ in range(240):
        time.sleep(0.5)
        lines = log_lines()
        window = [x for x in lines if '[bg] game window' in x]
        if window:
            print(window[0])
            return
        if any('ending the game' in x for x in lines) or (len(lines) and not game_running()):
            break
    print('\n'.join(log_lines()))
    stop()
    raise SystemExit('the game did not show its window in the background')


def stop() -> None:
    if game_running():
        (REC_DIR / 'input.txt').unlink(missing_ok=True)
        send(['quit'])
        for _ in range(100):
            time.sleep(0.2)
            if not game_running():
                break
        else:
            print(agent('Stop-Process -Name TS3W -Force; "TS3W ended"'))
    (REC_DIR / 'background.txt').unlink(missing_ok=True)
    unmute()
    print('game ended')


def shot(name: str, width: int) -> Path:
    from PIL import Image
    bmp = REC_DIR / f'{name}.bmp'
    bmp.unlink(missing_ok=True)
    send([f'shot {name}'])
    for _ in range(100):
        time.sleep(0.1)
        if bmp.exists():
            break
    else:
        raise SystemExit(f'no shot: {log_lines()[-3:]}')
    im = Image.open(bmp).convert('RGB')
    if width and im.width > width:
        im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f'{name}.png'
    im.save(out)
    bmp.unlink()
    return out


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('start')
    sub.add_parser('stop')
    sub.add_parser('log')
    p = sub.add_parser('send')
    p.add_argument('lines', nargs='+')
    p = sub.add_parser('console')
    p.add_argument('line')
    p = sub.add_parser('shot')
    p.add_argument('name')
    p.add_argument('--width', type=int, default=0)
    a = ap.parse_args(argv[1:])
    if a.cmd == 'start':
        start()
    elif a.cmd == 'stop':
        stop()
    elif a.cmd == 'log':
        print('\n'.join(x for x in log_lines() if '[bg]' in x or 'rec]' in x))
    elif a.cmd == 'send':
        send(a.lines)
    elif a.cmd == 'console':   # Ctrl+Shift+C opens the console; the line, then Enter
        send(['down 17', 'down 16', 'key 67', 'up 16', 'up 17', 'wait 1500', f'text {a.line}', 'wait 300', 'key 13'])
    elif a.cmd == 'shot':
        print(shot(a.name, a.width))


if __name__ == '__main__':
    main(sys.argv)
