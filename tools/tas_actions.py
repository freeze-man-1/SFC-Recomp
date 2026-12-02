#!/usr/bin/env python3
"""Battle actions that find their own input frames from RAM (docs/tas.md).

Nothing here is a fixed frame number. A press is made at the earliest frame the game takes it: the frame where tapping
the button changes RAM compared with not tapping (an ignored press changes nothing at all). So when something earlier
in a run changes, every later press finds its new frame by itself.

    from tas_ctl import Game
    from tas_actions import *
    with Game('tas/b1-6units.state') as g:
        start_turn(g, 'Sato'); move_to(g, 'Sato', 'Z6', 13); attack(g, 'Sato', 3); end_turn(g, 'Sato')
        g.write_movie('tas/x.mov')
"""
import math
import os
import struct

from tas_battle import BATTLE, NAMES, UNITS

U = {n: UNITS + i * 0x540 for i, n in enumerate(NAMES)}
C, X, SQ, L, R = 0x2000, 0x4000, 0x8000, 0x80, 0x20
MENU, PICKED, CUR = 0x11fff28, 0x11fff1c, 0x11fff18   # command menu open, item picked, cursor (0 Attack .. 5 End)
ST_CONTROL, ST_ATTACK, ST_DONE = 3, 9, 15                # unit state word u+0x34
# What a taken press is judged on: RAM below the stack. The stack (top of RAM) can differ by a word or two even when
# the game ignores a press, which made ignored dialogue presses look taken.
JUDGE = (0, 0x1f00000)
TMP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'runs/tas-scratch/ctl')


def state(g, n):
    return g.i32(U[n] + 0x34)


BASE = [0]  # buttons held under everything else (start_turn holds Square through enemy turns)


def tap(g, b, hold=2):
    g.pad(b | BASE[0])
    g.step(hold)
    g.pad(BASE[0])


RELEASE = 2  # frames with the button up before a new tap: a tap right after a release reads as one long hold


def first_free(g):
    """Frames to wait from now before a new tap may start (0 if the pad has been up long enough)."""
    last = next((t for t, b, *_ in reversed(g.inputs) if b & ~BASE[0]), None)
    if last is None:
        return 0
    up = next((t for t, b, *_ in g.inputs if t > last and not b & ~BASE[0]), None)
    return 0 if up is None else max(0, up + RELEASE - g.tick)


SEARCH = [False]  # True: find each press's earliest frame by rewinding; False: just press until the game takes it
LEARNED = {}  # key -> frames from the call to the earliest taken tap, found once by searching


def press_asap(g, b, hold=2, k=10, limit=4000, ok=None, key=None):
    """Tap b at the earliest frame from now where the game takes it. Returns that frame.
    Taken = ok(g) within k frames of the tap (or, without ok, RAM k frames later differs from not tapping).

    With a key (a press that comes the same number of frames after the same kind of moment every time, like the
    End-turn presses), the first call searches and remembers the delay. Later calls tap at that delay straight away
    and only watch RAM, a frame at a time, until ok(g): no rewinding. If the delay is later than the earliest
    allowed frame, one try a frame earlier makes sure it is still the earliest. If the remembered delay fails, it
    searches again. A search leaves the game just after the tap; a remembered tap leaves it where ok(g) came true."""
    t0 = g.tick
    if not SEARCH[0] and ok is not None:
        # no rewinding: tap, watch for ok, tap again (an ignored tap changes nothing)
        if first_free(g):
            g.step(first_free(g))
        while g.tick - t0 < limit:
            t = g.tick
            tap(g, b, hold)
            for _ in range(k):
                g.step(1)
                if ok(g):
                    return t
            if first_free(g):
                g.step(first_free(g))
        raise RuntimeError(f'nothing takes {b:#x} within {limit} frames of {t0}')
    if key is not None and ok is not None and key in LEARNED:
        lo = first_free(g)
        d = max(LEARNED[key], lo)
        tmp = os.path.join(TMP, 'asap.state')
        g.save(tmp)
        earlier = False
        if d > lo:  # could it be taken a frame sooner this time?
            g.step(d - 1)
            tap(g, b, hold)
            for _ in range(k):
                g.step(1)
                if ok(g):
                    earlier = True
                    break
            g.load(tmp)
        if not earlier:
            if d:
                g.step(d)
            tap(g, b, hold)
            for _ in range(k):
                g.step(1)
                if ok(g):
                    return t0 + d
            g.load(tmp)
    t = _search(g, b, hold, k, limit, ok)
    if key is not None:
        LEARNED[key] = t - t0
    return t


