#!/usr/bin/env python3
"""Drive a deterministic run frame by frame through PS2X_CTL (docs/tas.md).

    from tas_ctl import Game
    with Game('tas/b1-6units.state') as g:   # boots, loads the state, stops there
        g.step(10); g.pad(0x2000); g.step(2); g.pad(0)
        print(g.tick, g.i32(0x12ffe00 + 0x34))
        g.save('/tmp/x.state'); ...; g.load('/tmp/x.state')

The pad given with pad() holds from the frame about to run until changed. Run as a script for a small REPL:
    tas_ctl.py STATE     then type step/pad/peek/save/load lines, or `i32 ADDR`.
"""
import os
import signal
import struct
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.environ.get('PS2X_TAS_BIN') or os.path.join(ROOT, 'PS2Recomp/out/dev-sdl3/ps2xRuntime/ps2EntryRunner')
WORK = os.path.join(ROOT, 'runs/tas-scratch/ctl')


def _guest(sym):
    """'_Z28direct_FUN_00180950_0x180950Ph...' -> '0x180950'."""
    import re
    m = re.search(r'_0x([0-9a-f]+)P', sym)
    return '0x' + m.group(1) if m else sym


class Game:
    def __init__(self, state=None, work=WORK, show=False):
        # one game at a time: never start a second next to a running one (it may be the user's), unless the user
        # said a headless bot may run beside it (PS2X_TAS_BESIDE=1)
        if os.environ.get('PS2X_TAS_BESIDE') != '1' and subprocess.run(['pgrep', '-x', 'ps2EntryRunner'], capture_output=True).returncode == 0:
            raise RuntimeError('a ps2EntryRunner is already running; not starting another')
        os.makedirs(work, exist_ok=True)
        self.work = work
        ctl = os.path.join(work, 'ctl')
        for f in (ctl + '.in', ctl + '.out'):
            if os.path.exists(f):
                os.remove(f)
            os.mkfifo(f)
        mov = os.path.join(work, 'idle.mov')  # a movie keeps the keyboard out of it: no buttons until the end
        with open(mov, 'w', encoding="utf-8") as f:
            f.write('PS2XMOV 1\n99999999 0000\n')
        env = dict(os.environ, PS2X_GS='gpu', PS2X_LANG=os.environ.get('PS2X_TAS_LANG', 'en'), PS2X_DET_PACE=os.environ.get('PS2X_TAS_PACE', '0'), PS2X_MOVIE_PLAY=mov, PS2X_CTL=ctl,
                   PS2X_HIDDEN='0' if show else '1',
                   PS2X_STATE_DIR=os.path.join(work, 'states'))
        self.log = open(os.path.join(work, 'boot.log'), 'w', encoding="utf-8")
        self.p = subprocess.Popen([BIN, os.path.join(ROOT, 'disc/SLPM_659.67')], cwd=work, env=env, stdout=self.log,
                                  stderr=subprocess.STDOUT)
        self.w = open(ctl + '.in', 'w', encoding="utf-8")
        self.r = open(ctl + '.out', 'r', encoding="utf-8")
        self.tick = self._ok()
        self.saved = {}  # path -> frame, for the states this Game saved
        self.inputs = []  # (vsync, buttons, lx, ly, rx, ry) as set with pad(), for writing a movie
        if state:
            self.step(30)  # let the machine come up before loading
            self.load(state)

    def _ok(self):
        line = self.r.readline()
        if not line.startswith('ok'):
            raise RuntimeError(f'ctl: {line!r}')
        return int(line.split()[1])

    def _cmd(self, text):
        self.w.write(text + '\n')
        self.w.flush()

    def step(self, n=1):
        self._cmd(f'step {n}')
        self.tick = self._ok()
        return self.tick

    def pad(self, buttons=0, lx=0x80, ly=0x80, rx=0x80, ry=0x80):
        self._cmd(f'pad {buttons:x} {lx:x} {ly:x} {rx:x} {ry:x}')
        self._ok()
        while self.inputs and self.inputs[-1][0] >= self.tick:
            self.inputs.pop()  # replaced (same frame), or dropped by a load to an earlier frame
        self.inputs.append((self.tick, buttons, lx, ly, rx, ry))

    def write_movie(self, path, since=0):
        """The pad() calls from vsync `since` on, as a movie (each holds until the next)."""
        with open(path, 'w', encoding="utf-8") as f:
            f.write('PS2XMOV 1\n')
            for t, b, lx, ly, rx, ry in self.inputs:
                if t >= since:
                    axes = '' if (lx, ly, rx, ry) == (0x80,) * 4 else f' {lx:02x} {ly:02x} {rx:02x} {ry:02x}'
                    f.write(f'{t} {b:04x}{axes}\n')

    def peek(self, addr, n):
        self._cmd(f'peek {addr:x} {n}')
        return bytes.fromhex(self.r.readline().strip())

    def hash(self, addr=0, n=0x2000000):
        self._cmd(f'hash {addr:x} {n:x}')
        return self.r.readline().strip()

    def i32(self, addr):
        return struct.unpack('<i', self.peek(addr, 4))[0]

    def f32(self, addr):
        return struct.unpack('<f', self.peek(addr, 4))[0]

    def watch(self, addr, n=4, reads=False):
        """Log every write (reads=True: and every read) of EE RAM [addr, addr+n) from now on (one range at a
        time). The range's whole 4 KB pages fault on access, so a busy page slows the game down."""
        self._cmd(f'watch {addr:x} {n:x}' + (' r' if reads else ''))
        self._ok()

    def unwatch(self):
        self._cmd('unwatch')
        self._ok()

    def hits(self):
        """The accesses logged since the last call: [(vsync, function, addr, value, callers)]. function is the
        recompiled function holding the instruction, as a guest address like '0x116ca8' (or the host name when it is
        not a recompiled one); callers are the next functions up the host stack, innermost first."""
        self._cmd('hits')
        rows = []
        while (line := self.r.readline().strip()) != 'end':
            t, off, a, v, *stk = line.split()
            rows.append((int(t), int(off, 16), int(a, 16), int(v, 16), [int(x, 16) - 1 for x in stk]))
        names = {}
        offs = sorted({o for r in rows for o in [r[1]] + r[4]})
        if offs:
            out = subprocess.run(['addr2line', '-f', '-e', BIN] + [hex(o) for o in offs], capture_output=True,
                                 text=True, encoding="utf-8").stdout.split('\n')
            names = {o: _guest(out[2 * i]) for i, o in enumerate(offs)}
        return [(t, names.get(o, hex(o)), a, v, [names.get(x, hex(x)) for x in stk]) for t, o, a, v, stk in rows]

    def dump(self, path):
        self._cmd(f'dump {os.path.abspath(path)}')
        self._ok()

    # Saves are checked: once in a long run the runtime wrote a state under a garbled name ("start.stat`"), and the
    # next load of the real name then went back to an old frame. A save must touch its file; a load must land on the
    # frame that file was saved at (when this Game saved it).
    # A retry goes through a name of another length (the damage seems tied to where the queued string lands).
    def save(self, path):
        path = os.path.abspath(path)
        for k in range(8):
            via = path if k == 0 else f'{path}.{"r" * k}'
            before = os.stat(via).st_mtime_ns if os.path.exists(via) else None
            self._cmd(f'save {via}')
            self.tick = self._ok()
            if os.path.exists(via) and os.stat(via).st_mtime_ns != before:
                if via != path:
                    os.replace(via, path)
                self.saved[path] = self.tick
                return
            print(f'[tas_ctl] save of {path} at {self.tick} did not write it; again', file=sys.stderr, flush=True)
        raise RuntimeError(f'save {path} failed')

    def load(self, path):
        path = os.path.abspath(path)
        if not os.path.exists(path):
            raise FileNotFoundError(path)  # the runtime would just carry on where it is
        for k in range(8):
            via = path
            if k:
                via = f'{path}.{"r" * k}'
                if os.path.exists(via):
                    os.remove(via)
                os.link(path, via)
            self._cmd(f'load {via}')
            self.tick = self._ok()
            if via != path:
                os.remove(via)
            if self.saved.get(path, self.tick) == self.tick:
                break
            print(f'[tas_ctl] load of {path} gave {self.tick}, saved at {self.saved[path]}; again', file=sys.stderr,
                  flush=True)
        else:
            raise RuntimeError(f'load {path} failed')
        while self.inputs and self.inputs[-1][0] >= self.tick:
            self.inputs.pop()

    def close(self):
        try:
            self._cmd('go')
        except BrokenPipeError:
            pass
        if self.p.poll() is None:
            self.p.send_signal(signal.SIGINT)
            try:
                self.p.wait(10)
            except subprocess.TimeoutExpired:
                self.p.kill()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


if __name__ == '__main__':
    with Game(sys.argv[1] if len(sys.argv) > 1 else None) as g:
        print('at', g.tick)
        for line in sys.stdin:
            w = line.split()
            if not w:
                continue
            if w[0] == 'i32':
                print(g.i32(int(w[1], 16)))
            elif w[0] == 'step':
                print(g.step(int(w[1]) if len(w) > 1 else 1))
            elif w[0] == 'pad':
                g.pad(*[int(x, 16) for x in w[1:]])
            elif w[0] == 'peek':
                print(g.peek(int(w[1], 16), int(w[2])).hex())
            elif w[0] in ('save', 'load', 'dump'):
                getattr(g, w[0])(w[1])
                print(g.tick)
