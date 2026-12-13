#!/usr/bin/env python3
"""Pull each press of a battle input plan as early as it still works (docs/tas.md).

  tas_search.py PLAN.json OUT.mov

PLAN.json:
  {"state": "tas/b1-6units.state", "start": 7360,
   "steps": [{"unit": "0x12ffe00", "presses": [[7400, "2000"], [8000, "2000"], [8080, "0080"], [8140, "2000"]]}, ...]}

Each step is one unit's turn, given as presses that are known to end it (absolute vsyncs, generous). A step has
worked when the unit's turn is over at the check frame (u+0x34 = 15, or its CT set again). It runs on one game
through PS2X_CTL (tools/tas_ctl.py), loading states instead of rebooting. Press by press, the search first tries
dropping the press, then the smallest gap after the previous one that still works, with the step's later presses
kept at their original spacing. After each step a state is saved there so the next step starts close by. Presses are
held HOLD frames. The result is written as a movie, the gaps found to OUT.mov.log.
"""
import json
import os
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tas_ctl import Game  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.path.join(ROOT, 'runs/tas-scratch/search')
HOLD, MIN_GAP, SETTLE = 2, 4, 150


def play(state, presses, until, save=None):
    """From state, make the presses on the shared Game and run to vsync until (saving a state there if asked)."""
    g = GAME
    g.load(state)
    for t, b in sorted(presses):
        if t + HOLD <= g.tick:
            continue  # before the state
        if t > g.tick:
            g.step(t - g.tick)
        g.pad(int(b, 16))
        g.step(HOLD)
        g.pad(0)
    if until > g.tick:
        g.step(until - g.tick)
    if save:
        g.save(save)


def ended(state, presses, unit, check):
    """The unit's turn is over: its state word u+0x34 is 15, or its CT has been set again."""
    play(state, presses, check)
    return GAME.i32(unit + 0x34) == 15 or GAME.i32(unit + 0x138) > 0


def main():
    plan = json.load(open(sys.argv[1], encoding="utf-8"))
    out = sys.argv[2]
    log = open(out + '.log', 'w', encoding="utf-8")
    state, done, prev = plan['state'], [], plan['start']
    for si, step in enumerate(plan['steps']):
        unit = int(step['unit'], 16)
        base = [(int(t), b) for t, b in step['presses']]
        gaps = [base[0][0] - prev] + [base[i][0] - base[i - 1][0] for i in range(1, len(base))]
        keep = []  # (gap, buttons) fixed so far
        for k, (_, b) in enumerate(base):
            def presses_with(g, drop=False):
                fixed = list(keep) + ([] if drop else [(g, b)])
                rest = [(gaps[j], base[j][1]) for j in range(k + 1, len(base))]
                t, ps = prev, []
                for gg, bb in fixed + rest:
                    t += gg
                    ps.append((t, bb))
                return ps
            ps = presses_with(0, drop=True)
            if ps and ended(state, done + ps, unit, ps[-1][0] + SETTLE):
                print(f'step {si} press {k}: not needed', file=log, flush=True)
                continue
            lo, hi = MIN_GAP, gaps[k]  # hi is known to work
            while hi - lo > 1:
                mid = (lo + hi) // 2
                ps = presses_with(mid)
                if ended(state, done + ps, unit, ps[-1][0] + SETTLE):
                    hi = mid
                else:
                    lo = mid
            if lo == MIN_GAP:
                ps = presses_with(lo)
                if ended(state, done + ps, unit, ps[-1][0] + SETTLE):
                    hi = lo
            keep.append((hi, b))
            print(f'step {si} press {k} ({b}): gap {hi} (was {gaps[k]})', file=log, flush=True)
        t = prev
        for g, b in keep:
            t += g
            done.append((t, b))
        prev = t
        # checkpoint just after the step's last press
        save = os.path.join(WORK, f'step{si}.state')
        if os.path.exists(save):
            os.remove(save)
        play(state, done, prev + HOLD + 1, save=save)
        if os.path.exists(save):
            state = save
        print(f'step {si} done at {prev}', file=log, flush=True)
        with open(out, 'w', encoding="utf-8") as f:
            f.write('PS2XMOV 1\n')
            for tt, bb in done:
                f.write(f'{tt} {bb}\n{tt + HOLD} 0000\n')


with Game() as GAME:
    GAME.step(30)
    main()