def _search(g, b, hold, k, limit, ok):
    tmp = os.path.join(TMP, 'asap.state')
    g.save(tmp)
    t0 = g.tick
    idle = {}

    def taken(d):
        if ok is None and d not in idle:
            g.load(tmp)
            g.step(d + hold + k)
            idle[d] = g.hash(*JUDGE)
        g.load(tmp)
        if d:
            g.step(d)
        tap(g, b, hold)
        g.step(k)
        return ok(g) if ok else g.hash(*JUDGE) != idle[d]

    lo, hi = first_free(g) - 1, first_free(g)
    while not taken(hi):
        lo, hi = hi, max(hi + 1, hi * 2)
        if hi > limit:
            g.load(tmp)
            raise RuntimeError(f'nothing takes {b:#x} within {limit} frames of {t0}')
    while hi - lo > 1:
        m = (lo + hi) // 2
        if taken(m):
            hi = m
        else:
            lo = m
    g.load(tmp)
    if hi:
        g.step(hi)
    tap(g, b, hold)
    return t0 + hi


# Event dialogue (docs/battle-ram.md). The manager list (0x17bc08 walks it each frame) holds the dialogue objects;
# each object steps its messages in 0x17ad30, and Circle counts only while the current message is in phase 3 (text
# typing: Circle shows the rest) or 4 (shown: Circle closes it).
DLG_LIST = 0xc05680   # chapter 1 battle 1: +0 array of dialogue objects, +4 count, +8 any active


def dialog_phase(g):
    """The phase (3 or 4) of a message waiting on Circle, or 0."""
    arr, cnt = g.i32(DLG_LIST) & 0x1ffffff, g.i32(DLG_LIST + 4)
    if not 0 < cnt < 64:
        return 0
    raw = g.peek(arr, 4 * cnt)
    for i in range(cnt):
        d = int.from_bytes(raw[4 * i:4 * i + 4], 'little') & 0x1ffffff
        if not d:
            continue
        active, done, cur = struct.unpack('<iiI', g.peek(d + 0x10, 12))
        if active and not done and cur:
            ph = g.i32((cur & 0x1ffffff) + 0x1c)
            if ph in (3, 4):
                return ph
    return 0


def active(g):
    """The unit whose turn it is (battle+0x690), by name, or None."""
    a = g.i32(BATTLE + 0x690) & 0x1ffffff
    return next((k for k, v in U.items() if v == a), None)


def controllable(g):
    n = active(g)
    return n if n and g.i32(U[n] + 0x30) == 1 and state(g, n) == ST_CONTROL and g.i32(PICKED) == 0 else None


def start_turn(g, limit=6000, search=False):
    """Run on to the next party unit's control, one frame at a time without rewinding: Circle goes in on the first
    frame a dialogue message takes it (dialog_phase, read from RAM). search=True finds each press by trying frames
    and rewinding instead (the old way)."""
    if not search:
        BASE[0] = SQ  # fast-forward enemy actions
        g.pad(SQ)
        t0 = g.tick
        while not controllable(g):
            if g.tick - t0 > 40000:
                raise RuntimeError(f'no party control within 40000 frames of {t0}')
            if dialog_phase(g) and first_free(g) == 0:
                tap(g, C)  # a message waits on Circle (DialogueStepMessage): take it on this frame
            else:
                g.step(1)
        BASE[0] = 0
        g.pad(0)
        return controllable(g)
    return _start_turn_search(g, limit)


def _start_turn_search(g, limit=6000):
    """Get through whatever stands before the next party unit's control (turn banner, tutorial lines), tapping Circle
    as soon as each line takes it (only while no unit is starting its turn), and stop on the first frame a party
    unit is controllable. Returns its name. Enemy turns in between are not handled here."""
    tmp, at = os.path.join(TMP, 'start.state'), os.path.join(TMP, 'start_d.state')
    BASE[0] = SQ  # fast-forward enemy actions while waiting
    g.pad(SQ)
    while not controllable(g):
        g.save(tmp)
        t0 = g.tick

        def event(d):
            g.load(tmp)
            if d:
                g.step(d)
            if controllable(g):
                return 'control'
            n = active(g)
            if n and state(g, n) != 0:
                return None  # turn intro (state 2) or ending: only wait; a Circle here can carry over
            g.step(12)
            idle = g.hash(*JUDGE)
            g.load(tmp)
            if d:
                g.step(d)
            tap(g, C)
            g.step(10)
            return 'press' if g.hash(*JUDGE) != idle else None

        lo, hi = first_free(g) - 1, first_free(g)
        while event(hi) is None:
            lo, hi = hi, max(hi + 1, hi * 2)
            if hi > limit:
                raise RuntimeError(f'{n}: no control and no taken press within {limit} frames of {t0}')
        while hi - lo > 1:
            m = (lo + hi) // 2
            if event(m) is None:
                lo = m
            else:
                hi = m
        kind = event(hi)  # leaves the game after the tap for 'press'; redo it cleanly
        g.load(tmp)
        if hi:
            g.step(hi)
        if kind == 'press':
            tap(g, C)
    BASE[0] = 0
    g.pad(0)
    return controllable(g)


