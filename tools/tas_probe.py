#!/usr/bin/env python3
"""Probe a deterministic run without watching it (docs/tas.md).

  tas_probe.py run NAME MOVIE [--state FILE] [--secs N] [--frames N] [--dump T,T..] [--save FILE --save-after S | --save-at T]
      Play MOVIE flat out (no pacing, no sound) from power-on, or from --state, into runs/tas-scratch/NAME/:
      frames/ every N frames (0 = none), ram_<T>.bin at the listed frames, boot.log. The run is stopped after
      --secs wall seconds. --save writes a state once --save-after wall seconds have passed (the game must be
      somewhere a few seconds of extra frames don't matter, e.g. waiting on a window).
  tas_probe.py sheet NAME [--from T] [--step K] [--count C] [--out PNG]
      Contact sheet of the captured frames, frame numbers in yellow.
  tas_probe.py units RAM.bin
      Battle units found in a RAM dump: side, LV, HP, AP, CT, position.

Movies are text: `PS2XMOV 1`, then `<frame> <buttons hex> [lx ly rx ry hex]` (docs/tas.md).
"""
import argparse
import os
import signal
import struct
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, 'PS2Recomp/out/dev-sdl3/ps2xRuntime/ps2EntryRunner')
OUT = os.path.join(ROOT, 'runs/tas-scratch')


def run(a):
    out = os.path.join(OUT, a.name)
    os.makedirs(os.path.join(out, 'frames'), exist_ok=True)
    for sub in ('', 'frames'):
        d = os.path.join(out, sub)
        for f in os.listdir(d):
            if f.endswith('.png') or (f.startswith('ram_') and f.endswith('.bin')):
                os.remove(os.path.join(d, f))
    env = dict(os.environ, PS2X_GS='gpu', PS2X_LANG=os.environ.get('PS2X_LANG', 'en'), PS2X_DET_PACE='0',
               PS2X_MOVIE_PLAY=os.path.abspath(a.movie), PS2X_STATE_DIR=os.path.join(out, 'states'))
    if a.frames:
        env.update(PS2X_FRAME_DUMP_DIR=os.path.join(out, 'frames'), PS2X_FRAME_DUMP_EVERY=str(a.frames))
    if a.state:
        env.update(PS2X_STATE_LOAD=os.path.abspath(a.state), PS2X_STATE_LOAD_DELAY=str(a.load_after))
    if a.dump:
        env['PS2X_MOVIE_DUMP'] = a.dump
    if a.save:
        env.update(PS2X_STATE_SAVE=os.path.abspath(a.save), PS2X_STATE_SAVE_DELAY=str(a.save_after))
        if a.save_at:
            env['PS2X_STATE_SAVE_AT'] = str(a.save_at)
    with open(os.path.join(out, 'boot.log'), 'w', encoding="utf-8") as log:
        p = subprocess.Popen([BIN, os.path.join(ROOT, 'disc/SLPM_659.67')], cwd=out, env=env, stdout=log,
                             stderr=subprocess.STDOUT)
        t0 = time.time()
        while time.time() - t0 < a.secs and p.poll() is None:
            time.sleep(0.2)
        if p.poll() is None:
            p.send_signal(signal.SIGINT)
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
    frames = sorted(os.listdir(os.path.join(out, 'frames')))
    dumps = sorted(f for f in os.listdir(out) if f.startswith('ram_'))
    print(f'{out}: {len(frames)} frames (last {frames[-1][6:12] if frames else "-"}), dumps {dumps}')


def sheet(a):
    from PIL import Image, ImageDraw
    d = os.path.join(OUT, a.name, 'frames')
    fs = sorted(f for f in os.listdir(d) if int(f[6:12]) >= a.start)[::a.step][:a.count]
    if not fs:
        sys.exit('no frames')
    w, h, cols = 320, 224, 5
    img = Image.new('RGB', (w * cols, h * ((len(fs) + cols - 1) // cols)))
    for i, f in enumerate(fs):
        im = Image.open(os.path.join(d, f)).convert('RGB').resize((w, h))
        ImageDraw.Draw(im).text((4, 4), f[6:12], fill=(255, 255, 0))
        img.paste(im, ((i % cols) * w, (i // cols) * h))
    out = a.out or os.path.join(OUT, a.name, 'sheet.png')
    img.save(out)
    print(out)


# Battle unit fields (docs/battle-formulas.md): +8 record, +0x30 side, +0x84 x y z, +0x128 LV, +0x12c AP left,
# +0x130 HP, +0x134 SP, +0x138 CT. Units are 0x540 bytes apart in one block.
def units(a):
    ram = open(a.ram, 'rb').read()
    i32 = lambda o: struct.unpack_from('<i', ram, o)[0]
    found = []
    for u in range(0x1000000, min(len(ram), 0x1800000) - 0x540, 0x40):
        side, lv, hp, ap, ct = i32(u + 0x30), i32(u + 0x128), i32(u + 0x130), i32(u + 0x12c), i32(u + 0x138)
        rec = i32(u + 8) & 0x1ffffff
        if side in (1, 2) and 1 <= lv <= 99 and 0 <= hp <= 999 and 0 <= ap <= 7 and 0 <= ct <= 999 \
                and 0x100000 <= rec < 0x1ffffff - 0x400 and 0 < i32(rec + 0x214) <= 99:
            found.append(u)
    # keep the block of units 0x540 apart
    found = [u for u in found if (u - found[0]) % 0x540 == 0] if found else []
    for u in found:
        x, y, z = struct.unpack_from('<fff', ram, u + 0x84)
        print(f'{u:#09x} side {i32(u + 0x30)} rec {i32(u + 8) & 0x1ffffff:#08x} LV {i32(u + 0x128):2d} '
              f'HP {i32(u + 0x130):3d} AP {i32(u + 0x12c)} SP {i32(u + 0x134):3d} CT {i32(u + 0x138):3d} '
              f'pos {x:6.1f} {y:5.1f} {z:6.1f}')


p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
sp = p.add_subparsers(dest='cmd', required=True)
r = sp.add_parser('run')
r.add_argument('name')
r.add_argument('movie')
r.add_argument('--state')
r.add_argument('--load-after', type=float, default=2)
r.add_argument('--secs', type=float, default=30)
r.add_argument('--frames', type=int, default=6)
r.add_argument('--dump')
r.add_argument('--save')
r.add_argument('--save-after', type=float, default=10)
r.add_argument('--save-at', type=int, help='save at this vsync instead of after --save-after seconds')
s = sp.add_parser('sheet')
s.add_argument('name')
s.add_argument('--from', dest='start', type=int, default=0)
s.add_argument('--step', type=int, default=1)
s.add_argument('--count', type=int, default=25)
s.add_argument('--out')
u = sp.add_parser('units')
u.add_argument('ram')
a = p.parse_args()
{'run': run, 'sheet': sheet, 'units': units}[a.cmd](a)