def menu(g, n, key=None):
    if g.i32(MENU) == 1:
        return
    press_asap(g, C, ok=lambda g: g.i32(MENU) == 1, key=key and key + '-menu')


def cursor_to(g, idx, key=None):
    cur = g.i32(CUR)
    while cur != idx:
        b = L if (cur - idx) % 6 <= 3 else R
        want = (cur - 1) % 6 if b == L else (cur + 1) % 6
        press_asap(g, b, k=2, ok=lambda g, w=want: g.i32(CUR) == w, key=key and f'{key}-cur{cur}-{want}')
        cur = want


def pick(g):
    press_asap(g, C, k=2, ok=lambda g: g.i32(PICKED) == 1)


BATTLE_PHASE = BATTLE + 0x80  # SetBattlePhase 0x13ab38: 2 free control, 4 aiming, 6 attacking, 41 the killing blow
BATTLE_WON = BATTLE + 0x7a4   # set to 1 by BattleMain 0x12ae98 about 90 frames after the last enemy falls; stays 1
                              # through the results (loot) screen


def wait_ready(g, n, limit=3000):
    """After an attack: until n takes commands again (state 3, or 4 = its menu already open again, as after a kill
    in run 10), or its turn is over (15, or another unit active). Event text in between is skipped."""
    t0 = g.tick
    while True:
        st = state(g, n)
        if (g.i32(PICKED) == 0 and st in (ST_CONTROL, 4)) or st == 15 or active(g) != n:
            return
        if g.i32(BATTLE_WON) or all(g.i32(U[z] + 0x130) <= 0 for z in U if z[0] == 'Z' and z[1:].isdigit()):
            return  # the last enemy fell: the battle is won and the unit never takes commands again
        if g.tick - t0 > limit:
            raise RuntimeError(f'{n} not ready again within {limit} frames of {t0} (state {st})')
        if dialog_phase(g):
            tap(g, C)
        else:
            g.step(1)


def attack(g, n, level):
    """Attack with a level 1-3 charge; returns the frame Circle was released."""
    hold = {1: 2, 2: 42, 3: 92}[level]
    menu(g, n)
    cursor_to(g, 0)
    pick(g)
    t = press_asap(g, C, hold=hold, k=12, ok=lambda g: state(g, n) == ST_ATTACK)
    wait_ready(g, n)
    return t + hold


def end_turn(g, n, idle=False):
    """idle: called on the frame the unit got control (it does nothing else this turn). Those presses always come at
    the same delays, so after the first such turn they are made without searching (press_asap key)."""
    key = 'idle' if idle else None
    menu(g, n, key)
    cursor_to(g, 5, key)
    press_asap(g, C, k=30, ok=lambda g: state(g, n) == ST_DONE, key=key and key + '-end')
    while state(g, n) != ST_DONE:  # no input matters until then
        g.step(1)


def pos(g, n):
    return g.f32(U[n] + 0x84), g.f32(U[n] + 0x88), g.f32(U[n] + 0x8c)


CAMERA_YAW = 0xbbe718  # degrees: 360 in the opening view; the stick is turned with the camera (also at 0xbbe71c)


def stick(g, dx, dz, k=127):
    """Stick (lx, ly) that walks the unit toward world (dx, dz). In the opening view stick left = +x and up = +z;
    the camera turns the stick with it: world angle = that angle + (360 - yaw)."""
    yaw = g.f32(CAMERA_YAW)
    a = math.atan2(dz, dx) - math.radians(360 - yaw)
    return max(0, min(255, round(0x80 - k * math.cos(a)))), max(0, min(255, round(0x80 - k * math.sin(a))))


def move_to(g, n, target, stop=0.5, limit=1500):
    """Run n toward target (a unit name or an (x, y, z) point) until within stop units (x/z), holding the stick
    toward it (which also makes the unit hop up ledges). Camera at its default: stick right = -x, down = -z.
    Units block each other: when n stops getting closer, it steers 60 degrees to one side (then the other) for a
    while to get round."""
    t0 = g.tick
    side, detour, best, since = 1, 0, None, t0
    while g.tick - t0 < limit:
        x, _, z = pos(g, n)
        tx, _, tz = pos(g, target) if isinstance(target, str) else target
        dx, dz = tx - x, tz - z
        d = math.hypot(dx, dz)
        if d <= stop:
            break
        if best is None or d < best - 0.2:
            best, since = d, g.tick
        elif g.tick - since > 12 and not detour:
            detour, side, since = 24, -side, g.tick
        if detour:
            a = math.radians(60) * side
            dx, dz = dx * math.cos(a) - dz * math.sin(a), dx * math.sin(a) + dz * math.cos(a)
            detour -= 1
            if not detour:
                best = None
        g.pad(0, *stick(g, dx, dz))
        g.step(1)
    g.pad(0)
    return math.hypot(*(a - b for a, b in zip(pos(g, n)[::2], (pos(g, target) if isinstance(target, str) else target)[::2])))


EXTRA_MENU = 0x11fff04  # pointer to the Extra (skill) submenu object: +0x78 open, +0x60 cursor (sp-skills.md)
AIM_TARGET, AIM_OFFSET = BATTLE + 0x694, BATTLE + 0x838  # aimed unit; shape-4 aim point - caster (x, y, z floats)
TARGETS, TARGET_COUNT = BATTLE + 0x69c, BATTLE + 0x6c4


def skill(g, n, target=None, limit=150, slot=1):
    """Cast n's special in slot 1-3 (Extra; slot k costs k AP + 100*k SP): menu item 1, Circle, Right to the slot
    (the submenu cursor is +0x60), Circle, then (shape 4) steer the aim point onto target with the stick until it is
    the first in the target list, and Circle. False (backed out with Cross) if no target could be had."""
    menu(g, n)
    cursor_to(g, 1)
    press_asap(g, C, k=30, ok=lambda g: g.i32(g.i32(EXTRA_MENU) & 0x1ffffff) and
               g.i32((g.i32(EXTRA_MENU) & 0x1ffffff) + 0x78) == 1)
    sub = g.i32(EXTRA_MENU) & 0x1ffffff
    for _ in range(12):
        if g.i32(sub + 0x60) == slot - 1:
            break
        tap(g, R if g.i32(sub + 0x60) < slot - 1 else L)
        g.step(6)
    if g.i32(sub + 0x60) != slot - 1:
        raise RuntimeError(f'{n} Extra cursor stuck at {g.i32(sub + 0x60)}, wanted slot {slot}')
    press_asap(g, C, k=60, ok=lambda g: g.i32(BATTLE + 0x80) == 4)
    t0 = g.tick
    want = U[target] if target else None
    while g.tick - t0 < limit:
        first = g.i32(TARGETS) & 0x1ffffff if g.i32(TARGET_COUNT) else None
        d = 0.0
        if want is not None:
            # aim point should sit on the target: offset = target - caster (the game clamps it to the range)
            ox, _, oz = struct.unpack('<fff', g.peek(AIM_OFFSET, 12))
            tx, _, tz = pos(g, target)
            cx, _, cz = pos(g, n)
            dx, dz = tx - cx - ox, tz - cz - oz
            d = math.hypot(dx, dz)
        # the list right after aiming opens can still be the last attack's (run 26: Skeleton D's shot "on Z0" went
        # to Z1 at the default aim point), so it also needs a few frames and the aim point on the target
        if first and g.tick - t0 >= 4 and (want is None or (first == want and d <= 4)):
            break
        if want is not None:
            g.pad(0, *stick(g, dx, dz, 127 if d > 6 else 60))
        g.step(1)
    g.pad(0)
    first = g.i32(TARGETS) & 0x1ffffff if g.i32(TARGET_COUNT) else None
    if not first or (want is not None and first != want):
        press_asap(g, X, k=20, ok=lambda g: g.i32(BATTLE + 0x80) != 4)
        return False
    press_asap(g, C, k=20, ok=lambda g: g.i32(BATTLE + 0x80) != 4)
    wait_ready(g, n)
    return True
